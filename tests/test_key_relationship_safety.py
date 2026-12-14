from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import pytest

from api.data_discovery import discover_dataset
from api.relationship_integration import _composite_key_series, _safe_merge


def test_full_coverage_counts_missing_foreign_keys():
    left = pd.DataFrame({"fk": ["A", None, "B"], "amount": [10, 20, 30]})
    right = pd.DataFrame({"pk": ["A", "B"], "label": ["alpha", "beta"]})
    with pytest.raises(ValueError, match="missing or unmatched keys"):
        _safe_merge(left, right, ["fk"], ["pk"], "many_to_one", "test-link", require_full_coverage=True)


def test_left_join_preserves_rows_with_missing_foreign_keys_without_matching_nulls():
    left = pd.DataFrame({"fk": ["A", None, "B"], "amount": [10, 20, 30]})
    right = pd.DataFrame({"pk": ["A", None, "B"], "label": ["alpha", "must-not-match", "beta"]})
    merged, stats = _safe_merge(left, right, ["fk"], ["pk"], "many_to_one", "test-left", how="left")
    assert len(merged) == 3
    assert stats["left_rows"] == 3
    assert stats["matched_rows"] == 2
    assert stats["unmatched_left_rows"] == 1
    assert "must-not-match" not in merged["label"].dropna().tolist()


def test_composite_key_discovery_is_not_limited_to_identifier_plus_date():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        # Each individual component repeats in both files. Their pair uniquely
        # identifies each product-at-location row in the product dimension.
        pd.DataFrame({
            "product_id": ["P1", "P1", "P2", "P2"],
            "store_id": ["S1", "S2", "S1", "S2"],
            "product_name": ["Flour", "Flour", "Butter", "Butter"],
            "current_stock": [10, 20, 30, 40],
        }).to_csv(root / "products.csv", index=False)
        pd.DataFrame({
            "product_id": ["P1", "P1", "P2", "P2", "P2"],
            "store_id": ["S1", "S1", "S2", "S2", "S2"],
            "quantity": [1, 2, 3, 4, 5],
            "unit_price": [10, 10, 20, 20, 20],
        }).to_csv(root / "inventory.csv", index=False)
        result = discover_dataset([
            ("products.csv", str(root / "products.csv")),
            ("inventory.csv", str(root / "inventory.csv")),
        ])
        composites = [r for r in result["relationships"] if r.get("join_type") == "composite"]
        assert any(len(r.get("join_columns", [])) >= 2 for r in composites), result["relationships"]
        candidate = next(r for r in composites if len(r.get("join_columns", [])) >= 2)
        assert {part["meaning"] for part in candidate["join_columns"]} >= {"product_id", "store_id"}


def test_composite_product_identity_keeps_repeated_first_components_distinct():
    frame = pd.DataFrame({"product_id": ["P1", "P1"], "store_id": ["S1", "S2"]})
    keys = _composite_key_series(frame, ["product_id", "store_id"])
    assert keys.iloc[0] != keys.iloc[1]
    assert keys.notna().all()
