class OcrError(Exception):
    """Base exception for OCR operations."""


class OcrInputError(OcrError):
    """A page, region, or crop could not be used."""


class OcrUnavailableError(OcrError):
    """The recognition backend has not been configured."""


class OcrRecognitionError(OcrError):
    """The recognition backend failed on a crop."""
