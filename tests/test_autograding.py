from pathlib import Path

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.haiku import GradeResult
from backend.models import Project, Question
from backend.answer_keys import import_answer_keys


class StubGrader:
    config = type('Config', (), {'model': 'mock-haiku'})()

    def __init__(self):
        self.calls = 0

    def grade(self, prompt, *, expected_question_id, expected_max_score):
        self.calls += 1
        return GradeResult.model_validate({
            'question_id': expected_question_id, 'awarded_score': 2, 'max_score': expected_max_score,
            'verdict': 'partially_correct', 'reasoning': 'Partial evidence',
            'rubric_breakdown': {'criterion': 2}, 'confidence': .8, 'needs_human_review': False,
        })


def test_v2_import_and_auto_grading_history(tmp_path: Path):
    exam = Project().exam
    question = Question(id='q-a', number='1', kind='short_answer', title='Explain', score=2,
                        reference_answers=['reference'], rubric=[{'criterion': 'criterion', 'points': 2}])
    exam.questions.append(question)
    csv = ('schema_version,question,question_id,kind,score,reference_answer,rubric,acceptable_answers\n'
           '2,1,q-a,short_answer,2,reference,"[{""criterion"":""criterion"",""points"":2}]",\n')
    app = create_app(tmp_path / 'grading.sqlite3')
    client = TestClient(app)
    client.post('/api/exams', json={'exam': exam.model_dump(mode='json'), 'template': Project().template.model_dump(mode='json')})
    imported = client.post('/api/answer-keys/preview', json={'exam': exam.model_dump(mode='json'), 'csv': csv})
    assert imported.status_code == 200, imported.text
    assert imported.json()['problems'] == []
    assert imported.json()['questions'][0]['id'] == 'q-a'


def test_v2_preview_creates_subjective_question_with_typed_rubric(tmp_path: Path):
    client = TestClient(create_app(tmp_path / 'preview.sqlite3'))
    content = ('schema_version,question,question_id,kind,score,reference_answer,rubric,acceptable_answers\n'
               '2,1,new-q,short_answer,2,reference,"[{""criterion"":""criterion"",""points"":2}]",synonym\n')
    response = client.post('/api/answer-keys/preview', json={
        'exam': Project().exam.model_dump(mode='json'), 'csv': content,
    })
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview['problems'] == []
    assert preview['created'] == ['1']
    question = Question.model_validate(preview['questions'][0])
    assert question.source_import_version == '2'
    assert question.source_import_data['question_id'] == 'new-q'
    assert question.rubric[0].points == 2
    assert question.reference_answers == ['reference']
    assert question.acceptable_answers == ['synonym']


def test_jev_gate_and_manual_fallback_on_auto_grade_endpoint(tmp_path: Path):
    from backend.models import AutoGradeRecord, ScanSession
    from backend.ocr.result_schema import OcrAnswerResult, OcrAttempt, OcrRecognition
    from backend.ocr.service import OcrRun
    from backend.store import Store
    from datetime import datetime, timezone

    project = Project()
    question = Question(id='q-manual', number='1', kind='short_answer', score=2)
    project.exam.questions.append(question)
    grader = StubGrader()
    app = create_app(tmp_path / 'manual.sqlite3', haiku_client=grader)
    client = TestClient(app)
    client.post('/api/exams', json=project.model_dump(mode='json'))
    Store(tmp_path / 'manual.sqlite3').save('exams', project.exam.id, project)
    scan = ScanSession(id='scan-1', examination_id=project.exam.id, original_filename='x.pdf', original_path='x.pdf')
    Store(tmp_path / 'manual.sqlite3').save('scans', scan.id, scan)
    from backend.ocr.result_schema import SemanticValidation
    validation = SemanticValidation(status='failed', verdict='anomalous', confidence=.9, reason='mock anomaly', requested_at='now', responded_at='now')
    attempt = OcrAttempt(engine='mock', preprocessing='none', recognition=OcrRecognition(recognized_text='answer'), validation='rejected', semantic_validation=validation)
    rejected = OcrRun(scan_id=scan.id, result=OcrAnswerResult(question_id=question.id, recognized_text='answer',
        ocr_status='pending', image_reference=('crops/test.png',), attempts=(attempt,), auto_grading_allowed=False, needs_human_review=False, grading_status='blocked'))
    Store(tmp_path / 'manual.sqlite3').save('ocr', rejected.id, rejected)
    response = client.post(f'/api/scans/{scan.id}/grades/automatic/{question.id}')
    assert response.status_code == 409
    assert grader.calls == 0


def test_legacy_subjective_import_does_not_require_reference_answer(tmp_path: Path):
    exam = Project().exam
    content = 'question,kind,score,title\n1,short_answer,5,Explain briefly\n'
    _, problems, created, _ = import_answer_keys(exam, content)
    assert problems == []
    assert created == ['1']
    assert exam.questions[0].reference_answers == []


def test_v2_reimport_preserves_existing_configuration(tmp_path: Path):
    exam = Project().exam
    question = Question(id='stable-q', number='1', kind='short_answer', score=4,
                        reference_answers=['existing'], rubric=[{'criterion': 'criterion', 'points': 4}])
    exam.questions.append(question)
    content = ('schema_version,question,question_id,kind,score,reference_answer,rubric,acceptable_answers\n'
               '2,1,stable-q,short_answer,4,replacement,"[{""criterion"":""criterion"",""points"":4}]",\n')
    _, problems, _, _ = import_answer_keys(exam, content)
    assert problems
    assert question.reference_answers == ['existing']


def test_v2_reimport_rejects_objective_answer_change(tmp_path: Path):
    exam = Project().exam
    question = Question(id='stable-choice', number='1', kind='single_choice', options=['A', 'B', 'C', 'D'],
                        answer_key={'correct_option_id': 'A'})
    exam.questions.append(question)
    content = ('schema_version,question,question_id,kind,score,answer\n'
               '2,1,stable-choice,single_choice,1,B\n')
    _, problems, _, _ = import_answer_keys(exam, content)
    assert problems
    assert question.answer_key.correct_option_id == 'A'


def test_objective_scoring_remains_deterministic(tmp_path: Path):
    app = create_app(tmp_path / 'objective.sqlite3')
    client = TestClient(app)
    project = Project()
    question = Question(id='choice', number='1', kind='single_choice', options=['A', 'B', 'C', 'D'],
                        answer_key={'correct_option_id': 'A'})
    project.exam.questions.append(question)
    client.post('/api/exams', json=project.model_dump(mode='json'))
    from backend.store import Store
    Store(tmp_path / 'objective.sqlite3').save('exams', project.exam.id, project)
    result = client.post(f'/api/exams/{project.exam.id}/questions/{question.id}/score', json={'selected_options': ['A']})
    assert result.status_code == 200
    assert result.json()['score'] == question.score
