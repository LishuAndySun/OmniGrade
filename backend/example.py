import json
from pathlib import Path

from .layout import build_layout
from .models import Exam, Label, Project, Question, Template
from .pdf import render_pdf


def example() -> Project:
    sections = [Label(id='objective', label='Part A / Objective'), Label(id='written', label='Part B / Written')]
    questions = [
        *[Question(id=f'single-{index}', section_id='objective', score=2) for index in range(1, 11)],
        *[Question(id=f'multi-{index}', section_id='objective', kind='multiple_choice', score=4,
                   options=list('ABCDE')) for index in range(1, 6)],
        *[Question(id=f'fill-{index}', section_id='written', kind='fill_blank', score=5,
                   blanks=2) for index in range(1, 4)],
        Question(id='essay-1', section_id='written', kind='written', title='Show your reasoning',
                 height_mm=70, score=20),
        Question(id='essay-2', section_id='written', kind='written', title='Explain your conclusion',
                 height_mm=70, score=25),
    ]
    return Project(exam=Exam(name='Mathematics Practice Examination', subtitle='数学练习考试 / Form A',
                             duration=75, total_score=100, questions=questions, sections=sections),
                   template=Template(name='A4 three-column practice', footer='Mathematics / Form A'))


def main() -> None:
    output = Path('examples')
    output.mkdir(exist_ok=True)
    project = example()
    layout = build_layout(project)
    (output / 'practice.exam.json').write_text(project.model_dump_json(indent=2) + '\n', encoding='utf-8')
    (output / 'practice.layout.json').write_text(json.dumps(layout.metadata(), ensure_ascii=False, indent=2) + '\n',
                                                encoding='utf-8')
    (output / 'practice.pdf').write_bytes(render_pdf(layout))


if __name__ == '__main__':
    main()