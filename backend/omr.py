from __future__ import annotations

import numpy as np
from omrkit import __version__
from omrkit.models.scan import FieldReading, ReviewItem
from omrkit.models.template import BubbleCoord, DetectionConfig, FieldBlock, Template
from omrkit.vision.detector import HybridBubbleDetector

DETECTION = DetectionConfig()
ENGINE = f'omrkit/{__version__}'


class _LayoutField(FieldBlock):
    coordinates: list[BubbleCoord]

    def iter_field_bubbles(self) -> list[tuple[str, list[BubbleCoord]]]:
        return [(self.labels[0], self.coordinates)]


def read_fields(image: np.ndarray, fields: list[tuple[str, bool, list[dict]]]
                ) -> tuple[dict[str, FieldReading], dict[str, ReviewItem]]:
    if not fields:
        return {}, {}
    height, width = image.shape[:2]
    blocks = []
    for field_id, allow_multiple, bubbles in fields:
        coordinates = [BubbleCoord(
            field_id=field_id, option=bubble['label'],
            cx=(bubble['x'] + bubble['width'] / 2) * width,
            cy=(bubble['y'] + bubble['height'] / 2) * height,
            radius=min(bubble['width'] * width, bubble['height'] * height) / 2,
        ) for bubble in bubbles]
        first = coordinates[0]
        # OMRKit measures the supplied coordinates instead of generating a new grid.
        blocks.append(_LayoutField(name=field_id, labels=[field_id],
                                   options=[coord.option for coord in coordinates],
                                   origin=(first.cx, first.cy), bubble_radius=first.radius,
                                   bubbles_gap=3, labels_gap=3, allow_multiple=allow_multiple,
                                   coordinates=coordinates))
    template = Template(name='OmniGrade', page_width=width, page_height=height,
                        detection=DETECTION, blocks=blocks)
    readings, review = HybridBubbleDetector().detect_sheet(image, template)
    return readings, {item.field_id: item for item in review}
