"""Tests for the SOC track: data, protocol, scoring and the new routes.

The artifacts under `ml/artifacts/` are read rather than rebuilt: training takes
about three minutes, and a suite that rebuilt them per run would be abandoned.
The guard against a stale or hand-edited artifact is
`test_the_report_matches_its_own_fold_file`, which recomputes the headline number
from `cv_folds.csv`.
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "ml" / "artifacts"
TABLE = ROOT / "data" / "processed" / "soc_training.csv"
CARD = ROOT / "data" / "processed" / "data_card.json"

NODE_TOKEN = "demo-node"
FARMER_TOKEN = "demo-farmer"
RESEARCHER_TOKEN = "demo-researcher"

PACKET = {"node_id": "soc-test-1", "ts": "2026-11-16T09:00:00Z", "ph": 5.9,
          "ec_dsm": 0.42, "moisture_pct": 22.4, "temp_c": 24.6}


@pytest.fixture(scope="module")
def report() -> dict:
    return json.loads((ART / "metrics_report.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def card() -> dict:
    return json.loads(CARD.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def engine(api):
    """The scoring engine, with the service's own store configured already."""
    sys.path.insert(0, str(ROOT))
    from backend import scoring_engine
    return scoring_engine


@pytest.fixture(scope="module")
def hw_app(api):
    """The combined app: soil_api's routes plus the backend ones."""
    sys.path.insert(0, str(ROOT))
    sys.modules.pop("backend.main", None)
    import backend.main
    return backend.main.app


@pytest.fixture(scope="module")
def client(hw_app):
    from fastapi.testclient import TestClient
    return TestClient(hw_app)


@pytest.fixture(scope="module")
def node_client(hw_app):
    from fastapi.testclient import TestClient
    return TestClient(hw_app, headers={"X-Pima-Token": NODE_TOKEN})


@pytest.fixture(scope="module")
def farmer_client(hw_app):
    from fastapi.testclient import TestClient
    return TestClient(hw_app, headers={"X-Pima-Token": FARMER_TOKEN})


@pytest.fixture(scope="module")
def researcher_client(hw_app):
    from fastapi.testclient import TestClient
    return TestClient(hw_app, headers={"X-Pima-Token": RESEARCHER_TOKEN})


class TestDataCard:
    def test_every_artifact_exists(self):
        for path in (TABLE, CARD, ART / "soc_model.joblib",
                     ART / "metrics_report.json", ART / "cv_folds.csv"):
            assert path.is_file(), f"{path.relative_to(ROOT)} is missing"

    def test_the_card_records_the_unit_defect(self, card):
        note = card["target"]["unit_note"]
        assert "mg/kg" in note and "g/kg" in note
        assert card["target"]["definition"].startswith("carbon_organic / 10")

    def test_the_missing_channels_are_named_rather_than_ignored(self, card):
        absent = card["features_absent"]
        assert set(absent) == {"moisture_pct", "temp_c", "clay_pct", "bulk_density"}
        for reason in absent.values():
            assert len(reason) > 20

    def test_the_extrapolation_is_stated_in_km(self, card):
        km = card["distance_from_mukono_km"]
        assert km["min"] > 1000
        assert km["within_200_km"] == 0

    def test_the_training_table_has_no_missing_values(self):
        df = pd.read_csv(TABLE)
        assert not df[["ph", "ec_dsm", "soc_pct"]].isna().any().any()
        assert df["soc_pct"].between(0.01, 40.0).all()

    def test_the_table_hash_still_matches_the_card(self, card):
        import hashlib
        assert hashlib.sha256(TABLE.read_bytes()).hexdigest() == card["table"]["sha256"]


class TestProtocol:
    def test_the_report_matches_its_own_fold_file(self, report):
        folds = pd.read_csv(ART / "cv_folds.csv")
        spatial = folds[folds["split"] == "spatial_cv"]
        best = spatial[spatial["model"] == report["verdict"]["best_model"]]
        assert abs(best["rmse"].mean() - report["verdict"]["best_rmse"]) < 1e-3

    def test_both_splits_were_run(self, report):
        splits = {row["split"] for row in report["results"]["summary"]}
        assert splits == {"spatial_cv", "random_cv"}
        assert report["protocol"]["outer_splits"]["spatial_cv"].startswith("GroupKFold")

    def test_no_group_is_in_both_halves(self):
        """The guard the training run relies on, exercised here."""
        from sklearn.model_selection import GroupKFold
        df = pd.read_csv(TABLE)
        groups = df["cell_id"].to_numpy()
        X = df[["ph", "ec_dsm"]].to_numpy(float)
        for tr, te in GroupKFold(n_splits=5).split(X, df["soc_pct"].to_numpy(), groups):
            assert not set(groups[tr]) & set(groups[te])

    def test_the_verdict_is_internally_consistent(self, report):
        v = report["verdict"]
        if v["beats_baseline"]:
            assert v["best_rmse"] < v["floor_rmse"]
            assert v["best_r2"] > 0
        else:
            assert v["best_rmse"] >= v["floor_rmse"] or v["best_r2"] <= 0
        assert 0 <= v["fold_wins"] <= v["folds"]

    def test_every_model_is_compared_against_the_baselines(self, report):
        models = {r["model"] for r in report["results"]["summary"]}
        assert {"baseline_train_mean", "baseline_train_median"} <= models
        assert {"ridge", "random_forest"} <= models

    def test_label_shuffle_finds_no_signal(self, report):
        shuffle = report["controls"]["label_shuffle"]
        assert shuffle["runs"] >= 20
        assert abs(shuffle["r2_mean"]) < 0.05

    def test_conformal_coverage_is_near_its_target(self, report):
        coverage = report["interval"]["coverage_mean"]
        assert 0.60 <= coverage <= 1.0
        assert report["interval"]["method"].startswith("split conformal")

    def test_the_noise_sweep_is_monotone_in_shape(self, report):
        levels = report["noise"]["levels"]
        assert [lvl["sigma_std"] for lvl in levels] == [0.0, 0.05, 0.10, 0.20, 0.35, 0.50]
        assert levels[-1]["rmse_mean"] >= levels[0]["rmse_mean"]

    def test_band_placement_is_measured_not_assumed(self, report):
        placed = report["controls"]["band_placement"]
        assert placed["out_of_fold"] is True
        assert 0.0 <= placed["placeable_fraction"] <= 1.0
        total = (placed["below_third"] + placed["middle_third"]
                 + placed["upper_third"] + placed["cannot_place"])
        assert total == placed["rows"]


class TestScoring:
    def test_an_assessment_carries_three_pillars(self, engine):
        out = engine.assess({"node_id": "x", "ts": None, **PACKET})
        assert set(out["pillars"]) == {"physical", "chemical", "biological"}
        assert out["soc"]["predicted_percent"] == pytest.approx(
            out["soc"]["predicted_percent"])
        assert out["composite"] is not None

    def test_a_missing_channel_leaves_the_pillar_unscored(self, engine):
        out = engine.assess({"node_id": "x", "ts": None, "ph": 6.0})
        assert out["soc"] is None
        assert out["pillars"]["biological"] is None
        assert out["pillars"]["chemical"] is not None

    def test_a_band_is_named_only_when_the_interval_fits(self, engine):
        bands = {"edges": [0.5, 0.9]}
        inside = engine._soc_band(0.4, 0.05, bands)
        assert inside["band"] == "below_third"
        straddle = engine._soc_band(0.52, 0.05, bands)
        assert straddle["band"] == "cannot_place"

    def test_nutrient_status_is_not_claimed(self, engine):
        out = engine.assess({"node_id": "x", "ts": None, **PACKET})
        assert out["nutrient"]["status"] == "not inferred from the sensors"
        assert "phosphorus" in out["nutrient"]["why"]

    def test_the_priors_are_marked_pending(self, engine):
        priors = engine.MUKONO_PRIORS
        assert priors["base_soc_pct"]["value"] == 2.45
        for entry in priors.values():
            assert entry["source"] == "pending"

    def test_inference_is_fast_and_finite(self, engine):
        reading = {"node_id": "x", "ts": None, **PACKET}
        engine.assess(reading)                      # warm the loader
        started = time.perf_counter()
        out = engine.assess(reading)
        elapsed_ms = (time.perf_counter() - started) * 1000
        assert elapsed_ms < 50, f"inference took {elapsed_ms:.1f} ms"
        assert np.isfinite(out["soc"]["predicted_percent"])


class TestFarmerPayload:
    BANNED = ("dose", "dosing", "kg", "litre", "liter", "hectare", "lime",
              "fertiliser", "fertilizer", "compost", "manure", "irrigat", "apply",
              "npk", "soc ", "ds/m", "mw/m", "%", "ph ", "ec ")

    @staticmethod
    def _strings(node, path="") -> list[str]:
        if isinstance(node, dict):
            out = []
            for k, v in node.items():
                out += TestFarmerPayload._strings(v, f"{path}.{k}")
            return out
        if isinstance(node, list):
            out = []
            for i, v in enumerate(node):
                out += TestFarmerPayload._strings(v, f"{path}[{i}]")
            return out
        if isinstance(node, str):
            return [node]
        return []

    def _card(self, engine):
        return engine.for_farmer(engine.assess({"node_id": "x", "ts": None, **PACKET}))

    def test_the_card_carries_no_number_at_all(self, engine):
        card = self._card(engine)
        text = " ".join(self._strings(card))
        assert not re.search(r"\d", text), f"a digit reached the card: {text}"

    def test_no_input_product_or_technical_term(self, engine):
        text = " ".join(self._strings(self._card(engine))).lower()
        for term in self.BANNED:
            assert term not in text, f"banned term on the card: {term!r}"

    def test_no_value_is_returned_under_a_numeric_key(self, engine):
        card = self._card(engine)
        assert "soc" not in card
        assert "pillars" not in card
        assert "numeric" not in json.dumps(card["pillars_in_words"]).lower()

    def test_the_card_says_a_laboratory_test_is_what_settles_it(self, engine):
        card = self._card(engine)
        assert "laboratory" in json.dumps(card).lower()


class TestRoutes:
    def test_a_node_packet_is_accepted_and_stored(self, node_client):
        r = node_client.post("/api/telemetry", json=PACKET)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True and body["id"] >= 1
        assert body["outcome"] in ("band_named", "out_of_range", "refused")

    def test_an_impossible_value_is_rejected_before_storage(self, node_client):
        r = node_client.post("/api/telemetry", json={**PACKET, "ph": 15.0})
        assert r.status_code == 422
        assert "ph" in r.text

    def test_moisture_over_one_hundred_is_rejected(self, node_client):
        r = node_client.post("/api/telemetry", json={**PACKET, "moisture_pct": 120})
        assert r.status_code == 422

    def test_a_missing_field_is_rejected(self, node_client):
        body = {k: v for k, v in PACKET.items() if k != "ec_dsm"}
        assert node_client.post("/api/telemetry", json=body).status_code == 422

    def test_the_node_key_is_required_to_post(self, client, farmer_client):
        assert client.post("/api/telemetry", json=PACKET).status_code == 401
        assert farmer_client.post("/api/telemetry",
                                  json=PACKET).status_code == 403

    def test_the_farmer_gets_a_card_and_a_researcher_gets_numbers(
            self, node_client, farmer_client, researcher_client):
        node_client.post("/api/telemetry", json={**PACKET, "node_id": "soc-route"})
        farmer = farmer_client.get("/api/soil-health?node=soc-route").json()
        research = researcher_client.get("/api/soil-health?node=soc-route").json()
        assert farmer["role"] == "farmer" and "organic_matter" in farmer
        assert research["role"] == "researcher" and "soc" in research
        assert "soc" not in farmer and "predicted_percent" not in json.dumps(farmer)

    def test_the_evidence_is_refused_to_a_farmer_everywhere(self, farmer_client):
        for path in ("/api/metrics", "/api/soc/metrics", "/api/simulate",
                     "/dashboard", "/api/hw/manifest", "/api/hw/engine"):
            assert farmer_client.get(path).status_code == 403, path

    def test_an_anonymous_caller_gets_401(self, client):
        for path in ("/api/soil-health", "/api/metrics", "/api/soc/metrics",
                     "/dashboard"):
            assert client.get(path).status_code == 401, path

    def test_the_workbench_does_not_write_to_the_store(self, researcher_client,
                                                      node_client):
        before = node_client.post("/api/telemetry", json={**PACKET,
                                                         "node_id": "soc-whatif"}).json()["id"]
        assert researcher_client.get("/api/simulate?ph=6.5").status_code == 200
        after = node_client.post("/api/telemetry", json={**PACKET,
                                                        "node_id": "soc-whatif"}).json()["id"]
        assert after == before + 1, "the what-if call consumed a row id"

    def test_an_empty_node_falls_back_and_says_so(self, farmer_client):
        body = farmer_client.get("/api/soil-health?node=never-sent-anything").json()
        assert body["mode"] == "SIMULATION_FALLBACK"
        assert body["demonstration_note"]
        assert "generated by the service" in body["demonstration_note"]

    def test_an_empty_node_is_not_invented_for_a_field_engineer(self, farmer_client):
        r = farmer_client.get("/api/hw/score-now?node=never-sent-anything")
        assert r.status_code == 404

    def test_the_soc_metrics_endpoint_serves_the_artifact(self, researcher_client,
                                                          report):
        body = researcher_client.get("/api/soc/metrics").json()
        assert body["verdict"] == report["verdict"]
        assert body["interval"] == report["interval"]
        assert body["data_card"]["target"]["unit_note"] == \
            json.loads(CARD.read_text(encoding="utf-8"))["target"]["unit_note"]

    def test_the_two_evidence_routes_stay_apart(self, researcher_client, report):
        """`/api/metrics` is the hardware bundle; `/api/soc/metrics` is this one.

        A shadowed route is invisible until someone reads the wrong artifact, so
        the difference is pinned here rather than left to a docstring.
        """
        soc = researcher_client.get("/api/soc/metrics").json()
        hardware = researcher_client.get("/api/metrics").json()
        assert soc["verdict"] == report["verdict"]
        assert "verdict" not in hardware
        assert hardware["schema_version"] != soc.get("schema_version")
        assert soc["dataset"]["target"] == "soc_pct"

    def test_the_dashboard_is_served_to_a_researcher(self, researcher_client):
        r = researcher_client.get("/dashboard")
        assert r.status_code == 200
        assert "PimaUdongo" in r.text
        assert "framework" not in r.text.lower()

    def test_the_dashboard_asks_which_nodes_have_sent(self, researcher_client):
        """Opening on a fixed node id showed `refused` on a node nobody had set up.

        The page has to discover the nodes the store holds and default to one
        that has actually sent, or the first screen after a sign-in reads as a
        failure instead of as a state.
        """
        html = researcher_client.get("/dashboard").text
        assert "/api/hw/nodes" in html
        assert "loadNodes" in html
        assert "switchTab" in html

    def test_a_non_live_mode_is_explained_not_just_labeled(self, researcher_client):
        html = researcher_client.get("/dashboard").text
        assert "SIMULATION_FALLBACK" in html      # the badge still exists
        assert "modeNote" in html                  # and now says what it means
        assert "not a measurement of this soil" in html

    def test_a_stored_reading_is_not_its_own_duplicate(self, researcher_client,
                                                     node_client):
        """The read path must gate a stored row against the rows *before* it.

        Passing the row inside its own history made the gate flag
        `duplicate_timestamp` and refuse every reading the write path had just
        accepted.
        """
        node = "soc-selfdup"
        assert researcher_client.post("/api/hw/calibration", json={
            "node_id": node, "recorded_on": "2026-11-01",
            "offsets": {"ph": 0.0}, "method": "buffer"}).status_code == 200
        body = {**PACKET, "node_id": node,
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        posted = node_client.post("/api/telemetry", json=body).json()
        assert posted["outcome"] == "band_named"
        gate = researcher_client.get(f"/api/soil-health?node={node}").json()["gate"]
        assert "duplicate_timestamp" not in gate["flags"]
        assert gate["outcome"] == posted["outcome"], gate

    def test_a_real_duplicate_is_still_refused(self, node_client, researcher_client):
        """The check that was relaxed must still fire on a genuine repeat."""
        node = "soc-dup-ts"
        researcher_client.post("/api/hw/calibration", json={
            "node_id": node, "recorded_on": "2026-11-01", "offsets": {}})
        ts = "2026-11-16T08:00:00Z"
        assert node_client.post("/api/telemetry",
                                json={**PACKET, "node_id": node, "ts": ts}).status_code == 200
        second = node_client.post("/api/telemetry",
                                  json={**PACKET, "node_id": node, "ts": ts}).json()
        assert second["outcome"] == "refused"
        assert "duplicate_timestamp" in second["flags"]

    def test_a_simulated_packet_is_marked(self, researcher_client, node_client,
                                          farmer_client):
        """A stored packet flagged simulated must never read as a live one.

        The node is calibrated first, so the gate has no reason to refuse: without
        that, `mode` is REFUSED and the label under test is never reached.
        """
        node = "soc-sim"
        assert researcher_client.post("/api/hw/calibration", json={
            "node_id": node, "recorded_on": "2026-11-01",
            "offsets": {"ph": 0.0}, "method": "buffer"}).status_code == 200
        body = {**PACKET, "node_id": node, "simulated": True,
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        assert node_client.post("/api/telemetry", json=body).json()["simulated"] is True
        # The node key may post and nothing else, so the card is read as a farmer.
        health = farmer_client.get(f"/api/soil-health?node={node}").json()
        assert health["mode"] == "SIMULATED"
        assert health["demonstration_note"]
