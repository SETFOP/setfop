"""SheetSQL error codes, exception classes, envelope builder, code→HTTP map.

Owns (ARCHITECTURE §5): error codes, exception classes, envelope builder,
code→HTTP map. Knows nothing about SQL execution or file handling.
"""

from __future__ import annotations

from typing import Any

# code -> HTTP status (API_CONTRACT §1.2)
ERROR_HTTP: dict[str, int] = {
    "INVALID_REQUEST": 400,
    "CONFIRMATION_REQUIRED": 400,
    "UNAUTHORIZED": 401,
    "FORBIDDEN_HOST": 403,
    "FORBIDDEN_ORIGIN": 403,
    "SQL_ERROR": 400,
    "STATEMENT_DENIED": 403,
    "WRITE_REQUIRES_EXECUTE": 409,
    "NOT_A_WRITE_STATEMENT": 400,
    "TIMEOUT": 408,
    "WORKSPACE_EXISTS": 409,
    "DUPLICATE_FILE": 409,
    "ALREADY_IMPORTED": 409,
    "RECOVERY_REQUIRED": 409,
    "NOT_IN_RECOVERY": 409,
    "WORKSPACE_NOT_FOUND": 404,
    "FILE_NOT_FOUND": 404,
    "TABLE_NOT_FOUND": 404,
    "EXPORT_NOT_FOUND": 404,
    "ARTIFACT_NOT_FOUND": 404,
    "PAYLOAD_TOO_LARGE": 413,
    "UNSUPPORTED_FORMAT": 415,
    "IMPORT_FAILED": 422,
    "LIMIT_EXCEEDED": 422,
    "EXPORT_EXPIRED": 410,
    "ENGINE_BUSY": 503,
    "ORIGINAL_CORRUPTED": 500,
    "INTEGRITY_ERROR": 500,
    "AUDIT_UNAVAILABLE": 500,
    "EXPORT_FAILED": 500,
    "INTERNAL_ERROR": 500,
}

_MAX_TEXT_CHARS = 500


def truncate_text(text: str, limit: int = _MAX_TEXT_CHARS) -> str:
    """Truncate a human-readable string to the contract maximum."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_envelope(
    code: str,
    message: str,
    detail: dict[str, Any] | None = None,
    position: int | None = None,
    audit_seq: int | None = None,
) -> dict[str, Any]:
    """Build the error envelope exactly as API_CONTRACT §1.1."""
    return {
        "error": {
            "code": code,
            "message": truncate_text(message),
            "detail": detail or {},
            "position": {"offset": position} if position is not None else None,
            "audit_seq": audit_seq,
        }
    }


class SheetSQLError(Exception):
    """Base class for every contract error raised by the engine."""

    code = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        detail: dict[str, Any] | None = None,
        position: int | None = None,
        audit_seq: int | None = None,
    ) -> None:
        super().__init__(truncate_text(message))
        self.message = truncate_text(message)
        self.detail = detail or {}
        self.position = position
        self.audit_seq = audit_seq

    @property
    def http_status(self) -> int:
        return ERROR_HTTP.get(self.code, 500)

    def envelope(self) -> dict[str, Any]:
        return build_envelope(
            self.code, self.message, self.detail, self.position, self.audit_seq
        )


# --- concrete classes for every contract code ------------------------------

class UnauthorizedError(SheetSQLError):
    code = "UNAUTHORIZED"


class ForbiddenHostError(SheetSQLError):
    code = "FORBIDDEN_HOST"


class ForbiddenOriginError(SheetSQLError):
    code = "FORBIDDEN_ORIGIN"


class InvalidRequestError(SheetSQLError):
    code = "INVALID_REQUEST"


class ConfirmationRequiredError(SheetSQLError):
    code = "CONFIRMATION_REQUIRED"


class WorkspaceExistsError(SheetSQLError):
    code = "WORKSPACE_EXISTS"


class WorkspaceNotFoundError(SheetSQLError):
    code = "WORKSPACE_NOT_FOUND"


class FileNotFoundError_(SheetSQLError):
    code = "FILE_NOT_FOUND"


class TableNotFoundError(SheetSQLError):
    code = "TABLE_NOT_FOUND"


class SqlError(SheetSQLError):
    code = "SQL_ERROR"


class StatementDeniedError(SheetSQLError):
    code = "STATEMENT_DENIED"


class WriteRequiresExecuteError(SheetSQLError):
    code = "WRITE_REQUIRES_EXECUTE"


class NotAWriteStatementError(SheetSQLError):
    code = "NOT_A_WRITE_STATEMENT"


class TimeoutError_(SheetSQLError):
    code = "TIMEOUT"


class DuplicateFileError(SheetSQLError):
    code = "DUPLICATE_FILE"


class AlreadyImportedError(SheetSQLError):
    code = "ALREADY_IMPORTED"


class RecoveryRequiredError(SheetSQLError):
    code = "RECOVERY_REQUIRED"


class NotInRecoveryError(SheetSQLError):
    code = "NOT_IN_RECOVERY"


class PayloadTooLargeError(SheetSQLError):
    code = "PAYLOAD_TOO_LARGE"


class UnsupportedFormatError(SheetSQLError):
    code = "UNSUPPORTED_FORMAT"


class LimitExceededError(SheetSQLError):
    code = "LIMIT_EXCEEDED"


class EngineBusyError(SheetSQLError):
    code = "ENGINE_BUSY"


class OriginalCorruptedError(SheetSQLError):
    code = "ORIGINAL_CORRUPTED"


class IntegrityError_(SheetSQLError):
    code = "INTEGRITY_ERROR"


class AuditUnavailableError(SheetSQLError):
    code = "AUDIT_UNAVAILABLE"


class InternalError(SheetSQLError):
    code = "INTERNAL_ERROR"
