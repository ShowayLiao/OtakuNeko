"""Calibrated token estimation keeps the legacy default and tracks provider usage."""

import json

from harness_core.context.tokens import TokenEstimator


def test_default_estimator_remains_utf8_bytes() -> None:
    estimator = TokenEstimator()

    assert estimator.method == "utf8-bytes-v1"
    assert estimator.count("あ" * 10) == 30
    assert estimator.count("") == 0


def test_calibrated_estimator_uses_measured_characters_per_token() -> None:
    estimator = TokenEstimator.calibrated()

    assert estimator.method == "chars-calibrated-v2"
    assert estimator.margin_percent == 10
    assert estimator.count("a" * 400) == 100
    assert estimator.count("あ" * 100) == 75
    assert estimator.count("") == 0


def test_calibrated_estimator_lands_in_the_measured_ratio_band() -> None:
    estimator = TokenEstimator.calibrated()
    payload = {
        "endpoint": "get_person_subjects",
        "data": [
            {"id": index, "name": f"人物 {index}", "summary": "テキスト" * 40}
            for index in range(40)
        ],
    }
    sample = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    utf8_bytes = len(sample.encode("utf-8"))

    # The incident settled at 3.8-4.0 UTF-8 bytes per provider token; the calibrated
    # count should land within a broad band around that ratio, unlike utf8-bytes-v1.
    ratio = estimator.count(sample) / (utf8_bytes / 3.9)
    assert 0.6 <= ratio <= 1.4
    assert estimator.count(sample) < TokenEstimator().count(sample)
