"""
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0

Tests for the region that get_token_provider() uses, with real AWS config files
"""

import base64
import urllib.parse

import pytest
from botocore.exceptions import ProfileNotFound

from aws_bedrock_token_generator import get_token_provider, provide_token

CONFIG = """
[default]
region = eu-west-1

[profile team]
region = ap-southeast-2

[profile no-region]
output = json
"""


def region_of(token):
    url = base64.b64decode(token[len("bedrock-api-key-") :]).decode()
    query = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
    return query["X-Amz-Credential"].split("/")[2]


@pytest.fixture(autouse=True)
def aws_files(monkeypatch, tmp_path):
    for name in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    (tmp_path / "config").write_text(CONFIG)
    keys = "aws_access_key_id = AK\naws_secret_access_key = SK\n"
    names = ("default", "team", "no-region")
    (tmp_path / "credentials").write_text("".join(f"[{name}]\n{keys}" for name in names))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))


def test_uses_the_region_of_the_given_profile():
    assert region_of(get_token_provider(profile="team")()) == "ap-southeast-2"


def test_uses_the_region_of_the_default_profile():
    assert region_of(get_token_provider()()) == "eu-west-1"


def test_uses_the_region_of_aws_profile(monkeypatch):
    monkeypatch.setenv("AWS_PROFILE", "team")
    assert region_of(get_token_provider()()) == "ap-southeast-2"


def test_order_of_precedence(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-west-2")
    assert region_of(get_token_provider(profile="team")()) == "us-west-2"
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    assert region_of(get_token_provider(profile="team")()) == "us-east-2"
    assert region_of(get_token_provider("us-east-1", profile="team")()) == "us-east-1"


def test_missing_region_and_unknown_profile():
    with pytest.raises(ValueError, match="AWS_DEFAULT_REGION"):
        get_token_provider(profile="no-region")
    with pytest.raises(ProfileNotFound):
        get_token_provider(profile="unknown")


def test_provide_token_still_needs_an_explicit_region():
    with pytest.raises(ValueError):
        provide_token()
