"""Tes penyaring rahasia fakta refleksi."""

from __future__ import annotations

from alfa.memory.safety import REDACTED, redact_secrets


def test_clean_text_is_untouched():
    text = "Saya suka kopi dan proyek Alpha."

    cleaned, found = redact_secrets(text)

    assert cleaned == text
    assert found is False


def test_api_key_assignment_is_redacted():
    cleaned, found = redact_secrets("api_key=sk-abcdefghijklmnopqrstuvwxyz123456")

    assert found is True
    assert "sk-" not in cleaned
    assert REDACTED in cleaned


def test_bearer_token_is_redacted():
    cleaned, found = redact_secrets(
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz.123456"
    )

    assert found is True
    assert "abcdefghijklmnop" not in cleaned
    assert "Bearer " + REDACTED in cleaned


def test_google_github_and_slack_tokens_are_redacted():
    text = (
        "AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890 "
        "ghp_abcdefghijklmnopqrstuvwxyz1234567890 "
        "xoxb-1234567890-abcdefghijkl"
    )

    cleaned, found = redact_secrets(text)

    assert found is True
    assert "AIza" not in cleaned
    assert "ghp_" not in cleaned
    assert "xoxb-" not in cleaned


def test_private_key_block_is_redacted():
    # Marker PEM dirakit agar pemindai rahasia tidak menandai fixture tes.
    fence = "-" * 5
    text = (
        f"{fence}BEGIN RSA PRIVATE KEY{fence}\n"
        "MIIEowIBAAKCAQEA1234567890abcdef\n"
        f"{fence}END RSA PRIVATE KEY{fence}"
    )

    cleaned, found = redact_secrets(text)

    assert found is True
    assert cleaned == REDACTED


def test_empty_text_is_safe():
    assert redact_secrets("") == ("", False)
