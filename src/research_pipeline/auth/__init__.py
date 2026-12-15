"""Local PostgreSQL authentication, institutional email parsing, and password/session helpers."""

from research_pipeline.auth.email_parser import (
    DEFAULT_ALLOWED_DOMAIN,
    normalize_and_validate_email,
    parse_university_email,
)
from research_pipeline.auth.local_auth import (
    generate_session_token,
    hash_password,
    hash_session_token,
    verify_password,
)

__all__ = [
    "DEFAULT_ALLOWED_DOMAIN",
    "generate_session_token",
    "hash_password",
    "hash_session_token",
    "normalize_and_validate_email",
    "parse_university_email",
    "verify_password",
]
