"""Shared test setup."""

from __future__ import annotations

import os
import shutil
import tempfile

# Tests that run a whole research cycle write its CSV/PDF exports (and the
# autopilot digest) to settings.export_dir. Point it at a throwaway folder
# before anything reads the settings, so tests never add files next to the
# real nightly reports in ./exports.
_EXPORT_DIR = tempfile.mkdtemp(prefix="quant-agent-test-exports-")
os.environ["EXPORT_DIR"] = _EXPORT_DIR

import pytest  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _no_enrolled_rules(monkeypatch, tmp_path_factory):
    """Keep tests off the rules really enrolled in docs/forward.

    Once a rule's tracking has started, a test that runs the nightly hook would
    otherwise download prices for its whole universe.
    """
    from app.services import forward_tracking

    monkeypatch.setattr(forward_tracking, "FORWARD_DIR", tmp_path_factory.mktemp("forward"))


def pytest_unconfigure(config) -> None:  # noqa: ANN001
    shutil.rmtree(_EXPORT_DIR, ignore_errors=True)
