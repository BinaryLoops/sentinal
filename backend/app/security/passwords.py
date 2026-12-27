"""Password strength policy enforced whenever a password is set or changed."""

from __future__ import annotations

import re

from app.core.config import get_settings

BCRYPT_MAX_BYTES = 72

COMMON_PASSWORDS = {
    "password", "password1", "password123", "passw0rd", "p@ssw0rd", "p@ssword1", "qwerty",
    "qwerty123", "abc123", "letmein", "welcome", "welcome1", "admin", "admin123", "administrator",
    "changeme", "iloveyou", "monkey", "dragon", "football", "sunshine", "princess", "trustno1",
    "sentinel", "sentinel123", "sentinel123!", "winter2024", "summer2024", "spring2024",
}


class PasswordPolicyError(ValueError):
    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def _character_classes(password: str) -> int:
    classes = 0
    if re.search(r"[a-z]", password):
        classes += 1
    if re.search(r"[A-Z]", password):
        classes += 1
    if re.search(r"\d", password):
        classes += 1
    if re.search(r"[^A-Za-z0-9\s]", password):
        classes += 1
    return classes


def password_problems(password: str, *, email: str | None = None, full_name: str | None = None) -> list[str]:
    settings = get_settings()
    problems: list[str] = []
    if len(password) < settings.password_min_length:
        problems.append(f"Password must be at least {settings.password_min_length} characters long")
    if len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        problems.append(f"Password must be at most {BCRYPT_MAX_BYTES} bytes")
    if password != password.strip():
        problems.append("Password must not start or end with whitespace")
    if _character_classes(password) < 3:
        problems.append("Password must combine at least three of: lowercase letters, uppercase letters, digits, symbols")
    lowered = password.lower()
    if lowered in COMMON_PASSWORDS or any(word in lowered for word in ("password", "123456", "qwerty")):
        problems.append("Password is too common or predictable")
    if re.search(r"(.)\1{2,}", password):
        problems.append("Password must not repeat the same character three or more times in a row")
    if email:
        local = email.strip().lower().split("@", 1)[0]
        if len(local) >= 3 and local in lowered:
            problems.append("Password must not contain the user's email address")
    if full_name:
        for part in re.split(r"[\s._-]+", full_name.strip().lower()):
            if len(part) >= 3 and part in lowered:
                problems.append("Password must not contain the user's name")
                break
    return problems


def validate_password(password: str, *, email: str | None = None, full_name: str | None = None) -> None:
    problems = password_problems(password, email=email, full_name=full_name)
    if problems:
        raise PasswordPolicyError(problems)
