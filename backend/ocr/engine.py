from typing import Protocol

import numpy as np

from ..models import Question
from .result_schema import OcrAnswerResult, OcrRecognition


class OcrEngine(Protocol):
    def recognize(self, image: np.ndarray) -> OcrRecognition:
        """Recognize one prepared crop as a grayscale or BGR uint8 array."""
        ...


class SemanticValidator(Protocol):
    def validate(self, question: Question, recognition: OcrRecognition) -> bool:
        """Return whether the assembled answer is suitable for grading."""
        ...


class HumanReviewQueue(Protocol):
    def enqueue(self, scan_id: str, result: OcrAnswerResult) -> None:
        """Accept an exhausted answer with its original images and attempt history."""
        ...


class SubjectiveGrader(Protocol):
    def grade(self, question: Question, result: OcrAnswerResult) -> float:
        """Accept a validated answer and return a proposed score."""
        ...
