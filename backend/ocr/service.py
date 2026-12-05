from datetime import datetime, timezone
from pathlib import Path
import re
from threading import RLock
from typing import Any, Protocol

import cv2
from pydantic import Field

from ..models import Project, ScanSession, new_id
from ..store import Store
from .engine import OcrEngine
from .exceptions import OcrError, OcrInputError
from .result_schema import MAX_ATTEMPTS, OcrAnswerResult, OcrAttempt, OcrRecognition, OcrRecord, SemanticValidation

processing_lock = RLock()


class OcrCropResult(OcrRecord):
    image_reference: str
    page: int | None = None
    region_index: int | None = None
    blank_index: int = Field(ge=1)
    recognition: OcrRecognition


class OcrRun(OcrRecord):
    id: str = Field(default_factory=new_id)
    scan_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    completed_at: str | None = None
    result: OcrAnswerResult
    crops: tuple[OcrCropResult, ...] = ()
    attempt_crops: tuple[tuple[OcrCropResult, ...], ...] = Field(default=(), max_length=MAX_ATTEMPTS)


class OcrSemanticValidator(Protocol):
    def validate_ocr_semantics(self, *, transcript: str, context: dict[str, Any] | None = None) -> dict[str, Any]: ...


class OcrService:
    def __init__(self, store: Store, scan_root: Path, engine: OcrEngine,
                 semantic_validator: OcrSemanticValidator | None = None, grader: Any | None = None) -> None:
        self.store = store
        self.scan_root = scan_root
        self.engine = engine
        self.semantic_validator = semantic_validator
        self.grader = grader

    def history(self, scan_id: str, question_id: str | None = None) -> list[OcrRun]:
        return [run for run in self.store.list('ocr', OcrRun)
                if run.scan_id == scan_id and (question_id is None or run.result.question_id == question_id)]

    def _validate(self, transcript: str, context: dict[str, Any]) -> SemanticValidation:
        requested_at = datetime.now(timezone.utc).isoformat()
        if self.semantic_validator is None:
            return SemanticValidation(status='unavailable', error_code='invalid_configuration',
                issues=('Jev is not configured. Open Jev settings and verify the connection.',),
                requested_at=requested_at, responded_at=datetime.now(timezone.utc).isoformat())
        try:
            outcome = self.semantic_validator.validate_ocr_semantics(transcript=transcript, context=context)
            return SemanticValidation.model_validate({'requested_at': requested_at,
                'responded_at': datetime.now(timezone.utc).isoformat(), **outcome})
        except Exception:
            return SemanticValidation(status='unavailable', issues=('Semantic validation unavailable',),
                requested_at=requested_at, responded_at=datetime.now(timezone.utc).isoformat())

    def process(self, session: ScanSession, question_id: str) -> OcrRun:
        with processing_lock:
            root = (self.scan_root / session.id).resolve()
            references = []
            paths = []
            for value in session.subjective_crops.get(question_id, []):
                path = Path(value)
                # Historical scans contain paths rooted at the working directory.
                if not path.is_absolute() and not path.resolve().is_relative_to(root):
                    path = root / path
                path = path.resolve()
                if not path.is_relative_to(root) or not path.is_file():
                    raise OcrInputError('OCR crop is missing or outside the scan directory')
                references.append(path.relative_to(root).as_posix())
                paths.append(path)
            if not references:
                raise OcrInputError('Question has no persisted subjective crops')
            result = OcrAnswerResult(question_id=question_id, image_reference=tuple(references))
            run = OcrRun(scan_id=session.id, result=result)
            self.store.save('ocr', run.id, run)
            project = self.store.get('exams', session.examination_id, Project)
            question = next((item for item in project.exam.questions if item.id == question_id), None) if project else None
            context: dict[str, Any] = {'question_id': question_id}
            if question is not None:
                context.update({'question_number': question.number, 'blank_count': question.blanks,
                                'question_type': question.kind, 'question_text': question.title})
            attempts = []
            for _ in range(MAX_ATTEMPTS):
                crops = []
                try:
                    for index, (path, reference) in enumerate(zip(paths, references), start=1):
                        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
                        if image is None:
                            raise OcrInputError('Unable to decode OCR crop')
                        recognition = self.engine.recognize(image)
                        if not recognition.recognized_text.strip():
                            raise OcrError('OCR returned empty text')
                        match = re.search(r'-p(\d+)-r(\d+)\.[^.]+$', path.name)
                        crops.append(OcrCropResult(image_reference=reference, blank_index=index,
                            page=int(match[1]) if match else None,
                            region_index=int(match[2]) if match else None, recognition=recognition))
                    recognition = OcrRecognition(recognized_text='\n'.join(
                        crop.recognition.recognized_text for crop in crops))
                    validation = self._validate(recognition.recognized_text, context)
                    attempt = OcrAttempt(engine='paddleocr-vl-mlx', preprocessing='original', recognition=recognition,
                        validation={'passed': 'accepted', 'failed': 'rejected', 'unavailable': None}[validation.status],
                        semantic_validation=validation)
                except OcrError as error:
                    attempt = OcrAttempt(engine='paddleocr-vl-mlx', preprocessing='original', error=str(error) or type(error).__name__)
                attempts.append(attempt)
                accepted = attempt.validation == 'accepted'
                unavailable = attempt.semantic_validation is not None and attempt.semantic_validation.status == 'unavailable'
                done = accepted or unavailable or len(attempts) == MAX_ATTEMPTS
                status = 'validated' if accepted else 'needs_review' if done else 'pending'
                result = OcrAnswerResult(question_id=question_id, image_reference=tuple(references),
                    ocr_status=status, attempts=tuple(attempts), auto_grading_allowed=accepted,
                    needs_human_review=status == 'needs_review', grading_status='ready' if accepted else 'blocked',
                    recognized_text=attempt.recognition.recognized_text if attempt.recognition else None)
                run = run.model_copy(update={'result': result, 'crops': tuple(crops),
                    'attempt_crops': (*run.attempt_crops, tuple(crops)),
                    'completed_at': datetime.now(timezone.utc).isoformat() if done else None})
                self.store.save('ocr', run.id, run)
                if done:
                    break
            if run.result.auto_grading_allowed and question is not None:
                self._grade(session, question, run)
            return run

    def _grade(self, session: ScanSession, question: Any, run: OcrRun) -> None:
        from datetime import datetime, timezone
        from ..models import AutoGradeRecord

        text = run.result.recognized_text or ''
        base = {'question_id': question.id, 'max_score': question.score, 'original_text': text,
                'source_version': question.knowledge_base_version or question.source_import_version,
                'created_at': datetime.now(timezone.utc).isoformat()}
        if question.id in session.manual_grades:
            record = AutoGradeRecord(method='ai', status='manual_required', reasoning='Manual grade already exists; automatic grading did not replace it.', **base)
        elif question.kind in ('single_choice', 'multiple_choice'):
            answer = next((item for item in session.answers if item.question_id == question.id), None)
            record = AutoGradeRecord(method='deterministic', status='complete' if answer and answer.score is not None else 'needs_review',
                score=answer.score if answer else None, verdict=answer.status if answer else 'not_scored',
                reasoning='Existing deterministic scoring engine result.' if answer and answer.score is not None else 'Objective answer has no deterministic score; review required.', **base)
        elif not question.reference_answers or not question.rubric or sum(point.points for point in question.rubric) < question.score:
            record = AutoGradeRecord(method='manual', status='manual_required', reasoning='Complete reference answers and rubric are required for automatic grading.', **base)
        elif self.grader is None:
            record = AutoGradeRecord(method='manual', status='manual_required', reasoning='Haiku is not configured; manual grading is required.', **base)
        else:
            try:
                prompt = f'Question: {question.title}\nReference answers: {question.reference_answers}\nAcceptable answers: {question.acceptable_answers}\nRubric: {[point.model_dump() for point in question.rubric]}\nStudent answer: {text}'
                grade = self.grader.grade(prompt, expected_question_id=question.id, expected_max_score=question.score)
                record = AutoGradeRecord(method='ai', status='needs_review' if grade.needs_human_review else 'complete',
                    score=grade.awarded_score, reasoning=grade.reasoning, verdict=grade.verdict.value,
                    rubric_breakdown=[{'criterion': key, 'score': value} for key, value in grade.rubric_breakdown.items()],
                    confidence=grade.confidence, model=self.grader.config.model, **base)
            except Exception as error:
                record = AutoGradeRecord(method='ai', status='needs_review', reasoning='Haiku grading failed; manual review is required.', error=getattr(error, 'code', 'grading_error'), **base)
        session.auto_grade_history.append(record)
        self.store.save('scans', session.id, session)