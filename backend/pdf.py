from io import BytesIO

import pymupdf
from reportlab.pdfgen.canvas import Canvas

from .layout import PT, Layout, Rect, font, wrap


def render_pdf(layout: Layout) -> bytes:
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

    for number, page in enumerate(layout.pages, 1):
        canvas.setLineWidth(.55)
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
    canvas.save()
    return output.getvalue()


def preview_page(pdf: bytes, index: int) -> bytes:
    with pymupdf.open(stream=pdf, filetype='pdf') as document:
        page = document.load_page(index)
        return page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False).tobytes('png')