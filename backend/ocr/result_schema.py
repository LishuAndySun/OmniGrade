from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from ..models import Model, new_id

MAX_ADDITIONAL_RETRIES = 3
MAX_ATTEMPTS = 1 + MAX_ADDITIONAL_RETRIES
Confidence = Annotated[float, Field(ge=0, le=1)]
NonEmptyString = Annotated[str, Field(min_length=1)]
OcrStatus = Literal['pending', 'recognized', 'validated', 'needs_review']


class OcrRecord(Model):
    model_config = ConfigDict(frozen=True)


class OcrRecognition(OcrRecord):
    recognized_text: str
    confidence: Confidence | None = None


class SemanticValidation(OcrRecord):
    status: Literal['passed', 'failed', 'unavailable']
    issues: tuple[str, ...] = ()
    verdict: Literal['valid', 'anomalous'] | None = None
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False, strict=True)] | None = None
    reason: str | None = None
    anomalies: tuple[str, ...] = ()
    error_code: str | None = None
    provider: dict[str, str] = Field(default_factory=dict)
    requested_at: str
    responded_at: str

    @model_validator(mode='after')
    def check_decision(self) -> Self:
        if self.status != 'unavailable':
            expected = 'valid' if self.status == 'passed' else 'anomalous'
            if self.verdict != expected or self.confidence is None or self.reason is None:
                raise ValueError('Semantic decisions require matching verdict, confidence and reason')
        return self


class OcrAttempt(OcrRecord):
    id: str = Field(default_factory=new_id)
    engine: NonEmptyString
    preprocessing: NonEmptyString
    recognition: OcrRecognition | None = None
    error: NonEmptyString | None = None
    validation: Literal['accepted', 'rejected'] | None = None
    semantic_validation: SemanticValidation | None = None

    @model_validator(mode='after')
    def check_outcome(self) -> Self:
        if (self.recognition is None) == (self.error is None):
            raise ValueError('An attempt must record either recognition or an error')
        if (self.validation is not None or self.semantic_validation is not None) and self.recognition is None:
            raise ValueError('Validation requires a recognition result')
        if self.semantic_validation is not None:
            expected = {'passed': 'accepted', 'failed': 'rejected', 'unavailable': None}[self.semantic_validation.status]
            if self.validation != expected:
                raise ValueError('Validation must match the semantic outcome')
        return self


class OcrAnswerResult(OcrRecord):
    question_id: NonEmptyString
    ocr_status: OcrStatus = 'pending'
    # Keys are relative to the scan session, in blank or writing-region order.
    image_reference: tuple[NonEmptyString, ...] = Field(min_length=1)
    recognized_text: str | None = None
    confidence: Confidence | None = None
    auto_grading_allowed: bool = False
    needs_human_review: bool = False
    grading_status: Literal['blocked', 'ready'] = 'blocked'
    attempts: tuple[OcrAttempt, ...] = Field(default=(), max_length=MAX_ATTEMPTS)

    @model_validator(mode='before')
    @classmethod
    def populate_grading_flags(cls, value: object) -> object:
        if isinstance(value, dict):
            value = value.copy()
            allowed = value.get('auto_grading_allowed', False)
            value.setdefault('grading_status', 'ready' if allowed else 'blocked')
            value.setdefault('needs_human_review', value.get('ocr_status', 'pending') == 'needs_review')
        return value

    @model_validator(mode='after')
    def check_result(self) -> Self:
        latest = self.attempts[-1] if self.attempts else None
        recognition = latest.recognition if latest else None
        if (self.recognized_text, self.confidence) != (
            recognition.recognized_text if recognition else None,
            recognition.confidence if recognition else None,
        ):
            raise ValueError('Answer text and confidence must match the latest attempt')
        if latest is None:
            expected = 'pending'
        elif latest.validation == 'accepted':
            expected = 'validated'
        elif latest.semantic_validation is not None and latest.semantic_validation.status == 'unavailable':
            expected = 'needs_review'
        elif recognition is not None and latest.validation is None:
            expected = 'recognized'
        elif len(self.attempts) == MAX_ATTEMPTS:
            expected = 'needs_review'
        else:
            expected = 'pending'
        if self.ocr_status != expected:
            raise ValueError(f'Expected OCR status {expected}')
        if self.auto_grading_allowed and (latest is None or latest.semantic_validation is None or latest.semantic_validation.status != 'passed'):
            raise ValueError('Automatic grading requires a semantic validation pass')
        if self.grading_status != ('ready' if self.auto_grading_allowed else 'blocked'):
            raise ValueError('Grading status must match automatic grading eligibility')
        if self.needs_human_review != (self.ocr_status == 'needs_review'):
            raise ValueError('Human review flag must match OCR review status')
        if any(attempt.validation != 'rejected' and attempt.error is None for attempt in self.attempts[:-1]):
            raise ValueError('Only failed or rejected attempts may be retried')
        return self
