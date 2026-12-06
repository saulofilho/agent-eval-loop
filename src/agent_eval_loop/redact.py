"""Removes personal data and secrets before anything is stored.

Each match becomes a marker ([EMAIL], [CPF], [CNPJ], [CARD], [SECRET]).
CPF and CNPJ (Brazilian tax IDs) and card numbers are replaced only when their
check digits are valid, so ordinary numbers (order numbers, IDs, amounts) stay.
"""

from __future__ import annotations

import re
from typing import Any

# Local part capped at 64 chars (RFC 5321) and anchored, so long text stays linear.
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,}")
CPF = re.compile(r"(?<![\d.])\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?![\d])")
CNPJ = re.compile(r"(?<![\d.])\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}(?![\d])")
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
SECRETS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),                 # OpenAI / Anthropic (sk-ant-…)
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                     # AWS access key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),           # GitHub
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),           # Slack
    re.compile(r"\bovr_[A-Za-z0-9_-]{8,}"),                  # Overmind and similar
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),  # JWT
]
# Whole field name (or ending in _x / -x): "access_token" matches, "max_tokens" does not.
SECRET_KEYS = re.compile(
    r"^(?:.*[_-])?(?:password|passwd|senha|secret|token|api[_-]?key|authorization"
    r"|cookie|credentials?)$",
    re.IGNORECASE,
)


def _digits(s: str) -> list[int]:
    return [int(c) for c in s if c.isdigit()]


def _cpf_ok(s: str) -> bool:
    d = _digits(s)
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for n in (9, 10):
        total = sum(d[i] * (n + 1 - i) for i in range(n))
        if (total * 10 % 11) % 10 != d[n]:
            return False
    return True


def _cnpj_ok(s: str) -> bool:
    d = _digits(s)
    if len(d) != 14 or len(set(d)) == 1:
        return False
    for n, weights in ((12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]),
                       (13, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])):
        rest = sum(a * b for a, b in zip(d, weights)) % 11
        if (0 if rest < 2 else 11 - rest) != d[n]:
            return False
    return True


def _luhn_ok(s: str) -> bool:
    d = _digits(s)
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(d)):
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _checked(pattern: re.Pattern, ok, label: str, text: str) -> str:
    return pattern.sub(lambda m: label if ok(m.group()) else m.group(), text)


def redact_text(text: str) -> str:
    for pattern in SECRETS:
        text = pattern.sub("[SECRET]", text)
    text = EMAIL.sub("[EMAIL]", text)
    text = _checked(CNPJ, _cnpj_ok, "[CNPJ]", text)
    text = _checked(CPF, _cpf_ok, "[CPF]", text)
    text = _checked(CARD, _luhn_ok, "[CARD]", text)
    return text


def redact(value: Any) -> Any:
    """Applies redact_text to every string inside a JSON value (dict, list, str)."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and SECRET_KEYS.match(k) and isinstance(v, str):
                out[k] = "[SECRET]"
            else:
                out[k] = redact(v)
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value
