from pathlib import Path

import pytest

from app.decision.rules import load_rules

ROOT = Path(__file__).resolve().parents[2]


def test_default_rules_load_and_include_core_campaigns() -> None:
    rules = load_rules(ROOT / "app" / "decision" / "default_rules.json")
    assert rules.version
    assert "camp_brand_awareness" in rules.campaigns
    campaign = rules.get("camp_brand_awareness")
    assert campaign is not None
    assert campaign.default_variant == "v_control"
    assert campaign.frequency_cap == 5


def test_unknown_campaign_returns_none() -> None:
    rules = load_rules(ROOT / "app" / "decision" / "default_rules.json")
    assert rules.get("camp_missing") is None


def test_invalid_default_variant_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    path.write_text(
        """
        {
          "version": "test",
          "campaigns": {
            "camp_bad": {
              "active": true,
              "mode": "serve",
              "advertiser_id": "adv",
              "default_variant": "missing",
              "variants": [{"id": "v1", "weight": 1, "min_relevance": 0.0}]
            }
          }
        }
        """,
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_rules(path)
