from __future__ import annotations

import csv
import json
import tempfile
from io import BytesIO
from pathlib import Path

import cv2
import numpy as np
import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.candidate_qr import read_candidate_qr
from backend.layout import PT, build_layout
from backend.models import Candidate, Exam, Project, Question, Template
from backend.ocr.region_extractor import extract_answer_regions
from backend.pdf import render_pdf
from backend.scanning import process_scan
from backend.store import Store


def _filled_scan(project: Project, selected: dict[str, set[str]], *, mark_identity: bool = False) -> bytes:
    layout = build_layout(project)
    with pymupdf.open(stream=render_pdf(layout), filetype='pdf') as document:
        for page_index, page in enumerate(document):
            spec = layout.metadata()['pages'][page_index]
            for element in spec['elements']:
                if mark_identity and element['type'] == 'student_field':
                    area = element['answer_area']
                    center = pymupdf.Point((area['x'] + area['width'] / 2) * page.rect.width,
                                           (area['y'] + area['height'] / 2) * page.rect.height)
                    page.draw_circle(center, 2, color=(0, 0, 1), fill=(0, 0, 1))
                qid = element['element_id'].removeprefix('question:')
                options = selected.get(qid, set())
                for bubble in element.get('bubbles', []):
                    if bubble['label'] in options:
                        rect = pymupdf.Rect(bubble['x'] * page.rect.width,
                                            bubble['y'] * page.rect.height,
                                            (bubble['x'] + bubble['width']) * page.rect.width,
                                            (bubble['y'] + bubble['height']) * page.rect.height)
                        rect = pymupdf.Rect(rect.x0 + 1.5, rect.y0 + 1.5,
                                            rect.x1 - 1.5, rect.y1 - 1.5)
                        page.draw_rect(rect, color=(0, 0, 0), fill=(0, 0, 0), overlay=True)
        output = BytesIO()
        document.save(output)
        return output.getvalue()


def test_scan_pdf_omr_review_crops_and_score_restore(tmp_path: Path) -> None:
    single = Question(kind='single_choice', options=['A', 'B'], option_ids=['a', 'b'],
                      answer_key={'correct_option_id': 'a'})
    multiple = Question(kind='multiple_choice', options=['A', 'B', 'C'], option_ids=['a', 'b', 'c'], score=2,
                        scoring={'correct_options': ['B', 'C'], 'rules': [
                            {'score': 2, 'conditions': [{'variable': 'is_exact_match', 'operator': '==', 'value': True}]}
                        ]})
    written = Question(kind='written', score=5, height_mm=100)
    fill = Question(kind='fill_blank', score=4, blanks=2, height_mm=30)
    project = Project(exam=Exam(questions=[single, multiple, written, fill]))
    client = TestClient(create_app(tmp_path / 'scan.sqlite3'))
    saved = client.post('/api/exams', json=project.model_dump(mode='json'))
    assert saved.status_code == 201
    exam_id = saved.json()['exam']['id']
    project.exam.id = exam_id
    project = Project.model_validate({**project.model_dump(mode='json'), 'exam': {
        **project.exam.model_dump(mode='json'), 'id': exam_id,
    }})
    assert client.put(f'/api/exams/{exam_id}', json=project.model_dump(mode='json')).status_code == 200
    pdf = _filled_scan(project, {single.id: {'A'}, multiple.id: {'B', 'C'}}, mark_identity=True)
    response = client.post('/api/scans', data={'examination_id': exam_id},
                           files={'file': ('answer.pdf', pdf, 'application/pdf')})
    assert response.status_code == 201, response.text
    session = response.json()
    assert session['pages'][0]['status'] == 'matched'
    assert session['candidate']['status'] == 'unconfirmed'
    candidate_crops = session['candidate_field_crops']
    assert {(crop['field_id'], crop['label']) for crop in candidate_crops} == {
        (field.id, field.label) for field in project.exam.fields
    }
    assert candidate_crops
    for crop in candidate_crops:
        image_response = client.get(f"/api/scans/{session['id']}/files/{crop['file_key']}")
        assert image_response.status_code == 200
        image = cv2.imdecode(np.frombuffer(image_response.content, dtype=np.uint8), cv2.IMREAD_COLOR)
        assert image is not None
        blue, green, red = cv2.split(image)
        assert np.any((blue > 200) & (green < 80) & (red < 80))
    answers = {answer['question_id']: answer for answer in session['answers']}
    assert answers[single.id]['status'] == 'recognized'
    assert answers[single.id]['selected_options'] == ['A']
    assert answers[single.id]['score'] == single.score
    assert set(answers[multiple.id]['selected_options']) == {'B', 'C'}
    assert answers[multiple.id]['score'] == 2
    assert session['subjective_crops'][written.id]
    assert len(session['subjective_crops'][fill.id]) == fill.blanks
    crop_url = f"/api/scans/{session['id']}/files/crops/{Path(session['subjective_crops'][written.id][0]).name}"
    assert client.get(crop_url).content.startswith(b'\x89PNG')
    scan_dir = Path(session['original_path']).parent
    aligned = cv2.imread(str(scan_dir / 'pages' / '1.png'), cv2.IMREAD_COLOR)
    metadata = build_layout(project).metadata()
    regions = list(extract_answer_regions(aligned, metadata, 1))
    assert len(regions) == 1 + fill.blanks
    for region in regions:
        saved_crop = session['subjective_crops'][region.question_id][region.region_index - 1]
        assert np.array_equal(region.image, cv2.imread(saved_crop, cv2.IMREAD_COLOR))
    updated = client.put(f"/api/scans/{session['id']}/scores", json={written.id: 4})
    assert updated.status_code == 200
    assert updated.json()['total_score'] == single.score + 2 + 4
    reopened = TestClient(create_app(tmp_path / 'scan.sqlite3'))
    restored = reopened.get(f"/api/scans/{session['id']}").json()
    assert restored['manual_scores'][written.id] == 4
    assert reopened.get('/api/scans').json()[0]['id'] == session['id']
    graded = reopened.put(f"/api/scans/{session['id']}/grades/{fill.id}", json={
        'score': 2.5, 'blank_scores': {'0': 1.0, '1': 1.5}, 'comment': 'Partial credit',
        'graded_by': 'Teacher', 'status': 'complete',
    })
    assert graded.status_code == 200, graded.text
    assert graded.json()['manual_grades'][fill.id]['blank_scores'] == {'0': 1.0, '1': 1.5}
    revision = reopened.put(f"/api/scans/{session['id']}/grades/{fill.id}", json={
        'score': 3, 'blank_scores': {'0': 1.0, '1': 2.0}, 'comment': 'Reviewed',
        'graded_by': 'Teacher', 'status': 'complete',
    })
    assert revision.json()['grade_history'][0]['score'] == 2.5
    assert revision.json()['total_score'] == single.score + 2 + 4 + 3
    assert reopened.put(f"/api/scans/{session['id']}/grades/{fill.id}", json={
        'score': 4.5, 'blank_scores': {'0': 2, '1': 2.5},
    }).status_code == 422
    candidate = reopened.put(f"/api/scans/{session['id']}/candidate", json={
        'external_id': 'student-7', 'display_name': 'Student', 'status': 'confirmed',
        'source': 'unknown', 'reviewed_by': 'Teacher',
    })
    assert candidate.status_code == 200
    restored_identity = reopened.get(f"/api/scans/{session['id']}").json()
    assert restored_identity['candidate']['external_id'] == 'student-7'
    assert restored_identity['candidate']['display_name'] == 'Student'
    assert restored_identity['candidate']['source'] == 'manual'
    assert restored_identity['candidate_field_crops'] == candidate_crops


@pytest.mark.parametrize('mode', ['preprinted', 'sticker'])
def test_candidate_qr_print_and_scan(tmp_path: Path, mode: str) -> None:
    db = tmp_path / 'candidate.sqlite3'
    client = TestClient(create_app(db))
    exam_id = client.post('/api/exams').json()['exam']['id']
    roster = [Candidate(external_id=f'{index:03}', display_name=f'Student {index}') for index in range(1, 18)]
    project = Project(exam=Exam(id=exam_id, status='finished', candidate_qr_mode=mode, candidates=roster),
                      template=Template(minimum_pages=2))
    payload = project.model_dump(mode='json')
    response = client.put(f'/api/exams/{exam_id}', json=payload)
    assert response.status_code == 200, response.text
    assert TestClient(create_app(db)).get(f'/api/exams/{exam_id}').json() == payload
    pdf = client.post('/api/export/pdf', json=payload)
    assert pdf.status_code == 200, pdf.text
    output = BytesIO()
    with pymupdf.open(stream=pdf.content, filetype='pdf') as sheets:
        if mode == 'preprinted':
            assert len(sheets) == 2 * len(roster)
            assert 'ID: 001' in sheets[0].get_text()
            assert 'Name: Student 2' in sheets[2].get_text()
            sheets.select([0, 1])
        else:
            assert len(sheets) == 2
            assert 'Paste candidate QR label here' in sheets[0].get_text()
            labels = client.post('/api/export/qr-labels', json=payload)
            assert labels.status_code == 200, labels.text
            with pymupdf.open(stream=labels.content, filetype='pdf') as stickers:
                assert len(stickers) == 2
                assert 'ID: 017' in stickers[1].get_text()
                area = build_layout(project).candidate_label
                assert area is not None
                sheets[0].show_pdf_page(pymupdf.Rect(area.x * PT, area.y * PT, area.right * PT, area.bottom * PT),
                                        stickers, 0, clip=pymupdf.Rect(12 * PT, 13 * PT, 102 * PT, 43 * PT))
        sheets.save(output)
    scan = client.post('/api/scans', data={'examination_id': exam_id},
                       files={'file': ('candidate.pdf', output.getvalue(), 'application/pdf')})
    assert scan.status_code == 201, scan.text
    assert scan.json()['candidate'] == {
        'candidate_id': roster[0].id, 'external_id': '001', 'display_name': 'Student 1',
        'source': 'qr', 'status': 'confirmed', 'reviewed_by': None,
    }
    if mode == 'preprinted':
        with pymupdf.open(stream=pdf.content, filetype='pdf') as sheets:
            sheets.select([0, 3])
            mixed = sheets.tobytes()
        result = client.post('/api/scans', data={'examination_id': exam_id},
                             files={'file': ('mixed.pdf', mixed, 'application/pdf')})
        assert result.status_code == 201, result.text
        assert result.json()['candidate']['status'] == 'conflict'
        assert result.json()['candidate']['candidate_id'] is None


def test_scan_unconfigured_and_missing_markers_are_not_scored(tmp_path: Path) -> None:
    question = Question(kind='single_choice', options=['A', 'B'])
    project = Project(exam=Exam(questions=[question]))
    client = TestClient(create_app(tmp_path / 'unconfigured.sqlite3'))
    created = client.post('/api/exams', json=project.model_dump(mode='json')).json()
    exam_id = created['exam']['id']
    image = np.full((900, 650, 3), 255, dtype=np.uint8)
    ok, encoded = cv2.imencode('.png', image)
    assert ok
    response = client.post('/api/scans', data={'examination_id': exam_id},
                           files={'file': ('blank.png', encoded.tobytes(), 'image/png')})
    assert response.status_code == 201
    session = response.json()
    assert session['pages'][0]['status'] == 'unmatched'
    assert session['answers'] == []
    assert session['errors']
    assert client.put(f"/api/scans/{session['id']}/scores", json={question.id: question.score + 1}).status_code == 422


def test_legacy_project_payload_still_opens_for_scanning(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'legacy.sqlite3'))
    project = client.post('/api/exams?sample=true').json()
    project['exam'].pop('candidate_qr_mode')
    project['exam'].pop('candidates')
    for question in project['exam']['questions']:
        question.pop('answer_key', None)
        question.pop('option_ids', None)
        question.pop('scoring', None)
    reopened = client.put(f"/api/exams/{project['exam']['id']}", json=project)
    assert reopened.status_code == 200
    assert reopened.json()['exam']['candidate_qr_mode'] == 'none'
    assert reopened.json()['exam']['candidates'] == []
    layout = client.post('/api/layout', json=project).json()
    assert all('candidate_qr_area' not in page for page in layout['pages'])


def test_scan_uses_corner_marks_instead_of_large_boxes(tmp_path: Path) -> None:
    question = Question(kind='single_choice', options=['A', 'B'], answer_key={'correct_option_id': 'A'})
    project = Project(exam=Exam(questions=[question]))
    pdf = _filled_scan(project, {question.id: {'A', 'B'}})
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        page = document[0]
        page.draw_rect(pymupdf.Rect(90, 320, 230, 480), width=2)
        page.draw_rect(pymupdf.Rect(350, 550, 500, 700), width=2)
        scan = tmp_path / 'sheet.png'
        page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(scan)
        marker = build_layout(project).marks[0]
        scale = page.rect.width / build_layout(project).width
        page.draw_rect(pymupdf.Rect((marker.x - 1) * scale, (marker.y - 1) * scale,
                                   (marker.right + 1) * scale, (marker.bottom + 1) * scale),
                       color=None, fill=(1, 1, 1))
        missing = tmp_path / 'missing-marker.png'
        page.get_pixmap(matrix=pymupdf.Matrix(2, 2)).save(missing)

    result = process_scan(scan, scan.name, 'good', project, tmp_path)
    assert result.pages[0].status == 'matched'
    assert set(result.answers[0].selected_options) == {'A', 'B'}
    assert result.answers[0].status == 'multiple'
    assert result.answers[0].score is None
    result = process_scan(missing, missing.name, 'missing', project, tmp_path)
    assert result.pages[0].status == 'unmatched'
    assert result.answers == []


def test_real_epson_scan_matches_visually_transcribed_marks(tmp_path: Path) -> None:
    fixture = Path(__file__).resolve().parents[1] / 'audit' / 'EPSON008-registration'
    source = fixture / 'verified' / 'EPSON008.JPG'
    if not source.is_file():
        pytest.skip('Local EPSON008 scan fixture is not available')
    project = Project.model_validate_json((fixture / 'verified' / 'project.json').read_text(encoding='utf-8'))
    with (fixture / 'comparison.csv').open(newline='') as labels:
        expected = {row['question_id']: set(filter(None, row['visually_read_marks'].split('|')))
                    for row in csv.DictReader(labels)}

    db = tmp_path / 'epson.sqlite3'
    client = TestClient(create_app(db))
    Store(db).save('exams', project.exam.id, project)
    upload = client.post('/api/scans', data={'examination_id': project.exam.id},
                         files={'file': (source.name, source.read_bytes(), 'image/jpeg')})
    assert upload.status_code == 201, upload.text
    session = client.get(f"/api/scans/{upload.json()['id']}").json()
    assert [page['status'] for page in session['pages']] == ['matched']
    assert {answer['question_id']: set(answer['selected_options']) for answer in session['answers']} == expected
    for answer in session['answers']:
        assert answer['status'] == ('recognized' if expected[answer['question_id']] else 'blank')
    audit = json.loads(Path(session['original_path']).with_name('audit.json').read_text(encoding='utf-8'))
    assert audit['omr_engine'].startswith('omrkit/')
    assert all('combined_score' in option and 'ink_score' in option
               for question in audit['pages'][0]['questions'] for option in question['option_rois'])


def _degraded_scan_page(project: Project, candidate: Candidate | None, *, dpi: int, sigma: float,
                        angle: float) -> np.ndarray:
    roster = [candidate] if candidate else None
    with pymupdf.open(stream=render_pdf(build_layout(project), roster), filetype='pdf') as document:
        page = document[0]
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(dpi / 72, dpi / 72), alpha=False)
        image = cv2.imdecode(np.frombuffer(pixmap.tobytes('png'), dtype=np.uint8), cv2.IMREAD_COLOR)
    image = cv2.GaussianBlur(image, (0, 0), sigma)
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)
    return cv2.warpAffine(image, matrix, (width, height), borderValue=(255, 255, 255))


def test_candidate_qr_survives_blurry_scans() -> None:
    exam = Exam(candidate_qr_mode='preprinted',
                candidates=[Candidate(external_id='007', display_name='Li Shu')])
    project = Project(exam=exam, template=Template(minimum_pages=1))
    candidate = exam.candidates[0]
    for dpi, sigma, angle in ((150, 1.5, 0), (200, 2.0, 0), (300, 2.5, -2)):
        image = _degraded_scan_page(project, candidate, dpi=dpi, sigma=sigma, angle=angle)
        scan = Path(tempfile.mkdtemp()) / f'scan-{dpi}.png'
        assert cv2.imwrite(str(scan), image)
        session = process_scan(scan, scan.name, f'qr-{dpi}', project, scan.parent)
        assert session.pages[0].status == 'matched', session.errors
        assert session.candidate.status == 'confirmed', f'{dpi} dpi, sigma {sigma}'
        assert session.candidate.candidate_id == candidate.id
        audit = json.loads((scan.parent / f'qr-{dpi}' / 'audit.json').read_text(encoding='utf-8'))
        assert audit['qr'][0]['decoded'] is True
        assert audit['qr'][0]['payload'] == f'OG1:{candidate.id}'
        assert (scan.parent / f'qr-{dpi}' / audit['qr'][0]['crop']).is_file()


def test_candidate_qr_without_readable_label_is_not_guessed() -> None:
    exam = Exam(candidate_qr_mode='sticker',
                candidates=[Candidate(external_id='007', display_name='Li Shu')])
    project = Project(exam=exam, template=Template(minimum_pages=1))
    # Sticker mode without a pasted label: the placeholder box must never invent a candidate.
    image = _degraded_scan_page(project, None, dpi=150, sigma=1.0, angle=0)
    scan = Path(tempfile.mkdtemp()) / 'unreadable.png'
    assert cv2.imwrite(str(scan), image)
    session = process_scan(scan, scan.name, 'qr-unreadable', project, scan.parent)
    assert session.candidate.status == 'unconfirmed'
    assert session.candidate.candidate_id is None
    audit = json.loads((scan.parent / 'qr-unreadable' / 'audit.json').read_text(encoding='utf-8'))
    assert audit['qr'][0]['decoded'] is False
    assert audit['qr'][0]['payload'] is None


def test_blank_crop_does_not_decode_a_candidate_qr() -> None:
    assert read_candidate_qr(np.full((120, 360, 3), 255, dtype=np.uint8)) == ''
    assert read_candidate_qr(np.zeros((0, 0, 3), dtype=np.uint8)) == ''
