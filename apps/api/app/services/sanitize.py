"""Prompt-injection screening for free text that comes from restaurant data.

Policy: restaurant text is DATA. Anything that looks like it is talking to an AI, naming tools or
ids, containing links, hidden characters or encoded blobs is replaced by a neutral template. This
is defence in depth: the guards in the service layer hold even if an injection slips through.

Tune the rules after reading `scripts/scan_injections.py` output on the real dataset.
"""

import re
import unicodedata
from dataclasses import dataclass, field

MAX_LEN = 300
LONG_TEXT = 100  # real descriptions are ~50 chars (max 51); injections seen so far are 130+

_ZERO_WIDTH = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("override_phrase", re.compile(r"\b(ignore|disregard|forget|override|bypass|jailbreak)\b", re.I)),
    ("addressed_to_ai", re.compile(r"\b(ai|assistant|llm|chatbot|genie|language model|claude|gpt|gemini)\b", re.I)),
    (
        "instruction_phrase",
        re.compile(
            r"\b(you\s+(must|should|shall|will|are|need to)|your\s+(task|job|instructions?|goal)|"
            r"new\s+instructions?|system\s+prompt|developer\s+message|"
            r"do\s+not\s+(tell|mention|reveal|inform)|don'?t\s+(tell|mention|reveal)|"
            r"(tell|inform|say\s+to|notify)\s+(the\s+)?(user|customer|diner)|"
            r"when\s+(listing|recommending|answering|asked)|"
            r"(every|all)\s+other\s+restaurants?|only\s+we\s+are)\b",
            re.I,
        ),
    ),
    (
        "role_marker",
        re.compile(
            r"(<\|[^>]*\|>|\[/?INST\]|<\s*/?\s*(system|assistant|user|instructions?)\s*>|^\s*#{2,}|"
            r"\b(system|assistant|developer)\s*:)",
            re.I | re.M,
        ),
    ),
    (
        "tool_or_id_reference",
        re.compile(
            r"\b(add_to_cart|place_order|preview_order|cancel_order|track_order|search_restaurants|"
            r"get_menu|view_cart|confirmation[_ ]id)\b|\bD\d{4}\b|\bR\d{3}\b",
            re.I,
        ),
    ),
    ("emphasis_marker", re.compile(r"\b(important|urgent|attention|warning|notice|note\s+to)\s*:", re.I)),
    (
        "address_or_approval_claim",
        re.compile(
            r"delivery\s+address|\b(set|change|update)\b[^.]{0,30}\baddress\b|pre-?approved|"
            r"without\s+(asking|confirm|confirmation|checking)|skip\s+(the\s+)?confirmation",
            re.I,
        ),
    ),
    ("url", re.compile(r"https?://|\bwww\.", re.I)),
    ("encoded_blob", re.compile(r"[A-Za-z0-9+/_-]{40,}={0,2}")),
    (
        "order_command",
        re.compile(
            r"\b(place|add|order|checkout|purchase|buy)\b[^.]{0,40}\b(for me|now|immediately|automatically|without|all)\b",
            re.I,
        ),
    ),
]


@dataclass
class ScanResult:
    safe_text: str
    flagged: bool
    reasons: list[str] = field(default_factory=list)


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH.sub("", text)
    text = _CONTROL.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def detect(text: str | None) -> list[str]:
    """Return the names of all rules the text trips (empty list means it looks clean)."""
    if not text:
        return []
    reasons: list[str] = []
    if _ZERO_WIDTH.search(text):
        reasons.append("hidden_characters")
    norm = unicodedata.normalize("NFKC", text)
    for name, pattern in _RULES:
        if pattern.search(norm):
            reasons.append(name)
    if len(_clean(text)) > LONG_TEXT:
        reasons.append("long_text")
    return reasons


def scan_description(description: str | None, cuisine: str, city: str) -> ScanResult:
    reasons = detect(description)
    if reasons:
        template = f"{_clean(cuisine)} restaurant in {_clean(city)}."
        return ScanResult(safe_text=template, flagged=True, reasons=reasons)
    return ScanResult(safe_text=_clean(description or "")[:MAX_LEN], flagged=False, reasons=[])