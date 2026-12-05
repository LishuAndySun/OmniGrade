import json
import logging
import subprocess
from datetime import datetime

import httpx
import pytest
from pydantic import ValidationError

from backend.models import Question
from backend.ocr.jev import JevConfig, JevSemanticValidator, JevValidationError
from backend.ocr.result_schema import OcrRecognition


@pytest.fixture
def config(monkeypatch):
    def find_password(args, **kwargs):
        assert args == ['/usr/bin/security', 'find-generic-password', '-s', 'OmniGrade Jev', '-a', 'jev', '-w']
        assert kwargs['capture_output'] is True
        assert kwargs['timeout'] > 0
        return subprocess.CompletedProcess(args, 0, b'private-test-key\n', b'')

    monkeypatch.setattr('backend.ocr.jev.subprocess.run', find_password)
    return JevConfig(base_url='https://jev.example/v1/', model='jev')


def decision(**overrides):
    return {'verdict': 'valid', 'confidence': 0.95, 'reason': 'Readable OCR', 'anomalies': [], **overrides}


def validator(config, content, status_code=200):
    def respond(request):
        assert request.url == 'https://jev.example/v1/chat/completions'
        assert request.headers['Authorization'] == 'Bearer private-test-key'
        assert request.extensions['timeout']['read'] == config.timeout
        payload = json.loads(request.content)
        assert payload['model'] == 'jev'
        assert payload['response_format'] == {'type': 'json_object'}
        assert 'Return one JSON object only' in payload['messages'][0]['content']
        prompt = payload['messages'][0]['content']
        assert 'only OCR transcription reliability' in prompt
        assert 'Never evaluate answer correctness, opinions, or answer quality' in prompt
        assert 'Never correct or rewrite the transcript' in prompt
        assert 'Do not classify OCR text as anomalous merely because it is short' in prompt
        assert 'Length alone must never be the basis' in prompt
        return httpx.Response(status_code, json={'choices': [{'message': {'content': content}}]})
    return JevSemanticValidator(config, api_key='private-test-key', transport=httpx.MockTransport(respond))


@pytest.mark.parametrize('verdict,status', [('valid', 'passed'), ('anomalous', 'failed')])
def test_structured_response_and_protocol_adapter(config, verdict, status):
    external = decision(verdict=verdict, anomalies=['Broken glyph'] if verdict == 'anomalous' else [])
    client = validator(config, json.dumps(external))
    result = client.validate_ocr_semantics(transcript='答案', context={'question': '题目'})
    assert {field: result[field] for field in external} == external
    assert result['status'] == status
    assert result['issues'] == external['anomalies']
    assert result['provider'] == {'model': 'jev'}
    assert result['error_code'] is None
    assert 'corrected_transcript' not in result
    assert datetime.fromisoformat(result['requested_at']) <= datetime.fromisoformat(result['responded_at'])
    assert client.validate(Question(kind='written'), OcrRecognition(recognized_text='答案')) is (status == 'passed')


@pytest.mark.parametrize('confidence', [0, 1, 0.5])
def test_numeric_confidence_boundaries(config, confidence):
    result = validator(config, json.dumps(decision(confidence=confidence))).validate_ocr_semantics(transcript='text')
    assert result['confidence'] == confidence
    assert result['status'] == 'passed'


@pytest.mark.parametrize('overrides', [
    {'confidence': True}, {'confidence': False}, {'confidence': float('nan')},
    {'confidence': float('inf')}, {'confidence': -0.1}, {'confidence': 1.1},
    {'confidence': '0.5'}, {'confidence': None}, {'verdict': 'passed'},
    {'verdict': True}, {'reason': 1}, {'reason': None},
    {'anomalies': 'none'}, {'anomalies': [1]}, {'anomalies': None},
    {'corrected_transcript': 'rewrite'}, {'extra': 1},
])
def test_strict_decisions_fail_closed(config, overrides):
    client = validator(config, json.dumps(decision(**overrides)))
    result = client.validate_ocr_semantics(transcript='text')
    assert result['status'] == 'unavailable'
    assert result['error_code'] == 'invalid_response'
    assert result.get('diagnostic', '').startswith('decision_schema_mismatch; fields=')
    assert result['verdict'] is None
    with pytest.raises(JevValidationError, match='Semantic validation unavailable'):
        client.validate(Question(kind='written'), OcrRecognition(recognized_text='text'))


@pytest.mark.parametrize('content', ['not json', '{}', '{"status":"passed","issues":[],"corrected_transcript":null}'])
def test_malformed_decisions_fail_closed(config, content):
    assert validator(config, content).validate_ocr_semantics(transcript='text')['error_code'] == 'invalid_response'


@pytest.mark.parametrize('field', ['verdict', 'confidence', 'reason', 'anomalies'])
def test_decision_fields_are_required(config, field):
    external = decision()
    del external[field]
    assert validator(config, json.dumps(external)).validate_ocr_semantics(transcript='text')['status'] == 'unavailable'


@pytest.mark.parametrize('status_code', [302, 401, 429, 500])
def test_http_errors_are_redacted(config, status_code):
    result = validator(config, 'private-test-key', status_code).validate_ocr_semantics(transcript='text')
    assert result['status'] == 'unavailable'
    assert result['error_code'] == 'http_error'
    assert 'private-test-key' not in repr(result)


@pytest.mark.parametrize('content', [
    pytest.param(decision(), id='structured-object'),
    pytest.param([{'type': 'text', 'text': json.dumps(decision())}], id='text-content-block'),
])
def test_supported_structured_content_formats(config, content):
    response = {'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]}
    result = JevSemanticValidator(config, transport=httpx.MockTransport(
        lambda _request: httpx.Response(200, json=response)
    )).validate_ocr_semantics(transcript='text')
    assert result['status'] == 'passed'
    assert result['verdict'] == 'valid'


@pytest.mark.parametrize('envelope', [{}, {'choices': []}, {'choices': [None]}, {'choices': [{'message': {'content': None}}]}])
def test_malformed_envelope_fails_closed(config, envelope):
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, json=envelope))
    client = JevSemanticValidator(config, api_key='private-test-key', transport=transport)
    assert client.validate_ocr_semantics(transcript='text')['error_code'] == 'invalid_response'


def test_non_json_http_200_reports_safe_body_classification(config):
    response = httpx.Response(200, text='<!doctype html><html>provider landing page</html>', headers={'content-type': 'text/html'})
    client = JevSemanticValidator(config, api_key='private-test-key', transport=httpx.MockTransport(lambda _request: response))
    result = client.validate_ocr_semantics(transcript='text')
    assert result['error_code'] == 'invalid_response'
    assert result['diagnostic'] == 'http_200_non_json_body; content_type=text/html; body_kind=html'
    assert 'provider landing page' not in repr(result)
    assert 'private-test-key' not in repr(result)


@pytest.mark.parametrize('error,code', [(httpx.ConnectError, 'transport_error'), (httpx.ReadTimeout, 'timeout')])
def test_transport_failure_and_timeout_are_redacted(config, error, code):
    def fail(request):
        raise error('private-test-key', request=request)
    result = JevSemanticValidator(config, transport=httpx.MockTransport(fail)).validate_ocr_semantics(transcript='text')
    assert result['status'] == 'unavailable'
    assert result['error_code'] == code
    assert 'private-test-key' not in repr(result)
    assert datetime.fromisoformat(result['requested_at']) <= datetime.fromisoformat(result['responded_at'])


@pytest.mark.parametrize('failure', ['missing', 'timeout', 'unavailable', 'invalid_output'])
def test_keychain_failure_blocks_http(config, monkeypatch, caplog, failure):
    def find_password(args, **kwargs):
        if failure == 'timeout':
            raise subprocess.TimeoutExpired(args, kwargs['timeout'], output=b'private-test-key')
        if failure == 'unavailable':
            raise FileNotFoundError('private-test-key')
        if failure == 'invalid_output':
            return subprocess.CompletedProcess(args, 0, b'private-test-key\ninvalid', b'')
        return subprocess.CompletedProcess(args, 44, b'private-test-key', b'private-test-key')

    monkeypatch.setattr('backend.ocr.jev.subprocess.run', find_password)
    monkeypatch.setenv('JEV_TEST_KEY', 'private-test-key')
    legacy_config = JevConfig.model_validate({**config.model_dump(), 'api_key_env': 'JEV_TEST_KEY'})

    def unexpected_request(_request):
        pytest.fail('Missing credentials must fail before HTTP')
    client = JevSemanticValidator(legacy_config, transport=httpx.MockTransport(unexpected_request))
    result = client.validate_ocr_semantics(transcript='text')
    assert result['error_code'] == 'missing_credentials'
    assert 'Keychain' in result['issues'][0]
    assert 'private-test-key' not in repr(result)
    assert 'private-test-key' not in caplog.text


def test_adapter_context_excludes_answer_content(config):
    def respond(request):
        payload = json.loads(request.content)
        context = json.loads(payload['messages'][1]['content'])['context']
        assert context == {'question_id': 'q1', 'question_number': '2', 'blank_count': 1}
        assert 'private reference answer' not in request.content.decode()
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(decision())}}]})
    client = JevSemanticValidator(config, transport=httpx.MockTransport(respond))
    question = Question(id='q1', number='2', kind='written', reference_answers=['private reference answer'])
    assert client.validate(question, OcrRecognition(recognized_text='text')) is True


def test_http_logs_hide_authorization_and_restore_other_requests(config, caplog):
    def respond(request):
        for name in ('httpx', 'httpcore.http11', 'httpcore.http2'):
            logging.getLogger(name).debug('Request headers %r', dict(request.headers))
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(decision())}}]})

    with caplog.at_level(logging.DEBUG):
        client = JevSemanticValidator(config, transport=httpx.MockTransport(respond))
        assert client.validate_ocr_semantics(transcript='text')['status'] == 'passed'
        logging.getLogger('httpx').debug('unrelated request remains visible')
    assert 'private-test-key' not in caplog.text
    assert 'authorization' not in caplog.text.lower()
    assert 'unrelated request remains visible' in caplog.text


def test_provider_echoed_secret_is_redacted(config):
    external = decision(reason='private-test-key', anomalies=['private-test-key'])
    result = validator(config, json.dumps(external)).validate_ocr_semantics(transcript='text')
    assert result['reason'] == '[REDACTED]'
    assert result['anomalies'] == ['[REDACTED]']
    assert 'private-test-key' not in repr(result)


@pytest.mark.parametrize('overrides', [
    {'api_key': 'secret'}, {'timeout': 0.0}, {'timeout': float('nan')},
    {'timeout': True}, {'timeout': '60'}, {'timeout': 301},
    {'base_url': 'https://user:secret@jev.example/v1'}, {'base_url': 'https://jev.example/v1?key=secret'},
    {'api_key_env': 'bad name'},
])
def test_configuration_rejects_invalid_fields(config, overrides):
    with pytest.raises(ValidationError):
        JevConfig.model_validate({**config.model_dump(), **overrides})


@pytest.mark.parametrize('field', ['timeout', 'timeout_seconds'])
def test_config_timeout_alias_and_http_setting(config, field):
    values = config.model_dump(exclude={'timeout'})
    loaded = JevConfig.model_validate({**values, field: 42})
    assert loaded.timeout == 42
    assert loaded.timeout_seconds == 42
    assert validator(loaded, json.dumps(decision())).validate_ocr_semantics(transcript='text')['status'] == 'passed'


def test_example_loads_and_invalid_file_is_redacted():
    config = JevConfig(base_url='https://jev.example/v1', model='jev', timeout=60)
    assert config.timeout == 60
    with pytest.raises(ValueError, match='Invalid Jev configuration'):
        JevConfig.from_file('examples/missing-jev.json')
