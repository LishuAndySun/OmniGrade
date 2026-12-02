from __future__ import annotations

import json
from datetime import datetime, timezone
from math import ceil
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from omrkit.models.scan import FieldReading

from .candidate_qr import identify_candidate, read_candidate_qr, sample_candidate_qr
from .layout import build_layout
from .models import CandidateFieldCrop, CandidateQrCrop, Project, ScanAnswer, ScanPage, ScanSession, numbered_questions
from .omr import DETECTION, ENGINE, read_fields
from .registration import register_page
from .scoring import evaluate


def decode_pages(path: Path) -> list[np.ndarray]:
    if path.suffix.lower() == '.pdf':
        with pymupdf.open(path) as document:
            return [cv2.imdecode(np.frombuffer(page.get_pixmap(
                matrix=pymupdf.Matrix(3, 3), alpha=False).tobytes('png'), dtype=np.uint8),
                cv2.IMREAD_COLOR) for page in document]
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('Unsupported or unreadable image file')
    return [image]


def bubble_bounds(bubble: dict, width: int, height: int) -> tuple[int, int, int, int]:
    return (round(bubble['x'] * width), round(bubble['y'] * height),
            round((bubble['x'] + bubble['width']) * width),
            round((bubble['y'] + bubble['height']) * height))


def diagnostic_page(image: np.ndarray, metadata: dict, answers: dict[str, ScanAnswer],
                    page_number: int, reason: str | None = None,
                    readings: dict[str, FieldReading] | None = None) -> np.ndarray:
    """Overlay printed regions and the actual detector sampling masks."""
    output = image.copy()
    height, width = output.shape[:2]
    for marker in metadata.get('registration_markers', []):
        x0, y0 = round(marker['x'] * width), round(marker['y'] * height)
        x1 = round((marker['x'] + marker['width']) * width)
        y1 = round((marker['y'] + marker['height']) * height)
        cv2.rectangle(output, (x0, y0), (x1, y1), (255, 0, 255), 3)
        cv2.putText(output, marker['id'], (x0, max(18, y0 - 6)), cv2.FONT_HERSHEY_SIMPLEX,
                    .45, (255, 0, 255), 1, cv2.LINE_AA)

    for element in metadata.get('elements', []):
        if not element.get('bubbles'):
            continue
        qid = element['element_id'].removeprefix('question:')
        answer = answers.get(qid)
        field = readings.get(qid) if readings else None
        measurements = {bubble.option: bubble for bubble in field.bubbles} if field else {}
        x0, y0 = round(element['x'] * width), round(element['y'] * height)
        x1, y1 = round((element['x'] + element['width']) * width), round(
            (element['y'] + element['height']) * height)
        cv2.rectangle(output, (x0, y0), (x1, y1), (255, 180, 0), 2)
        for bubble in element['bubbles']:
            bx0, by0, bx1, by1 = bubble_bounds(bubble, width, height)
            reading = measurements.get(bubble['label'])
            measured = reading.combined_score if reading else None
            color = (0, 0, 255) if bubble['label'] in (answer.selected_options if answer else []) else (0, 180, 0)
            cv2.rectangle(output, (bx0, by0), (bx1 - 1, by1 - 1), color, 1)
            if reading:
                center = round(reading.cx), round(reading.cy)
                for ratio in (DETECTION.inner_radius_ratio, DETECTION.ring_inner_ratio,
                              DETECTION.ring_outer_ratio):
                    cv2.circle(output, center, round(reading.radius * ratio), color, 1)
            label = f"{bubble['label']}:{measured:.2f}" if measured is not None else bubble['label']
            cv2.putText(output, label, (bx0, max(16, by0 - 3)), cv2.FONT_HERSHEY_SIMPLEX,
                        .38, color, 1, cv2.LINE_AA)
        selected = ','.join(answer.selected_options) if answer and answer.selected_options else '-'
        status = answer.status if answer else 'not-measured'
        cv2.putText(output, f"{element.get('number', qid)}: {selected} [{status}]",
                    (x0, max(18, y0 - 8)), cv2.FONT_HERSHEY_SIMPLEX, .48,
                    (255, 80, 0), 1, cv2.LINE_AA)
    if reason:
        cv2.putText(output, f'Page {page_number}: {reason}', (24, 36), cv2.FONT_HERSHEY_SIMPLEX,
                    .8, (0, 0, 255), 2, cv2.LINE_AA)
    return output


def process_scan(path: Path, original_filename: str, session_id: str, project: Project,
                 scan_root: Path) -> ScanSession:
    session_dir = scan_root / session_id
    pages_dir = session_dir / 'pages'
    crops_dir = session_dir / 'crops'
    pages_dir.mkdir(parents=True, exist_ok=True)
    crops_dir.mkdir(parents=True, exist_ok=True)
    layout = build_layout(project)
    questions = {question.id: question for _, question in numbered_questions(project.exam)}
    pages: list[ScanPage] = []
    answers: dict[str, ScanAnswer] = {}
    crops: dict[str, list[str]] = {}
    candidate_field_crops: list[CandidateFieldCrop] = []
    candidate_qr_crops: list[CandidateQrCrop] = []
    audit = {'source': original_filename, 'omr_engine': ENGINE,
             'omr_config': DETECTION.model_dump(), 'pages': []}
    errors: list[str] = []
    try:
        if path.suffix.lower() == '.pdf':
            images = decode_pages(path)
        else:
            image = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError('Unsupported or unreadable image file')
            images = [image]
    except Exception as error:
        return ScanSession(id=session_id, examination_id=project.exam.id, original_filename=original_filename,
                           original_path=str(path), status='error', errors=[str(error)],
                           updated_at=datetime.now(timezone.utc).isoformat())
    metadata_pages = layout.metadata()['pages']
    candidate_codes: set[str] = set()
    for page_number, encoded in enumerate(images, 1):
        image = encoded
        if image is None:
            pages.append(ScanPage(page=page_number, status='error', error='Unable to decode page'))
            continue
        try:
            registration = register_page(image, layout.width, layout.height,
                                         metadata_pages[0]['registration_markers'])
            aligned = registration.image
            rotation = 0
        except ValueError as error:
            pages.append(ScanPage(page=page_number, status='unmatched', error=str(error)))
            errors.append(f'Page {page_number}: {error}')
            diagnostic_path = pages_dir / f'{page_number}-diagnostic.png'
            failed = image.copy()
            cv2.putText(failed, f'Page {page_number}: {error}', (24, 36), cv2.FONT_HERSHEY_SIMPLEX,
                        .8, (0, 0, 255), 2, cv2.LINE_AA)
            cv2.imwrite(str(diagnostic_path), failed)
            audit['pages'].append({'page': page_number, 'registration': 'failed', 'reason': str(error),
                                   'diagnostic': str(diagnostic_path)})
            continue
        page_path = pages_dir / f'{page_number}.png'
        cv2.imwrite(str(page_path), aligned)
        pages.append(ScanPage(page=page_number, status='matched', matched_template_id=project.template.id,
                              rotation=rotation))
        if page_number > len(metadata_pages):
            pages[-1] = ScanPage(page=page_number, status='unmatched', error='No matching template page')
            errors.append(f'Page {page_number}: no matching template page')
            diagnostic_path = pages_dir / f'{page_number}-diagnostic.png'
            cv2.imwrite(str(diagnostic_path),
                        diagnostic_page(aligned, {}, answers, page_number, 'No matching template page'))
            audit['pages'].append({'page': page_number, 'registration': 'matched', 'template': 'unmatched',
                                   'reason': 'No matching template page', 'diagnostic': str(diagnostic_path)})
            continue
        spec = metadata_pages[page_number - 1]
        if (area := spec.get('candidate_qr_area')) is not None:
            height, width = aligned.shape[:2]
            x0, y0 = round(area['x'] * width), round(area['y'] * height)
            x1 = round((area['x'] + area['width']) * width)
            y1 = round((area['y'] + area['height']) * height)
            # Decode from the original scan first: the 8 px/mm alignment leaves too few pixels per
            # QR module to survive print/scan blur, so the normalized crop is only a fallback.
            try:
                sampled = sample_candidate_qr(image, registration.transform, aligned.shape[:2], area)
            except (ValueError, cv2.error):
                sampled = aligned[y0:y1, x0:x1]
            qr_crop_path = crops_dir / f'candidate-p{page_number}-qr.png'
            cv2.imwrite(str(qr_crop_path), sampled)
            code = read_candidate_qr(sampled)
            origin = 'original'
            if not code:
                code, origin = read_candidate_qr(aligned[y0:y1, x0:x1]), 'aligned'
            candidate_qr_crops.append(CandidateQrCrop(
                page=page_number, file_key=f'crops/{qr_crop_path.name}', decoded=bool(code)))
            audit.setdefault('qr', []).append({
                'page': page_number, 'decoded': bool(code), 'decoded_from': origin if code else None,
                'crop': f'crops/{qr_crop_path.name}', 'payload': code or None,
            })
            if code:
                candidate_codes.add(code)
        fields = []
        for index, element in enumerate(spec['elements'], 1):
            if element['type'] == 'student_field':
                height, width = aligned.shape[:2]
                x0 = round(element['x'] * width)
                y0 = round(element['y'] * height)
                x1 = round((element['x'] + element['width']) * width)
                y1 = round((element['y'] + element['height']) * height)
                crop_path = crops_dir / f'candidate-p{page_number}-field{index}.png'
                if x1 > x0 and y1 > y0 and cv2.imwrite(str(crop_path), aligned[y0:y1, x0:x1]):
                    candidate_field_crops.append(CandidateFieldCrop(
                        field_id=element['element_id'].removeprefix('field:'), label=element['label'],
                        page=page_number, file_key=f'crops/{crop_path.name}',
                    ))
            qid = element['element_id'].removeprefix('question:')
            if element.get('bubbles') and qid in questions:
                fields.append((qid, questions[qid].kind == 'multiple_choice', element['bubbles']))
        readings, review_items = read_fields(aligned, fields)
        page_answer_report = []
        for element in spec['elements']:
            qid = element['element_id'].removeprefix('question:')
            question = questions.get(qid)
            if question is None:
                continue
            if qid in readings:
                reading = readings[qid]
                selected = reading.selected_options
                review = review_items.get(qid)
                reason = review.message if review else None
                status = {'ok': 'recognized', 'blank': 'blank', 'multi_marked': 'multiple',
                          'low_confidence': 'ambiguous'}[reading.status]
                if status == 'blank':
                    reason = 'no clear mark detected by OMRKit'
                elif status == 'recognized' and (
                    (question.kind == 'single_choice' and question.answer_key is None)
                    or (question.kind == 'multiple_choice' and question.scoring is None)
                ):
                    status, reason = 'unconfigured', 'no answer key or scoring policy configured'
                option_rois = []
                for bubble, measured in zip(element['bubbles'], reading.bubbles, strict=True):
                    cx, cy = round(measured.cx), round(measured.cy)
                    half = max(4, ceil(measured.radius * DETECTION.ring_outer_ratio) + 1)
                    option_rois.append({**bubble, **measured.model_dump(),
                                        'sample_bounds_px': [cx - half, cy - half,
                                                             cx + half + 1, cy + half + 1]})
                scoring_selections = selected
                if question.kind == 'single_choice' and question.option_ids:
                    option_ids = dict(zip(question.options, question.option_ids))
                    scoring_selections = [option_ids[label] for label in selected]
                result = evaluate(question, scoring_selections) if status == 'recognized' else None
                answers[qid] = ScanAnswer(question_id=qid, status=status, selected_options=selected,
                                          confidence=reading.confidence,
                                          raw={bubble.option: bubble.combined_score
                                               for bubble in reading.bubbles},
                                          score=result.score if result and result.status is None else None)
                page_answer_report.append({
                    'question_id': qid,
                    'question_roi': {key: element[key] for key in ('x', 'y', 'width', 'height')},
                    'option_rois': option_rois,
                    'selected': selected,
                    'status': status,
                    'confidence': reading.confidence,
                    'failure_reason': reason,
                })
            else:
                page_answer_report.append({'question_id': qid,
                                           'question_roi': {key: element[key] for key in ('x', 'y', 'width', 'height')},
                                           'option_rois': [], 'selected': [], 'status': 'manual',
                                           'confidence': 1.0, 'failure_reason': 'manual grading required'})
                regions = element.get('blanks') or ([element['answer_area']] if 'answer_area' in element else [])
                height, width = aligned.shape[:2]
                for region_index, box in enumerate(regions, 1):
                    x0, y0 = round(box['x'] * width), round(box['y'] * height)
                    x1 = round((box['x'] + box['width']) * width)
                    y1 = round((box['y'] + box['height']) * height)
                    if x1 <= x0 or y1 <= y0:
                        continue
                    crop_path = crops_dir / f'{qid}-p{page_number}-r{region_index}.png'
                    cv2.imwrite(str(crop_path), aligned[y0:y1, x0:x1],
                                [cv2.IMWRITE_PNG_COMPRESSION, 1])
                    crops.setdefault(qid, []).append(str(crop_path))
                if regions:
                    page_answer_report[-1]['answer_regions'] = regions
                    page_answer_report[-1]['score'] = question.score
        page_answers = {qid: answer for qid, answer in answers.items()
                        if any(element['element_id'] == f'question:{qid}' for element in spec['elements'])}
        marker_path = pages_dir / f'{page_number}-markers.png'
        marker_view = image.copy()
        for index, center in enumerate(registration.source_centers, 1):
            x, y = (round(value) for value in center)
            cv2.circle(marker_view, (x, y), 30, (255, 0, 255), 3)
            cv2.putText(marker_view, str(index), (x + 32, y), cv2.FONT_HERSHEY_SIMPLEX,
                        1, (255, 0, 255), 2, cv2.LINE_AA)
        cv2.imwrite(str(marker_path), marker_view)
        diagnostic_path = pages_dir / f'{page_number}-diagnostic.png'
        cv2.imwrite(str(diagnostic_path), diagnostic_page(aligned, spec, page_answers, page_number, readings=readings))
        audit['pages'].append({'page': page_number, 'registration': 'matched', 'rotation': rotation,
                               'template_id': project.template.id, 'diagnostic': str(diagnostic_path),
                               'source_marker_diagnostic': str(marker_path),
                               'source_marker_centers_px': registration.source_centers,
                               'aligned_marker_centers_px': registration.target_centers,
                               'questions': page_answer_report})
    (session_dir / 'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
    session = ScanSession(id=session_id, examination_id=project.exam.id, original_filename=original_filename,
                          original_path=str(path), status='review', pages=pages, answers=list(answers.values()),
                          subjective_crops=crops, candidate_field_crops=candidate_field_crops,
                          candidate_qr_crops=candidate_qr_crops,
                          errors=errors, updated_at=datetime.now(timezone.utc).isoformat())
    if project.exam.candidate_qr_mode != 'none':
        session.candidate = identify_candidate(candidate_codes, project.exam.candidates)
    return session
