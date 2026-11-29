import json

import pytest

from backend.layout import build_layout
from backend.models import Exam, Placement, Project, Question, Template


def test_columns_pages_and_normalization() -> None:
    project = Project(exam=Exam(questions=[Question() for _ in range(150)]))
    layout = build_layout(project)
    metadata = json.loads(json.dumps(layout.metadata()))
    assert len(metadata['pages']) > 1
    first = metadata['pages'][0]
    assert len({element['x'] for element in first['elements']}) == 3
    assert len(first['registration_markers']) == 4
    assert first['registration_markers'][0]['x'] * 210 == pytest.approx(6)
    assert first['registration_markers'][3]['y'] * 297 == pytest.approx(287)
    assert sum(len(page['elements']) for page in metadata['pages']) == 154
    for page in metadata['pages']:
        for element in page['elements']:
            assert 0 <= element['x'] < element['x'] + element['width'] <= 1
            assert 0 <= element['y'] < element['y'] + element['height'] <= 1
            for bubble in element.get('bubbles', []):
                assert bubble['width'] * 210 == pytest.approx(3.4)


def test_manual_block_and_reflow() -> None:
    exam = Exam(questions=[Question(kind='written')])
    key = f'question:{exam.questions[0].id}'
    template = Template(orientation='landscape', placements={
        key: Placement(page=2, x=.2, y=.4, width=.4, height=.3),
    })
    layout = build_layout(Project(exam=exam, template=template))
    assert (layout.width, layout.height) == (297, 210)
    element = layout.metadata()['pages'][1]['elements'][0]
    assert element['element_id'] == key
    assert element['x'] == .2
    assert element['answer_area']['height'] < .3
    template.placements[key].x = .03
    with pytest.raises(ValueError, match='printable content area'):
        build_layout(Project(exam=exam, template=template))