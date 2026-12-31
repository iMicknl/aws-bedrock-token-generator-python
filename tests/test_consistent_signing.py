"""
Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0

Tests that a token is signed with one matching set of credentials
"""

import base64
import datetime as dt
import itertools
import urllib.parse

from botocore.credentials import RefreshableCredentials

from aws_bedrock_token_generator import BedrockTokenGenerator


def test_never_mixes_old_and_new_credentials():
    numbers = itertools.count(1)

    def refresh():
        # A one-minute lifetime is inside botocore's refresh window, so every read refreshes.
        n = next(numbers)
        expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=60)
        return {
            "access_key": f"AK{n}",
            "secret_key": f"SK{n}",
            "token": f"ST{n}",
            "expiry_time": expires.isoformat(),
        }

    credentials = RefreshableCredentials.create_from_metadata(refresh(), refresh, "test")
    token = BedrockTokenGenerator().get_token(credentials, "us-east-1")

    url = base64.b64decode(token[len("bedrock-api-key-") :]).decode()
    query = dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))
    access_key_number = query["X-Amz-Credential"].split("/")[0][2:]
    session_token_number = query["X-Amz-Security-Token"][2:]
    assert access_key_number == session_token_number
