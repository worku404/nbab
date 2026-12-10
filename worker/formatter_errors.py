"""Provider-neutral errors shared by text formatter implementations."""


class FormatterError(RuntimeError):
    """Base class for failures raised by a text formatting provider."""


class FormatterMalformedResponseError(FormatterError):
    """The provider returned content that could not be parsed or used."""


class FormatterTruncatedResponseError(FormatterMalformedResponseError):
    """The provider stopped before completing a structured response."""


class FormatterAlignmentError(FormatterMalformedResponseError):
    """The provider returned a translation that does not match its source part."""
