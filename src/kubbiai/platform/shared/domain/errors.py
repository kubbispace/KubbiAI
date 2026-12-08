"""Domain errors carry the API error code; the HTTP adapter turns them into `{"detail": code}`."""

from __future__ import annotations


class DomainError(Exception):
    status = 422

    def __init__(self, code: str, status: int | None = None):
        super().__init__(code)
        self.code = code
        if status is not None:
            self.status = status


class Invalid(DomainError):
    status = 422


class NotFound(DomainError):
    status = 404


class Forbidden(DomainError):
    status = 403

    def __init__(self, code: str = "forbidden"):
        super().__init__(code)


class Conflict(DomainError):
    """The record changed under the caller (stage moved, duplicate key) or the action is out of turn."""

    status = 409


class Unauthenticated(DomainError):
    status = 401

    def __init__(self, code: str = "authentication_required"):
        super().__init__(code)
