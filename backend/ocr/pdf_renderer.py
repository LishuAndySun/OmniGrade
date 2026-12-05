from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np
import pymupdf

from .exceptions import OcrInputError


def render_pdf_pages(path: Path) -> Iterator[np.ndarray]:
    """Yield BGR scan pages in PDF order at the scanner's 216 dpi."""
    try:
        with pymupdf.open(path, filetype='pdf') as document:
            for page in document:
                pixmap = page.get_pixmap(dpi=216, colorspace=pymupdf.csRGB, alpha=False)
                rgb = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)
                yield cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    except (OSError, RuntimeError, ValueError, cv2.error) as error:
        raise OcrInputError('Unable to render PDF pages') from error
