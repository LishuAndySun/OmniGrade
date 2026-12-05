from collections.abc import Mapping
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

import pymupdf
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .models import Project, Question, numbered_questions

PT = 72 / 25.4
CHINESE_FONT = 'OmniGradeCJK'
pdfmetrics.registerFont(TTFont(CHINESE_FONT, BytesIO(pymupdf.Font('china-s').buffer)))


def pixel_bounds(box: Mapping[str, float], width: int, height: int) -> tuple[int, int, int, int]:
    return (round(box['x'] * width), round(box['y'] * height),
            round((box['x'] + box['width']) * width), round((box['y'] + box['height']) * height))


def font(text: str) -> str:
    return CHINESE_FONT if any(ord(character) > 255 for character in text) else 'Helvetica'


def text_width(text: str, size: float) -> float:
    return pdfmetrics.stringWidth(text, font(text), size) / PT


def wrap(text: str, width: float, size: float) -> list[str]:
    lines: list[str] = []
    for paragraph in text.splitlines() or ['']:
        line = ''
        for character in paragraph:
            if line and text_width(line + character, size) > width:
                boundary = line.rfind(' ')
                if boundary > 0:
                    lines.append(line[:boundary])
                    line = line[boundary + 1:]
                else:
                    lines.append(line)
                    line = ''
            if line or not character.isspace():
                line += character
        lines.append(line)
    return lines


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    def intersects(self, other: 'Rect') -> bool:
        return (self.x < other.right - 1e-6 and self.right > other.x + 1e-6
                and self.y < other.bottom - 1e-6 and self.bottom > other.y + 1e-6)

    def normalized(self, width: float, height: float) -> dict[str, float]:
        return dict(x=round(self.x / width, 8), y=round(self.y / height, 8),
                    width=round(self.width / width, 8), height=round(self.height / height, 8))


@dataclass
class Element:
    id: str
    kind: str
    label: str
    box: Rect
    lines: list[str] = field(default_factory=list)
    bubbles: list[tuple[str, Rect]] = field(default_factory=list)
    blanks: list[Rect] = field(default_factory=list)
    answer: Rect | None = None
    number: str | None = None
    score: float | None = None


@dataclass
class Page:
    elements: list[Element] = field(default_factory=list)


@dataclass
class Layout:
    project: Project
    width: float
    height: float
    pages: list[Page]
    marks: list[Rect]
    body: Rect
    header: list[tuple[str, float, float]]
    candidate_label: Rect | None = None

    def metadata(self) -> dict[str, Any]:
        def bounds(box: Rect) -> dict[str, float]:
            return box.normalized(self.width, self.height)

        pages = []
        for number, page in enumerate(self.pages, 1):
            elements = []
            for element in page.elements:
                entry: dict[str, Any] = dict(page=number, element_id=element.id, type=element.kind,
                                             label=element.label, **bounds(element.box))
                if element.number is not None:
                    entry.update(number=element.number, score=element.score)
                if element.bubbles:
                    entry.update(options=[label for label, _ in element.bubbles],
                                 bubbles=[dict(label=label, **bounds(box)) for label, box in element.bubbles])
                if element.blanks:
                    entry['blanks'] = [bounds(box) for box in element.blanks]
                if element.answer:
                    entry['answer_area'] = bounds(element.answer)
                elements.append(entry)
            page_spec = dict(page=number, width_mm=self.width, height_mm=self.height,
                             content_bounds=bounds(self.body), elements=elements,
                             registration_markers=[dict(id=key, **bounds(box)) for key, box in zip(
                                 ('top_left', 'top_right', 'bottom_left', 'bottom_right'), self.marks)])
            if self.candidate_label and (number == 1 or self.project.exam.candidate_qr_mode == 'preprinted'):
                page_spec['candidate_qr_area'] = bounds(self.candidate_label)
            pages.append(page_spec)
        return dict(version=1, coordinate_system='normalized_top_left', paper='A4',
                    template_id=self.project.template.id, examination_id=self.project.exam.id,
                    orientation=self.project.template.orientation, pages=pages)


def question_element(number: str, question: Question, box: Rect) -> Element:
    label = f'{number}. {question.title or "Answer"}  [{question.score:g} pts]'
    lines = wrap(label, box.width - 4, 8)
    element = Element(f'question:{question.id}', question.kind, label, box, lines,
                      number=number, score=question.score)
    cursor = box.y + 3 + len(lines) * 3.6
    if question.kind in ('single_choice', 'multiple_choice'):
        left = box.x + 2
        for option in question.options:
            item_width = 6 + text_width(option, 7)
            if item_width > box.width - 4:
                raise ValueError(f'Option {option!r} in question {number} is too wide')
            if left + item_width > box.right - 2 + 1e-6:
                left = box.x + 2
                cursor += 6
            element.bubbles.append((option, Rect(left, cursor, 3.4, 3.4)))
            left += item_width + 2
        cursor += 5
    elif question.kind == 'fill_blank':
        for _ in range(question.blanks):
            element.blanks.append(Rect(box.x + 2, cursor, box.width - 4, 5))
            cursor += 6
    else:
        height = box.bottom - cursor - 2 if box.height else question.height_mm
        if height < 8:
            raise ValueError(f'Question {number} needs at least 8 mm of writing space')
        element.answer = Rect(box.x + 2, cursor, box.width - 4, height)
        cursor += height
    required = cursor - box.y + 2
    if box.height and required > box.height + 1e-6:
        raise ValueError(f'Question {number} needs a taller answer block')
    if not box.height:
        element.box = Rect(box.x, box.y, box.width, required)
    return element


def build_layout(project: Project) -> Layout:
    exam, template = project.exam, project.template
    width, height = (210., 297.) if template.orientation == 'portrait' else (297., 210.)
    margin = template.margin_mm
    body_width = width - 2 * margin
    header: list[tuple[str, float, float]] = []
    cursor = margin + 1
    candidate_label = (Rect(width - margin - 90, margin, 90, 30)
                       if exam.candidate_qr_mode != 'none' else None)
    header_width = body_width - 94 if candidate_label else body_width
    for text, size in ((template.header, 8), (exam.name, 17), (exam.subtitle, 10),
                       (f'{exam.duration} min  /  {exam.total_score:g} points', 8), (exam.description, 8)):
        if text:
            step = size / PT + 1.3
            for line in wrap(text, header_width, size):
                cursor += step
                header.append((line, size, cursor))
    body_top = max(cursor, candidate_label.bottom if candidate_label else 0) + 5
    footer_lines = wrap(template.footer, body_width - 24, 7)
    footer_height = 10 + (len(footer_lines) - 1) * 3.1
    body = Rect(margin, body_top, body_width, height - margin - footer_height - body_top)
    if body.height < 16:
        raise ValueError('The header leaves insufficient room for answers')
    column_width = (body_width - (template.columns - 1) * template.gap_mm) / template.columns
    marks = [Rect(mark_x, mark_y, 4, 4) for mark_y in (6, height - 10) for mark_x in (6, width - 10)]
    pages = [Page() for _ in range(template.minimum_pages)]

    def get_page(index: int) -> Page:
        if index >= 200:
            raise ValueError('An answer sheet may contain at most 200 pages')
        while len(pages) <= index:
            pages.append(Page())
        return pages[index]

    definitions: list[tuple[str, str, str, tuple[str, Question] | None]] = [
        (f'field:{item.id}', 'student_field', item.label, None) for item in exam.fields
    ]
    sections = {section.id: section for section in exam.sections}
    seen_sections: set[str] = set()
    for number, question in numbered_questions(exam):
        section_id = question.section_id
        if section_id and section_id not in seen_sections:
            definitions.append((f'section:{section_id}', 'section', sections[section_id].label, None))
            seen_sections.add(section_id)
        definitions.append((f'question:{question.id}', question.kind, '', (number, question)))

    def make(element_id: str, kind: str, label: str, data: tuple[str, Question] | None, box: Rect) -> Element:
        if data:
            return question_element(*data, box)
        lines = wrap(label, box.width - 4, 8)
        required = len(lines) * 3.6 + (8 if kind == 'student_field' else 4)
        if box.height and required > box.height + 1e-6:
            raise ValueError(f'{label} needs a taller block')
        actual = Rect(box.x, box.y, box.width, box.height or required)
        answer = Rect(actual.x + 2, actual.y + 3 + len(lines) * 3.6, actual.width - 4,
                      actual.height - 5 - len(lines) * 3.6) if kind == 'student_field' else None
        return Element(element_id, kind, label, actual, lines, answer=answer)

    for element_id, kind, label, data in definitions:
        placement = template.placements.get(element_id)
        if placement is None:
            continue
        box = Rect(placement.x * width, placement.y * height, placement.width * width, placement.height * height)
        page = get_page(placement.page - 1)
        if (box.x < body.x - .001 or box.right > body.right + .001 or box.y < body.y - .001
                or box.bottom > body.bottom + .001 or box.width < 19.999):
            raise ValueError(f'Manual block {element_id} must fit inside the printable content area')
        if any(box.intersects(element.box) for element in page.elements):
            raise ValueError(f'Manual block {element_id} overlaps another manual block')
        page.elements.append(make(element_id, kind, label, data, box))

    page_index = column = 0
    top = body.y
    alignment = {'left': 0, 'center': .5, 'right': 1}[template.align]
    for element_id, kind, label, data in definitions:
        if element_id in template.placements:
            continue
        preferred = data[1].width_mm if data else None
        item_width = min(preferred, column_width) if preferred else column_width
        prototype = make(element_id, kind, label, data, Rect(0, 0, item_width, 0))
        if prototype.box.height > body.height:
            raise ValueError(f'{prototype.label} is too tall for this page layout')
        while True:
            page = get_page(page_index)
            left = body.x + column * (column_width + template.gap_mm) + (column_width - item_width) * alignment
            if top + prototype.box.height <= body.bottom + 1e-6:
                candidate = Rect(left, top, item_width, prototype.box.height)
                collisions = [element.box.bottom for element in page.elements if candidate.intersects(element.box)]
                if collisions:
                    top = max(collisions) + template.spacing_mm
                    continue
                page.elements.append(make(element_id, kind, label, data, candidate))
                top = candidate.bottom + template.spacing_mm
                break
            column += 1
            if column == template.columns:
                page_index += 1
                column = 0
            top = body.y
    return Layout(project, width, height, pages, marks, body, header, candidate_label)