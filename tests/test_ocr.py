import numpy as np
import pymupdf
import pytest
from pydantic import ValidationError

from backend.layout import build_layout, pixel_bounds
from backend.models import Exam, Project, Question, Template
from backend.ocr.engine import OcrEngine
from backend.ocr.exceptions import OcrInputError, OcrRecognitionError, OcrUnavailableError
from backend.ocr.image_preprocessor import grayscale_crop
from backend.ocr.paddle_engine import PaddleOcrEngine
from backend.ocr.pdf_renderer import render_pdf_pages
from backend.ocr.region_extractor import extract_answer_regions
from backend.ocr.result_schema import OcrAnswerResult, OcrAttempt, OcrRecognition


def test_paddle_adapter_contract_and_original_crop(tmp_path):
    original = np.full((5, 9, 3), 42, dtype=np.uint8)
    prepared = grayscale_crop(original)

    def recognize(image: np.ndarray) -> OcrRecognition:
        assert image.shape == (5, 9)
        image[:] = 0
        return OcrRecognition(recognized_text='答案', confidence=0.9)

    engine: OcrEngine = PaddleOcrEngine(recognize)
    assert engine.recognize(prepared).recognized_text == '答案'
    assert np.all(original == 42)
    with pytest.raises(OcrInputError):
        engine.recognize(np.empty((0, 9), dtype=np.uint8))
    with pytest.raises(OcrUnavailableError):
        from backend.ocr.config import OcrConfig
        PaddleOcrEngine(config=OcrConfig(model_path=tmp_path)).recognize(prepared)

    def fail(image: np.ndarray) -> OcrRecognition:
        raise RuntimeError('predictor failed')

    with pytest.raises(OcrRecognitionError) as failure:
        PaddleOcrEngine(fail).recognize(prepared)
    assert isinstance(failure.value.__cause__, RuntimeError)


def test_layout_mapping_rounds_edges_using_independent_page_dimensions():
    box = {'x': 0.126, 'y': 0.274, 'width': 0.226, 'height': 0.344}
    assert pixel_bounds(box, 80, 51) == (10, 14, 28, 32)


def test_extract_uses_layout_order_and_ignores_choice_and_candidate_fields():
    fill = Question(kind='fill_blank', blanks=2)
    written = Question(kind='written')
    choice = Question(kind='single_choice', options=['A', 'B'])
    layout = build_layout(Project(exam=Exam(questions=[choice, fill, written]),
                                  template=Template(orientation='landscape')))
    metadata = layout.metadata()
    aligned = np.arange(840 * 594, dtype=np.uint8).reshape(594, 840)
    regions = list(extract_answer_regions(aligned, metadata, 1))
    assert [(region.question_id, region.page, region.region_index) for region in regions] == [
        (fill.id, 1, 1), (fill.id, 1, 2), (written.id, 1, 1),
    ]
    fill_spec = next(element for element in metadata['pages'][0]['elements'] if element['type'] == 'fill_blank')
    box = fill_spec['blanks'][1]
    x0, y0, x1, y1 = pixel_bounds(box, 840, 594)
    assert np.array_equal(regions[1].image, aligned[y0:y1, x0:x1])
    assert not np.shares_memory(regions[1].image, aligned)
    box['width'] = 0
    with pytest.raises(OcrInputError, match='Invalid bounds'):
        list(extract_answer_regions(aligned, metadata, 1))
    with pytest.raises(OcrInputError, match='No layout metadata'):
        list(extract_answer_regions(aligned, metadata, 9))


def test_ocr_history_round_trip_and_retry_limit():
    recognition = OcrRecognition(recognized_text='第一行\n第二行', confidence=0.81)
    rejected = OcrAttempt(engine='paddle', preprocessing='grayscale', recognition=recognition, validation='rejected')
    failed = OcrAttempt(engine='paddle', preprocessing='original', error='timeout')
    references = ('crops/written-p1-r1.png', 'crops/written-p1-r2.png')
    result = OcrAnswerResult(question_id='written', ocr_status='needs_review', image_reference=references,
                             attempts=(rejected, failed, rejected, failed))
    json_result = result.model_dump(mode='json')
    assert json_result['image_reference'] == list(references)
    assert json_result['attempts'][0]['recognition']['recognized_text'] == '第一行\n第二行'
    assert OcrAnswerResult.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError, match='at most 4'):
        OcrAnswerResult.model_validate({**json_result, 'attempts': [*result.attempts, failed]})
    with pytest.raises(ValidationError, match='Expected OCR status needs_review'):
        OcrAnswerResult.model_validate({**json_result, 'ocr_status': 'pending'})


def test_validated_answer_cannot_be_retried():
    recognition = OcrRecognition(recognized_text='answer', confidence=1)
    accepted = OcrAttempt(engine='paddle', preprocessing='original', recognition=recognition, validation='accepted')
    result = OcrAnswerResult(question_id='q', ocr_status='validated', image_reference=('crops/q-p1-r1.png',),
                             recognized_text='answer', confidence=1, attempts=(accepted,))
    with pytest.raises(ValidationError, match='Only failed or rejected attempts'):
        OcrAnswerResult.model_validate({**result.model_dump(), 'attempts': (accepted, accepted)})


def test_pdf_renderer_preserves_page_order_dimensions_and_bgr(tmp_path):
    path = tmp_path / 'input.pdf'
    with pymupdf.open() as document:
        for color in ((1, 0, 0), (0, 0, 1)):
            page = document.new_page(width=40, height=20)
            page.draw_rect(page.rect, fill=color)
        document.save(path)
    red, blue = render_pdf_pages(path)
    assert red.shape == blue.shape == (60, 120, 3)
    assert tuple(red[30, 60]) == (0, 0, 255)
    assert tuple(blue[30, 60]) == (255, 0, 0)
    with pytest.raises(OcrInputError, match='Unable to render'):
        list(render_pdf_pages(tmp_path / 'missing.pdf'))


def test_ocr_api_history_retry_and_grade_isolation(tmp_path):
    import cv2
    from fastapi.testclient import TestClient
    from backend.api import create_app
    from backend.models import ScanSession
    from backend.store import Store

    db = tmp_path / 'test.sqlite3'
    root = tmp_path / 'test_scans' / 'scan'
    (root / 'crops').mkdir(parents=True)
    paths = []
    for page, region in ((1, 1), (2, 2)):
        path = root / 'crops' / f'q-p{page}-r{region}.png'
        cv2.imwrite(str(path), np.zeros((5, 5, 3), dtype=np.uint8))
        paths.append(str(path))
    store = Store(db)
    session = ScanSession(id='scan', examination_id='exam', original_filename='input.png',
        original_path='input.png', subjective_crops={'q': paths}, manual_scores={'q': 7})
    store.save('scans', session.id, session)
    calls = []

    def recognize(image):
        calls.append(image.shape)
        if len(calls) == 2:
            raise OcrRecognitionError('transient failure')
        return OcrRecognition(recognized_text='中文 English 日本語')

    client = TestClient(create_app(db, ocr_engine=PaddleOcrEngine(recognize)))
    first = client.post('/api/scans/scan/ocr/q')
    assert first.status_code == 201
    run = first.json()
    assert len(run['result']['attempts']) == 2
    assert run['result']['recognized_text'] == '中文 English 日本語\n中文 English 日本語'
    assert [len(crops) for crops in run['attempt_crops']] == [1, 2]
    assert run['attempt_crops'][0][0]['recognition']['recognized_text'] == '中文 English 日本語'
    assert run['result']['confidence'] is None
    assert [(crop['page'], crop['region_index'], crop['blank_index']) for crop in run['crops']] == [(1, 1, 1), (2, 2, 2)]
    assert client.post('/api/scans/scan/ocr/q').status_code == 201
    reopened = TestClient(create_app(db, ocr_engine=PaddleOcrEngine(recognize)))
    history = reopened.get('/api/scans/scan/ocr?question_id=q').json()
    assert len(history) == 2
    assert next(item for item in history if item['id'] == run['id'])['attempt_crops'] == run['attempt_crops']
    session.manual_scores['q'] = 9
    store.save('scans', session.id, session)
    assert reopened.post('/api/scans/scan/ocr/q').status_code == 201
    assert reopened.get('/api/scans/scan').json()['manual_scores'] == {'q': 9}
    session.manual_scores['q'] = 7
    store.save('scans', session.id, session)
    assert reopened.get('/api/scans/scan').json()['manual_scores'] == {'q': 7}

    def fail(image):
        raise OcrRecognitionError('failure')

    failed = TestClient(create_app(db, ocr_engine=PaddleOcrEngine(fail)))
    result = failed.post('/api/scans/scan/ocr/q').json()['result']
    assert len(result['attempts']) == 4
    assert result['ocr_status'] == 'needs_review'
    assert len(failed.get('/api/scans/scan/ocr').json()) == 4
    assert failed.get('/api/scans/scan').json()['manual_scores'] == {'q': 7}
    assert failed.post('/api/scans/scan/ocr/missing').status_code == 422


def test_ocr_rejects_crop_outside_session(tmp_path):
    from backend.models import ScanSession
    from backend.ocr.service import OcrService
    from backend.store import Store

    outside = tmp_path / 'outside.png'
    outside.write_bytes(b'image')
    session = ScanSession(id='scan', examination_id='e', original_filename='x', original_path='x',
                          subjective_crops={'q': [str(outside)]})
    service = OcrService(Store(tmp_path / 'test.sqlite3'), tmp_path / 'scans', PaddleOcrEngine())
    with pytest.raises(OcrInputError, match='outside'):
        service.process(session, 'q')
    assert service.history('scan') == []


@pytest.mark.parametrize('text', ['Hello world 123', '中文答案', '日本語の回答'])
@pytest.mark.parametrize('grayscale', [False, True])
@pytest.mark.parametrize('load_failure', [False, True])
def test_mlx_runtime_gpu_stream_color_and_lazy_reuse(tmp_path, monkeypatch, text, grayscale, load_failure):
    import sys
    from types import ModuleType, SimpleNamespace
    from contextlib import contextmanager
    from backend.ocr.config import OcrConfig
    from backend.ocr.runtime import MlxRuntime

    events = []

    @contextmanager
    def stream(device):
        events.append('enter')
        yield
        events.append('exit')

    core = ModuleType('mlx.core')
    core.gpu = 'gpu'
    core.stream = stream
    core.synchronize = lambda: events.append('sync')
    core.metal = SimpleNamespace(is_available=lambda: True)
    mlx = ModuleType('mlx')
    mlx.core = core
    vlm = ModuleType('mlx_vlm')

    def load(path, **kwargs):
        assert kwargs == {'local_files_only': True, 'trust_remote_code': False}
        assert events[-1] == 'enter'
        events.append('load')
        if load_failure and events.count('load') == 1:
            raise RuntimeError('invalid weights')
        return SimpleNamespace(config={}), object()

    def generate(model, processor, prompt, **kwargs):
        assert isinstance(kwargs['image'], list)
        assert kwargs['image'][0].getpixel((0, 0)) == (42 if grayscale else (30, 20, 10))
        assert kwargs['temperature'] == 0.0
        return SimpleNamespace(text=f' {text} ')

    vlm.load = load
    vlm.generate = generate
    prompts = ModuleType('mlx_vlm.prompt_utils')
    prompts.apply_chat_template = lambda *args, **kwargs: 'OCR:'
    for name, module in [('mlx', mlx), ('mlx.core', core), ('mlx_vlm', vlm), ('mlx_vlm.prompt_utils', prompts)]:
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(MlxRuntime, 'check', lambda self: None)
    engine = PaddleOcrEngine(config=OcrConfig(model_path=tmp_path))
    image = np.full((1, 1), 42, dtype=np.uint8) if grayscale else np.array([[[10, 20, 30]]], dtype=np.uint8)
    original = image.copy()
    if load_failure:
        with pytest.raises(OcrUnavailableError, match='Unable to load') as failure:
            engine.recognize(image)
        assert isinstance(failure.value.__cause__, RuntimeError)
        assert engine.availability()['loaded'] is False
    for _ in range(2):
        result = engine.recognize(image)
        assert result == OcrRecognition(recognized_text=text)
    assert events.count('load') == (2 if load_failure else 1)
    assert events.count('sync') == 2
    assert np.array_equal(image, original)
    assert engine.availability()['loaded'] is True


@pytest.mark.parametrize('metal', ['available', 'missing', 'error'])
def test_runtime_availability_checks_metal_without_loading(tmp_path, monkeypatch, metal):
    import sys
    from types import ModuleType, SimpleNamespace
    from backend.ocr.config import OcrConfig
    from backend.ocr import runtime

    for name in ('config.json', 'preprocessor_config.json', 'tokenizer_config.json', 'tokenizer.json', 'weights.safetensors'):
        (tmp_path / name).write_text('{}')
    monkeypatch.setattr(runtime, 'find_spec', lambda name: object())

    def available():
        if metal == 'error':
            raise RuntimeError('Metal initialization failed')
        return metal == 'available'

    core = ModuleType('mlx.core')
    core.metal = SimpleNamespace(is_available=available)
    mlx = ModuleType('mlx')
    mlx.core = core
    monkeypatch.setitem(sys.modules, 'mlx', mlx)
    monkeypatch.setitem(sys.modules, 'mlx.core', core)
    engine = PaddleOcrEngine(config=OcrConfig(model_path=tmp_path))
    assert engine.availability()['available'] is (metal == 'available')
    assert engine.availability()['loaded'] is False
    if metal != 'available':
        engine._runtime.loaded = (object(), object())
        assert engine.availability()['available'] is False
        assert engine._runtime.loaded is None


@pytest.mark.parametrize('last_failure', ['empty', 'error'])
def test_partial_crop_history_survives_retries_and_legacy_records(tmp_path, last_failure):
    import cv2
    from backend.models import ScanSession
    from backend.ocr.service import OcrRun, OcrService
    from backend.store import Store

    root = tmp_path / 'scans' / 'scan'
    root.mkdir(parents=True)
    paths = []
    for index in range(3):
        path = root / f'q-p1-r{index + 1}.png'
        assert cv2.imwrite(str(path), np.full((2, 2), index, dtype=np.uint8))
        paths.append(str(path))
    calls = []

    def recognize(image):
        calls.append(int(image[0, 0]))
        if image[0, 0] == 2:
            if last_failure == 'error':
                raise OcrRecognitionError('last blank failed')
            return OcrRecognition(recognized_text='   ')
        return OcrRecognition(recognized_text=['中文', '日本語'][int(image[0, 0])])

    session = ScanSession(id='scan', examination_id='e', original_filename='x', original_path='x',
                          subjective_crops={'q': paths}, manual_scores={'q': 6})
    store = Store(tmp_path / 'history.sqlite3')
    service = OcrService(store, tmp_path / 'scans', PaddleOcrEngine(recognize))
    run = service.process(session, 'q')
    assert run.result.ocr_status == 'needs_review'
    assert run.result.recognized_text is None
    assert calls == [0, 1, 2] * 4
    assert [len(crops) for crops in run.attempt_crops] == [2] * 4
    assert [crop.recognition.recognized_text for crop in run.crops] == ['中文', '日本語']
    assert all(attempt.error for attempt in run.result.attempts)
    assert service.history('scan') == [run]
    with pytest.raises(ValidationError):
        run.attempt_crops[0][0].blank_index = 99
    legacy = run.model_dump()
    del legacy['attempt_crops']
    assert OcrRun.model_validate(legacy).attempt_crops == ()
    assert session.manual_scores == {'q': 6}
