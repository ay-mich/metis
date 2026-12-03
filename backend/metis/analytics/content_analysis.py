"""Deterministic, privacy-safe analysis helpers for opt-in content captures.

These functions classify developer prompt intent, detect code/stack-trace
context, compute length buckets, normalize fingerprints for retry/duplicate
detection, and check for credential/secret patterns (boolean only — matched
strings are never returned or stored).
"""
from __future__ import annotations

import hashlib
import re

INTENT_LABELS: dict[str, str] = {
    "debugging": "Debugging & Errors",
    "testing": "Testing & QA",
    "refactoring": "Refactoring & Cleanup",
    "review_plan": "Review & Planning",
    "explanation": "Explanation & Q&A",
    "generation": "Code Generation",
    "other": "General / Other",
}

_INTENT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "debugging",
        re.compile(
            r"(?:"
            r"\berror\b|\bexception\b|\btraceback\b|stack\s*trace|\bbug\b|\bfailing\b|"
            r"\bcrash(?:ing|ed)?\b|\bbroken\b|fix\s+(?:this|the|that|it|my)\b|"
            r"\btypeerror\b|\breferenceerror\b|\bsyntaxerror\b|\bkeyerror\b|"
            r"\bundefined\b|\b(?:500|404|403|401)\b|\bdebug(?:ging)?\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "testing",
        re.compile(
            r"(?:"
            r"\bpytest\b|\bvitest\b|\bjest\b|\bunit\s*test(?:s|ing)?\b|"
            r"\bintegration\s*test(?:s|ing)?\b|\b(?:write|add)\s+tests?\b|"
            r"\btest\s*case(?:s)?\b|\bmock(?:ing)?\b|\bassertion(?:s)?\b|"
            r"\bcoverage\b|\bspec\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "refactoring",
        re.compile(
            r"(?:"
            r"\brefactor(?:ing)?\b|\brename\b|\bextract\b|\bsimplify\b|"
            r"\bclean\s*up\b|\bcleanup\b|\boptimize\b|\bdeduplicate\b|"
            r"\bmigrate\b|\bupgrade\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "review_plan",
        re.compile(
            r"(?:"
            r"\breview\b|\baudit\b|\bplan\b|\barchitecture\b|\bdesign\b|"
            r"\bcompare\b|\bpull\s+request\b|\bpr\b|\bdiff\b|\bfeedback\b|\bcritique\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "explanation",
        re.compile(
            r"(?:"
            r"\bexplain\b|\bhow\s+does\b|\bwhat\s+is\b|\bwhy\s+does\b|"
            r"\bsummarize\b|\bwalk\s+me\s+through\b|\bdocument\b|\breadme\b|\bdocstring\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "generation",
        re.compile(
            r"(?:"
            r"\bimplement\b|\bcreate\b|\badd\b|\bbuild\b|\bwrite\b|\bgenerate\b|"
            r"\bscaffold\b|\bnew\s+feature\b|\bendpoint\b|\bcomponent\b"
            r")",
            re.IGNORECASE,
        ),
    ),
)

_CODE_CONTEXT_RE = re.compile(
    r"(?:"
    r"```|"
    r"Traceback \(most recent call last\)|"
    r"^\s*at\s+.*?\([^)]+:\d+:\d+\)|"
    r"^\s*(?:async\s+def|def|class|import|from\s+\S+\s+import|function|const|let|export\s+(?:default\s+)?(?:function|class|const)|SELECT\s+.+\s+FROM)\b"
    r")",
    re.MULTILINE,
)

# Boolean-only secret detection. Never return or log matched groups.
_SENSITIVE_PATTERN_RE = re.compile(
    r"(?:"
    r"\bsk-[A-Za-z0-9_-]{20,}\b|"
    r"\bghp_[A-Za-z0-9]{20,}\b|"
    r"\bAKIA[0-9A-Z]{16}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\bmts_[A-Za-z0-9_-]{16,}\b|"
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b|"
    r"\bAIza[0-9A-Za-z_-]{30,}\b"
    r")"
)

LENGTH_BUCKETS: tuple[tuple[str, str, int, int | None], ...] = (
    ("short", "Short (<200)", 0, 200),
    ("medium", "Medium (200–1k)", 200, 1000),
    ("long", "Long (1k–4k)", 1000, 4000),
    ("very_long", "Very Long (4k+)", 4000, None),
)


def classify_prompt_intent(text: str | None) -> str:
    """Return a canonical prompt intent key for the given text."""
    if not text or not text.strip():
        return "other"
    sample = text[:2000]
    for intent, pattern in _INTENT_RULES:
        if pattern.search(sample):
            return intent
    return "other"


def has_code_context(text: str | None) -> bool:
    """Return True if text appears to contain code blocks, stack traces, or code syntax."""
    if not text or not text.strip():
        return False
    return bool(_CODE_CONTEXT_RE.search(text[:4000]))


def detect_sensitive_patterns(text: str | None) -> bool:
    """Return True if text matches a known API key or private-key pattern.

    Security invariant: callers must never return, persist, or log the matched text.
    """
    if not text:
        return False
    return bool(_SENSITIVE_PATTERN_RE.search(text[:8000]))


def prompt_length_bucket(char_len: int) -> str:
    """Map a prompt character length into a standardized bucket ID."""
    safe_len = max(0, int(char_len))
    for bucket_id, _label, min_chars, max_chars in LENGTH_BUCKETS:
        if safe_len >= min_chars and (max_chars is None or safe_len < max_chars):
            return bucket_id
    return "very_long"


def normalize_prompt_fingerprint(text: str | None) -> str | None:
    """Return a short hash fingerprint for duplicate/retry prompt detection."""
    if not text:
        return None
    normalized = " ".join(text.lower().split()).strip()
    if len(normalized) < 12:
        return None
    return hashlib.sha256(normalized[:512].encode("utf-8")).hexdigest()[:16]
