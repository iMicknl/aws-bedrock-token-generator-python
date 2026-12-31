"""Resolves AWS credentials once and reuses them while botocore can keep them current."""

import threading
from typing import Callable, Optional

from botocore.credentials import Credentials, RefreshableCredentials


class CredentialResolver:
    """
    Keeps credentials that refresh themselves: SSO, assumed roles, credential_process with an
    expiration, and instance or container roles. These are also the slow ones to resolve.

    Static keys are resolved again on each call. botocore cannot refresh them, so a key that was
    rotated in the environment or the credentials file would otherwise go unnoticed.
    """

    def __init__(self, load: Callable[[], Optional[Credentials]]) -> None:
        self._load = load
        self._lock = threading.Lock()
        self._kept: Optional[Credentials] = None
        self._static = False

    def resolve(self) -> Optional[Credentials]:
        if self._kept is not None:
            return self._kept
        if not self._static:
            # Until the kind of credentials is known, one thread resolves and the others wait,
            # so that a slow source is asked once.
            with self._lock:
                if self._kept is not None:
                    return self._kept
                if not self._static:
                    credentials = self._load()
                    self._remember(credentials)
                    return credentials
        # Static credentials are resolved on every call. Do that outside the lock, so that
        # threads don't wait for each other.
        credentials = self._load()
        self._remember(credentials)
        return credentials

    def _remember(self, credentials: Optional[Credentials]) -> None:
        if isinstance(credentials, RefreshableCredentials):
            self._kept = credentials
        elif credentials is not None:
            self._static = True
