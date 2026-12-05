"""Optional MLX imports are deferred until status or recognition is requested."""
from importlib.util import find_spec
from threading import RLock

import numpy as np

from .config import OcrConfig
from .exceptions import OcrUnavailableError
from .result_schema import OcrRecognition

runtime_lock = RLock()


class MlxRuntime:
    def __init__(self, config: OcrConfig) -> None:
        self.config = config
        self.loaded = None

    def check(self) -> None:
        try:
            path = self.config.local_path()
            required = ('config.json', 'preprocessor_config.json', 'tokenizer_config.json', 'tokenizer.json')
            if not all((path / name).is_file() for name in required) or not any(path.glob('*.safetensors')):
                raise OcrUnavailableError(f'Local PaddleOCR-VL model missing at {path}. Download the pinned model explicitly as documented.')
            if find_spec('mlx') is None or find_spec('mlx_vlm') is None:
                raise OcrUnavailableError('Install requirements-ocr.txt on Apple Silicon to enable MLX OCR')
            import mlx.core as mx

            if not mx.metal.is_available():
                raise OcrUnavailableError('MLX Metal GPU is unavailable')
        except Exception as error:
            self.loaded = None
            if isinstance(error, OcrUnavailableError):
                raise
            raise OcrUnavailableError('Unable to initialize MLX Metal runtime') from error

    def recognize(self, image: np.ndarray) -> OcrRecognition:
        with runtime_lock:
            self.check()
            try:
                import mlx.core as mx
                from mlx_vlm import generate, load
                from mlx_vlm.prompt_utils import apply_chat_template
                from PIL import Image
            except Exception as error:
                self.loaded = None
                raise OcrUnavailableError('Unable to import MLX OCR runtime') from error
            rgb = image if image.ndim == 2 else image[:, :, ::-1].copy()
            with mx.stream(mx.gpu):
                if self.loaded is None:
                    try:
                        loaded = load(str(self.config.local_path()), local_files_only=True, trust_remote_code=False)
                        model, processor = loaded
                    except Exception as error:
                        self.loaded = None
                        raise OcrUnavailableError('Unable to load local PaddleOCR-VL model') from error
                    self.loaded = loaded
                model, processor = self.loaded
                prompt = apply_chat_template(processor, model.config, 'OCR:', num_images=1)
                try:
                    result = generate(model, processor, prompt, image=[Image.fromarray(rgb)],
                                      max_tokens=self.config.max_tokens, temperature=0.0, verbose=False)
                finally:
                    mx.synchronize()
            text = result if isinstance(result, str) else getattr(result, 'text', None)
            if not isinstance(text, str):
                raise ValueError('MLX returned an unsupported recognition result')
            return OcrRecognition(recognized_text=text.strip(), confidence=None)
