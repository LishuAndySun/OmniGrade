from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..layout import pixel_bounds
from .exceptions import OcrInputError
from .image_preprocessor import validate_crop


@dataclass(frozen=True)
class AnswerRegion:
    question_id: str
    page: int
    region_index: int
    image: np.ndarray


def extract_answer_regions(aligned: np.ndarray, metadata: dict[str, Any], page: int) -> Iterator[AnswerRegion]:
    """Extract independent crops from a registered page and layout metadata v1."""
    validate_crop(aligned)
    if metadata.get('version') != 1 or metadata.get('coordinate_system') != 'normalized_top_left':
        raise OcrInputError('Expected OmniGrade normalized_top_left layout metadata v1')
    spec = next((entry for entry in metadata['pages'] if entry['page'] == page), None)
    if spec is None:
        raise OcrInputError(f'No layout metadata for page {page}')

    height, width = aligned.shape[:2]
    for element in spec['elements']:
        prefix, _, question_id = element['element_id'].partition(':')
        if prefix != 'question' or element['type'] not in {'fill_blank', 'short_answer', 'written'}:
            continue
        boxes = element.get('blanks') or ([element['answer_area']] if 'answer_area' in element else [])
        for index, box in enumerate(boxes, 1):
            try:
                x0, y0, x1, y1 = pixel_bounds(box, width, height)
            except (KeyError, TypeError, ValueError, OverflowError) as error:
                raise OcrInputError(f'Invalid region {index} for question {question_id}') from error
            if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                raise OcrInputError(f'Invalid bounds for region {index} of question {question_id}')
            yield AnswerRegion(question_id, page, index, aligned[y0:y1, x0:x1].copy())
