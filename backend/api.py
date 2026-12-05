import json
import os
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any, TypeVar
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .answer_keys import AppliedRow, ImportProblem, example_answer_keys, import_answer_keys
from .candidate_qr import import_roster
from .example import example
from .layout import Layout, build_layout
from .haiku import HaikuClient, HaikuConfig, HaikuError, GradeResult
from .models import (AutoGradeRecord, Candidate, CandidateIdentity, Exam, GradeRevision, ManualGrade, Model, Project, Question, ScanSession, Template, new_id)
from .ocr.engine import OcrEngine
from .ocr.exceptions import OcrInputError
from .ocr.paddle_engine import PaddleOcrEngine
from .ocr.jev import JevConfig, JevSemanticValidator
from .ocr.service import OcrRun, OcrService, OcrSemanticValidator
from .pdf import preview_page, render_pdf, render_sticker_pdf
from .scanning import process_scan
from .scoring import ScoringResult, evaluate
from .store import Collection, Store

Record = TypeVar('Record', Project, Template, ScanSession)


class ScoringSubmission(Model):
    selected_options: list[str] = Field(max_length=500)


class CandidateRosterImport(Model):
    candidates: list[Candidate] = Field(max_length=500)
    csv: str = Field(max_length=300_000)


class AnswerKeyImport(Model):
    exam: Exam
    csv: str = Field(max_length=128_000)


class AnswerKeyPreview(Model):
    questions: list[Question]
    answers: dict[str, str]
    created: list[str]
    applied: list[AppliedRow]
    problems: list[ImportProblem] = Field(default_factory=list)


class AnswerKeyExampleRequest(Model):
    exam: Exam


class AnswerKeyExample(Model):
    csv: str


def create_app(db_path: Path, *, ocr_engine: OcrEngine | None = None,
               semantic_validator: OcrSemanticValidator | None = None,
               haiku_client: HaikuClient | None = None) -> FastAPI:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(db_path)
    scan_root = db_path.parent / f'{db_path.stem}_scans'
    app = FastAPI(title='OmniGrade', version='1.0.0')
    engine = ocr_engine if ocr_engine is not None else PaddleOcrEngine()
    grader = haiku_client
    if grader is None:
        config_path = Path(os.environ.get('OMNIGRADE_HAIKU_CONFIG', 'backend/config/haiku.json'))
        if config_path.is_file():
            try:
                grader = HaikuClient(HaikuConfig.from_file(config_path))
            except (ValueError, OSError):
                grader = None
    ocr = OcrService(store, scan_root, engine, semantic_validator, grader)

    @app.get('/api/jev/status')
    def jev_status() -> dict[str, Any]:
        return {'configured': semantic_validator is not None}

    @app.get('/api/haiku/status')
    def haiku_status() -> dict[str, Any]:
        return {'configured': grader is not None}

    @app.post('/api/jev/verify')
    def verify_jev(payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal semantic_validator, ocr
        if set(payload) != {'base_url', 'model', 'api_key', 'timeout'}:
            raise HTTPException(422, 'Provide Base URL, model, API key, and timeout.')
        try:
            config = JevConfig.model_validate({
                'base_url': payload['base_url'], 'model': payload['model'],
                'timeout': payload['timeout'],
            })
            api_key = payload['api_key']
            if not isinstance(api_key, str) or not api_key or any(ord(char) < 33 or ord(char) > 126 for char in api_key):
                raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(422, 'Invalid Jev connection settings or API key.') from None
        validator = JevSemanticValidator(config, api_key=api_key)
        result = validator.validate_ocr_semantics(
            transcript='OmniGrade connection test: readable sample text.',
        )
        if result['status'] != 'passed':
            messages = {
                'timeout': 'Jev request timed out.', 'http_error': 'Jev returned an HTTP error; check the Base URL, model, and API key.',
                'transport_error': 'Could not connect to Jev; check the Base URL and network.',
                'invalid_response': 'Jev returned HTTP 200, but the response format was not recognized.' + (f" Diagnostic: {result['diagnostic']}" if result.get('diagnostic') else ''),
                'provider_refusal': 'Jev refused or did not complete the verification response.',
            }
            raise HTTPException(502, messages.get(result['error_code'], 'Jev verification failed.'))
        semantic_validator = validator
        ocr = OcrService(store, scan_root, engine, semantic_validator, grader)
        return {'configured': True, 'model': config.model, 'verified': True}

    @app.post('/api/haiku/verify')
    def verify_haiku(payload: dict[str, Any]) -> dict[str, Any]:
        nonlocal grader, ocr
        if set(payload) != {'base_url', 'model', 'api_key', 'timeout'}:
            raise HTTPException(422, 'Provide Base URL, model, API key, and timeout.')
        try:
            config = HaikuConfig.model_validate({
                'base_url': payload['base_url'], 'model': payload['model'],
                'timeout': float(payload['timeout']), 'api_key_env': 'OMNIGRADE_HAIKU_API_KEY',
            })
            api_key = payload['api_key']
            if not isinstance(api_key, str) or not api_key or any(ord(char) < 33 or ord(char) > 126 for char in api_key):
                raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(422, 'Invalid Haiku connection settings or API key.') from None
        client = HaikuClient(config, api_key=api_key)
        try:
            client.grade(
                'Connection check. Return a valid zero-score grading JSON object for question_id connection-check and maximum score 1.',
                expected_question_id='connection-check', expected_max_score=1,
            )
        except HaikuError as error:
            messages = {
                'timeout': 'Haiku request timed out.',
                'http_error': 'Haiku returned an HTTP error; check the Base URL, model, and API key.',
                'transport_error': 'Could not connect to Haiku; check the Base URL and network.',
                'invalid_response': 'Haiku responded, but its response did not match the required grading schema.',
                'non_json_response': 'Haiku returned a non-JSON HTTP body; check the provider Base URL.',
                'invalid_completion_envelope': 'Haiku returned an invalid ChatCompletions response envelope.',
                'missing_grade_content': 'Haiku returned no grading content.',
                'invalid_grade_json': 'Haiku returned grading content that could not be parsed as JSON.',
                'invalid_grade_schema': 'Haiku grading JSON did not match the required fields and types.',
                'truncated_completion': 'Haiku grading output was truncated; check the provider output limit.',
                'missing_credentials': 'Haiku API key is missing.',
                'question_id_mismatch': 'Haiku response did not match the connection check.',
                'score_out_of_range': 'Haiku returned an invalid score in the connection check.',
            }
            raise HTTPException(502, messages.get(error.code, 'Haiku verification failed.')) from None
        grader = client
        ocr = OcrService(store, scan_root, engine, semantic_validator, grader)
        return {'configured': True, 'model': config.model, 'verified': True}

    @app.get('/api/ocr/status')
    def ocr_status() -> dict[str, Any]:
        if isinstance(engine, PaddleOcrEngine):
            return engine.availability()
        return {'available': True, 'engine': type(engine).__name__}

    @app.get('/api/scans/{key}/ocr')
    def ocr_history(key: str, question_id: str | None = None) -> list[OcrRun]:
        get('scans', key, ScanSession)
        return ocr.history(key, question_id)

    @app.get('/api/scans/{key}/grades/automatic')
    def automatic_grades(key: str) -> list[AutoGradeRecord]:
        return get('scans', key, ScanSession).auto_grade_history

    @app.post('/api/scans/{key}/grades/automatic/{question_id}', status_code=201)
    def run_automatic_grade(key: str, question_id: str) -> AutoGradeRecord:
        session = get('scans', key, ScanSession)
        history = [record for record in session.auto_grade_history if record.question_id == question_id]
        if history and history[-1].status == 'complete':
            raise HTTPException(409, 'Automatic grading is already complete; review the saved result.')
        if not history:
            raise HTTPException(409, 'Run OCR and Jev validation before grading this answer.')
        if question_id in session.manual_grades:
            raise HTTPException(409, 'A teacher grade exists; automatic grading cannot replace it.')
        latest_ocr = next(iter(ocr.history(key, question_id)), None)
        if latest_ocr is None or not latest_ocr.result.auto_grading_allowed:
            raise HTTPException(409, 'OCR semantic validation has not passed.')
        question = next((item for item in get('exams', session.examination_id, Project).exam.questions
                         if item.id == question_id), None)
        if question is None:
            raise HTTPException(404, 'Question not found.')
        before = len(session.auto_grade_history)
        if question.kind in ('single_choice', 'multiple_choice'):
            raise HTTPException(409, 'Objective questions use deterministic grading.')
        if grader is None:
            raise HTTPException(503, 'Haiku is not configured.')
        ocr._grade(session, question, latest_ocr)
        return session.auto_grade_history[before]

    @app.post('/api/scans/{key}/ocr', status_code=201)
    def recognize_scan(key: str) -> list[OcrRun]:
        session = get('scans', key, ScanSession)
        return [recognize_question(key, question_id) for question_id in session.subjective_crops]

    @app.post('/api/scans/{key}/ocr/{question_id}', status_code=201)
    def recognize_question(key: str, question_id: str) -> OcrRun:
        session = get('scans', key, ScanSession)
        try:
            return ocr.process(session, question_id)
        except OcrInputError as error:
            raise HTTPException(422, str(error)) from error

    def get(collection: Collection, key: str, model: type[Record]) -> Record:
        record = store.get(collection, key, model)
        if record is None:
            raise HTTPException(404, 'Record not found')
        return record

    def remove(collection: Collection, key: str) -> Response:
        if not store.remove(collection, key):
            raise HTTPException(404, 'Record not found')
        return Response(status_code=204)

    def compute(project: Project) -> Layout:
        try:
            return build_layout(project)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/exams')
    def exams() -> list[Project]:
        return store.list('exams', Project)

    @app.post('/api/exams', status_code=201)
    def create_exam(sample: bool = False) -> Project:
        project = example() if sample else Project()
        store.save('exams', project.exam.id, project)
        return project

    @app.get('/api/exams/{key}')
    def open_exam(key: str) -> Project:
        return get('exams', key, Project)

    @app.put('/api/exams/{key}')
    def update_exam(key: str, project: Project) -> Project:
        get('exams', key, Project)
        if key != project.exam.id:
            raise HTTPException(422, 'Examination ID must match the URL')
        if project.exam.status in ('ready', 'finished'):
            compute(project)
        store.save('exams', key, project)
        return project

    @app.post('/api/candidates/import')
    def import_candidates(payload: CandidateRosterImport) -> list[Candidate]:
        try:
            return import_roster(payload.csv, payload.candidates)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post('/api/exams/{key}/duplicate', status_code=201)
    def duplicate_exam(key: str) -> Project:
        project = get('exams', key, Project)
        project.exam.id = new_id()
        project.exam.name = f'{project.exam.name[:113]} (copy)'
        project.exam.status = 'draft'
        project.exam.candidates = [candidate.model_copy(update={'id': new_id()}) for candidate in project.exam.candidates]
        project.template.id = new_id()
        store.save('exams', project.exam.id, project)
        return project

    @app.delete('/api/exams/{key}', status_code=204)
    def delete_exam(key: str) -> Response:
        return remove('exams', key)

    @app.post('/api/answer-keys/preview')
    def preview_answer_keys(payload: AnswerKeyImport) -> AnswerKeyPreview:
        try:
            answers, problems, created, applied = import_answer_keys(payload.exam, payload.csv)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return AnswerKeyPreview(
            questions=payload.exam.questions, answers=answers, created=created, applied=applied, problems=problems,
        )

    @app.post('/api/answer-keys/example')
    def answer_key_example(payload: AnswerKeyExampleRequest) -> AnswerKeyExample:
        try:
            return AnswerKeyExample(csv=example_answer_keys(payload.exam))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.post('/api/exams/{key}/questions/{question_id}/score')
    def score_question(key: str, question_id: str, submission: ScoringSubmission) -> dict[str, float | int | None]:
        project = get('exams', key, Project)
        question = next((item for item in project.exam.questions if item.id == question_id), None)
        if question is None:
            raise HTTPException(404, 'Question not found')
        result = evaluate(question, submission.selected_options)
        if result is None:
            raise HTTPException(409, 'This question has no custom scoring policy')
        if result.status == 'configuration_error':
            raise HTTPException(409, result.message)
        return {'score': result.score, 'matched_rule_index': result.matched_rule_index}

    @app.post('/api/scans', status_code=201)
    async def create_scan(examination_id: Annotated[str, Form()], file: UploadFile = File(...)) -> ScanSession:
        project = get('exams', examination_id, Project)
        suffix = Path(file.filename or '').suffix.lower()
        if suffix not in {'.pdf', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp'}:
            raise HTTPException(415, 'Upload a PDF or supported image file')
        session_id = new_id()
        session_dir = scan_root / session_id
        session_dir.mkdir(parents=True, exist_ok=True)
        original_path = session_dir / f'original{suffix}'
        content = await file.read(80 * 1024 * 1024 + 1)
        if len(content) > 80 * 1024 * 1024:
            raise HTTPException(413, 'Scan file exceeds the 80 MB limit')
        original_path.write_bytes(content)
        session = process_scan(original_path, file.filename or original_path.name, session_id, project, scan_root)
        store.save('scans', session.id, session)
        return session

    @app.get('/api/scans')
    def scans() -> list[ScanSession]:
        return store.list('scans', ScanSession)

    @app.get('/api/scans/{key}')
    def open_scan(key: str) -> ScanSession:
        return get('scans', key, ScanSession)

    @app.put('/api/scans/{key}/scores')
    def save_scan_scores(key: str, scores: dict[str, float]) -> ScanSession:
        session = get('scans', key, ScanSession)
        for question_id, score in scores.items():
            save_manual_grade(key, question_id, {'score': score, 'comment': '', 'graded_by': ''})
        return get('scans', key, ScanSession)

    @app.put('/api/scans/{key}/grades/{question_id}')
    def save_manual_grade(key: str, question_id: str, submission: dict[str, Any]) -> ScanSession:
        session = get('scans', key, ScanSession)
        project = get('exams', session.examination_id, Project)
        question = next((item for item in project.exam.questions if item.id == question_id), None)
        if question is None or question.kind in ('single_choice', 'multiple_choice'):
            raise HTTPException(422, 'Manual grades require a non-OMR question')
        try:
            score = float(submission['score'])
            blank_scores = {int(index): float(value) for index, value in submission.get('blank_scores', {}).items()}
            comment = str(submission.get('comment', ''))
            graded_by = str(submission.get('graded_by', ''))
            status = submission.get('status', 'complete')
            if status not in ('in_progress', 'complete', 'needs_review'):
                raise ValueError('Invalid grade status')
            if not 0 <= score <= question.score or any(index < 0 or index >= question.blanks or value < 0
                                                       for index, value in blank_scores.items()):
                raise ValueError('Score is outside allowed bounds')
            if question.kind == 'fill_blank':
                if sum(blank_scores.values()) > question.score + 1e-8:
                    raise ValueError('Per-blank scores exceed the question maximum')
                if blank_scores and abs(sum(blank_scores.values()) - score) > 1e-6:
                    raise ValueError('Question score must equal the sum of per-blank scores')
            if len(comment) > 4000 or len(graded_by) > 200:
                raise ValueError('Comment or grader name is too long')
        except (KeyError, TypeError, ValueError) as error:
            raise HTTPException(422, str(error)) from error
        prior = session.manual_grades.get(question_id)
        if prior:
            session.grade_history.append(GradeRevision(question_id=question_id, revision=prior.revision,
                score=prior.score, blank_scores=prior.blank_scores, comment=prior.comment,
                graded_by=prior.graded_by, saved_at=prior.updated_at))
        revision = prior.revision + 1 if prior else 1
        grade = ManualGrade(question_id=question_id, score=score, blank_scores=blank_scores,
            comment=comment, graded_by=graded_by, status=status, revision=revision,
            updated_at=__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat())
        session.manual_grades[question_id] = grade
        session.manual_scores[question_id] = score
        objective = sum(answer.score or 0 for answer in session.answers)
        session.total_score = objective + sum(item.score for item in session.manual_grades.values())
        manual_ids = {question.id for question in project.exam.questions if question.kind not in ('single_choice', 'multiple_choice')}
        session.status = 'complete' if manual_ids.issubset(session.manual_grades) and all(
            session.manual_grades[item].status == 'complete' for item in manual_ids) else 'review'
        session.updated_at = __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
        store.save('scans', key, session)
        return session

    @app.put('/api/scans/{key}/candidate')
    def confirm_candidate(key: str, candidate: CandidateIdentity) -> ScanSession:
        session = get('scans', key, ScanSession)
        if candidate.status == 'confirmed' and not (candidate.candidate_id or candidate.external_id):
            raise HTTPException(422, 'Confirmed identity requires a candidate or external ID')
        roster = get('exams', session.examination_id, Project).exam.candidates
        if candidate.external_id:
            match = next((item for item in roster if item.external_id == candidate.external_id), None)
            candidate.candidate_id = match.id if match else None
        candidate.source = 'manual'
        session.candidate = candidate
        session.updated_at = __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()
        store.save('scans', key, session)
        return session

    @app.get('/api/scans/{key}/files/{file_key:path}')
    def scan_file(key: str, file_key: str) -> Response:
        session = get('scans', key, ScanSession)
        root = (scan_root / key).resolve()
        path = (root / file_key).resolve()
        if root not in path.parents or not path.is_file():
            raise HTTPException(404, 'Scan file not found')
        media_type = 'image/png' if path.suffix.lower() == '.png' else 'application/octet-stream'
        return Response(path.read_bytes(), media_type=media_type,
                        headers={'Cache-Control': 'no-store', 'X-Scan-Session': session.id})

    @app.get('/api/templates')
    def templates() -> list[Template]:
        return store.list('templates', Template)

    @app.get('/api/templates/{key}')
    def open_template(key: str) -> Template:
        return get('templates', key, Template)

    @app.post('/api/templates', status_code=201)
    def create_template(template: Template) -> Template:
        template.id = new_id()
        store.save('templates', template.id, template)
        return template

    @app.put('/api/templates/{key}')
    def update_template(key: str, template: Template) -> Template:
        get('templates', key, Template)
        if template.id != key:
            raise HTTPException(422, 'Template ID must match the URL')
        store.save('templates', key, template)
        return template

    @app.post('/api/templates/{key}/duplicate', status_code=201)
    def duplicate_template(key: str) -> Template:
        template = get('templates', key, Template)
        template.name = f'{template.name[:113]} (copy)'
        return create_template(template)

    @app.delete('/api/templates/{key}', status_code=204)
    def delete_template(key: str) -> Response:
        return remove('templates', key)

    @app.post('/api/layout')
    def metadata(project: Project) -> dict[str, Any]:
        return compute(project).metadata()

    @app.post('/api/preview')
    def preview(project: Project, page: Annotated[int, Query(ge=1)] = 1) -> Response:
        layout = compute(project)
        if page > len(layout.pages):
            raise HTTPException(404, 'Page not found')
        candidates = project.exam.candidates[:1] if project.exam.candidate_qr_mode == 'preprinted' else None
        return Response(preview_page(render_pdf(layout, candidates), page - 1), media_type='image/png')

    @app.post('/api/export/{format}')
    def export(project: Project, format: str) -> Response:
        exam = project.exam
        if format == 'qr-labels':
            if exam.candidate_qr_mode != 'sticker' or not exam.candidates:
                raise HTTPException(422, 'Select QR sticker mode and add at least one candidate first')
            return Response(render_sticker_pdf(exam.candidates), media_type='application/pdf',
                            headers={'Content-Disposition': 'attachment; filename="candidate-qr-labels.pdf"'})
        layout = compute(project)
        candidates = None
        if exam.candidate_qr_mode == 'preprinted' and format in ('pdf', 'zip'):
            if not exam.candidates:
                raise HTTPException(422, 'Add at least one candidate before exporting preprinted sheets')
            candidates = exam.candidates
        if format == 'pdf':
            payload, media_type = render_pdf(layout, candidates), 'application/pdf'
            filename = 'answer-sheet.pdf'
        elif format == 'json':
            payload = json.dumps(layout.metadata(), ensure_ascii=False, indent=2).encode()
            media_type, filename = 'application/json', 'answer-sheet.layout.json'
        elif format == 'zip':
            output = BytesIO()
            with ZipFile(output, 'w', ZIP_DEFLATED) as archive:
                archive.writestr('answer-sheet.pdf', render_pdf(layout, candidates))
                archive.writestr('answer-sheet.layout.json', json.dumps(layout.metadata(), ensure_ascii=False, indent=2))
            payload, media_type, filename = output.getvalue(), 'application/zip', 'answer-sheet.zip'
        else:
            raise HTTPException(404, 'Unknown export format')
        return Response(payload, media_type=media_type,
                        headers={'Content-Disposition': f'attachment; filename="{filename}"'})

    dist = Path(__file__).resolve().parents[1] / 'dist'
    if (dist / 'index.html').is_file():
        app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

        @app.get('/', include_in_schema=False)
        def frontend() -> FileResponse:
            return FileResponse(dist / 'index.html')

    return app


def local_app() -> FastAPI:
    return create_app(Path(os.environ.get('OMNIGRADE_DB', 'omni.sqlite3')))
