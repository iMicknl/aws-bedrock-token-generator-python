"""
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0

Tests for credential reuse in get_token_provider() and provide_token()
"""

import base64
import datetime as dt
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import pytest
from botocore.credentials import Credentials, RefreshableCredentials

import aws_bedrock_token_generator as lib
from aws_bedrock_token_generator import get_token_provider, provide_token
from aws_bedrock_token_generator._credentials import DefaultCredentialResolver

REGION = "us-east-1"


def now():
    return dt.datetime.now(dt.timezone.utc)


def signed_with(token):
    """Return the access key and session token that signed a bearer token."""
    url = base64.b64decode(token[len("bedrock-api-key-") :]).decode()
    query = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
    return query["X-Amz-Credential"].split("/")[0], query["X-Amz-Security-Token"]


class Source:
    """A credential source that hands out numbered keys: AK1/ST1, then AK2/ST2, and so on."""

    def __init__(self, lifetime=3600):
        self.lifetime = lifetime
        self.refreshes = 0
        self.fail = False
        self.credentials = RefreshableCredentials.create_from_metadata(
            self.refresh(), self.refresh, "test"
        )

    def refresh(self):
        if self.fail:
            raise ConnectionError("credential source is down")
        self.refreshes += 1
        n = self.refreshes
        return {
            "access_key": f"AK{n}",
            "secret_key": f"SK{n}",
            "token": f"ST{n}",
            "expiry_time": (now() + dt.timedelta(seconds=self.lifetime)).isoformat(),
        }

    def expire(self):
        self.credentials._expiry_time = now() - dt.timedelta(seconds=1)


class FakeSession:
    """Stands in for botocore's Session and records how often credentials are resolved."""

    credentials = None
    profiles = []
    on_resolve = staticmethod(lambda: None)

    def __init__(self, profile=None):
        self.profile = profile

    def get_credentials(self):
        FakeSession.profiles.append(self.profile)
        FakeSession.on_resolve()
        return FakeSession.credentials

    def get_config_variable(self, name):
        return None


@pytest.fixture(autouse=True)
def session(monkeypatch):
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    FakeSession.credentials = None
    FakeSession.profiles = []
    FakeSession.on_resolve = staticmethod(lambda: None)
    monkeypatch.setattr(lib, "Session", FakeSession)
    monkeypatch.setattr(
        lib,
        "_default_credentials",
        DefaultCredentialResolver(lambda: lib.Session().get_credentials()),
    )


@pytest.fixture(params=["get_token_provider", "provide_token"])
def get_token(request):
    if request.param == "get_token_provider":
        return get_token_provider(REGION)
    return lambda: provide_token(REGION)


def test_refreshable_credentials_are_resolved_once(get_token):
    FakeSession.credentials = Source().credentials
    for _ in range(5):
        get_token()
    assert len(FakeSession.profiles) == 1


def test_expired_credentials_are_refreshed_before_signing(get_token):
    source = Source()
    FakeSession.credentials = source.credentials
    assert signed_with(get_token()) == ("AK1", "ST1")
    source.expire()
    assert signed_with(get_token()) == ("AK2", "ST2")
    assert len(FakeSession.profiles) == 1


def test_recovers_after_a_failed_refresh(get_token):
    source = Source()
    FakeSession.credentials = source.credentials
    get_token()
    source.expire()
    source.fail = True
    with pytest.raises(ConnectionError):
        get_token()
    source.fail = False
    assert signed_with(get_token()) == ("AK2", "ST2")


def test_static_credentials_are_resolved_every_time(get_token):
    FakeSession.credentials = Credentials("OLD", "secret", "old-session")
    assert signed_with(get_token()) == ("OLD", "old-session")
    FakeSession.credentials = Credentials("NEW", "secret", "new-session")
    assert signed_with(get_token()) == ("NEW", "new-session")


def test_static_credentials_are_resolved_concurrently(get_token):
    FakeSession.credentials = Credentials("AK", "secret", "session")
    get_token()
    together = threading.Barrier(4, timeout=5)
    FakeSession.on_resolve = together.wait  # passes only if four threads resolve at the same time
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: get_token(), range(4)))


def test_missing_credentials_are_not_remembered(get_token):
    with pytest.raises(RuntimeError):
        get_token()
    FakeSession.credentials = Source().credentials
    assert signed_with(get_token()) == ("AK1", "ST1")


def test_concurrent_first_calls_resolve_once(get_token):
    FakeSession.credentials = Source().credentials
    start = threading.Barrier(20)

    def call(_):
        start.wait()
        return get_token()

    with ThreadPoolExecutor(20) as pool:
        list(pool.map(call, range(20)))
    assert len(FakeSession.profiles) == 1


def test_provider_uses_profile():
    FakeSession.credentials = Source().credentials
    get_token_provider(REGION, profile="team")()
    assert FakeSession.profiles == ["team"]


def test_provider_loads_custom_credentials_provider_once():
    source = Source()
    loads = []

    class CustomProvider:
        def load(self):
            loads.append(1)
            return source.credentials

    provide = get_token_provider(REGION, aws_credentials_provider=CustomProvider())
    provide()
    assert signed_with(provide()) == ("AK1", "ST1")
    assert len(loads) == 1


def test_provider_validates_arguments_when_created():
    with pytest.raises(ValueError):
        get_token_provider()
    with pytest.raises(ValueError):
        get_token_provider(REGION, expiry=dt.timedelta(hours=13))
    with pytest.raises(ValueError):
        get_token_provider(REGION, profile="team", aws_credentials_provider=object())
    with pytest.raises(TypeError):
        get_token_provider(REGION, object())  # only region can be given by position


@pytest.mark.parametrize(
    "variable", ["AWS_PROFILE", "AWS_ROLE_SESSION_NAME", "AWS_NEW_IN_BOTOCORE"]
)
def test_provide_token_follows_a_changed_environment(monkeypatch, variable):
    FakeSession.credentials = Source().credentials
    provide_token(REGION)
    monkeypatch.setenv(variable, "other")
    FakeSession.credentials = Source().credentials
    provide_token(REGION)
    provide_token(REGION)
    assert len(FakeSession.profiles) == 2


def test_provide_token_resolves_again_after_five_minutes(monkeypatch):
    time = [0.0]
    resolver = DefaultCredentialResolver(lambda: lib.Session().get_credentials(), lambda: time[0])
    monkeypatch.setattr(lib, "_default_credentials", resolver)
    FakeSession.credentials = Source().credentials
    provide_token(REGION)
    time[0] = 299
    assert signed_with(provide_token(REGION)) == ("AK1", "ST1")
    assert len(FakeSession.profiles) == 1
    time[0] = 300
    FakeSession.credentials = Source().credentials
    provide_token(REGION)
    assert len(FakeSession.profiles) == 2
