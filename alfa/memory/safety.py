"""Penyaring rahasia sederhana untuk fakta hasil refleksi (RFC-003 §6.8).

Tujuan utama bukan klasifikasi sempurna, melainkan mencegah pola kredensial
yang jelas (API key/token/private key) ikut tersimpan ke memori jangka
panjang. Teks yang terdeteksi diredaksi dan ditandai agar pemanggil dapat
menaikkan ``sensitivity``.
"""

from __future__ import annotations

import re

REDACTED = "[REDACTED]"

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|"
    r"password|passwd|pwd)\s*[:=]\s*[\"']?([^\s\"',;]{6,})"
)
_BEARER = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/-]{12,}=*")
_SK = re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}\b")
_GOOGLE = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")
_GITHUB = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")
_SLACK = re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")


def _mask_assignment(match: re.Match[str]) -> str:
    return f"{match.group(1)}={REDACTED}"


def _mask_bearer(match: re.Match[str]) -> str:
    return f"{match.group(1)} {REDACTED}"


def _mask_secret(_match: re.Match[str]) -> str:
    return REDACTED


def redact_secrets(text: str) -> tuple[str, bool]:
    """Redaksi pola kredensial; return ``(teks_bersih, terdeteksi)``."""
    cleaned = str(text or "")
    found = False

    for pattern, replacer in (
        (_PRIVATE_KEY, None),
        (_ASSIGNMENT, _mask_assignment),
        (_BEARER, _mask_bearer),
        (_SK, None),
        (_GOOGLE, None),
        (_GITHUB, None),
        (_SLACK, None),
    ):
        replacement = replacer or _mask_secret
        cleaned, count = pattern.subn(replacement, cleaned)
        if count:
            found = True

    return cleaned, found
