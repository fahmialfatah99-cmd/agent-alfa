"""Harness package untuk tes hermetic ALFA OS.

Exports:
- ptb_app: TestApplication, build_test_application
- discord_client: FakeDiscordClient, FakeChannel, FakeMessage, FakeInteraction, fixtures
- fake_llm: DeterministicLLM, RecordingBackend, ReplayBackend, FakeBackend, fixtures
- worker_pool: FakeTaskGroup, SequentialTaskGroup, patch_parallel_task_group

Submodul diekspor secara lazy agar `pytest_plugins` di `tests/conftest.py`
dapat memuat dan melakukan assertion-rewrite tiap plugin tanpa warning
"Module already imported so cannot be rewritten".
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORT_MAP: dict[str, str] = {
    # ptb_app
    "TestApplication": "tests.harness.ptb_app",
    "build_test_application": "tests.harness.ptb_app",
    # discord_client
    "FakeDiscordClient": "tests.harness.discord_client",
    "FakeUser": "tests.harness.discord_client",
    "FakeGuild": "tests.harness.discord_client",
    "FakeChannel": "tests.harness.discord_client",
    "FakeMessage": "tests.harness.discord_client",
    "FakeInteraction": "tests.harness.discord_client",
    "FakeCommandTree": "tests.harness.discord_client",
    # fake_llm
    "DeterministicLLM": "tests.harness.fake_llm",
    "LLMRequest": "tests.harness.fake_llm",
    "LLMResponse": "tests.harness.fake_llm",
    "RecordingBackend": "tests.harness.fake_llm",
    "ReplayBackend": "tests.harness.fake_llm",
    "FakeBackend": "tests.harness.fake_llm",
    "LLMMode": "tests.harness.fake_llm",
    "llm_mode": "tests.harness.fake_llm",
    "get_fixture_path": "tests.harness.fake_llm",
    "patch_llm_module": "tests.harness.fake_llm",
    # worker_pool
    "FakeTaskGroup": "tests.harness.worker_pool",
    "SequentialTaskGroup": "tests.harness.worker_pool",
    "TaskRecord": "tests.harness.worker_pool",
    "fake_task_group": "tests.harness.worker_pool",
    "sequential_task_group": "tests.harness.worker_pool",
    "patch_parallel_task_group": "tests.harness.worker_pool",
}

__all__ = list(_EXPORT_MAP)


def __getattr__(name: str) -> Any:
    mod_path = _EXPORT_MAP.get(name)
    if mod_path is None:
        raise AttributeError(name)
    mod = import_module(mod_path)
    value = getattr(mod, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
