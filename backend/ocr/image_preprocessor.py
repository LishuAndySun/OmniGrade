import cv2
import numpy as np

from .exceptions import OcrInputError


def validate_crop(image: np.ndarray) -> None:
    if (image.dtype != np.uint8 or not image.size
            or not (image.ndim == 2 or (image.ndim == 3 and image.shape[2] == 3))):
        raise OcrInputError('Expected a non-empty grayscale or BGR uint8 crop')


def grayscale_crop(image: np.ndarray) -> np.ndarray:
    validate_crop(image)
    return image.copy() if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
