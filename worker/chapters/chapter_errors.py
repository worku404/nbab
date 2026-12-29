"""Errors raised while validating and assembling cleaned chapter chunks."""


class ChapterAssemblyError(RuntimeError):
    """Raised when structured chunk assembly fails."""


class ChunkValidationError(ChapterAssemblyError):
    """Raised when one formatter chunk response violates validation rules."""


class EmptyCleanedChunkError(ChunkValidationError):
    """Raised when the formatter returns no readable text for non-empty source text."""
