import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.api import create_app
from backend.layout import PT
from backend.models import Project, Question


def test_candidate_roster_reimport_keeps_existing_qr_tokens(tmp_path: Path) -> None:
    client = TestClient(create_app(tmp_path / 'roster.sqlite3'))
    imported = client.post('/api/candidates/import', json={
        'csv': '\ufeffName,ID\n张三,001\nStudent Two,002\n', 'candidates': [],
    })
    assert imported.status_code == 200, imported.text
    first = imported.json()
    updated = client.post('/api/candidates/import', json={
        'csv': 'ID,Name\n001,张三甲\n003,Student Three\n', 'candidates': first,
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()[0] == {**first[0], 'display_name': '张三甲'}
    assert [item['external_id'] for item in updated.json()] == ['001', '003']
    duplicate = client.post('/api/candidates/import', json={
        'csv': 'ID,Name\n001,One\n001,Two\n', 'candidates': first,
    })
    assert duplicate.status_code == 422
    assert 'Line 3' in duplicate.json()['detail']


def test_workflow_and_pdf(tmp_path: Path) -> None:
    db = tmp_path / 'exam.sqlite3'
    client = TestClient(create_app(db))
    created = client.post('/api/exams?sample=true')
    assert created.status_code == 201
    project = Project.model_validate(created.json())
    assert len(project.exam.questions) == 20
    key = project.exam.id
    project.exam.questions.extend(Question(kind='written', height_mm=110) for _ in range(8))
    project.template.orientation = 'landscape'
    project.exam.status = 'ready'
    data = project.model_dump(mode='json')
    assert client.put(f'/api/exams/{key}', json=data).status_code == 200
    reopened = TestClient(create_app(db))
    assert reopened.get(f'/api/exams/{key}').json() == data
    copy = reopened.post(f'/api/exams/{key}/duplicate').json()
    assert copy['exam']['id'] != key
    assert copy['exam']['questions'] == data['exam']['questions']
    assert reopened.delete(f"/api/exams/{copy['exam']['id']}").status_code == 204
    template = reopened.post('/api/templates', json=data['template']).json()
    template['name'] = 'Library template'
    assert reopened.put(f"/api/templates/{template['id']}", json=template).json() == template
    duplicate = reopened.post(f"/api/templates/{template['id']}/duplicate").json()
    assert duplicate['id'] != template['id']
    assert reopened.delete(f"/api/templates/{duplicate['id']}").status_code == 204
    assert reopened.get('/api/templates').json() == [template]

    metadata = reopened.post('/api/export/json', json=data).json()
    bundle = reopened.post('/api/export/zip', json=data)
    with ZipFile(BytesIO(bundle.content)) as archive:
        assert json.loads(archive.read('answer-sheet.layout.json')) == metadata
        pdf = archive.read('answer-sheet.pdf')
    assert pdf == reopened.post('/api/export/pdf', json=data).content
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        assert len(document) == len(metadata['pages']) > 1
        assert '数学练习考试' in document[0].get_text()
        assert any(document.extract_font(entry[0])[3] for entry in document[0].get_fonts()
               if 'Droid' in entry[3])
        for page, spec in zip(document, metadata['pages']):
            assert (page.rect.width, page.rect.height) == pytest.approx((297 * PT, 210 * PT))
            assert f"{spec['page']} / {len(document)}" in page.get_text()
            drawings = page.get_drawings()
            for element in spec['elements']:
                for bubble in element.get('bubbles', []):
                    expected = (bubble['x'] * page.rect.width, bubble['y'] * page.rect.height,
                                bubble['width'] * page.rect.width, bubble['height'] * page.rect.height)
                    assert any((rect.x0, rect.y0, rect.width, rect.height) == pytest.approx(expected, abs=.002)
                               for drawing in drawings if drawing['type'] == 's' and len(drawing['items']) == 4
                               for rect in [drawing['rect']])
            for marker in spec['registration_markers']:
                expected = (marker['x'] * page.rect.width, marker['y'] * page.rect.height,
                            marker['width'] * page.rect.width, marker['height'] * page.rect.height)
                assert any((rect.x0, rect.y0, rect.width, rect.height) == pytest.approx(expected, abs=.002)
                           for drawing in drawings if drawing['fill'] == (0., 0., 0.)
                           for rect in [drawing['rect']])
    assert reopened.post('/api/preview?page=2', json=data).content.startswith(b'\x89PNG')