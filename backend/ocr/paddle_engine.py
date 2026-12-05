from collections.abc import Callable

import numpy as np

from .exceptions import OcrError, OcrRecognitionError, OcrUnavailableError
from .image_preprocessor import validate_crop
from .result_schema import OcrRecognition

from .config import OcrConfig
from .runtime import MlxRuntime, runtime_lock


class PaddleOcrEngine:
    """Lazy local MLX adapter with a backwards-compatible predictor seam."""

    def __init__(self, predictor: Callable[[np.ndarray], OcrRecognition] | None = None,
                 *, config: OcrConfig | None = None) -> None:
        self._predictor = predictor
        self._runtime = MlxRuntime(config or OcrConfig.from_environment())

    def availability(self) -> dict[str, str | bool]:
        try:
            with runtime_lock:
                if self._predictor is None:
                    self._runtime.check()
                return {'available': True, 'loaded': self._runtime.loaded is not None}
        except OcrUnavailableError as error:
            return {'available': False, 'loaded': False, 'reason': str(error)}

    def recognize(self, image: np.ndarray) -> OcrRecognition:
        validate_crop(image)
        try:
            with runtime_lock:
                return self._predictor(image) if self._predictor else self._runtime.recognize(image)
        except OcrError:
            raise
        except Exception as error:
            raise OcrRecognitionError('PaddleOCR prediction failed') from error
