from io import BytesIO

import pymupdf
from reportlab.pdfgen.canvas import Canvas

from .candidate_qr import QR_SIZE_MM, qr_modules
from .layout import PT, Layout, Page, Rect, font, wrap
from .models import Candidate


def draw_candidate_label(canvas: Canvas, box: Rect, page_height: float, candidate: Candidate) -> None:
    modules = qr_modules(candidate)
    step = QR_SIZE_MM / len(modules)
    left, top = box.x + 1, box.y + 1
    path = canvas.beginPath()
    for row, column in zip(*(modules == 0).nonzero(), strict=True):
        path.rect((left + column * step) * PT, (page_height - top - (row + 1) * step) * PT,
                  step * PT, step * PT)
    canvas.drawPath(path, stroke=0, fill=1)
    values = (f'ID: {candidate.external_id}', f'Name: {candidate.display_name}')
    text_width = box.width - QR_SIZE_MM - 6
    size = 8
    lines = [line for value in values for line in wrap(value, text_width, size)]
    if len(lines) > 7:
        size = 7
        lines = [line for value in values for line in wrap(value, text_width, size)]
    line_step = min(3.2, (box.height - 7) / max(1, len(lines) - 1))
    for index, line in enumerate(lines):
        canvas.setFont(font(line), size)
        baseline = box.y + 5 + index * line_step
        canvas.drawString((left + QR_SIZE_MM + 2) * PT, (page_height - baseline) * PT, line)


def render_sticker_pdf(candidates: list[Candidate]) -> bytes:
    output = BytesIO()
    canvas = Canvas(output, pagesize=(210 * PT, 297 * PT), invariant=1)
    canvas.setTitle('OmniGrade candidate QR labels')
    for index, candidate in enumerate(candidates):
        slot = index % 16
        if index and not slot:
            canvas.showPage()
        box = Rect(12 + (slot % 2) * 96, 13 + (slot // 2) * 34, 90, 30)
        canvas.setLineWidth(.4)
        canvas.setFillGray(1)
        canvas.rect(box.x * PT, (297 - box.bottom) * PT, box.width * PT, box.height * PT, fill=1)
        canvas.setFillGray(0)
        draw_candidate_label(canvas, box, 297, candidate)
    canvas.save()
    return output.getvalue()


def render_pdf(layout: Layout, candidates: list[Candidate] | None = None) -> bytes:
    output = BytesIO()
    canvas = Canvas(output, pagesize=(layout.width * PT, layout.height * PT), invariant=1)
    canvas.setTitle(layout.project.exam.name)
    canvas.setAuthor('OmniGrade')
    template = layout.project.template

    def y_point(top: float) -> float:
        return (layout.height - top) * PT

    def text(value: str, left: float, top: float, size: float) -> None:
        canvas.setFont(font(value), size)
        canvas.drawString(left * PT, y_point(top), value)

    def rectangle(box: Rect, fill: bool = False) -> None:
        canvas.rect(box.x * PT, y_point(box.bottom), box.width * PT, box.height * PT,
                    stroke=not fill, fill=fill)

    def line(left: float, right: float, top: float) -> None:
        canvas.line(left * PT, y_point(top), right * PT, y_point(top))

    def draw_page(number: int, page: Page, candidate: Candidate | None) -> None:
        canvas.setLineWidth(.55)
        if layout.candidate_label and (number == 1 or layout.project.exam.candidate_qr_mode == 'preprinted'):
            box = layout.candidate_label
            if candidate:
                draw_candidate_label(canvas, box, layout.height, candidate)
            else:
                rectangle(box)
                label = 'Paste candidate QR label here' if layout.project.exam.candidate_qr_mode == 'sticker' else 'Candidate QR and information'
                text(label, box.x + 4, box.y + 16, 9)
        for mark in layout.marks:
            rectangle(mark, fill=True)
        for value, size, baseline in layout.header:
            text(value, layout.body.x, baseline, size)
        line(layout.body.x, layout.body.right, layout.body.y - 2)
        for element in page.elements:
            box = element.box
            if element.kind == 'section':
                line(box.x, box.right, box.y + .5)
            for index, value in enumerate(element.lines):
                text(value, box.x + 2, box.y + 4.5 + index * 3.6, 8)
            for option, bubble in element.bubbles:
                radius = bubble.width / 2
                canvas.circle((bubble.x + radius) * PT, y_point(bubble.y + radius), radius * PT)
                text(option, bubble.right + 1, bubble.y + 2.8, 7)
            for blank in element.blanks:
                line(blank.x, blank.right, blank.bottom)
            if element.answer:
                answer = element.answer
                if element.kind == 'student_field':
                    line(answer.x, answer.right, answer.bottom)
                else:
                    rectangle(answer)
                    baseline = answer.y + 7
                    while baseline <= answer.bottom - 3:
                        canvas.setStrokeGray(.72)
                        line(answer.x + 2, answer.right - 2, baseline)
                        baseline += 7
                    canvas.setStrokeGray(0)
        line(layout.body.x, layout.body.right, layout.body.bottom + 3)
        for index, value in enumerate(wrap(template.footer, layout.body.width - 24, 7)):
            text(value, layout.body.x, layout.body.bottom + 7 + index * 3.1, 7)
        if template.numbering:
            canvas.setFont('Helvetica', 8)
            canvas.drawRightString(layout.body.right * PT, y_point(layout.body.bottom + 7),
                                   f'{number} / {len(layout.pages)}')
        canvas.showPage()

    for candidate in candidates or [None]:
        for number, page in enumerate(layout.pages, 1):
            draw_page(number, page, candidate)
    canvas.save()
    return output.getvalue()


def preview_page(pdf: bytes, index: int) -> bytes:
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        page = document.load_page(index)
        return page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).tobytes('png')