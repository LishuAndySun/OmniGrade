import os
from dataclasses import dataclass
from pathlib import Path

MODEL_ID = 'PaddlePaddle/PaddleOCR-VL-1.6'
MODEL_REVISION = '132c45f52c0a26ed5a6b2f6bd8e3985794cc27dd'


@dataclass(frozen=True)
class OcrConfig:
    model_path: Path | None = None
    max_tokens: int = 1024

    def __post_init__(self) -> None:
        if not 1 <= self.max_tokens <= 4096:
            raise ValueError('OCR max_tokens must be between 1 and 4096')

    @classmethod
    def from_environment(cls) -> 'OcrConfig':
        value = os.environ.get('OMNIGRADE_OCR_MODEL_PATH')
        return cls(model_path=Path(value).expanduser() if value else None,
                   max_tokens=int(os.environ.get('OMNIGRADE_OCR_MAX_TOKENS', '1024')))

    def local_path(self) -> Path:
        if self.model_path is not None:
            return self.model_path.resolve()
        hub = Path(os.environ.get('HF_HUB_CACHE', Path(os.environ.get('HF_HOME', Path.home() / '.cache/huggingface')) / 'hub'))
        return hub.expanduser().resolve() / 'models--PaddlePaddle--PaddleOCR-VL-1.6' / 'snapshots' / MODEL_REVISION
