"""Read errors shared across models, repositories, policy and services."""

class ReadServiceError(RuntimeError):
    error_code = "internal_error"


class RejectedByPolicyError(ReadServiceError):
    error_code = "rejected_by_policy"

    def __init__(
        self,
        message: str = "workspace access denied",
        *,
        error_code: str | None = None,
        warnings: list | None = None,
    ) -> None:
        super().__init__(message)
        if error_code is not None:
            self.error_code = error_code
        # A refusal the caller can act on carries the defects it found, in the
        # caller's own coordinates. The REST layer relays these through the
        # error body's warnings channel so a client can render them instead of
        # re-deriving why the write was refused.
        self.warnings = list(warnings or [])


class ContextStorageServiceError(ReadServiceError):
    def __init__(self, code: str) -> None:
        self.error_code = code
        super().__init__("Context version storage operation failed")
