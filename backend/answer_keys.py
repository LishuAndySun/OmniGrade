import csv
import json
import math
import re
from io import StringIO
from string import ascii_uppercase

from .models import MAX_EXAM_QUESTIONS, Exam, Model, MultipleChoiceScoring, ObjectiveAnswerKey, Question, RubricPoint, numbered_questions

CHOICE_KINDS = ('single_choice', 'multiple_choice')
SUBJECTIVE_KINDS = ('fill_blank', 'short_answer', 'written')
QUESTION_HEADERS = {'question', 'questions', 'no', 'no.', 'number', '题号', '题', '序号', '编号'}
ANSWER_HEADERS = {'answer', 'answers', 'key', '答案', '正确答案'}
KIND_HEADERS = {'kind', 'type', 'question_type', 'question type', '题型', '类型'}
SCORE_HEADERS = {'score', 'points', 'point', 'pts', 'max_score', '分值', '满分', '分数'}
BLANKS_HEADERS = {'blanks', 'blank', 'blank_count', '空', '空格', '空数', '空格数'}
TITLE_HEADERS = {'title', 'prompt', 'instruction', 'instructions', 'question_title', '题目', '题干', '说明'}
VERSION_HEADERS = {'schema_version'}
ID_HEADERS = {'question_id'}
RUBRIC_HEADERS = {'rubric'}
ACCEPTABLE_HEADERS = {'acceptable_answers'}
HEADER_ROLES = (
    ('answer', ANSWER_HEADERS - {'reference_answer'}),
    ('reference_answer', {'reference_answer'}),
    ('kind', KIND_HEADERS),
    ('score', SCORE_HEADERS),
    ('blanks', BLANKS_HEADERS),
    ('title', TITLE_HEADERS),
    ('question_id', ID_HEADERS),
    ('rubric', RUBRIC_HEADERS),
    ('acceptable_answers', ACCEPTABLE_HEADERS),
    ('schema_version', VERSION_HEADERS),
)
KIND_ALIASES = {
    'single_choice': ('single_choice', 'single', 'sc', '单选', '单选题'),
    'multiple_choice': ('multiple_choice', 'multiple', 'multi', 'mc', '多选', '多选题'),
    'fill_blank': ('fill_blank', 'fill', 'fill_in_the_blank', 'blank', 'blanks', 'fib', '填空', '填空题'),
    'short_answer': ('short_answer', 'short', '简答', '简答题', '问答', '问答题'),
    'written': ('written', 'essay', '综合', '综合题', '主观', '主观题', '作文'),
}
KIND_NAMES = {alias: kind for kind, aliases in KIND_ALIASES.items() for alias in aliases}
SEPARATORS = re.compile(r'[|,;/、\s]+')
BLANK_SEPARATORS = re.compile(r'[|;；\n]')


class ImportProblem(Model):
    line: int
    message: str


class AppliedRow(Model):
    line: int
    number: str
    question_id: str
    created: bool
    answer: str = ''


def example_answer_keys(exam: Exam) -> str:
    """Build a template CSV whose question numbers and option labels match this examination."""
    numbered = dict(numbered_questions(exam))
    rows = []
    for number, question in numbered.items():
        if question.kind in CHOICE_KINDS:
            answer = question.options[0]
            if question.kind == 'multiple_choice':
                combined = '|'.join(question.options[:2])
                if [label for _, label in _resolve_cells(combined, question)] == question.options[:2]:
                    answer = combined
            rows.append((number, answer))
        elif question.reference_answers:
            rows.append((number, '|'.join(question.reference_answers)))
    if not rows:
        available = (str(number) for number in range(1, MAX_EXAM_QUESTIONS + 4) if str(number) not in numbered)
        samples = ('A', 'A|C', 'Y')[:MAX_EXAM_QUESTIONS - len(numbered)]
        rows = [(next(available), answer) for answer in samples]
        if not rows:
            raise ValueError('This examination has no choice questions and is at the question limit.')
    output = StringIO(newline='')
    writer = csv.writer(output, lineterminator='\r\n')
    writer.writerow(('question', 'answer'))
    writer.writerows(rows)
    return output.getvalue()


def _resolve_cells(answer: str, question: Question) -> list[tuple[str, str | None]]:
    """Match a whole cell first, then fall back to splitting combined answers such as ``A,C``."""
    direct = _resolve_option(answer, question)
    if direct is not None:
        return [(answer, direct)]
    return [(part, _resolve_option(part, question)) for part in SEPARATORS.split(answer) if part]


def _resolve_option(answer: str, question: Question) -> str | None:
    if answer in question.options:
        return answer
    folded = [option for option in question.options if option.casefold() == answer.casefold()]
    return folded[0] if len(folded) == 1 else None


def _kind_name(kind: str) -> str:
    return kind.replace('_', ' ')


def _normalise(text: str) -> str:
    return text.strip().lower().replace('-', '_').replace(' ', '_')


def _roles(names: list[str]) -> list[str | None]:
    """Map the columns after the question column to their meaning; unknown columns also carry answers."""
    roles: list[str | None] = []
    claimed: set[str] = set()
    for name in names:
        key = name.strip().lower()
        role = next((role for role, aliases in HEADER_ROLES if key in aliases), None)
        if role is None:
            roles.append('answer')
        elif role in claimed:
            roles.append(None)
        else:
            claimed.add(role)
            roles.append(role)
    return roles


def _cells(row: list[str], roles: list[str | None]) -> dict[str, list[str]]:
    cells: dict[str, list[str]] = {}
    for index, value in enumerate(row):
        role = roles[index] if index < len(roles) else 'answer'
        text = value.strip()
        if role and text:
            cells.setdefault(role, []).append(text)
    return cells


def _reference_answers(answer: str) -> list[str]:
    """Split a subjective answer cell into per-blank reference answers."""
    return [part.strip() for part in BLANK_SEPARATORS.split(answer) if part.strip()]


def _new_question(number: str, answer: str, kind: str | None) -> Question:
    if not 1 <= len(number) <= 20:
        raise ValueError('The question number must contain 1 to 20 characters.')
    if kind in SUBJECTIVE_KINDS:
        return Question(number=number, kind=kind)
    letter_options = ascii_uppercase[:12]
    labels = [label.upper() for label in SEPARATORS.split(answer) if label]
    if not labels:
        raise ValueError('Give a question type (kind column) or an answer to create this question.')
    if len(labels) != len(set(labels)):
        raise ValueError('Duplicate option in the answer.')
    if len(labels) == 1 and labels[0] in ('Y', 'N'):
        options = ['Y', 'N']
    elif all(len(label) == 1 and label in letter_options for label in labels):
        options = list(letter_options[:max(4, letter_options.index(max(labels)) + 1)])
    else:
        raise ValueError('To create a question, use option labels A–L or a single Y/N answer. '
                         'For custom labels, define the question first.')
    inferred = 'single_choice' if len(labels) == 1 else 'multiple_choice'
    if kind == 'single_choice' and inferred == 'multiple_choice':
        raise ValueError('This is a single choice question; give one option only.')
    return Question(number=number, kind=kind or inferred, options=options)


def _details_problem(question: Question, score: float | None, blanks: int | None, title: str,
                     reference: list[str] | None = None) -> str | None:
    if blanks is not None and question.kind != 'fill_blank':
        return 'The blanks column only applies to fill blank questions.'
    if question.kind == 'fill_blank':
        references = question.reference_answers if reference is None else reference
        limit = blanks if blanks is not None else question.blanks
        if len(references) > limit:
            return (f'This row gives {len(references)} reference answer(s) but the question has '
                    f'{limit} blank(s); raise the blanks column or check the "|" separators.')
    if len(title) > 400:
        return 'The title must contain at most 400 characters.'
    if question.rubric and sum(point.points for point in question.rubric) > (score if score is not None else question.score) + 1e-8:
        return 'Rubric points cannot exceed the question maximum.'
    if score is not None and question.scoring is not None:
        awarded = max([question.scoring.default_score] + [rule.score for rule in question.scoring.rules])
        if awarded > score:
            return f'A score of {score:g} is below the existing rule that awards {awarded:g} points.'
    return None


def _apply_details(question: Question, score: float | None, blanks: int | None, title: str,
                   reference: list[str] | None = None) -> None:
    if score is not None:
        question.score = score
    if blanks is not None:
        question.blanks = blanks
    if title:
        question.title = title
    if reference is not None:
        question.reference_answers = reference


def _set_key(question: Question, number: str, answer: str) -> tuple[str | None, str]:
    cells = _resolve_cells(answer, question)
    if not cells:
        return f'Question {number!r} has no answer in this row.', ''
    options = [resolved for _, resolved in cells if resolved is not None]
    invalid = [raw for raw, resolved in cells if resolved is None]
    if invalid:
        return (f'Unknown option {", ".join(repr(item) for item in invalid)} for question {number!r} '
                f'(options: {", ".join(question.options)}).'), ''
    if question.kind == 'single_choice' and len(options) > 1:
        return f'Question {number!r} is a single choice question; give one option, not {len(options)}.', ''
    if len(set(options)) != len(options):
        return f'Duplicate option for question {number!r}.', ''
    if question.kind == 'single_choice':
        position = question.options.index(options[0])
        option_id = question.option_ids[position] if question.option_ids else options[0]
        question.answer_key = ObjectiveAnswerKey(correct_option_id=option_id)
        return None, options[0]
    if question.scoring is not None:
        question.scoring.correct_options = options
    else:
        question.scoring = MultipleChoiceScoring.model_validate({
            'correct_options': options,
            'rules': [{'score': question.score, 'conditions': [
                {'variable': 'is_exact_match', 'operator': '==', 'value': True},
            ]}],
        })
    return None, '|'.join(options)


def import_answer_keys(
    exam: Exam, content: str,
) -> tuple[dict[str, str], list[ImportProblem], list[str], list[AppliedRow]]:
    """Create or update questions from a CSV and apply the answer keys it carries."""
    questions = dict(numbered_questions(exam))
    imported: dict[str, str] = {}
    problems: list[ImportProblem] = []
    created: list[str] = []
    applied: list[AppliedRow] = []
    seen: set[str] = set()
    reader = csv.reader(StringIO(content.removeprefix('\ufeff'), newline=''), strict=True)
    try:
        header = [cell.strip().lower() for cell in next(reader, [])]
        if not header:
            raise ValueError('CSV header needs a question column, for example question,answer.')
        version_index = next((index for index, name in enumerate(header) if name in VERSION_HEADERS), None)
        version = None
        if version_index is not None:
            versions = {row[version_index].strip() for row in list(reader) if version_index < len(row) and row[version_index].strip()}
            reader = csv.reader(StringIO(content.removeprefix('\ufeff'), newline=''), strict=True)
            next(reader, None)
            if versions != {'2'}:
                raise ValueError('Unsupported or inconsistent CSV schema_version; supported version is 2.')
            version = '2'
        if version == '2' and (sum(name in VERSION_HEADERS for name in header) != 1 or sum(name in ID_HEADERS for name in header) != 1):
            raise ValueError('Version 2 CSV must contain exactly one schema_version and question_id column.')
        question_index = next((index for index, name in enumerate(header) if name in QUESTION_HEADERS), None)
        if question_index is None:
            raise ValueError('CSV header needs a question column, for example question,answer.')
        roles = _roles(header)
        roles[question_index] = 'question'
        if 'answer' not in roles and 'kind' not in roles:
            raise ValueError('CSV header needs an answer column, or a kind column to create subjective questions.')
        for row in reader:
            if not row or not any(cell.strip() for cell in row):
                continue
            line = reader.line_num
            cells = _cells(row, roles)
            number = next(iter(cells.get('question', [])), '').rstrip('.').strip()
            if number and number in seen:
                problems.append(ImportProblem(
                    line=line, message=f'Duplicate answer for question {number!r}; the first row was kept.',
                ))
                continue
            seen.add(number)
            answer = '|'.join(cells.get('answer', []) or cells.get('reference_answer', []))
            kind_text = next(iter(cells.get('kind', [])), '')
            raw_score = next(iter(cells.get('score', [])), '')
            raw_blanks = next(iter(cells.get('blanks', [])), '')
            title = ' '.join(cells.get('title', []))
            question_id = next(iter(cells.get('question_id', [])), '')
            rubric_raw = next(iter(cells.get('rubric', [])), '')
            acceptable_raw = next(iter(cells.get('acceptable_answers', [])), '')
            row_version = next(iter(cells.get('schema_version', [])), '')
            if version == '2' and row_version != '2':
                problems.append(ImportProblem(line=line, message='Every version 2 row must declare schema_version=2.'))
                continue
            if version is None and any((question_id, rubric_raw, acceptable_raw, bool(cells.get('reference_answer')))):
                problems.append(ImportProblem(line=line, message='Extended fields require an explicit schema_version=2 column.'))
                continue
            if version == '2' and not question_id:
                problems.append(ImportProblem(line=line, message='Version 2 rows require a question_id.'))
                continue
            rubric_data = []
            if rubric_raw:
                try:
                    rubric_data = json.loads(rubric_raw)
                    if not isinstance(rubric_data, list):
                        raise ValueError
                    rubric_data = [{'criterion': str(item['criterion']), 'points': float(item['points'])}
                                   for item in rubric_data if isinstance(item, dict)]
                    if len(rubric_data) != len(json.loads(rubric_raw)):
                        raise ValueError
                except (ValueError, TypeError, KeyError, json.JSONDecodeError):
                    problems.append(ImportProblem(line=line, message='Rubric must be a JSON array of {"criterion", "points"} objects.'))
                    continue
            acceptable = _reference_answers(acceptable_raw)
            kind = KIND_NAMES.get(_normalise(kind_text)) if kind_text else None
            if kind_text and kind is None:
                problems.append(ImportProblem(line=line, message=(
                    f'Unknown question type {kind_text!r}; use single choice, multiple choice, fill blank, '
                    'short answer or written.')))
                continue
            score: float | None = None
            if raw_score:
                try:
                    score = float(raw_score)
                except ValueError:
                    score = math.nan
                if not math.isfinite(score) or not 0 <= score <= 10000:
                    problems.append(ImportProblem(line=line, message=(
                        f'Question {number!r}: the score must be a number between 0 and 10000, '
                        f'not {raw_score!r}.')))
                    continue
            blanks: int | None = None
            if raw_blanks:
                try:
                    blanks = int(raw_blanks)
                except ValueError:
                    blanks = 0
                if not 1 <= blanks <= 20:
                    problems.append(ImportProblem(line=line, message=(
                        f'Question {number!r}: blanks must be a whole number between 1 and 20, '
                        f'not {raw_blanks!r}.')))
                    continue
            existing = questions.get(number) is not None
            question = questions.get(number)
            if question is not None and version == '2' and question.id != question_id:
                problems.append(ImportProblem(line=line, message=f'Question ID does not match question number {number!r}.'))
                continue
            if question is None and version == '2' and any(item.id == question_id for item in exam.questions):
                problems.append(ImportProblem(line=line, message=f'Question ID {question_id!r} is already assigned to another question.'))
                continue
            if question is None and version == '2' and number in questions:
                problems.append(ImportProblem(line=line, message=f'Question number {number!r} is not mapped to its existing Question ID.'))
                continue
            if question is None:
                if len(exam.questions) >= MAX_EXAM_QUESTIONS:
                    problems.append(ImportProblem(
                        line=line, message=f'The examination already has {MAX_EXAM_QUESTIONS} questions.',
                    ))
                    continue
                try:
                    question = _new_question(number, answer, kind)
                except ValueError as error:
                    problems.append(ImportProblem(line=line, message=f'Question {number!r}: {error}'))
                    continue
                reference = (_reference_answers(answer)
                             if question.kind in SUBJECTIVE_KINDS and answer else None)
                detail = _details_problem(question, score, blanks, title, reference)
                if detail:
                    problems.append(ImportProblem(line=line, message=f'Question {number!r}: {detail}'))
                    continue
                _apply_details(question, score, blanks, title, reference)
                if version == '2':
                    if question.kind in CHOICE_KINDS and (rubric_data or acceptable):
                        problems.append(ImportProblem(line=line, message='Rubric and acceptable answers apply only to subjective questions.'))
                        continue
                    try:
                        rubric_points = [item['points'] for item in rubric_data]
                        if any(not math.isfinite(value) or value < 0 for value in rubric_points):
                            raise ValueError
                        question.rubric = [RubricPoint.model_validate(item) for item in rubric_data]
                    except (TypeError, ValueError):
                        problems.append(ImportProblem(line=line, message='Rubric points must be non-negative numbers.'))
                        continue
                    question.source_import_version = '2'
                    question.source_import_data = {'question_id': question_id, **{key: '|'.join(values) for key, values in cells.items()}, '_raw_row': json.dumps(row, ensure_ascii=False)}
                    question.acceptable_answers = acceptable
                if question.kind in CHOICE_KINDS:
                    problem, value = _set_key(question, number, answer)
                    if problem:
                        problems.append(ImportProblem(line=line, message=problem))
                        continue
                    imported[number] = value
                exam.questions.append(question)
                created.append(number)
            else:
                reference: list[str] | None = None
                if version == '2':
                    incoming_reference = _reference_answers(answer) if answer and question.kind in SUBJECTIVE_KINDS else None
                    incoming_key = answer if answer and question.kind in CHOICE_KINDS else None
                    saved_key = (question.answer_key.correct_option_id if question.answer_key else
                                 '|'.join(question.scoring.correct_options) if question.scoring else None)
                    conflicts = (
                        (score is not None and score != question.score)
                        or (kind_text and kind != question.kind)
                        or (incoming_key is not None and saved_key is not None and incoming_key != saved_key)
                        or (incoming_reference is not None and question.reference_answers and incoming_reference != question.reference_answers)
                        or (rubric_data and question.rubric and rubric_data != [point.model_dump() for point in question.rubric])
                        or (acceptable and question.acceptable_answers and acceptable != question.acceptable_answers)
                    )
                    if conflicts:
                        problems.append(ImportProblem(line=line, message='Version 2 import conflicts with saved grading configuration; existing data was preserved.'))
                        continue
                if kind_text and kind != question.kind:
                    if question.answer_key is not None or question.scoring is not None:
                        problems.append(ImportProblem(line=line, message=(
                            f'Question {number!r} is a {_kind_name(question.kind)} question with a saved '
                            f'answer key; the CSV says {_kind_name(kind)}. Clear its key first.')))
                        continue
                    if kind not in SUBJECTIVE_KINDS and not answer:
                        problems.append(ImportProblem(line=line, message=(
                            f'Question {number!r} is created as a {_kind_name(kind)} question and needs '
                            'an answer such as A.')))
                        continue
                    question.kind = kind
                    if kind in CHOICE_KINDS:
                        question.reference_answers = []
                    elif kind != 'fill_blank':
                        question.reference_answers = question.reference_answers[:1]
                if question.kind in SUBJECTIVE_KINDS and answer:
                    reference = _reference_answers(answer)
                    if version == '2' and question.reference_answers and question.reference_answers != reference:
                        problems.append(ImportProblem(line=line, message='Saved reference answers differ; existing configuration was preserved.'))
                        reference = None
                detail = _details_problem(question, score, blanks, title, reference)
                if detail:
                    problems.append(ImportProblem(line=line, message=f'Question {number!r}: {detail}'))
                    continue
                if version == '2' and question.kind in SUBJECTIVE_KINDS and question.reference_answers and not reference:
                    reference = None
                if question.kind in CHOICE_KINDS:
                    if version == '2' and question.answer_key is not None:
                        problem, value = None, question.answer_key.correct_option_id
                    elif version == '2' and question.scoring is not None:
                        problem, value = None, '|'.join(question.scoring.correct_options)
                    else:
                        problem, value = _set_key(question, number, answer)
                    if problem:
                        problems.append(ImportProblem(line=line, message=problem))
                        continue
                    imported[number] = value
                _apply_details(question, score, blanks, title, reference)
                if version == '2':
                    question.source_import_version = '2'
                    question.source_import_data = {'question_id': question_id, **{key: '|'.join(values) for key, values in cells.items()}, '_raw_row': json.dumps(row, ensure_ascii=False)}
                    if acceptable:
                        if question.acceptable_answers and question.acceptable_answers != acceptable:
                            problems.append(ImportProblem(line=line, message='Saved acceptable answers differ; existing configuration was preserved.'))
                        elif not question.acceptable_answers:
                            question.acceptable_answers = acceptable
                    if rubric_data:
                        incoming_rubric = [RubricPoint.model_validate(item) for item in rubric_data]
                        if question.rubric and [point.model_dump() for point in question.rubric] != rubric_data:
                            problems.append(ImportProblem(line=line, message='Saved rubric differs; existing configuration was preserved.'))
                        elif not question.rubric:
                            question.rubric = incoming_rubric
                    if reference:
                        if question.reference_answers and question.reference_answers != reference:
                            problems.append(ImportProblem(line=line, message='Saved reference answers differ; existing configuration was preserved.'))
                        elif not question.reference_answers:
                            question.reference_answers = reference
            applied.append(AppliedRow(
                line=line, number=number, question_id=question.id,
                created=not existing,
                answer=imported.get(number, '') or '|'.join(question.reference_answers),
            ))
    except csv.Error as error:
        raise ValueError(f'CSV line {reader.line_num}: {error}.') from error
    if not applied and not problems:
        raise ValueError('CSV contains no answers or questions.')
    return imported, problems, created, applied
