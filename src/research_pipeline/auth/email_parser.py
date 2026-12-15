"""XYZ University email parser and @xyzuniversity.edu.in domain validation."""

from __future__ import annotations

import re
from typing import Any

DEFAULT_ALLOWED_DOMAIN = "xyzuniversity.edu.in"

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_YEAR_4_RE = re.compile(r"(?:^|[^0-9])(20[1-3][0-9])(?:$|[^0-9])")
_TRAILING_2DIGIT_YEAR_RE = re.compile(r"^([a-z]+?)(2[0-9]|3[0-5])$")
_ROLL_TOKEN_RE = re.compile(
    r"^(?:\d{2,4}[a-z]{1,12}\d*|[a-z]{1,6}\d{2,6}|\d{4,})$",
    re.IGNORECASE,
)

_DEPT_ALIASES: dict[str, str] = {
    "cs": "CSE",
    "cse": "CSE",
    "ai": "CSE",
    "eai": "CSE",
    "aiml": "CSE",
    "ml": "CSE",
    "se": "CSE",
    "ds": "DMW",
    "dmw": "DMW",
    "data": "DMW",
    "it": "CSE",
    "cyb": "CYB",
    "sec": "CYB",
    "rob": "ROB",
    "robotics": "ROB",
    "me": "ROB",
    "mech": "ROB",
    "ec": "ECE",
    "ece": "ECE",
    "eee": "ECE",
    "iot": "ECE",
    "bio": "BIO",
    "bt": "BIO",
    "biotech": "BIO",
    "phy": "PHY",
    "math": "PHY",
    "eco": "ECO",
    "econ": "ECO",
    "fin": "ECO",
    "fintech": "ECO",
    "mba": "ECO",
    "bba": "ECO",
}
_HONORIFICS = {"dr", "prof", "mr", "ms", "mrs"}


def normalize_and_validate_email(
    raw_email: str,
    *,
    required_domain: str = DEFAULT_ALLOWED_DOMAIN,
) -> str:
    """Validate format and strictly require `@<required_domain>` institutional email."""
    email = (raw_email or "").strip().lower()
    if not email or not _EMAIL_RE.match(email) or email.count("@") != 1:
        raise ValueError("Please enter a valid email address.")
    _, domain = email.split("@", 1)
    expected = required_domain.strip().lower().lstrip("@")
    if domain != expected:
        raise ValueError(
            f"Only official @{expected} email addresses are allowed."
        )
    return email


def parse_university_email(
    raw_email: str,
    *,
    required_domain: str = DEFAULT_ALLOWED_DOMAIN,
    strict_domain: bool = True,
) -> dict[str, Any]:
    """Infer full name, university ID, role, department, and batch year from email."""
    cleaned = (raw_email or "").strip().lower()
    if strict_domain:
        cleaned = normalize_and_validate_email(cleaned, required_domain=required_domain)
    elif "@" not in cleaned:
        raise ValueError("Please enter a valid email address.")

    local_part, domain = cleaned.split("@", 1)
    expected = required_domain.strip().lower().lstrip("@")
    domain_valid = domain == expected

    # Strip Gmail-style "+tag" suffix if used during email aliases
    core_local = local_part.split("+", 1)[0]
    raw_tokens = [tok for tok in re.split(r"[._-]+", core_local) if tok]

    role = "student"
    department: str | None = None
    batch_year: int | None = None
    university_id = core_local
    name_parts: list[str] = []

    for tok in raw_tokens:
        low = tok.lower()

        if low in _HONORIFICS:
            if low in {"dr", "prof"}:
                role = "faculty"
            continue

        if low in {"faculty", "professor"}:
            role = "faculty"
            continue
        if low in {"researcher", "phd", "postdoc", "scholar"}:
            role = "researcher"
            continue
        if low in {"admin", "office", "library"}:
            role = "admin"
            continue

        # Extract 4-digit cohort year (e.g. 2024 or embedded 2024btechcs012)
        ym = _YEAR_4_RE.search(low)
        if ym and batch_year is None:
            batch_year = int(ym.group(1))
        elif re.fullmatch(r"2[0-9]", low) and batch_year is None:
            batch_year = 2000 + int(low)

        # Look for department abbreviations inside roll tokens or standalone tokens
        if low in _DEPT_ALIASES:
            if department is None:
                department = _DEPT_ALIASES[low]
            # Keep pure roll/dept indicators out of human name unless no other tokens exist
            if len(raw_tokens) > 1:
                continue
        else:
            for abbr, dept_code in _DEPT_ALIASES.items():
                if len(abbr) >= 2 and re.search(rf"(?:\d|^){re.escape(abbr)}(?:\d|$)", low):
                    department = department or dept_code
                    if not batch_year:
                        m2 = re.match(r"^(2[0-9]|3[0-5])", low) or re.search(r"(2[0-9]|3[0-5])$", low)
                        if m2:
                            batch_year = 2000 + int(m2.group(1))
                    break

        if _ROLL_TOKEN_RE.match(low):
            university_id = low.upper() if any(ch.isdigit() for ch in low) else core_local
            if any(ch.isdigit() for ch in low) and role == "student" and batch_year is None:
                m2 = re.match(r"^(2[0-9]|3[0-5])", low) or re.search(r"(2[0-9]|3[0-5])$", low)
                if m2:
                    batch_year = 2000 + int(m2.group(1))
            continue

        # Handle trailing digits on a name token like "sharma24" or "rahul2025"
        if m_year_suffix := re.match(r"^([a-z]+?)(20[1-3][0-9])$", low):
            name_word = m_year_suffix.group(1)
            batch_year = batch_year or int(m_year_suffix.group(2))
            if name_word:
                name_parts.append(name_word.capitalize())
            continue

        if m_two := _TRAILING_2DIGIT_YEAR_RE.match(low):
            name_word = m_two.group(1)
            batch_year = batch_year or (2000 + int(m_two.group(2)))
            if name_word:
                name_parts.append(name_word.capitalize())
            continue

        stripped = re.sub(r"\d+$", "", low)
        if stripped:
            name_parts.append(stripped.capitalize())

    if not name_parts:
        fallback = re.sub(r"\d+", "", core_local.replace(".", " ").replace("_", " ").replace("-", " ")).strip()
        name_parts = [w.capitalize() for w in fallback.split() if w] or ["XYZ Member"]

    first_name = name_parts[0]
    last_name = " ".join(name_parts[1:])
    full_name = " ".join(name_parts)

    return {
        "email": cleaned,
        "domain_valid": domain_valid,
        "required_domain": expected,
        "full_name": full_name,
        "first_name": first_name,
        "last_name": last_name,
        "university_id": university_id,
        "role": role,
        "department": department or "CSE",
        "batch_year": batch_year,
    }
