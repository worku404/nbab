"""Provider-neutral errors shared by text formatter implementations."""


class FormatterError(RuntimeError):
    """Base class for failures raised by a text formatting provider."""


class FormatterMalformedResponseError(FormatterError):
    """The provider returned content that could not be parsed or used."""


class FormatterTruncatedResponseError(FormatterMalformedResponseError):
    """The provider stopped before completing a structured response."""


class FormatterRecoverableRequestError(FormatterMalformedResponseError):
    """A bad request that may succeed after bounded prompt or input recovery."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int,
        provider_code: str = "",
        structured_output: bool = False,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.provider_code = provider_code
        self.structured_output = structured_output


class FormatterRequestTooLargeError(FormatterRecoverableRequestError):
    """The prompt exceeds the provider's request or token budget and must be reduced."""


class FormatterAlignmentError(FormatterMalformedResponseError):
    """The provider returned a translation that does not match its source part."""
