import json

import httpx
import pytest
from pydantic import ValidationError

from backend.haiku import GradeResult, HaikuClient, HaikuConfig, HaikuError, validate_grade


def result(**overrides):
    return {
        'question_id': 'q1', 'awarded_score': 2.0, 'max_score': 3.0,
        'verdict': 'partially_correct', 'reasoning': 'Some criteria met',
        'rubric_breakdown': {'method': 1.0, 'answer': 1.0},
        'confidence': 0.8, 'needs_human_review': False, **overrides,
    }


def config():
    return HaikuConfig(base_url='https://api.example/v1/', model='haiku', timeout=4.0, api_key_env='HAIKU_TEST_KEY')


def test_config_and_environment_key_only(monkeypatch):
    monkeypatch.setenv('HAIKU_TEST_KEY', 'secret-value')
    cfg = config()
    def respond(request):
        assert request.url == 'https://api.example/v1/chat/completions'
        assert request.headers['Authorization'] == 'Bearer secret-value'
        assert request.extensions['timeout']['read'] == 4.0
        payload = json.loads(request.content)
        assert payload['model'] == 'haiku'
        grading_input = json.loads(payload['messages'][1]['content'])
        assert grading_input == {'question_id': 'q1', 'max_score': 3.0, 'grading_material': 'question and answer'}
        content = result(question_id=grading_input['question_id'], max_score=grading_input['max_score'])
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(content)}}]})
    grade = HaikuClient(cfg, transport=httpx.MockTransport(respond)).grade(
        'question and answer', expected_question_id='q1', expected_max_score=3.0,
    )
    assert grade.awarded_score == 2.0
    assert 'secret-value' not in repr(grade)


@pytest.mark.parametrize('value', ['', '  '])
def test_empty_env_key_fails_before_request(monkeypatch, value):
    monkeypatch.setenv('HAIKU_TEST_KEY', value)
    client = HaikuClient(config(), transport=httpx.MockTransport(lambda _: pytest.fail('unexpected request')))
    with pytest.raises(HaikuError, match='missing_credentials'):
        client.grade('prompt', expected_question_id='q1', expected_max_score=3)


@pytest.mark.parametrize('content', [
    lambda value: f'```json\n{json.dumps(value)}\n```',
    lambda value: [{'type': 'text', 'text': json.dumps(value)}],
    lambda value: f'Here is the grade:\\n{json.dumps(value)}',
])
def test_common_provider_json_content_variants(monkeypatch, content):
    monkeypatch.setenv('HAIKU_TEST_KEY', 'secret-value')
    body = result()
    response = httpx.Response(200, json={'choices': [{'message': {'content': content(body)}}]})
    grade = HaikuClient(config(), transport=httpx.MockTransport(lambda _: response)).grade(
        'prompt', expected_question_id='q1', expected_max_score=3,
    )
    assert grade.question_id == 'q1'


def test_structured_result_is_strict():
    assert GradeResult.model_validate(result()).question_id == 'q1'
    for invalid in (
        result(extra='field'), result(awarded_score=True), result(confidence=1.1),
        result(verdict='maybe'), result(needs_human_review=1), result(rubric_breakdown={'x': '1'}),
    ):
        with pytest.raises(ValidationError):
            GradeResult.model_validate(invalid)


@pytest.mark.parametrize(('field', 'value', 'code'), [
    ('question_id', 'wrong', 'question_id_mismatch'),
    ('max_score', 4.0, 'score_out_of_range'),
    ('awarded_score', 3.1, 'score_out_of_range'),
])
def test_grade_bound_to_expected_question_and_max(field, value, code):
    with pytest.raises(HaikuError, match=code):
        validate_grade(result(**{field: value}), expected_question_id='q1', expected_max_score=3.0)


@pytest.mark.parametrize(('response', 'code'), [
    (httpx.Response(401, text='secret-value'), 'http_error'),
    (httpx.Response(200, json={'choices': []}), 'invalid_completion_envelope'),
    (httpx.Response(200, json={'choices': [{'message': {'content': '{bad'}}]}), 'invalid_grade_json'),
    (httpx.Response(200, text='<html>gateway error</html>'), 'non_json_response'),
    (httpx.Response(200, json={'choices': [{'message': {'content': ''}}]}), 'missing_grade_content'),
    (httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(result(extra="unexpected"))}}]}), 'invalid_grade_schema'),
    (httpx.Response(200, json={'choices': [{'finish_reason': 'length', 'message': {'content': json.dumps(result())}}]}), 'truncated_completion'),
])
def test_failures_are_safe(monkeypatch, response, code):
    monkeypatch.setenv('HAIKU_TEST_KEY', 'secret-value')
    client = HaikuClient(config(), transport=httpx.MockTransport(lambda _: response))
    with pytest.raises(HaikuError) as error:
        client.grade('prompt', expected_question_id='q1', expected_max_score=3)
    assert error.value.code == code
    assert 'secret-value' not in str(error.value)
