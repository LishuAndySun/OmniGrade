from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.models import Exam, Project, Question

EXAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'answer-key.example.csv'
ALL_FORMATS = Path(__file__).resolve().parents[1] / 'examples' / 'answer-key.all-formats.csv'


def preview(client: TestClient, exam: Exam | dict, csv: str):
    payload = exam if isinstance(exam, dict) else exam.model_dump(mode='json')
    return client.post('/api/answer-keys/preview', json={'exam': payload, 'csv': csv})


def test_preview_maps_question_and_answer_columns_by_header_name(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    response = preview(client, Exam(), 'answer,题号\nA,1\nA|C,2\n')
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['problems'] == []
    assert result['answers'] == {'1': 'A', '2': 'A|C'}
    assert [question['number'] for question in result['questions']] == ['1', '2']


def test_preview_uses_draft_numbering_and_preserves_existing_rules(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    project = Project.model_validate(client.post('/api/exams').json())
    project.exam.questions = [
        Question(id='single', options=['A', 'B, custom'], option_ids=['a', 'b']),
        Question(id='multi', number='1', kind='multiple_choice', score=2),
        Question(id='custom', number='3b', kind='multiple_choice', score=2, scoring={
            'correct_options': ['D'], 'default_score': 0.5,
            'rules': [{'score': 2, 'conditions': [{'variable': 'is_exact_match', 'operator': '==', 'value': True}]}],
        }),
        Question(id='omitted', answer_key={'correct_option_id': 'D'}),
    ]
    response = preview(client, project.exam, '\ufeffquestion,answer\r\n2,"B, custom"\r\n1,A|C\r\n3b,B|D\r\n')
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['problems'] == []
    assert result['answers'] == {'2': 'B, custom', '1': 'A|C', '3b': 'B|D'}
    single, multi, custom, omitted = result['questions']
    assert single['answer_key'] == {'correct_option_id': 'b'}
    assert custom['scoring'] == {
        **project.exam.questions[2].scoring.model_dump(mode='json'), 'correct_options': ['B', 'D'],
    }
    assert omitted['answer_key'] == {'correct_option_id': 'D'}
    url = f'/api/exams/{project.exam.id}'
    assert client.get(url).json()['exam']['questions'] == []
    payload = project.model_dump(mode='json')
    payload['exam']['questions'] = result['questions']
    saved = client.put(url, json=payload)
    assert saved.status_code == 200, saved.text
    for question, options, score in [('single', ['b'], 1), ('multi', ['C', 'A'], 2), ('multi', ['A'], 0), ('custom', ['D'], 0.5)]:
        response = client.post(f'{url}/questions/{question}/score', json={'selected_options': options})
        assert response.status_code == 200, response.text
        assert response.json()['score'] == score


@pytest.mark.parametrize(('csv', 'answers', 'message'), [
    ('question\n1,A', {}, 'CSV header needs an answer column'),
    ('question,kind,answer\n1,single_choice,A', {'1': 'A'}, ''),
    ('question,answer\n1,A\n1,B', {'1': 'A'}, 'Duplicate answer'),
    ('question,answer\n1,A\n2,B', {'1': 'A'}, ''),
    ('question,answer,blanks\n1,A,1', {}, 'only applies to fill blank'),
    ('question,answer,score\n1,A,-1', {}, 'between 0 and 10000'),
    ('question,answer\n1,A\n99,Z', {'1': 'A'}, 'option labels A–L'),
    ('question,answer\n,A', {}, 'number must contain'),
    ('question,answer\n8,A|a', {}, 'Duplicate option'),
    ('question,answer\n1,A|B', {}, 'single choice question'),
    ('question,answer\n3,B|B', {}, 'Duplicate option'),
])
def test_preview_reports_rows_it_cannot_apply(
    tmp_path: Path, csv: str, answers: dict[str, str], message: str,
) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    exam = Exam(questions=[Question(), Question(kind='written'), Question(kind='multiple_choice')])
    response = preview(client, exam, csv)
    if csv.splitlines()[0] == 'question':
        assert response.status_code == 422, response.text
        assert message in response.json()['detail']
        return
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['answers'] == answers
    if not message:
        assert result['problems'] == []
        return
    assert len(result['problems']) == 1
    assert message in result['problems'][0]['message']


@pytest.mark.parametrize('existing', [False, True])
def test_import_creates_missing_questions_and_persists_the_mixed_key(tmp_path: Path, existing: bool) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    project = Project.model_validate(client.post('/api/exams').json())
    if existing:
        project.exam.questions = [Question(id='existing', score=3, option_ids=['a', 'b', 'c', 'd'])]
    labels = ['A', 'B', 'A', 'A', 'A', 'A', 'A|B|C', 'A|B|C', 'A|B|C', 'A|C|D',
              'N', 'Y', 'Y', 'N', 'N', 'N']
    answers = {str(number): label for number, label in enumerate(labels, 1)}
    csv = 'question,answer\n' + ''.join(f'{number},{label}\n' for number, label in answers.items())

    response = preview(client, project.exam, csv)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['problems'] == []
    assert result['answers'] == answers
    assert result['created'] == list(answers)[int(existing):]
    assert len(result['questions']) == 16
    for n, question in enumerate(result['questions'], 1):
        if existing and n == 1:
            assert (question['id'], question['number'], question['score']) == ('existing', '', 3)
            assert question['answer_key'] == {'correct_option_id': 'a'}
            continue
        assert (question['number'], question['score']) == (str(n), 1)
        assert question['options'] == list('YN' if n > 10 else 'ABCD')
        if 7 <= n <= 10:
            assert question['kind'] == 'multiple_choice'
            assert question['scoring']['correct_options'] == labels[n - 1].split('|')
        else:
            assert question['kind'] == 'single_choice'
            assert question['answer_key'] == {'correct_option_id': labels[n - 1]}

    url = f'/api/exams/{project.exam.id}'
    assert client.get(url).json()['exam']['questions'] == []
    payload = project.model_dump(mode='json')
    payload['exam']['questions'] = result['questions']
    saved = client.put(url, json=payload)
    assert saved.status_code == 200, saved.text
    reloaded = client.get(url).json()
    assert reloaded['exam']['questions'] == result['questions']
    pdf = client.post('/api/export/pdf', json=reloaded)
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b'%PDF')
    repeat = preview(client, reloaded['exam'], csv).json()
    assert repeat['created'] == []
    assert repeat['questions'] == reloaded['exam']['questions']


def test_all_formats_example_creates_every_supported_question_type(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, Exam(), ALL_FORMATS.read_text(encoding='utf-8')).json()
    assert result['problems'] == []
    assert result['created'] == [str(number) for number in range(1, 14)]
    assert [(question['kind'], question['score']) for question in result['questions']] == (
        [('single_choice', 2)] * 5 + [('multiple_choice', 3)] * 5
        + [('fill_blank', 6), ('short_answer', 10), ('written', 20)])
    assert [question['options'] for question in result['questions'][:5]] == (
        [list('ABCD'), list('ABCDE'), list('ABCD'), ['Y', 'N'], ['Y', 'N']])
    assert result['answers'] == {
        '1': 'A', '2': 'E', '3': 'C', '4': 'Y', '5': 'N',
        '6': 'A|C', '7': 'A|B|D', '8': 'B|D', '9': 'C|D', '10': 'D|A',
    }
    assert [question['scoring']['correct_options'] for question in result['questions'][5:10]] == [
        ['A', 'C'], ['A', 'B', 'D'], ['B', 'D'], ['C', 'D'], ['D', 'A'],
    ]
    fill, short, written = result['questions'][10:]
    assert (fill['blanks'], fill['title'], fill['answer_key'], fill['scoring']) == (
        3, 'Write one answer in each blank', None, None)
    assert fill['reference_answers'] == ['A', 'B', 'C']
    assert short['reference_answers'] == ['Photosynthesis converts light into chemical energy']
    assert written['reference_answers'] == ['Both parts, including the final step']
    assert (short['blanks'], short['title']) == (1, 'Answer in two or three sentences')
    assert (written['blanks'], written['title']) == (1, 'Show your reasoning for each part')
    assert [(row['number'], row['created'], row['answer']) for row in result['applied']] == [
        *((str(number), True, answers) for number, answers in result['answers'].items()),
        ('11', True, 'A|B|C'),
        ('12', True, 'Photosynthesis converts light into chemical energy'),
        ('13', True, 'Both parts, including the final step'),
    ]


def test_preview_ignores_case_when_matching_labels(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    exam = Exam(questions=[Question(options=['A', 'B', 'C', 'D'])])
    result = preview(client, exam, 'question,answer\n1,c').json()
    assert result['answers'] == {'1': 'C'}
    assert result['problems'] == []


@pytest.mark.parametrize(('csv', 'message'), [
    ('name,points\n1,A', 'header'),
    ('question,answer\n1,"A', 'CSV line 2'),
    ('question,answer\n', 'no answers'),
])
def test_preview_rejects_unusable_csv(tmp_path: Path, csv: str, message: str) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    response = preview(client, Exam(questions=[Question()]), csv)
    assert response.status_code == 422
    assert message in response.json()['detail']


def test_example_csv_matches_practice_exam(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    project = client.post('/api/exams?sample=true').json()
    response = preview(client, project['exam'], EXAMPLE.read_text(encoding='utf-8'))
    assert response.status_code == 200, response.text
    assert response.json()['answers'] == {'1': 'A', '2': 'C', '11': 'A|C', '12': 'B|D|E'}


def test_generated_example_imports_cleanly_into_its_own_exam(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    exam = Exam(questions=[
        Question(number='1'),
        Question(kind='multiple_choice', number='2'),
        Question(kind='short_answer'),
        Question(number='4', options=['①', '②', '③']),
    ])
    generated = client.post('/api/answer-keys/example', json={'exam': exam.model_dump(mode='json')})
    assert generated.status_code == 200, generated.text
    csv = generated.json()['csv']
    assert csv.splitlines() == ['question,answer', '1,A', '2,A|B', '4,①']
    result = preview(client, exam, csv)
    assert result.status_code == 200, result.text
    assert result.json()['answers'] == {'1': 'A', '2': 'A|B', '4': '①'}
    assert result.json()['problems'] == []


def test_example_uses_unused_numbers_for_a_subjective_only_exam(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    exam = Exam(questions=[Question(kind='short_answer')])
    response = client.post('/api/answer-keys/example', json={'exam': exam.model_dump(mode='json')})
    assert response.status_code == 200, response.text
    result = preview(client, exam, response.json()['csv']).json()
    assert result['problems'] == []
    assert result['answers'] == {'2': 'A', '3': 'A|C', '4': 'Y'}
    assert result['created'] == ['2', '3', '4']


def test_shipped_example_creates_questions_on_an_empty_exam(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, Exam(), EXAMPLE.read_text(encoding='utf-8')).json()
    assert result['problems'] == []
    assert result['created'] == ['1', '2', '11', '12', '16']
    assert result['questions'][-2]['options'] == list('ABCDE')
    assert (result['questions'][-1]['kind'], result['questions'][-1]['reference_answers']) == (
        'fill_blank', ['A', 'B'])


def test_preview_accepts_chinese_headers_and_combined_separators(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    exam = Exam(questions=[
        Question(kind='single_choice'),
        Question(kind='multiple_choice', score=2),
        Question(kind='multiple_choice', score=2),
    ])
    csv = '题号,答案\n1.,A\n2,"A,C"\n3,A、C\n'
    result = preview(client, exam, csv).json()
    assert result['problems'] == []
    assert result['answers'] == {'1': 'A', '2': 'A|C', '3': 'A|C'}


def test_preview_accepts_extra_columns_as_multiple_answers(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    exam = Exam(questions=[Question(), Question(kind='multiple_choice', score=2)])
    result = preview(client, exam, 'question,answer\n1,A,C\n2,B,D,').json()
    assert result['answers'] == {'2': 'B|D'}
    assert 'single choice question' in result['problems'][0]['message']


def test_preview_reports_a_row_without_an_answer(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, Exam(questions=[Question()]), 'question,answer\n1').json()
    assert result['answers'] == {}
    assert 'no answer in this row' in result['problems'][0]['message']


def test_preview_reports_blank_answer(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, Exam(questions=[Question()]), 'question,answer\n1,').json()
    assert result['answers'] == {}
    assert 'no answer in this row' in result['problems'][0]['message']


@pytest.mark.parametrize('existing', [False, True])
def test_import_creates_and_updates_subjective_questions(tmp_path: Path, existing: bool) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    project = Project.model_validate(client.post('/api/exams').json())
    if existing:
        project.exam.questions = [Question(number='1', kind='fill_blank', score=2, blanks=1, title='Old prompt')]
    csv = ('question,answer,kind,score,blanks,title\n'
           '1,,fill_blank,5,3,Fill the three blanks\n'
           '2,,short_answer,10,,Explain the result\n'
           '3,,written,20,,"Discuss both parts"\n')
    result = preview(client, project.exam, csv).json()
    assert result['problems'] == []
    assert result['answers'] == {}
    assert result['created'] == (['2', '3'] if existing else ['1', '2', '3'])
    fill, short, written = result['questions']
    assert (fill['kind'], fill['score'], fill['blanks'], fill['title']) == (
        'fill_blank', 5, 3, 'Fill the three blanks')
    assert (short['kind'], short['score'], short['blanks'], short['title']) == (
        'short_answer', 10, 1, 'Explain the result')
    assert (written['kind'], written['score'], written['title']) == ('written', 20, 'Discuss both parts')
    assert [(row['number'], row['created'], row['answer']) for row in result['applied']] == (
        [('1', not existing, ''), ('2', True, ''), ('3', True, '')])

    url = f'/api/exams/{project.exam.id}'
    payload = project.model_dump(mode='json')
    payload['exam']['questions'] = result['questions']
    saved = client.put(url, json=payload)
    assert saved.status_code == 200, saved.text
    reloaded = client.get(url).json()
    assert reloaded['exam']['questions'] == result['questions']
    pdf = client.post('/api/export/pdf', json=reloaded)
    assert pdf.status_code == 200, pdf.text
    repeat = preview(client, reloaded['exam'], csv).json()
    assert repeat['created'] == []
    assert repeat['problems'] == []
    assert repeat['questions'] == reloaded['exam']['questions']


@pytest.mark.parametrize(('csv', 'reference', 'title'), [
    ('question,answer,kind\n1,B,fill_blank\n', ['B'], ''),
    ('question,answer,kind,blanks\n1,A|B,fill_blank,2\n', ['A', 'B'], ''),
    ('question,answer,kind,blanks\n1,"d = 4, e = 5",fill_blank,1\n', ['d = 4, e = 5'], ''),
    ('question,answer,kind,title\n1,B,fill_blank,Solve for x\n', ['B'], 'Solve for x'),
    ('question,answer,kind\n1,Two or three sentences,short_answer\n', ['Two or three sentences'], ''),
    ('question,answer,kind\n1,Show every step,written\n', ['Show every step'], ''),
])
def test_import_keeps_subjective_answers_out_of_the_title(
    tmp_path: Path, csv: str, reference: list[str], title: str,
) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, Exam(), csv).json()
    assert result['problems'] == []
    question = result['questions'][0]
    assert (question['reference_answers'], question['title']) == (reference, title)
    assert [row['answer'] for row in result['applied']] == ['|'.join(reference)]


def test_import_accepts_subjective_answers_for_chinese_headers(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    csv = '题号,答案,题型,分值,空数,题目\n1,甲|乙,填空,6,2,写出两个空\n'
    result = preview(client, Exam(), csv).json()
    assert result['problems'] == []
    assert result['questions'][0]['reference_answers'] == ['甲', '乙']
    assert result['questions'][0]['title'] == '写出两个空'


def test_import_never_asks_for_the_answer_in_the_title(tmp_path: Path) -> None:
    questions = [Question(number=str(number), kind='single_choice') for number in (1, 2)]
    questions += [Question(number=str(number), kind='fill_blank', score=3) for number in (3, 32, 57)]
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    csv = 'question,answer\n3,Written response\n32,Two marks for the method\n57,Show the working\n'
    result = preview(client, Exam(questions=questions), csv).json()
    assert result['problems'] == []
    stored = {question['number']: question for question in result['questions']}
    assert [stored[number]['reference_answers'] for number in ('3', '32', '57')] == (
        [['Written response'], ['Two marks for the method'], ['Show the working']])
    assert [stored[number]['title'] for number in ('3', '32', '57')] == ['', '', '']


def test_import_loads_questions_saved_before_reference_answers_existed(tmp_path: Path) -> None:
    legacy = {
        'id': 'legacy', 'number': '1', 'title': '', 'kind': 'fill_blank', 'score': 5,
        'options': list('ABCD'), 'option_ids': [], 'answer_key': None, 'blanks': 2,
        'width_mm': None, 'height_mm': 32, 'section_id': None, 'scoring': None,
    }
    exam = Exam.model_validate({'id': 'exam', 'name': 'Legacy', 'questions': [legacy]})
    assert exam.questions[0].reference_answers == []
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, exam, 'question,answer\n1,A|B\n').json()
    assert result['problems'] == []
    assert result['questions'][0]['reference_answers'] == ['A', 'B']


@pytest.mark.parametrize('kind,tail', [
    ('multiple_choice', '1,A|C,multiple_choice,3,,'),
    ('fill_blank', '1,,fill_blank,4,2,Show your working'),
    ('written', '1,,written,6,,Show your working'),
])
def test_import_retypes_an_unconfigured_question(tmp_path: Path, kind: str, tail: str) -> None:
    draft = Exam(questions=[Question(title='Placeholder')])
    result = preview(TestClient(create_app(tmp_path / 'retype.sqlite3')), draft, 'question,answer,kind,score,blanks,title\n' + tail + '\n').json()
    assert result['problems'] == []
    assert [row['created'] for row in result['applied']] == [False]
    question = result['questions'][0]
    assert question['kind'] == kind
    assert result['answers'] == ({} if kind != 'multiple_choice' else {'1': 'A|C'})


def test_import_splits_reference_answers_on_pipes_and_semicolons(tmp_path: Path) -> None:
    draft = Exam(questions=[Question(number='1', kind='short_answer')])
    result = preview(TestClient(create_app(tmp_path / 'retype.sqlite3')), draft,
                     'question,answer,kind\n1,"x, then y|z;w",short_answer\n').json()
    assert result['problems'] == []
    assert result['questions'][0]['reference_answers'] == ['x, then y', 'z', 'w']


def test_import_retype_trims_reference_answers_short_answer_cannot_show(tmp_path: Path) -> None:
    draft = Exam(questions=[Question(number='1', kind='fill_blank', blanks=3, reference_answers=['A', 'B', 'C'])])
    result = preview(TestClient(create_app(tmp_path / 'retype.sqlite3')), draft,
                     'question,answer,kind\n1,one answer,short_answer\n').json()
    assert result['problems'] == []
    assert result['questions'][0]['reference_answers'] == ['one answer']


def test_import_accepts_chinese_subjective_headers(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    csv = '题号,答案,题型,分值,空数,题目\n1,,填空,6,2,写出两个空\n2,A,单选,2,,选择\n'
    result = preview(client, Exam(), csv).json()
    assert result['problems'] == []
    assert [(question['kind'], question['score'], question['blanks'], question['title'])
            for question in result['questions']] == [
        ('fill_blank', 6, 2, '写出两个空'), ('single_choice', 2, 1, '选择')]
    assert result['answers'] == {'2': 'A'}


@pytest.mark.parametrize(('exam', 'csv', 'message'), [
    (Exam(questions=[Question()]), 'question,answer,kind\n1,A,essay-ish', 'Unknown question type'),
    (Exam(), 'question,answer,score\n1,A,many', 'score must be a number'),
    (Exam(), 'question,answer,score\n1,A,-2', 'between 0 and 10000'),
    (Exam(), 'question,answer,kind,blanks\n1,,fill_blank,0', 'blanks must be a whole number'),
    (Exam(questions=[Question()]), 'question,answer,blanks\n1,A,2', 'only applies to fill blank'),
    (Exam(questions=[Question(answer_key={'correct_option_id': 'A'})]), 'question,answer,kind\n1,A,fill_blank',
     'Clear its key first'),
    (Exam(questions=[Question(kind='written')]), 'question,answer,kind\n1,,single_choice',
     'needs an answer such as A'),
    (Exam(questions=[Question()]), 'question,answer,kind,blanks\n1,A|B,fill_blank,1',
     'reference answer(s)'),
    (Exam(questions=[Question(kind='multiple_choice', score=3, scoring={
        'correct_options': ['A'], 'rules': [{'score': 3, 'conditions': [
            {'variable': 'is_exact_match', 'operator': '==', 'value': True}]}],
    })]), 'question,answer,score\n1,B,1', 'below the existing rule'),
])
def test_import_rejects_subjective_rows_it_cannot_apply(
    tmp_path: Path, exam: Exam, csv: str, message: str,
) -> None:
    client = TestClient(create_app(tmp_path / 'answer-keys.sqlite3'))
    result = preview(client, exam, csv).json()
    assert len(result['problems']) == 1
    assert message in result['problems'][0]['message']
    assert result['applied'] == []
