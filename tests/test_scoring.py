from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.models import Exam, Project, Question
from backend.store import Store

from backend.scoring import ScoringResult, evaluate


@pytest.fixture
def configured_question() -> Question:
    return Question.model_validate({
        'kind': 'multiple_choice', 'score': 3,
        'scoring': {'correct_options': list('ABC'), 'rules': [
            {'score': 3, 'conditions': [{'variable': 'is_exact_match', 'operator': '==', 'value': True}]},
            {'score': 1.5, 'conditions': [
                {'variable': 'correct_selected_count', 'operator': '>=', 'value': 1},
                {'variable': 'incorrect_selected_count', 'operator': '==', 'value': 0},
            ]},
            {'score': 0, 'conditions': [{'variable': 'incorrect_selected_count', 'operator': '>', 'value': 0}]},
            {'score': 0, 'conditions': [{'variable': 'is_blank', 'operator': '==', 'value': True}]},
        ]},
    })


@pytest.mark.parametrize(('selection', 'score', 'rule'), [
    ('ABC', 3, 0), ('AB', 1.5, 1), ('AC', 1.5, 1), ('A', 1.5, 1), ('BC', 1.5, 1),
    ('ABD', 0, 2), ('AD', 0, 2), ('D', 0, 2), ('', 0, 3), ('AA', 1.5, 1), ('CBBA', 3, 0),
])
def test_example(configured_question: Question, selection: str, score: float, rule: int) -> None:
    assert evaluate(configured_question, selection) == ScoringResult(score=score, matched_rule_index=rule)


def test_priority_and_fallback(configured_question: Question) -> None:
    policy = configured_question.scoring
    assert policy is not None
    policy.rules[0], policy.rules[1] = policy.rules[1], policy.rules[0]
    assert evaluate(configured_question, list('ABC')) == ScoringResult(score=1.5, matched_rule_index=0)
    policy.rules = policy.rules[:1]
    policy.default_score = .25
    assert evaluate(configured_question, ['A', 'D']) == ScoringResult(score=.25)
    assert evaluate(configured_question, []) == ScoringResult(score=.25)


@pytest.mark.parametrize(('variable', 'operator', 'value', 'matches'), [
    ('correct_option_count', '!=', 2, True), ('correct_option_count', '!=', 3, False),
    ('selected_option_count', '<', 2, True), ('selected_option_count', '<', 1, False),
    ('selected_option_count', '<=', 1, True), ('selected_option_count', '<=', 0, False),
    ('is_blank', '!=', True, True),
])
def test_remaining_comparisons(configured_question: Question, variable: str, operator: str,
                               value: int | bool, matches: bool) -> None:
    data = configured_question.model_dump()
    data['scoring']['rules'] = [{'score': 2, 'conditions': [
        {'variable': variable, 'operator': operator, 'value': value},
    ]}]
    assert evaluate(Question.model_validate(data), ['A', 'A']) == ScoringResult(
        score=2 if matches else 0, matched_rule_index=0 if matches else None,
    )


@pytest.mark.parametrize(('field', 'invalid'), [
    ('conditions', []),
    ('conditions', [{'variable': 'missing', 'operator': '==', 'value': 0}]),
    ('conditions', [{'variable': 'selected_option_count', 'operator': 'OR', 'value': 0}]),
    ('conditions', [{'variable': 'selected_option_count', 'operator': '=='}]),
    ('conditions', [{'variable': 'selected_option_count', 'operator': '==', 'value': '1'}]),
    ('conditions', [{'variable': 'selected_option_count', 'operator': '==', 'value': True}]),
    ('conditions', [{'variable': 'selected_option_count', 'operator': '==', 'value': -1}]),
    ('conditions', [{'variable': 'is_blank', 'operator': '==', 'value': 1}]),
    ('conditions', [{'variable': 'is_blank', 'operator': '>', 'value': False}]),
    ('score', -1), ('score', 3.01), ('score', '2'),
    ('default_score', 3.01), ('default_score', -1),
    ('correct_options', []), ('correct_options', ['A', 'A']), ('correct_options', ['Z']),
    ('kind', 'single_choice'),
])
def test_api_rejects_invalid_policy(tmp_path: Path, configured_question: Question, field: str, invalid: object) -> None:
    client = TestClient(create_app(tmp_path / 'validation.sqlite3'))
    project = client.post('/api/exams').json()
    question = configured_question.model_dump(mode='json')
    project['exam']['questions'] = [question]
    if field in ('conditions', 'score'):
        question['scoring']['rules'][0][field] = invalid
    elif field == 'kind':
        question[field] = invalid
    else:
        question['scoring'][field] = invalid
    assert client.put(f"/api/exams/{project['exam']['id']}", json=project).status_code == 422


def test_reload_evaluation_and_export_regressions(tmp_path: Path, configured_question: Question) -> None:
    path = tmp_path / 'scoring.sqlite3'
    store = Store(path)
    legacy = Project(exam=Exam(questions=[configured_question.model_copy(update={'scoring': None}),
                                         Question(), Question(kind='written')]))
    store.save('exams', legacy.exam.id, legacy)
    client = TestClient(create_app(path))
    url = f'/api/exams/{legacy.exam.id}'
    before = client.get(url).json()
    for question in before['exam']['questions']:
        assert client.post(f"{url}/questions/{question['id']}/score", json={'selected_options': []}).status_code == 409
        del question['scoring']
    assert client.put(url, json=before).status_code == 200
    assert Project.model_validate(before) == legacy
    scored = Project.model_validate(before)
    scored.exam.questions[0] = configured_question
    payload = scored.model_dump(mode='json')
    assert client.put(url, json=payload).status_code == 200

    reopened = TestClient(create_app(path))
    assert reopened.get(url).json() == payload
    score_url = f'{url}/questions/{configured_question.id}/score'
    result = reopened.post(score_url, json={'selected_options': ['B', 'A', 'A']})
    assert result.json() == {'score': 1.5, 'matched_rule_index': 1}
    assert reopened.post(score_url, json={'selected_options': 'ABC'}).status_code == 422
    assert reopened.post(f'{url}/questions/unknown/score', json={'selected_options': []}).status_code == 404
    for export in ('pdf', 'json'):
        original = reopened.post(f'/api/export/{export}', json=before)
        configured = reopened.post(f'/api/export/{export}', json=payload)
        assert original.status_code == configured.status_code == 200
        assert original.content == configured.content


def test_single_choice_answer_scoring() -> None:
    question = Question(kind='single_choice', score=4, options=['A', 'B'],
                        option_ids=['opt-a', 'opt-b'],
                        answer_key={'correct_option_id': 'opt-b'})
    assert evaluate(question, ['opt-b']) == ScoringResult(score=4)
    assert evaluate(question, ['opt-a']) == ScoringResult(score=0)
    assert evaluate(question, []) == ScoringResult(score=0)
    assert evaluate(question, ['opt-b', 'opt-a']) == ScoringResult(score=0)


def test_single_choice_missing_key_is_explicit() -> None:
    question = Question(kind='single_choice', options=['A', 'B'], option_ids=['a', 'b'])
    result = evaluate(question, ['a'])
    assert result is not None
    assert result.status == 'configuration_error'
    assert result.message and 'Configure a correct answer' in result.message


@pytest.mark.parametrize('key', [
    {'correct_option_id': 'missing'}, {'correct_option_id': ''},
])
def test_single_choice_rejects_invalid_key(key: dict[str, str]) -> None:
    with pytest.raises(ValueError, match='answer key'):
        Question(kind='single_choice', options=['A', 'B'], option_ids=['a', 'b'], answer_key=key)


def test_single_choice_key_tracks_option_identity_across_rename_and_reorder() -> None:
    question = Question(kind='single_choice', options=['A', 'B'], option_ids=['a', 'b'],
                        answer_key={'correct_option_id': 'b'})
    renamed = question.model_copy(update={'options': ['Alpha', 'B']})
    assert evaluate(renamed, ['b']) == ScoringResult(score=1)
    reordered = question.model_copy(update={'options': ['B', 'A'], 'option_ids': ['b', 'a']})
    assert evaluate(reordered, ['b']) == ScoringResult(score=1)
    with pytest.raises(ValueError, match='answer key'):
        Question.model_validate({**question.model_dump(), 'options': ['A', 'C'], 'option_ids': ['a', 'c']})


def test_api_reports_single_choice_configuration_error(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'single.sqlite3'))
    project = client.post('/api/exams').json()
    question = Question(kind='single_choice').model_dump(mode='json')
    project['exam']['questions'] = [question]
    assert client.put(f"/api/exams/{project['exam']['id']}", json=project).status_code == 200
    response = client.post(
        f"/api/exams/{project['exam']['id']}/questions/{question['id']}/score",
        json={'selected_options': ['A']},
    )
    assert response.status_code == 409
    assert 'Configure a correct answer' in response.json()['detail']


def test_single_choice_key_survives_persistence_and_legacy_loading(tmp_path: Path) -> None:
    path = tmp_path / 'single-reopen.sqlite3'
    store = Store(path)
    configured = Question(kind='single_choice', options=['A', 'B'], option_ids=['a', 'b'],
                          answer_key={'correct_option_id': 'b'})
    project = Project(exam=Exam(questions=[configured, Question(kind='single_choice')]))
    store.save('exams', project.exam.id, project)
    reopened = Store(path).get('exams', project.exam.id, Project)
    assert reopened is not None
    assert reopened.exam.questions[0].answer_key == configured.answer_key
    assert reopened.exam.questions[1].answer_key is None