import csv
from io import StringIO
from typing import Iterable

import cv2
import numpy as np

from .models import Candidate, CandidateIdentity

QR_SIZE_MM = 28
QR_PREFIX = 'OG1:'


def import_roster(csv_text: str, current: list[Candidate]) -> list[Candidate]:
    rows = csv.reader(StringIO(csv_text.removeprefix('\ufeff'), newline=''), strict=True)
    previous = {candidate.external_id: candidate for candidate in current}
    roster: dict[str, Candidate] = {}
    try:
        header = [column.strip().lower() for column in next(rows, [])]
        if sorted(header) != ['id', 'name']:
            raise ValueError('Candidate CSV must have ID and Name columns')
        id_column, name_column = header.index('id'), header.index('name')
        for row in rows:
            if not any(value.strip() for value in row):
                continue
            if len(row) != 2:
                raise ValueError(f'Line {rows.line_num}: expected two columns')
            external_id, name = row[id_column].strip(), row[name_column].strip()
            if not external_id or not name or max(len(external_id), len(name)) > 64 or any(
                    not character.isprintable() for character in external_id + name):
                raise ValueError(f'Line {rows.line_num}: ID and name must contain 1–64 printable characters')
            if external_id in roster:
                raise ValueError(f'Line {rows.line_num}: duplicate candidate ID')
            candidate = previous.get(external_id)
            roster[external_id] = (candidate.model_copy(update={'display_name': name}) if candidate else
                                   Candidate(external_id=external_id, display_name=name))
            if len(roster) > 500:
                raise ValueError('An examination may have at most 500 candidates')
    except csv.Error as error:
        raise ValueError(f'Line {rows.line_num}: invalid CSV') from error
    if not roster:
        raise ValueError('Candidate CSV has no data rows')
    return list(roster.values())


def qr_modules(candidate: Candidate) -> np.ndarray:
    return np.pad(cv2.QRCodeEncoder_create().encode(f'{QR_PREFIX}{candidate.id}'), 4, constant_values=255)


def sample_candidate_qr(image: np.ndarray, transform: np.ndarray, aligned_shape: tuple[int, int],
                        area: dict) -> np.ndarray:
    """Re-sample the QR box from the original scan so decoding is not limited by the 8 px/mm alignment."""
    aligned_height, aligned_width = aligned_shape[:2]
    corners = np.float32([
        [area['x'] * aligned_width, area['y'] * aligned_height],
        [(area['x'] + area['width']) * aligned_width, area['y'] * aligned_height],
        [(area['x'] + area['width']) * aligned_width, (area['y'] + area['height']) * aligned_height],
        [area['x'] * aligned_width, (area['y'] + area['height']) * aligned_height],
    ])
    invertible, inverse = cv2.invert(transform.astype(np.float64))
    if not invertible:
        raise ValueError('Page registration transform is not invertible')
    source = cv2.perspectiveTransform(corners[None], inverse)[0]
    edge = np.linalg.norm(np.diff(np.vstack([source, source[:1]]), axis=0), axis=1)
    width, height = max(float(edge[0]), float(edge[2])), max(float(edge[1]), float(edge[3]))
    # The QR is drawn in the left square of the label box, so the label height sets the QR size.
    # Aim for ~500 px across the QR before decoding, but never exceed a sane raster limit.
    scale = min(max(1.0, 500 / max(height, 1.0)), max(1.0, 3000 / max(width, height, 1.0)))
    output_width, output_height = max(round(width * scale), 1), max(round(height * scale), 1)
    target = np.float32([[0, 0], [output_width, 0], [output_width, output_height], [0, output_height]])
    warp = cv2.getPerspectiveTransform(source, target)
    return cv2.warpPerspective(image, warp, (output_width, output_height), borderValue=(255, 255, 255))


def _qr_detectors() -> list:
    detectors = [cv2.QRCodeDetector()]
    if hasattr(cv2, 'QRCodeDetectorAruco'):
        detectors.append(cv2.QRCodeDetectorAruco())
    return detectors


def _qr_variants(gray: np.ndarray):
    """Yield progressively more aggressive binarisations, all with a white quiet zone."""
    sharpen = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]])
    padded = cv2.copyMakeBorder(gray, 24, 24, 24, 24, cv2.BORDER_CONSTANT, value=255)
    sharpened = cv2.filter2D(padded, cv2.CV_8U, sharpen)
    yield padded
    yield sharpened
    yield cv2.threshold(padded, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    yield cv2.adaptiveThreshold(padded, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 5)
    for base in (padded, sharpened):
        for factor in (2, 3):
            yield cv2.resize(base, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)


def _decode_qr(gray: np.ndarray) -> str:
    for variant in _qr_variants(gray):
        for detector in _qr_detectors():
            try:
                value, _, _ = detector.detectAndDecode(variant)
            except (cv2.error, UnicodeDecodeError):
                continue
            if value:
                return value
    return ''


def read_candidate_qr(image: np.ndarray) -> str:
    """Decode a candidate QR from a cropped label area.

    Printed-then-scanned labels are blurry and the crop is small, so a single
    ``detectAndDecode`` on the raw pixels misses far too often. Small crops are
    scaled up first, then several binarisation passes are tried. An unreadable
    label returns an empty string: the caller must never invent a candidate.
    """
    if image is None or not image.size:
        return ''
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    longest = max(gray.shape[:2])
    if longest < 320:
        factor = min(4.0, 640 / longest)
        gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
    elif longest > 2400:
        factor = 2400 / longest
        gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
    if value := _decode_qr(gray):
        return value
    # The QR is printed in the leftmost square of the label box; isolating it keeps the
    # printed ID/Name text from being mistaken for finder patterns.
    side = gray.shape[0]
    return _decode_qr(gray[:, :side]) if gray.shape[1] > side * 1.2 else ''


def identify_candidate(codes: Iterable[str], roster: list[Candidate]) -> CandidateIdentity:
    distinct = set(codes)
    if not distinct:
        return CandidateIdentity(source='qr', status='unconfirmed')
    if len(distinct) != 1:
        return CandidateIdentity(source='qr', status='conflict')
    code = next(iter(distinct))
    candidate = next((item for item in roster if code == f'{QR_PREFIX}{item.id}'), None)
    if candidate is None:
        return CandidateIdentity(source='qr', status='unknown')
    return CandidateIdentity(candidate_id=candidate.id, external_id=candidate.external_id,
                             display_name=candidate.display_name, source='qr', status='confirmed')
