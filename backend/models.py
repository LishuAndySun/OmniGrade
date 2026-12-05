from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator


def new_id() -> str:
    return uuid4().hex


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Label(Model):
    id: str = Field(default_factory=new_id)
    label: str = Field(min_length=1, max_length=100)


def default_fields() -> list[Label]:
    return [Label(id=key, label=label) for key, label in (
        ('name', 'Student name'), ('student_id', 'Student ID'),
        ('room', 'Examination room'), ('seat', 'Seat number'),
    )]


CountVariable = Literal['correct_selected_count', 'incorrect_selected_count', 'correct_option_count', 'selected_option_count']
FlagVariable = Literal['is_exact_match', 'is_blank']
Comparison = Literal['==', '!=', '>', '>=', '<', '<=']


class CountCondition(Model):
    variable: CountVariable
    operator: Comparison
    value: StrictInt = Field(ge=0)


class FlagCondition(Model):
    variable: FlagVariable
    operator: Literal['==', '!=']
    value: StrictBool


class ScoringRule(Model):
    score: float = Field(ge=0, strict=True)
    conditions: list[CountCondition | FlagCondition] = Field(min_length=1)


class MultipleChoiceScoring(Model):
    correct_options: list[str] = Field(min_length=1, max_length=12)
    default_score: float = Field(default=0, ge=0, strict=True)
    rules: list[ScoringRule] = Field(default_factory=list)


class ObjectiveAnswerKey(Model):
    correct_option_id: str


class RubricPoint(Model):
    criterion: str = Field(min_length=1, max_length=400)
    points: float = Field(ge=0, le=10000, strict=True)


class Question(Model):
    id: str = Field(default_factory=new_id)
    number: str = Field(default='', max_length=20)
    title: str = Field(default='', max_length=400)
    kind: Literal['single_choice', 'multiple_choice', 'fill_blank', 'short_answer', 'written'] = 'single_choice'
    score: float = Field(default=1, ge=0, le=10000)
    options: list[str] = Field(default_factory=lambda: list('ABCD'), max_length=12)
    option_ids: list[str] = Field(default_factory=list, max_length=12)
    answer_key: ObjectiveAnswerKey | None = None
    blanks: int = Field(default=1, ge=1, le=20)
    reference_answers: list[str] = Field(default_factory=list, max_length=20)
    width_mm: float | None = Field(default=None, ge=20, le=280)
    height_mm: float = Field(default=32, ge=10, le=235)
    section_id: str | None = None
    scoring: MultipleChoiceScoring | None = None
    rubric: list[RubricPoint] = Field(default_factory=list, max_length=50)
    acceptable_answers: list[str] = Field(default_factory=list, max_length=50)
    knowledge_base_version: str | None = Field(default=None, max_length=120)
    source_import_version: str | None = Field(default=None, max_length=32)
    source_import_data: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode='after')
    def validate_options(self) -> Self:
        if self.kind in ('single_choice', 'multiple_choice'):
            if len(self.options) < 2 or len(set(self.options)) != len(self.options):
                raise ValueError('Choice questions require at least two unique options')
            if any(not label.strip() or len(label) > 16 for label in self.options):
                raise ValueError('Option labels must contain 1 to 16 characters')
            if self.option_ids and (len(self.option_ids) != len(self.options) or len(set(self.option_ids)) != len(self.option_ids)):
                raise ValueError('Choice option IDs must be unique and match the options')
            if self.answer_key is not None:
                if self.kind != 'single_choice':
                    raise ValueError('Standard answer keys are only supported for single-choice questions')
                if self.option_ids and self.answer_key.correct_option_id not in self.option_ids:
                    raise ValueError('The answer key must reference an existing option')
                if not self.option_ids and not any(
                    option_id == self.answer_key.correct_option_id for option_id in self.options
                ):
                    raise ValueError('The answer key must reference an existing option')
        if self.scoring is not None:
            if self.kind != 'multiple_choice':
                raise ValueError('Custom scoring requires a multiple-choice question')
            correct = set(self.scoring.correct_options)
            if len(correct) != len(self.scoring.correct_options) or not correct.issubset(self.options):
                raise ValueError('The answer key must contain unique question options')
            if self.scoring.default_score > self.score or any(rule.score > self.score for rule in self.scoring.rules):
                raise ValueError('Scoring awards cannot exceed the maximum question score')
        if self.kind != 'single_choice' and self.answer_key is not None:
            raise ValueError('Answer keys are only supported for single-choice questions')
        if self.rubric:
            if self.kind in ('single_choice', 'multiple_choice'):
                raise ValueError('Rubrics are only supported for subjective questions')
            if sum(point.points for point in self.rubric) > self.score + 1e-8:
                raise ValueError('Rubric points cannot exceed the question maximum')
        if self.acceptable_answers and self.kind in ('single_choice', 'multiple_choice'):
            raise ValueError('Acceptable answers are only supported for subjective questions')
        if self.reference_answers:
            if self.kind in ('single_choice', 'multiple_choice'):
                raise ValueError('Reference answers are only supported for subjective questions')
            if any(len(answer) > 400 for answer in self.reference_answers):
                raise ValueError('Reference answers must contain at most 400 characters')
            if self.kind == 'fill_blank':
                if len(self.reference_answers) > self.blanks:
                    raise ValueError('Reference answers cannot outnumber the answer blanks')
            elif any(not answer.strip() for answer in self.reference_answers):
                raise ValueError('Reference answers cannot be blank')
        return self


MAX_EXAM_QUESTIONS = 500
CandidateQRMode = Literal['none', 'preprinted', 'sticker']


class Candidate(Model):
    id: str = Field(default_factory=new_id, pattern=r'^[0-9a-f]{32}$')
    external_id: str = Field(min_length=1, max_length=64, pattern=r'^\S(?:[^\r\n]*\S)?$')
    display_name: str = Field(min_length=1, max_length=64, pattern=r'^\S(?:[^\r\n]*\S)?$')


class Exam(Model):
    id: str = Field(default_factory=new_id)
    name: str = Field(default='Untitled examination', min_length=1, max_length=120)
    subtitle: str = Field(default='', max_length=160)
    description: str = Field(default='', max_length=500)
    duration: int = Field(default=60, ge=0, le=1440)
    total_score: float = Field(default=100, ge=0, le=100000)
    status: Literal['draft', 'ready', 'finished'] = 'draft'
    candidate_qr_mode: CandidateQRMode = 'none'
    candidates: list[Candidate] = Field(default_factory=list, max_length=500)
    fields: list[Label] = Field(default_factory=default_fields, max_length=24)
    sections: list[Label] = Field(default_factory=list, max_length=100)
    questions: list[Question] = Field(default_factory=list, max_length=MAX_EXAM_QUESTIONS)

    @model_validator(mode='after')
    def validate_references(self) -> Self:
        if len({candidate.external_id for candidate in self.candidates}) != len(self.candidates):
            raise ValueError('Candidate IDs must be unique within an examination')
        for records in (self.fields, self.sections, self.questions, self.candidates):
            if len({record.id for record in records}) != len(records):
                raise ValueError('Element IDs must be unique within each element type')
        sections = {section.id for section in self.sections}
        if any(question.section_id is not None and question.section_id not in sections for question in self.questions):
            raise ValueError('Question section does not exist')
        numbered_questions(self)
        return self


class Placement(Model):
    page: int = Field(ge=1, le=200)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)


class Template(Model):
    id: str = Field(default_factory=new_id)
    name: str = Field(default='Standard A4', min_length=1, max_length=120)
    orientation: Literal['portrait', 'landscape'] = 'portrait'
    columns: int = Field(default=3, ge=1, le=3)
    margin_mm: float = Field(default=14, ge=12, le=32)
    gap_mm: float = Field(default=4, ge=2, le=10)
    spacing_mm: float = Field(default=2, ge=1, le=10)
    align: Literal['left', 'center', 'right'] = 'left'
    header: str = Field(default='', max_length=120)
    footer: str = Field(default='', max_length=120)
    numbering: bool = True
    minimum_pages: int = Field(default=1, ge=1, le=200)
    placements: dict[str, Placement] = Field(default_factory=dict, max_length=624)


class Project(Model):
    exam: Exam = Field(default_factory=Exam)
    template: Template = Field(default_factory=Template)


class ScanAnswer(Model):
    question_id: str
    status: Literal['recognized', 'blank', 'multiple', 'ambiguous', 'unconfigured']
    selected_options: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    raw: dict[str, float] = Field(default_factory=dict)
    score: float | None = Field(default=None, ge=0)


class ScanPage(Model):
    page: int
    status: Literal['matched', 'unmatched', 'error']
    matched_template_id: str | None = None
    rotation: int = 0
    error: str | None = None


class CandidateIdentity(Model):
    candidate_id: str | None = None
    external_id: str | None = None
    display_name: str = ''
    source: Literal['manual', 'barcode', 'qr', 'unknown'] = 'unknown'
    status: Literal['unconfirmed', 'confirmed', 'conflict', 'unknown'] = 'unconfirmed'
    reviewed_by: str | None = None


class CandidateFieldCrop(Model):
    field_id: str
    label: str
    page: int
    file_key: str


class CandidateQrCrop(Model):
    page: int
    file_key: str
    decoded: bool


class ManualGrade(Model):
    question_id: str
    score: float = Field(ge=0)
    blank_scores: dict[int, float] = Field(default_factory=dict)
    comment: str = ''
    graded_by: str = ''
    status: Literal['in_progress', 'complete', 'needs_review'] = 'complete'
    revision: int = Field(default=1, ge=1)
    updated_at: str = ''


class GradeRevision(Model):
    question_id: str
    revision: int
    score: float
    blank_scores: dict[int, float] = Field(default_factory=dict)
    comment: str = ''
    graded_by: str = ''
    saved_at: str


class AutoGradeRecord(Model):
    id: str = Field(default_factory=new_id)
    question_id: str
    method: Literal['deterministic', 'ai', 'manual']
    status: Literal['complete', 'manual_required', 'needs_review', 'blocked']
    score: float | None = Field(default=None, ge=0)
    max_score: float = Field(ge=0)
    original_text: str = ''
    reasoning: str = ''
    verdict: str = ''
    rubric_breakdown: list[dict[str, object]] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    model: str | None = None
    source_version: str | None = None
    created_at: str
    error: str | None = None


class ScanSession(Model):
    id: str = Field(default_factory=new_id)
    examination_id: str
    original_filename: str
    original_path: str
    status: Literal['processing', 'review', 'complete', 'error'] = 'processing'
    pages: list[ScanPage] = Field(default_factory=list)
    answers: list[ScanAnswer] = Field(default_factory=list)
    subjective_crops: dict[str, list[str]] = Field(default_factory=dict)
    manual_scores: dict[str, float] = Field(default_factory=dict)
    manual_grades: dict[str, ManualGrade] = Field(default_factory=dict)
    grade_history: list[GradeRevision] = Field(default_factory=list)
    auto_grade_history: list[AutoGradeRecord] = Field(default_factory=list)
    candidate: CandidateIdentity = Field(default_factory=CandidateIdentity)
    candidate_field_crops: list[CandidateFieldCrop] = Field(default_factory=list)
    candidate_qr_crops: list[CandidateQrCrop] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    total_score: float = 0
    updated_at: str = ''


def numbered_questions(exam: Exam) -> list[tuple[str, Question]]:
    manual = {question.number.strip() for question in exam.questions if question.number.strip()}
    if len(manual) != sum(bool(question.number.strip()) for question in exam.questions):
        raise ValueError('Manual question numbers must be unique')
    next_number = 1
    result: list[tuple[str, Question]] = []
    for question in exam.questions:
        number = question.number.strip()
        if not number:
            while str(next_number) in manual:
                next_number += 1
            number = str(next_number)
            next_number += 1
        result.append((number, question))
    return result