"""Pytest configuration for backend test isolation."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _disable_test_example_seeding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEED_TEST_EXAMPLES", "false")
