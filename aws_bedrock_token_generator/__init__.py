"""
AWS Bedrock Token Generator

A lightweight library for generating short-term bearer tokens for AWS Bedrock API authentication.

This library provides the BedrockTokenGenerator class that can generate secure, time-limited
bearer tokens using AWS SigV4 signing.
Recommended usage:
    >>> from aws_bedrock_token_generator import provide_token
    >>> token = provide_token()
"""

import os
from datetime import timedelta
from typing import Callable, Optional

from botocore.credentials import CredentialProvider, Credentials
from botocore.session import Session

from ._credentials import CredentialResolver, DefaultCredentialResolver
from .token_generator import (TOKEN_DURATION, BedrockTokenGenerator,
                              _generate_token)

__version__ = "1.1.0"
__author__ = "Amazon Web Services"
__email__ = "aws-bedrock-token-generator@amazon.com"
__all__ = ["BedrockTokenGenerator", "get_token_provider", "provide_token"]

_default_credentials = DefaultCredentialResolver(lambda: Session().get_credentials())


def _require_region(region: Optional[str]) -> str:
    region = region or os.environ.get("AWS_REGION")
    if not region:
        raise ValueError("Region must be provided or set via the AWS_REGION environment variable.")
    return region


def _require_valid_expiry(expiry: timedelta) -> None:
    if (
        expiry.total_seconds() <= 0 or expiry.total_seconds() > TOKEN_DURATION
    ):  # 12 hours in seconds
        raise ValueError(
            "Token expiry must be greater than zero and less than or equal to 12 hours"
        )


def _sign(credentials: Optional[Credentials], region: str, expiry: timedelta) -> str:
    if credentials is None:
        raise RuntimeError(
            "No AWS credentials found. Check your environment or credential provider."
        )

    return _generate_token(credentials, region, int(expiry.total_seconds()))


def get_token_provider(
    region: Optional[str] = None,
    *,
    profile: Optional[str] = None,
    aws_credentials_provider: Optional[CredentialProvider] = None,
    expiry: timedelta = timedelta(hours=12),
) -> Callable[[], str]:
    """
    Create a reusable function that returns a new token each time it is called.

    Create it once and call it before every request. Credentials that refresh themselves are
    resolved on the first call and reused. botocore refreshes them before they expire, so a token
    is always signed with current credentials. Signing is local. The function is thread-safe.

    Use each token straight away and don't store it. A token stops working when the credentials
    that signed it expire, which can be a few minutes after it was created.

    Args:
        region: AWS region to use. If not provided, falls back to the `AWS_REGION` environment variable,
            then to `AWS_DEFAULT_REGION`, then to the region of the AWS profile.
        profile: AWS profile to take credentials and region from. If not provided, the default AWS
            credential chain and profile are used.
        aws_credentials_provider: Optional credential provider. Cannot be combined with `profile`.
        expiry: Expiry duration for each token. Must be greater than 0 seconds and less than or equal to 12 hours.

    Returns:
        A function without arguments that returns a bearer token string. It raises RuntimeError
        if no AWS credentials are found, and passes on botocore's exceptions, for example
        ProfileNotFound for an unknown profile or an error from a failed credential refresh.

    Raises:
        ValueError: If region is missing, expiry is invalid, or both profile and
            aws_credentials_provider are given.
        botocore.exceptions.ProfileNotFound: If the region has to come from the AWS profile and
            that profile does not exist.

    Example:
        >>> token_provider = get_token_provider(region="us-east-1")
        >>> token = token_provider()
    """
    _require_valid_expiry(expiry)
    if profile and aws_credentials_provider:
        raise ValueError("Provide either profile or aws_credentials_provider, not both.")
    region = (
        region
        or os.environ.get("AWS_REGION")
        or Session(profile=profile).get_config_variable("region")
    )
    if not region:
        raise ValueError(
            "Region must be provided, or set via AWS_REGION, AWS_DEFAULT_REGION or the AWS profile."
        )

    if aws_credentials_provider:
        resolver = CredentialResolver(aws_credentials_provider.load)
    else:
        resolver = CredentialResolver(lambda: Session(profile=profile).get_credentials())

    def provide() -> str:
        return _sign(resolver.resolve(), region, expiry)

    return provide


def provide_token(
    region: Optional[str] = None,
    aws_credentials_provider: Optional[CredentialProvider] = None,
    expiry: timedelta = timedelta(hours=12),
) -> str:
    """
    Generate a short-lived AWS Bedrock bearer token.

    Each call signs a new token. Credentials from the default chain that refresh themselves are
    reused for up to 5 minutes, unless an AWS environment variable changes.

    Args:
        region: AWS region to use. If not provided, falls back to the `AWS_REGION` environment variable.
        aws_credentials_provider: Optional credential provider. If not provided, the default AWS credential chain is used.
        expiry: Expiry duration for the token. Must be greater than 0 seconds and less than or equal to 12 hours.

    Returns:
        A bearer token string.

    Raises:
        ValueError: If region is missing or expiry is invalid.
        RuntimeError: If no valid AWS credentials are found.
    """
    region = _require_region(region)
    _require_valid_expiry(expiry)

    if aws_credentials_provider:
        credentials = aws_credentials_provider.load()
    else:
        credentials = _default_credentials.resolve()
    return _sign(credentials, region, expiry)
