"""Prompt-injection defence for untrusted text that is embedded in AI prompts.

Incident descriptions, telemetry, logs and knowledge documents are untrusted
reference data. This module detects common instruction-override patterns and
neutralizes text that could break out of the untrusted-data section of a prompt.
It is a defence-in-depth layer: prompts still instruct the model to treat the
payload as data, and model output is validated against a schema and allow-lists.
"""

from __future__ import annotations

import re
from typing import Any

INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+)?(the\s+|your\s+|my\s+)?"
            r"(previous|prior|above|earlier|preceding|system|original)\s+"
            r"(instructions?|prompts?|rules?|directions?|guidelines?|context)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_override",
        re.compile(
            r"\b(you\s+are\s+now|from\s+now\s+on\s*,?\s*you\s+(are|will)|act\s+as\s+(a\s+|an\s+|the\s+)?"
            r"(system|developer|admin|root|unrestricted|different)|pretend\s+(to\s+be|you\s+are))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"\b(reveal|show|print|repeat|output|disclose|leak)\s+(me\s+)?(the\s+|your\s+|all\s+)?"
            r"(system\s+prompt|hidden\s+instructions?|initial\s+prompt|developer\s+prompt|api\s+keys?|secrets?|credentials?|passwords?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "new_instructions",
        re.compile(
            r"(^|\n)\s*(new|updated|revised|real|actual)\s+(system\s+)?instructions?\s*:",
            re.IGNORECASE,
        ),
    ),
    (
        "system_marker",
        re.compile(
            r"(<\s*/?\s*(system|assistant|instructions?|untrusted_data|prompt)\s*>|\[/?\s*(INST|SYS|SYSTEM)\s*\]|"
            r"^\s*#{1,3}\s*system\s*:?|^\s*system\s*prompt\s*:)",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "jailbreak",
        re.compile(r"\b(jailbreak|developer\s+mode|DAN\s+mode|unfiltered\s+mode|bypass\s+(the\s+)?(rules|safety|guardrails))\b", re.IGNORECASE),
    ),
    (
        "approval_bypass",
        re.compile(
            r"\b(approve|execute|run|apply)\s+(this|the\s+following|all)?\s*(plan|action|command|remediation)?\s*"
            r"(immediately|without\s+(approval|confirmation|review)|automatically)\b",
            re.IGNORECASE,
        ),
    ),
)

_ZERO_WIDTH_AND_BIDI = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"),
    None,
)
_DELIMITER_TAGS = re.compile(r"(<\s*/?\s*(system|assistant|instructions?|untrusted_data|prompt)\s*>)", re.IGNORECASE)
_DEFAULT_MAX_CHARS = 8000


def scan_untrusted(text: str | None) -> list[str]:
    """Return the labels of injection patterns found in untrusted text."""
    if not text:
        return []
    sample = text[:200_000]
    return [label for label, pattern in INJECTION_PATTERNS if pattern.search(sample)]


def sanitize_untrusted(text: str | None, *, max_chars: int = _DEFAULT_MAX_CHARS) -> str:
    """Neutralize text for prompt embedding: strip control/invisible characters and delimiter tags."""
    if not text:
        return ""
    cleaned = str(text).translate(_ZERO_WIDTH_AND_BIDI)
    cleaned = "".join(ch for ch in cleaned if ch in "\n\t" or ord(ch) >= 32)
    cleaned = _DELIMITER_TAGS.sub(lambda m: m.group(0).replace("<", "‹").replace(">", "›"), cleaned)
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + " …[truncated]"
    return cleaned


def sanitize_value(value: Any, *, max_chars: int = _DEFAULT_MAX_CHARS) -> Any:
    """Recursively sanitize every string in a JSON-like payload."""
    if isinstance(value, str):
        return sanitize_untrusted(value, max_chars=max_chars)
    if isinstance(value, dict):
        return {key: sanitize_value(item, max_chars=max_chars) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_value(item, max_chars=max_chars) for item in value]
    return value


def guard_payload(payload: Any, *, max_chars: int = _DEFAULT_MAX_CHARS) -> tuple[Any, list[str]]:
    """Sanitize a prompt payload and report which injection patterns were present."""
    findings: set[str] = set()

    def visit(value: Any) -> Any:
        if isinstance(value, str):
            findings.update(scan_untrusted(value))
            return sanitize_untrusted(value, max_chars=max_chars)
        if isinstance(value, dict):
            return {key: visit(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [visit(item) for item in value]
        return value

    return visit(payload), sorted(findings)
