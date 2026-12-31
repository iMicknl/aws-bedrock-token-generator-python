"""Resolves AWS credentials once and reuses them while botocore can keep them current."""

import os
import threading
import time
from typing import Callable, Optional, Tuple

from botocore.credentials import Credentials, RefreshableCredentials

# provide_token() resolves credentials again after this many seconds. This limits how much of
# their lifetime is already used when they sign a token, and picks up edits to the AWS config file.
MAX_AGE_SECONDS = 300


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


class DefaultCredentialResolver:
    """
    Reuses credentials from the default chain for a few minutes, or until an AWS environment
    variable changes.
    """

    def __init__(
        self,
        load: Callable[[], Optional[Credentials]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._load = load
        self._clock = clock
        self._lock = threading.Lock()
        self._current: Optional[Tuple[Tuple[Tuple[str, str], ...], float, CredentialResolver]]
        self._current = None

    def resolve(self) -> Optional[Credentials]:
        # Any AWS_ variable can change which credentials the default chain gives, and botocore
        # adds new ones over time. Comparing all of them avoids a list that has to be kept current.
        environment = tuple(
            sorted(item for item in os.environ.items() if item[0].startswith("AWS_"))
        )
        now = self._clock()
        with self._lock:
            current = self._current
            if current is None or current[0] != environment or now - current[1] >= MAX_AGE_SECONDS:
                current = self._current = (environment, now, CredentialResolver(self._load))
        return current[2].resolve()
