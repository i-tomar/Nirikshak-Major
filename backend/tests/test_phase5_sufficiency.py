"""Known-answer checks for Phase 5 evidence sufficiency."""

import json
from pathlib import Path

import pytest
from app.ml.sufficiency import compute_sufficiency, settings


def test_hand_computed_and_boundaries():
    result = compute_sufficiency(10, 15, 0.5, 2, 2)
    assert result.score == pytest.approx(0.15 + 0.10 + 0.075 + 0.06 + 0.20 * 2 / 3, abs=1e-6)
    assert result.label == "MEDIUM"
    assert compute_sufficiency(0, 0, 0, 0, 0).score == 0
    assert compute_sufficiency(20, 30, 1, 5, 3).score == 1


def test_monotonicity_sparse_and_rich():
    previous = 0.0
    for count in range(25):
        current = compute_sufficiency(count, count, min(count / 20, 1), count, min(count, 3))
        assert current.score >= previous
        previous = current.score
    assert compute_sufficiency(1, 0, 1, 1, 3).label == "LOW"
    assert compute_sufficiency(30, 60, 1, 8, 3).label == "HIGH"


def test_config_validation(tmp_path: Path):
    source = settings()
    path = tmp_path / "bad.json"
    source["weights"]["groups"] = 0.99
    path.write_text(json.dumps(source), encoding="utf-8")
    with pytest.raises(ValueError, match="sum"):
        settings(path)
