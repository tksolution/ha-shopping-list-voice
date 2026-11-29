"""Errors of the sync client."""


class SyncError(Exception):
    """Base class."""


class InvalidAuth(SyncError):
    """Wrong e-mail/password, or the login is no longer valid (password changed, account deleted)."""


class CannotConnect(SyncError):
    """Network error or unexpected answer from Firebase."""


class AccessDenied(SyncError):
    """Firebase refused access to the data (database rules)."""
