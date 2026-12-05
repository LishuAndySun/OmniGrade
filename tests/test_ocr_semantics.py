from datetime import datetime
import json

import cv2
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.haiku import HaikuClient, HaikuConfig
from backend.models import Exam, Project, Question, ScanSession
from backend.ocr.paddle_engine import PaddleOcrEngine
from backend.ocr.result_schema import OcrAnswerResult, OcrAttempt, OcrRecognition
from backend.ocr.service import OcrRun, OcrService
from backend.store import Store


def decision(status):
    return {'status': status, 'verdict': 'valid' if status == 'passed' else 'anomalous',
            'confidence': 0.85, 'reason': 'OCR legibility check',
            'anomalies': [] if status == 'passed' else ['Unreadable symbol'],
            'issues': [], 'provider': {'model': 'test'}}


class Validator:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.calls = []

    def validate_ocr_semantics(self, *, transcript, context=None):
        self.calls.append((transcript, context))
        outcome = next(self.outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def setup_service(tmp_path, validator, recognized_text='raw 中文'):
    root = tmp_path / 'test_scans' / 'scan'
    root.mkdir(parents=True)
    path = root / 'q-p1-r1.png'
    assert cv2.imwrite(str(path), np.zeros((2, 2), dtype=np.uint8))
    store = Store(tmp_path / 'test.sqlite3')
    session = ScanSession(id='scan', examination_id='exam', original_filename='input.png',
                          original_path='input.png', subjective_crops={'q': [str(path)]},
                          manual_scores={'q': 7})
    store.save('scans', session.id, session)
    engine = PaddleOcrEngine(lambda image: OcrRecognition(recognized_text=recognized_text))
    return OcrService(store, tmp_path / 'test_scans', engine, validator), session


@pytest.mark.parametrize('retry_outcome', ['success', 'newer_rejected_ocr', 'teacher_grade'])
def test_failed_haiku_grade_retry_uses_latest_validated_ocr(tmp_path, retry_outcome):
    validator = Validator([decision('passed'), *[decision('failed')] * 4])
    service, scan = setup_service(tmp_path, validator, recognized_text='AI')
    question = Question(id='q', kind='written', title='Name the field', score=5,
                        reference_answers=['Artificial intelligence'], acceptable_answers=['AI'],
                        rubric=[{'criterion': 'Field identified', 'points': 5}])
    project = Project(exam=Exam(id=scan.examination_id, questions=[question]))
    service.store.save('exams', scan.examination_id, project)
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        submitted = json.loads(payload['messages'][-1]['content'])
        requests.append(submitted)
        if len(requests) == 1:
            return httpx.Response(200, text='<html>Provider error</html>')
        grade = {'question_id': submitted['question_id'], 'max_score': submitted['max_score'],
                 'awarded_score': 4, 'verdict': 'partially_correct', 'reasoning': 'Partial credit',
                 'rubric_breakdown': {'Field identified': 4}, 'confidence': .9, 'needs_human_review': False}
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(grade)}}]})

    haiku = HaikuClient(HaikuConfig(base_url='https://mock.invalid/v1', model='test-haiku', api_key_env='TEST_HAIKU_KEY'),
                        api_key='test-placeholder', transport=httpx.MockTransport(respond))
    client = TestClient(create_app(tmp_path / 'test.sqlite3', ocr_engine=service.engine,
                                   semantic_validator=validator, haiku_client=haiku))
    scan_url = f'/api/scans/{scan.id}'
    ocr_url = f'{scan_url}/ocr/{question.id}'
    retry_url = f'{scan_url}/grades/automatic/{question.id}'
    first_run = client.post(ocr_url)
    assert first_run.status_code == 201, first_run.text
    assert first_run.json()['result']['auto_grading_allowed']
    assert requests[0]['question_id'] == question.id
    assert requests[0]['max_score'] == question.score
    assert 'Student answer: AI' in requests[0]['grading_material']
    failed, = client.get(f'{scan_url}/grades/automatic').json()
    assert failed['status'] == 'needs_review'
    assert failed['error'] == 'non_json_response'
    assert failed['score'] is None

    if retry_outcome == 'newer_rejected_ocr':
        rejected = client.post(ocr_url)
        assert rejected.status_code == 201
        assert not rejected.json()['result']['auto_grading_allowed']
        retry = client.post(retry_url)
        assert retry.status_code == 409
        assert retry.json()['detail'] == 'OCR semantic validation has not passed.'
    elif retry_outcome == 'teacher_grade':
        assert client.put(f'{scan_url}/grades/{question.id}', json={'score': 3}).status_code == 200
        retry = client.post(retry_url)
        assert retry.status_code == 409
        assert client.get(scan_url).json()['manual_grades'][question.id]['score'] == 3
    else:
        retry = client.post(retry_url)
        assert retry.status_code == 201, retry.text
        completed = retry.json()
        assert completed['status'] == 'complete'
        assert completed['score'] == 4
        assert completed['original_text'] == 'AI'
        assert completed['model'] == 'test-haiku'
        assert client.get(scan_url).json()['auto_grade_history'] == [failed, completed]
        assert requests == [requests[0], requests[0]]
        assert len(validator.calls) == 1
        return

    assert len(requests) == 1
    assert client.get(scan_url).json()['auto_grade_history'] == [failed]


@pytest.mark.parametrize('statuses, expected', [
    (['passed'], 'validated'),
    (['failed', 'passed'], 'validated'),
    (['failed'] * 4, 'needs_review'),
])
def test_semantic_decisions_persist_and_gate_grading(tmp_path, statuses, expected):
    validator = Validator([decision(status) for status in statuses])
    service, session = setup_service(tmp_path, validator)
    run = service.process(session, 'q')
    assert run.result.ocr_status == expected
    assert run.result.auto_grading_allowed is (expected == 'validated')
    assert run.result.recognized_text == 'raw 中文'
    assert len(run.result.attempts) == len(statuses)
    assert len({attempt.id for attempt in run.result.attempts}) == len(statuses)
    assert len(run.attempt_crops) == len(statuses)
    for attempt, status in zip(run.result.attempts, statuses):
        validation = attempt.semantic_validation
        assert validation.status == status
        assert validation.verdict == decision(status)['verdict']
        assert validation.confidence == 0.85
        assert validation.reason == 'OCR legibility check'
        assert list(validation.anomalies) == decision(status)['anomalies']
        assert datetime.fromisoformat(validation.responded_at) >= datetime.fromisoformat(validation.requested_at)
    assert service.store.get('ocr', run.id, OcrRun) == run
    assert service.store.get('scans', session.id, ScanSession).manual_scores == {'q': 7}
    second = service.process(session, 'q')
    assert second.id != run.id
    assert len(service.history(session.id)) == 2


@pytest.mark.parametrize('outcome', [None, RuntimeError('secret'), {'status': 'passed'},
    {'status': 'unavailable', 'issues': ['offline'], 'error_code': 'transport'},
    {**decision('passed'), 'confidence': True}, {**decision('passed'), 'confidence': float('nan')}])
def test_unavailable_and_malformed_validation_fail_closed(tmp_path, outcome):
    validator = Validator([outcome])
    service, session = setup_service(tmp_path, validator)
    run = service.process(session, 'q')
    assert run.result.ocr_status == 'needs_review'
    assert not run.result.auto_grading_allowed
    assert len(run.result.attempts) == 1
    validation = run.result.attempts[0].semantic_validation
    assert validation.status == 'unavailable'
    assert validation.requested_at and validation.responded_at
    assert 'secret' not in run.model_dump_json()
    assert run.completed_at
    assert service.store.get('ocr', run.id, OcrRun) == run



@pytest.mark.parametrize('text', ['RAT', 'AI', 'Yes', '光合作用', 'The answer is 42.'])
def test_short_essay_answers_are_valid_and_context_is_preserved(tmp_path, text):
    validator = Validator([decision('passed')])
    service, session = setup_service(tmp_path, validator, recognized_text=text)
    question = Question(id='q', kind='written', title='Explain your answer')
    service.store.save('exams', session.examination_id, Project(exam=Exam(id=session.examination_id, questions=[question])))
    run = service.process(session, 'q')
    assert run.result.ocr_status == 'validated'
    assert run.result.auto_grading_allowed
    context = validator.calls[0][1]
    assert context['question_type'] == 'written'
    assert context['question_text'] == 'Explain your answer'


def test_client_validation_timestamps_are_preserved(tmp_path):
    outcome = {**decision('passed'), 'requested_at': '2026-01-01T00:00:00+00:00',
               'responded_at': '2026-01-01T00:00:01+00:00'}
    service, session = setup_service(tmp_path, Validator([outcome]))
    run = service.process(session, 'q')
    validation = run.result.attempts[0].semantic_validation
    assert validation.requested_at == outcome['requested_at']
    assert validation.responded_at == outcome['responded_at']
    assert service.store.get('ocr', run.id, OcrRun) == run


@pytest.mark.parametrize('text', ['RAT', 'AI', 'Yes', '光合作用', 'The answer is 42.'])
def test_short_essay_answers_reach_validator_without_length_based_rejection(tmp_path, text):
    validator = Validator([decision('passed')])
    service, session = setup_service(tmp_path, validator, recognized_text=text)
    question = Question(id='q', kind='written', title='Explain your answer')
    service.store.save('exams', session.examination_id, Project(exam=Exam(id=session.examination_id, questions=[question])))
    run = service.process(session, 'q')
    assert run.result.ocr_status == 'validated'
    assert run.result.auto_grading_allowed
    assert validator.calls[0][0] == text
    assert validator.calls[0][1] == {
        'question_id': 'q', 'question_number': '', 'blank_count': 1,
        'question_type': 'written', 'question_text': 'Explain your answer',
    }


def test_unconfigured_jev_persists_review_and_historical_records_fail_closed(tmp_path):
    service, session = setup_service(tmp_path, None)
    client = TestClient(create_app(tmp_path / 'test.sqlite3', ocr_engine=service.engine))
    response = client.post('/api/scans/scan/ocr/q')
    assert response.status_code == 201
    result = response.json()['result']
    assert result['ocr_status'] == 'needs_review'
    assert not result['auto_grading_allowed']
    validation = result['attempts'][0]['semantic_validation']
    assert validation['status'] == 'unavailable'
    assert validation['error_code'] == 'invalid_configuration'
    assert 'not configured' in validation['issues'][0]
    assert len(client.get('/api/scans/scan/ocr').json()) == 1
    recognition = OcrRecognition(recognized_text='old')
    for validation, status in [(None, 'recognized'), ('accepted', 'validated')]:
        historical = OcrAnswerResult(question_id='q', image_reference=('q.png',),
            recognized_text='old', ocr_status=status,
            attempts=(OcrAttempt(engine='old', preprocessing='original', recognition=recognition,
                                 validation=validation),))
        assert not historical.auto_grading_allowed
        with pytest.raises(ValueError, match='semantic validation pass'):
            OcrAnswerResult.model_validate({**historical.model_dump(), 'auto_grading_allowed': True})
