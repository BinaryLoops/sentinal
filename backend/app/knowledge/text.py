"""Text normalisation, tokenisation, language detection and entity extraction."""

from __future__ import annotations

import hashlib
import re
import unicodedata

ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9:-]*(?:\s[^<>]*)?/?>")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_.\-/#]*")
ERROR_CODE_RE = re.compile(
    r"\b(?:[45]\d\d|E[A-Z]{3,}|OOMKilled|CrashLoopBackOff|ImagePullBackOff|ErrImagePull|"
    r"ECONN[A-Z]+|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|EPERM|ENOSPC|SIGKILL|SIGSEGV)\b"
)
QUOTED_RE = re.compile(r"[\"“”']([^\"“”']{3,80})[\"“”']")

STOPWORDS = frozenset(
    """
    a an and are as at be been being but by can could did do does doing for from had has have having
    he her here hers him his how i if in into is it its itself just me more most my no nor not of off
    on once only or other our out over own same she should so some such than that the their theirs
    them then there these they this those through to too under until up very was we were what when
    where which while who whom why will with would you your yours
    der die das und ist ein eine einer eines mit von zu den dem des im auf fur für nicht oder auch
    le la les et est un une des du en pour dans que qui avec pas sur au aux
    el los las y es un una de del en para por que con no se al lo como
    """.split()
)

# Operational synonym groups: tokens in a group share a semantic feature so a query using one
# term can find a document written with another. Extend as domain vocabulary grows.
SYNONYM_GROUPS: dict[str, tuple[str, ...]] = {
    "oom": ("oom", "oomkilled", "out of memory", "memory", "heap", "leak", "allocation", "exhaustion"),
    "cpu": ("cpu", "processor", "throttling", "saturation", "load", "loadaverage", "busy"),
    "disk": ("disk", "storage", "filesystem", "inode", "volume", "space", "full"),
    "latency": ("latency", "slow", "sluggish", "delay", "timeout", "timedout", "p99", "response", "slowdown"),
    "errors": ("error", "errors", "5xx", "500", "502", "503", "504", "exception", "crash", "failures", "failing", "failed", "fault"),
    "connectivity": ("connection", "refused", "unreachable", "dns", "network", "packet", "reset", "timeout", "reachability"),
    "database": ("database", "postgres", "postgresql", "pool", "replication", "deadlock", "query", "queries", "lock", "connection"),
    "deploy": ("deployment", "deploy", "release", "rollout", "rollback", "change", "config", "configuration"),
    "tls": ("certificate", "cert", "tls", "ssl", "expired", "expiry", "handshake"),
    "queue": ("queue", "backlog", "consumer", "lag", "kafka", "rabbitmq", "worker", "processing"),
    "auth": ("authentication", "auth", "login", "401", "403", "token", "unauthorized", "forbidden", "credentials"),
    "availability": ("down", "unavailable", "outage", "unreachable", "healthcheck", "probe", "outage", "unhealthy"),
    "restart": ("restart", "reboot", "crashloopbackoff", "oomkilled", "killed", "exit", "crashloop", "recovery"),
}

_WORD_TO_GROUPS: dict[str, list[str]] = {}
for _group, _terms in SYNONYM_GROUPS.items():
    for _term in _terms:
        for _word in _term.split():
            _WORD_TO_GROUPS.setdefault(_word, []).append(_group)


def normalize_text(raw: str) -> str:
    """Normalise extracted or pasted text into the stored plain-text form."""
    if not raw:
        return ""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFKC", text)
    text = ZERO_WIDTH_RE.sub("", text)
    text = SCRIPT_STYLE_RE.sub(" ", text)
    text = HTML_COMMENT_RE.sub(" ", text)
    text = HTML_TAG_RE.sub(" ", text)
    text = CONTROL_RE.sub("", text)
    text = text.replace("\u00a0", " ")
    text = text.replace("\t", "    ")
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ ]{3,}", "  ", text)
    return text.strip()


def content_checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for match in TOKEN_RE.findall(text.lower()):
        token = match.strip("._-/#")
        if len(token) < 2:
            continue
        tokens.append(token)
        for part in re.split(r"[._\-/#]+", token):
            if len(part) >= 2 and part != token:
                tokens.append(part)
    return tokens


def content_tokens(text: str) -> list[str]:
    """Tokens that carry meaning: stop-words removed."""
    return [token for token in tokenize(text) if token not in STOPWORDS]


def expand_terms(text: str) -> list[str]:
    """Tokens plus synonym-group features for the hashing embedder."""
    features: list[str] = []
    lower = text.lower()
    for token in tokenize(lower):
        features.append(f"w:{token}")
        for group in _WORD_TO_GROUPS.get(token, ()):
            features.append(f"syn:{group}")
    for phrase, group in (("out of memory", "oom"), ("connection refused", "connectivity"), ("timed out", "latency"), ("health check", "availability")):
        if phrase in lower:
            features.append(f"syn:{group}")
    return features


def detect_language(text: str) -> str:
    sample = text[:4000].lower()
    words = set(re.findall(r"[a-zà-ÿ]+", sample))
    if not words:
        return "unknown"
    scores = {
        "en": len(words & {"the", "and", "is", "to", "of", "in", "for", "with", "on", "that", "this", "are", "be", "if"}),
        "de": len(words & {"der", "die", "das", "und", "ist", "mit", "von", "zu", "den", "dem", "nicht", "ein", "eine", "für"}),
        "fr": len(words & {"le", "la", "les", "et", "est", "un", "une", "des", "du", "en", "pour", "dans", "que", "qui"}),
        "es": len(words & {"el", "los", "las", "y", "es", "un", "una", "de", "del", "en", "para", "por", "que", "con"}),
    }
    best, best_score = max(scores.items(), key=lambda item: item[1])
    if best_score >= 2:
        return best
    if best_score == 1 and sum(1 for score in scores.values() if score == 1) == 1:
        return best
    return "unknown"


def extract_entities(text: str) -> list[str]:
    """Extract weighted entity terms (error codes, quoted phrases, content tokens)."""
    entities: dict[str, float] = {}
    for match in ERROR_CODE_RE.findall(text):
        entities[match.lower()] = 1.5
    for match in QUOTED_RE.findall(text):
        phrase = match.strip().lower()
        if len(phrase) >= 3:
            entities[phrase] = 1.6
    for token in content_tokens(text):
        entities.setdefault(token, 1.0)
    return list(entities.keys())


def weighted_entities(text: str, extra_terms: list[str] | None = None) -> dict[str, float]:
    entities: dict[str, float] = {}
    for match in ERROR_CODE_RE.findall(text):
        entities[match.lower()] = 1.5
    for match in QUOTED_RE.findall(text):
        phrase = match.strip().lower()
        if len(phrase) >= 3:
            entities[phrase] = 1.6
    for token in content_tokens(text):
        entities.setdefault(token, 1.0)
    for term in extra_terms or []:
        clean = term.strip().lower()
        if len(clean) >= 2:
            entities[clean] = max(entities.get(clean, 0.0), 1.2)
    return entities


def token_count(text: str) -> int:
    return len(TOKEN_RE.findall(text))


def make_snippet(text: str, query_terms: list[str], max_chars: int = 600) -> str:
    """Return a window of text around the best-matching query term."""
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= max_chars:
        return clean
    lower = clean.lower()
    best_pos = -1
    for term in sorted(query_terms, key=len, reverse=True):
        if len(term) < 3:
            continue
        pos = lower.find(term)
        if pos != -1 and (best_pos == -1 or pos < best_pos):
            best_pos = pos
    if best_pos == -1:
        return clean[:max_chars].rstrip() + "…"
    start = max(0, best_pos - max_chars // 3)
    end = min(len(clean), start + max_chars)
    start = max(0, end - max_chars)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"
