"""Shared fixtures: synthetic bags are generated once per test session into a temp dir."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_fixtures


@pytest.fixture(scope="session")
def fx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Directory holding every generated fixture bag."""
    dest = tmp_path_factory.mktemp("fixtures") / "generated"
    generate_fixtures.main(dest)
    return dest


@pytest.fixture(scope="session")
def gen():
    """The fixture generator module (for expected constants)."""
    return generate_fixtures
