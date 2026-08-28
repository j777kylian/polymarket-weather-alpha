"""Postmortem production-source guard: Phase4/Phase45 paths must match archival base."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_PRODUCTION_SOURCE_PATHS = (
    "src/weather_alpha/phase4/corpus.py",
    "src/weather_alpha/phase45/probabilization.py",
    "src/weather_alpha/phase45/rows.py",
    "src/weather_alpha/phase45/validation.py",
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _git_show(rev: str, path: str) -> str:
    result = subprocess.run(
        ["git", "show", f"{rev}:{path}"],
        cwd=_REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


@pytest.mark.parametrize("relative_path", _PRODUCTION_SOURCE_PATHS)
def test_postmortem_production_source_matches_archival_base(relative_path: str) -> None:
    archival = _git_show("HEAD", relative_path)
    current = (_REPO_ROOT / relative_path).read_text(encoding="utf-8")
    assert current == archival, (
        f"{relative_path} must match archival base (git HEAD); "
        "postmortem-only logic belongs under src/weather_alpha/postmortem/"
    )


def test_postmortem_modules_import_test_features_from_postmortem_adapter_only() -> None:
    adapter_root = _REPO_ROOT / "src" / "weather_alpha" / "postmortem"
    forbidden_on_phase45_rows = (
        "build_phase45_test_feature_rows_from_frozen_baseline",
        "Phase45TestFeatureRow",
        "apply_selected_policy_to_test_features",
        "with_test_feature_probability",
    )
    for path in adapter_root.rglob("*.py"):
        if path.name in {
            "phase45_test_features.py",
            "phase45_projection.py",
            "phase4_corpus_adapter.py",
        }:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped.startswith("from weather_alpha.phase45.rows import"):
                continue
            for token in forbidden_on_phase45_rows:
                assert token not in stripped, (
                    f"{path.relative_to(_REPO_ROOT)} must not import {token!r} from "
                    "weather_alpha.phase45.rows; use postmortem adapters"
                )
            assert "bind_settlement_labels" not in stripped
