from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.models import Project, numbered_questions
from backend.scanning import process_scan
from backend.store import Store


def main() -> None:
    parser = argparse.ArgumentParser(description='Capture OMR diagnostics for a real scan in a new directory.')
    parser.add_argument('--image', type=Path, required=True)
    parser.add_argument('--database', type=Path, default=Path('omni.sqlite3'))
    parser.add_argument('--exam-id', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()

    project = Store(args.database).get('exams', args.exam_id, Project)
    if project is None:
        raise SystemExit(f'No exam found for id {args.exam_id}')
    if args.output.exists():
        parser.error('--output must be a new directory to preserve prior results and labels')
    args.output.mkdir(parents=True)
    source_copy = args.output / args.image.name
    if args.image.resolve() != source_copy.resolve():
        shutil.copy2(args.image, source_copy)

    session = process_scan(source_copy, source_copy.name, 'scan', project, args.output)
    session_dir = args.output / 'scan'
    audit_path = session_dir / 'audit.json'
    if not audit_path.exists():
        raise SystemExit('; '.join(session.errors) or 'No scan audit was produced')
    audit = json.loads(audit_path.read_text(encoding='utf-8'))
    (args.output / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')

    answers = {answer.question_id: answer for answer in session.answers}
    objective = [(number, question) for number, question in numbered_questions(project.exam)
                 if question.kind in ('single_choice', 'multiple_choice')]
    with (args.output / 'ground-truth.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=(
            'question_id', 'printed_number', 'question_kind', 'ground_truth_options',
            'detected_options', 'detector_status', 'confirmed_by',
        ))
        writer.writeheader()
        for number, question in objective:
            result = answers.get(question.id)
            writer.writerow({
                'question_id': question.id,
                'printed_number': number,
                'question_kind': question.kind,
                'ground_truth_options': '',
                'detected_options': '|'.join(result.selected_options) if result else '',
                'detector_status': result.status if result else 'no-answer-record',
                'confirmed_by': '',
            })

    matched = sum(page.status == 'matched' for page in session.pages)
    recognized = sum(answer.status == 'recognized' for answer in session.answers)
    blank = sum(answer.status == 'blank' for answer in session.answers)
    multiple = sum(answer.status == 'multiple' for answer in session.answers)
    report = f'''# OMR scan audit

- Source image `{source_copy.name}` ({source_copy.stat().st_size} bytes)
- Exam `{project.exam.name}` (`{project.exam.id}`)
- Template `{project.template.name}` (`{project.template.id}`)
- Registered pages {matched}/{len(session.pages)}
- Recognized objective answers {recognized}/{len(objective)}
- Blank outcomes {blank}
- Single-choice questions with multiple marks {multiple}

See [per-page images](scan/pages), [per-option measurements and failure reasons](audit.json),
and the [annotation sheet](ground-truth.csv). Accuracy requires independently verified labels.
'''
    (args.output / 'REPORT.md').write_text(report, encoding='utf-8')
    print(f'Audit artifacts written to {args.output.resolve()}')


if __name__ == '__main__':
    main()