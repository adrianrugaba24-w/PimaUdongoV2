"""Tests for the hardware surface: schema, splits, protocol, gate, roles, views.

These are new tests for the new path.  The existing suite is untouched and still
runs against the laboratory bundle; nothing here replaces a carbon test.

The banned-terms matcher is imported from ``farmer_view`` on purpose: the two
farmer surfaces must be held to one list, not to two.
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid

import numpy as np
import pandas as pd
import pytest

import datasets.registry as registry
import farmer_view as F
import hw_farmer_view
import hw_gate
import hw_model
import hw_schema
import hw_train
import readings_store
import roles

ADAPTER = registry.get("lsacroft")


def node_id(tag: str = "n") -> str:
    """A fresh node per test, so one test's history cannot change another's."""
    return f"test-{tag}-{uuid.uuid4().hex[:8]}"


def payload(**over):
    body = {"node_id": "x", "ts": "2026-11-16T07:00:00Z", "ph": 6.4,
            "ec_dsm": 0.31, "moisture_pct": 9.4, "temp_c": 27.5}
    body.update(over)
    return body


def ingest(client, body):
    return client.post("/api/ingest", json=body)


# ---------------------------------------------------------------------------
# Adapter and schema
# ---------------------------------------------------------------------------


class TestAdapter:
    def test_every_canonical_field_is_produced(self):
        frame = ADAPTER.load_canonical()
        for field in hw_schema.CANONICAL_FIELDS:
            assert field in frame.columns, field
        for field in hw_schema.CONTEXT_FIELDS:
            assert field in frame.columns, field

    def test_the_model_sees_only_what_the_node_sends(self):
        assert set(ADAPTER.FEATURES) <= set(hw_schema.CANONICAL_FIELDS)
        assert set(ADAPTER.FEATURES) <= set(hw_schema.NUMERIC_FIELDS)

    def test_no_labouratory_column_becomes_a_feature(self):
        for forbidden in ("N_raw_mg_kg", "P_raw_mg_kg", "K_raw_mg_kg",
                          "Salinity_g_L", "TDS_g_L", "pH_conv", "pH_cal"):
            assert forbidden not in ADAPTER.FEATURES

    def test_every_source_column_is_mapped_or_dropped_with_a_reason(self):
        source = set(ADAPTER.read_raw().columns)
        accounted = set(ADAPTER.TO_CANONICAL) | set(ADAPTER.DROP_REASONS)
        assert source == accounted, source.symmetric_difference(accounted)

    def test_a_group_is_plot_and_crop_not_plot_alone(self):
        card = ADAPTER.card()
        assert card["groups"]["series"] > card["groups"]["plot_slots"]

    def test_weekly_frame_has_one_row_per_group_and_week(self):
        weekly = ADAPTER.weekly()
        assert not weekly.duplicated(subset=["plot_id", "week"]).any()

    def test_the_card_records_the_defects_it_found(self):
        card = ADAPTER.card()
        assert card["defects"]
        assert card["leakage"]["target"] == ADAPTER.TARGET
        assert card["files"][0]["sha256"]

    def test_switching_datasets_is_configuration(self):
        assert registry.describe()["known"] == ["lsacroft"]
        with pytest.raises(KeyError):
            registry.get("not-a-dataset")


class TestSchema:
    def test_a_good_payload_has_no_problems(self):
        record, problems = hw_schema.check_payload(payload())
        assert problems == []
        assert record["ph"] == pytest.approx(6.4)
        assert record["ts"].startswith("2026-11-16T07:00:00")

    @pytest.mark.parametrize("field,value", [
        ("ph", 16.0), ("ph", -1.0), ("ec_dsm", 75.0),
        ("moisture_pct", 120.0), ("temp_c", 200.0)])
    def test_a_physically_impossible_value_is_named(self, field, value):
        _, problems = hw_schema.check_payload(payload(**{field: value}))
        assert f"impossible:{field}" in problems

    def test_a_missing_field_is_named(self):
        body = payload()
        del body["temp_c"]
        _, problems = hw_schema.check_payload(body)
        assert "missing:temp_c" in problems

    def test_a_string_that_is_not_a_number_is_named(self):
        _, problems = hw_schema.check_payload(payload(ph="wet"))
        assert "bad:ph" in problems

    def test_a_number_sent_as_a_string_is_accepted(self):
        record, problems = hw_schema.check_payload(payload(ph="6.4"))
        assert problems == [] and record["ph"] == pytest.approx(6.4)

    def test_nan_is_not_a_reading(self):
        _, problems = hw_schema.check_payload(payload(ph=float("nan")))
        assert "bad:ph" in problems

    def test_plausible_bands_are_narrower_than_physical(self):
        for field in hw_schema.FIELDS.values():
            assert (field.plausible[0] >= field.physical[0]
                    and field.plausible[1] <= field.physical[1])
            assert field.basis, field.name


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def split_data():
    """(X, y, meta, features) once for the split tests."""
    X, y, meta, features = ADAPTER.supervised()
    return X, y, meta, features


@pytest.fixture(scope="module")
def protocol_results(hw_export):
    return json.loads((hw_export / "results.json").read_text())


class TestSplits:
    def test_no_group_appears_on_both_sides(self, split_data):
        _, _, meta, _ = split_data
        groups = meta["plot_id"].to_numpy()
        folds = hw_train.grouped_folds(meta, 4)
        assert folds
        for train, test in folds:
            assert not (set(groups[train]) & set(groups[test]))

    def test_every_row_is_scored_exactly_once(self, split_data):
        _, _, meta, _ = split_data
        folds = hw_train.grouped_folds(meta, 4)
        scored = np.concatenate([test for _, test in folds])
        assert sorted(scored) == list(range(len(meta)))

    def test_the_ordered_split_predicts_forward_only(self, split_data):
        _, _, meta, _ = split_data
        train, test = hw_train.ordered_split(meta)
        assert len(test) == meta["plot_id"].nunique()
        for row in test:
            series = meta.iloc[row]["plot_id"]
            mine = meta.iloc[train]
            earlier = mine[mine["plot_id"] == series]["to_week"]
            assert earlier.max() < meta.iloc[row]["to_week"]

    def test_the_target_is_the_next_week_of_the_same_series(self, split_data):
        _, y, meta, _ = split_data
        weekly = ADAPTER.weekly()
        for i in range(min(20, len(y))):
            row = meta.iloc[i]
            target = weekly[(weekly["plot_id"] == row["plot_id"])
                            & (weekly["week"] == row["to_week"])]
            assert target["moisture_pct"].iloc[0] == pytest.approx(y.iloc[i])


# ---------------------------------------------------------------------------
# Protocol and its output files
# ---------------------------------------------------------------------------


class TestProtocol:
    def test_the_protocol_names_both_baselines(self, protocol_results):
        results = protocol_results
        assert results["protocol"]["baselines"] == ["baseline_persistence",
                                                    "baseline_train_mean"]
        assert results["verdict"]["bar"]

    def test_every_model_is_reported_with_a_spread(self, protocol_results):
        grouped = [r for r in protocol_results["summary"]
                   if r["split"] == "grouped"]
        models = {r["model"] for r in grouped}
        assert {"baseline_persistence", "ridge", "tree", "boosting"} <= models
        assert all(r["r2_sd"] is not None for r in grouped), \
            "a fold table without a spread is not a fold table"

    def test_the_verdict_matches_the_numbers(self, protocol_results):
        results = protocol_results
        v = results["verdict"]
        floor = min(v["baseline_rmse"].values())
        if v["beats_baseline"]:
            assert v["best_rmse"] < floor and v["best_r2"] > 0
        else:
            assert v["best_rmse"] >= floor or v["best_r2"] <= 0

    def test_no_test_row_was_seen_in_training(self, protocol_results):
        assert protocol_results["controls"]["leaked_test_rows"] == 0

    def test_the_shuffle_control_learns_nothing(self, protocol_results):
        shuffle = protocol_results["controls"]["label_shuffle"]
        assert shuffle["runs"] == 20
        assert shuffle["r2_mean"] < 0.2

    def test_the_interval_is_conformal_and_covered(self, protocol_results):
        results = protocol_results
        model = results["verdict"]["best_model"]
        row = next(r for r in results["summary"]
                   if r["model"] == model and r["split"] == "grouped")
        assert row["halfwidth80_mean"] > 0
        assert 0.4 <= row["coverage80_mean"] <= 1.0

    def test_results_writes_shape(self, hw_export):
        for name in ("results.json", "results_runs.csv", "results_summary.csv",
                     "model.joblib", "model_meta.json", "bands.json",
                     "reading_bands.json", "learning_curve.csv",
                     "label_shuffle.csv"):
            assert (hw_export / name).is_file(), name


class TestBundle:
    def test_the_bundle_round_trips(self, hw_export):
        bundle = hw_model.load_bundle(hw_export)
        assert bundle["features"] == ["moisture_pct", "ph", "ec_dsm", "temp_c"]
        assert hw_model.predict(bundle, payload()) is not None

    def test_a_tampered_model_is_refused(self, hw_export, tmp_path):
        import shutil
        for f in hw_model.REQUIRED:
            shutil.copy(hw_export / f, tmp_path / f)
        (tmp_path / "model.joblib").write_bytes(b"not the model")
        with pytest.raises(hw_model.BundleError):
            hw_model.load_bundle(tmp_path)

    def test_tampered_results_are_refused(self, hw_export, tmp_path):
        import shutil
        for f in hw_model.REQUIRED:
            shutil.copy(hw_export / f, tmp_path / f)
        text = (tmp_path / "results.json").read_text()
        (tmp_path / "results.json").write_text(text.replace('"seed": 20261116',
                                                            '"seed": 1'))
        with pytest.raises(hw_model.BundleError):
            hw_model.load_bundle(tmp_path)

    def test_a_bundle_on_a_feature_the_node_lacks_is_refused(self, hw_export,
                                                             tmp_path):
        import shutil
        for f in hw_model.REQUIRED:
            shutil.copy(hw_export / f, tmp_path / f)
        meta = json.loads((tmp_path / "model_meta.json").read_text())
        meta["feature_order"] = ["pH", "clay"]
        (tmp_path / "model_meta.json").write_text(json.dumps(meta))
        with pytest.raises(hw_model.BundleError):
            hw_model.load_bundle(tmp_path)


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------


CAL = {"recorded_on": "2026-10-01", "method": "buffer 7.0", "offsets": {}}


class TestGate:
    def test_a_reading_inside_the_band_names_a_band(self):
        result = hw_gate.gate(payload(node_id="g1"), [], CAL,
                              {"moisture_pct": {"cuts": [8.0, 11.0]}})
        assert result["outcome"] == "band_named"
        assert result["bands"]["moisture_pct"]["key"] == "middle"
        assert result["bands"]["ph"]["key"] == "slightly_acid"
        assert result["edge"]["field"] in ("ph", "ec_dsm", "moisture_pct")

    def test_a_possible_but_implausible_value_is_out_of_range(self):
        result = hw_gate.gate(payload(node_id="g2", ph=2.4), [], CAL)
        assert result["outcome"] == "out_of_range"
        assert "ph" in result["out_of_range_fields"]
        assert result["advice_withheld"] is True

    def test_a_stale_calibration_refuses(self):
        result = hw_gate.gate(payload(node_id="g3"), [],
                              {"recorded_on": "2024-01-01"})
        assert result["outcome"] == "refused"
        assert "stale_calibration" in result["flags"]

    def test_no_calibration_record_refuses(self):
        result = hw_gate.gate(payload(node_id="g4"), [], None)
        assert result["outcome"] == "refused"
        assert "no_calibration_record" in result["flags"]

    def test_a_frozen_probe_refuses(self):
        history = [{"ts": f"2026-11-{d:02d}T07:00:00+00:00", "ph": 6.4,
                    "ec_dsm": 0.31, "moisture_pct": 9.4, "temp_c": 27.5}
                   for d in (13, 14, 15)]
        result = hw_gate.gate(payload(node_id="g5"), history, CAL)
        assert result["outcome"] == "refused"
        assert "frozen:moisture_pct" in result["flags"]

    def test_a_jump_refuses(self):
        history = [{"ts": "2026-11-15T07:00:00+00:00", "ph": 6.4,
                    "ec_dsm": 0.31, "moisture_pct": 9.4, "temp_c": 27.5}]
        result = hw_gate.gate(payload(node_id="g6", moisture_pct=45.0),
                              history, CAL)
        assert "jump:moisture_pct" in result["flags"]
        assert result["outcome"] == "refused"

    def test_a_refusal_outranks_an_out_of_range(self):
        history = [{"ts": f"2026-11-{d:02d}T07:00:00+00:00", "ph": 2.4,
                    "ec_dsm": 0.31, "moisture_pct": 9.4, "temp_c": 27.5}
                   for d in (13, 14, 15)]
        result = hw_gate.gate(payload(node_id="g7", ph=2.4), history, CAL)
        assert result["outcome"] == "refused"

    def test_a_refused_reading_carries_no_bands_and_no_edge(self):
        result = hw_gate.gate(payload(node_id="g8"), [], None)
        assert result["bands"] == {}
        assert result["edge"] is None

    def test_the_described_rules_are_json_safe(self):
        json.dumps(hw_gate.describe())


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class TestStore:
    def test_a_reading_is_appended_and_read_back(self, tmp_path):
        path = tmp_path / "store.sqlite3"
        record, problems = hw_schema.check_payload(payload(node_id="s1"))
        assert not problems
        row_id = readings_store.append(record, "band_named", [], None, path)
        assert row_id == 1
        assert readings_store.latest("s1", path)["node_id"] == "s1"

    def test_the_store_is_append_only(self, tmp_path):
        path = tmp_path / "store.sqlite3"
        record, _ = hw_schema.check_payload(payload(node_id="s2"))
        readings_store.append(record, "refused", [], None, path)
        with pytest.raises(sqlite3.IntegrityError):
            with readings_store.connect(path) as conn:
                conn.execute("UPDATE readings SET ph = 1")
        with pytest.raises(sqlite3.IntegrityError):
            with readings_store.connect(path) as conn:
                conn.execute("DELETE FROM readings")

    def test_history_reads_oldest_first(self, tmp_path):
        path = tmp_path / "store.sqlite3"
        for i, week in enumerate(("2026-11-01", "2026-11-02", "2026-11-03")):
            record, _ = hw_schema.check_payload(
                payload(node_id="s3", ts=f"{week}T07:00:00Z"))
            readings_store.append(record, "band_named", [], None, path)
        stamps = [r["ts"] for r in readings_store.history("s3", path=path)]
        assert stamps == sorted(stamps)

    def test_the_latest_calibration_wins(self, tmp_path):
        path = tmp_path / "store.sqlite3"
        readings_store.add_calibration("s4", "2025-01-01", {"ph": 0.1}, path=path)
        readings_store.add_calibration("s4", "2026-06-01", {"ph": 0.2}, path=path)
        latest = readings_store.latest_calibration("s4", path)
        assert latest["recorded_on"] == "2026-06-01"
        assert latest["offsets"]["ph"] == 0.2


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------


class TestRoles:
    def test_no_token_is_401(self, anonymous_client):
        assert anonymous_client.get("/api/hw/farmer").status_code == 401
        assert anonymous_client.get("/api/metrics").status_code == 401

    def test_a_wrong_token_is_401(self, anonymous_client):
        r = anonymous_client.get("/api/hw/farmer",
                                 headers={"X-Pima-Token": "guess"})
        assert r.status_code == 401

    def test_a_farmer_cannot_reach_the_evidence(self, farmer_client):
        assert farmer_client.get("/api/hw/researcher").status_code == 403
        assert farmer_client.get("/api/metrics").status_code == 403
        assert farmer_client.get("/hw/researcher").status_code == 403

    def test_a_farmer_can_reach_the_card(self, farmer_client):
        assert farmer_client.get("/api/hw/farmer").status_code == 200
        assert farmer_client.get("/hw").status_code == 200

    def test_a_farmer_cannot_post_a_reading(self, farmer_client):
        assert ingest(farmer_client, payload(node_id="r1")).status_code == 403

    def test_the_node_may_post_and_nothing_else(self, anonymous_client):
        headers = {"X-Pima-Token": "demo-node"}
        assert anonymous_client.post("/api/ingest", json=payload(node_id="r2"),
                                     headers=headers).status_code == 200
        assert anonymous_client.get("/api/hw/farmer",
                                    headers=headers).status_code == 403

    def test_a_researcher_may_read_both_views(self, client):
        assert client.get("/api/hw/farmer").status_code == 200
        assert client.get("/api/hw/researcher").status_code == 200

    def test_the_role_is_decided_by_the_token_not_the_page(self):
        assert roles.role_for("demo-farmer") == roles.FARMER
        assert roles.role_for("demo-researcher") == roles.RESEARCHER
        assert roles.role_for("demo-node") == roles.NODE
        assert roles.role_for("demo-farmer ") == roles.FARMER
        assert roles.role_for(None) is None

    def test_the_login_form_trades_a_key_for_a_cookie(self, anonymous_client):
        r = anonymous_client.post("/hw/login", data={"token": "demo-farmer"},
                                  follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/hw"
        assert "pima_token=demo-farmer" in r.headers["set-cookie"]

    def test_the_login_form_sends_a_researcher_to_the_evidence(
            self, anonymous_client):
        r = anonymous_client.post("/hw/login", data={"token": "demo-researcher"},
                                  follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/hw/researcher"

    def test_an_unknown_key_is_401_and_no_cookie(self, anonymous_client):
        r = anonymous_client.post("/hw/login", data={"token": "guess"},
                                  follow_redirects=False)
        assert r.status_code == 401
        assert "set-cookie" not in {k.lower() for k in r.headers}

    def test_the_login_page_asks_for_a_key_and_has_no_script(self, anonymous_client):
        html = anonymous_client.get("/hw/login").text
        assert 'name="token"' in html
        assert 'type="password"' in html
        assert "<script" not in html.lower()
        assert "framework" not in html.lower()


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------


class TestIngest:
    def test_a_valid_reading_returns_the_three_keys(self, client):
        body = payload(node_id=node_id("i1"))
        r = ingest(client, body)
        assert r.status_code == 200
        out = r.json()
        assert out["ok"] is True
        assert out["outcome"] in hw_gate.OUTCOMES
        assert "edge" in out
        assert out["stored"] is True

    def test_an_impossible_value_is_422_and_not_stored(self, client):
        node = node_id("i2")
        r = ingest(client, payload(node_id=node, moisture_pct=140.0))
        assert r.status_code == 422
        assert "impossible:moisture_pct" in r.json()["detail"]["problems"]
        assert client.get("/api/hw/nodes").json()["nodes"] == [] or all(
            n["node_id"] != node
            for n in client.get("/api/hw/nodes").json()["nodes"])

    def test_a_missing_field_is_422(self, client):
        body = payload(node_id=node_id("i3"))
        del body["ec_dsm"]
        r = ingest(client, body)
        assert r.status_code == 422
        assert "missing:ec_dsm" in r.json()["detail"]["problems"]

    def test_the_same_moment_twice_is_flagged(self, client):
        node = node_id("i4")
        body = payload(node_id=node)
        assert ingest(client, body).status_code == 200
        second = ingest(client, body).json()
        assert second["outcome"] == "refused"
        assert "duplicate_timestamp" in second["flags"]

    def test_a_reading_is_stored_even_when_refused(self, client):
        node = node_id("i5")
        out = ingest(client, payload(node_id=node)).json()
        assert out["outcome"] == "refused"          # no calibration for this node
        assert out["stored"] is True
        log = client.get("/api/hw/nodes").json()["nodes"]
        assert any(n["node_id"] == node and n["n"] == 1 for n in log)

    def test_calibration_then_reading_names_a_band(self, client):
        node = node_id("i6")
        r = client.post("/api/hw/calibration",
                        json={"node_id": node, "recorded_on": "2026-11-01",
                              "offsets": {"ph": 0.0}, "method": "buffer"})
        assert r.status_code == 200
        out = ingest(client, payload(node_id=node)).json()
        assert out["outcome"] == "band_named"
        assert out["bands"]["moisture_pct"] in ("drier", "middle", "wetter")

    def test_a_farmer_cannot_read_the_calibration_log(self, farmer_client):
        assert farmer_client.get("/api/hw/researcher").status_code == 403

    def test_a_simulated_reading_is_marked_as_simulated(self, client):
        """A demo run must stay separable from field data in the store."""
        node = node_id("i7")
        body = payload(node_id=node)
        body["simulated"] = True
        assert ingest(client, body).status_code == 200
        log = client.get(f"/api/hw/researcher?node={node}").json()["quality_log"]
        assert log and log[-1]["simulated"] == 1

    def test_a_field_reading_is_not_marked_as_simulated(self, client):
        node = node_id("i8")
        assert ingest(client, payload(node_id=node)).status_code == 200
        log = client.get(f"/api/hw/researcher?node={node}").json()["quality_log"]
        assert log and log[-1]["simulated"] == 0


# ---------------------------------------------------------------------------
# The farmer card
# ---------------------------------------------------------------------------


def _farmer_payload(client, node, crop="maize"):
    r = client.get(f"/api/hw/farmer?node={node}&crop={crop}")
    assert r.status_code == 200
    return r.json()


@pytest.fixture(scope="module")
def node(client):
    """A calibrated node with three readings that move a little."""
    name = node_id("f1")
    client.post("/api/hw/calibration",
                json={"node_id": name, "recorded_on": "2026-11-01",
                      "offsets": {}})
    for i, moisture in enumerate((9.4, 9.1, 8.8)):
        ingest(client, payload(node_id=name, moisture_pct=moisture,
                               ts=f"2026-11-{14 + i:02d}T07:00:00Z"))
    return name


class TestFarmerCard:
    def test_the_card_has_one_headline_and_one_next_step(self, client, node):
        body = _farmer_payload(client, node)
        assert isinstance(body["headline"], str) and body["headline"]
        assert isinstance(body["next_step"], str) and body["next_step"]

    def test_every_reading_has_a_plain_label(self, client, node):
        body = _farmer_payload(client, node)
        labels = [r["label"] for r in body["readings"]]
        assert labels == ["Soil water", "Soil acidity", "Soil salt level",
                          "Soil warmth"]
        for row in body["readings"]:
            assert row["plain"] and not re.search(r"\d", row["plain"])

    def test_the_trust_meter_carries_words_and_an_icon(self, client, node):
        trust = _farmer_payload(client, node)["trust"]
        assert trust["level"] in hw_farmer_view.TRUST
        assert trust["icon"] and trust["words"]

    def test_the_laboratory_line_is_always_there(self, client, node):
        body = _farmer_payload(client, node)
        assert "laboratory" in body["laboratory"].lower()

    def test_the_card_page_opens_on_a_node_that_has_sent(self, client, node):
        """`/hw` used to default to a fixed id, so a farmer saw an empty card.

        The card was right about that node and wrong about the service.  With no
        node named it now reads the one that last sent; ?node= still wins.
        """
        assert _farmer_payload(client, node)["headline"]
        page = client.get("/hw").text
        assert "has not sent anything yet" not in page

    def test_crop_guidance_is_sourced_and_prediction_independent(self, client,
                                                                 node):
        crop = _farmer_payload(client, node)["crop"]
        assert crop["cycle"] in ("annual", "perennial")
        assert crop["source"] and crop["source_status"] == "recorded"

    def test_an_unknown_crop_says_so_instead_of_guessing(self, client, node):
        crop = _farmer_payload(client, node, crop="cassava")["crop"]
        assert crop["cycle"] == "not recorded"
        assert crop["source_status"] == "pending"

    def test_no_forecast_while_the_model_loses_to_its_baseline(self, client,
                                                               node,
                                                               hw_export):
        results = json.loads((hw_export / "results.json").read_text())
        body = _farmer_payload(client, node)
        if not results["verdict"]["beats_baseline"]:
            assert body["forecast"] is None
            assert body["forecast_note"]

    def test_no_string_carries_a_banned_term(self, client, node):
        body = _farmer_payload(client, node)
        bad = [(path, text, F.find_banned(text))
               for path, text in F.iter_strings(body) if F.find_banned(text)]
        assert bad == []

    def test_no_headline_or_next_step_quotes_a_number(self, client, node):
        body = _farmer_payload(client, node)
        for key in ("headline", "next_step"):
            assert not re.search(r"\d", body[key]), body[key]
        assert not re.search(r"\d", body["trust"]["words"])

    DOSE_WORDS = ("apply", "dose", "kg", "litre", "lime", "urea", "fertiliser",
                  "fertilizer", "compost", "manure", "irrigat", "spray")

    def test_no_input_product_or_amount_appears(self, client, node):
        text = " ".join(t for _, t in F.iter_strings(_farmer_payload(client, node)))
        low = text.lower()
        hits = [w for w in self.DOSE_WORDS if w in low]
        assert hits == [], hits

    def test_the_rendered_page_is_clean_too(self, client, node):
        html = client.get(f"/hw?node={node}&crop=maize").text
        body = re.sub(r"<style>.*?</style>", " ", html, flags=re.S)
        text = re.sub(r"<[^>]+>", " ", body)
        bad = [w for w in F.find_banned(text)]
        assert bad == [], bad

    def test_the_page_is_marked_and_fetchless(self, client, node):
        html = client.get(f"/hw?node={node}&crop=maize").text
        assert 'name="pima-view" content="hw_farmer"' in html
        assert "<script" not in html.lower()

    def test_a_node_with_nothing_sent_says_so(self, client):
        body = _farmer_payload(client, node_id("f2"))
        assert body["trust"]["level"] == "none"
        assert "has not sent anything" in " ".join(body["withheld"]).lower()
        assert body["forecast"] is None


# ---------------------------------------------------------------------------
# The researcher view
# ---------------------------------------------------------------------------


class TestResearcherView:
    def test_it_carries_the_evidence_and_not_the_model(self, client):
        body = client.get("/api/hw/researcher").json()
        for key in ("dataset", "task", "controls", "gate", "quality_log",
                    "calibration_log", "bundle"):
            assert key in body, key
        assert "model" not in body

    def test_the_dataset_card_keeps_its_defects(self, client):
        ds = client.get("/api/hw/researcher").json()["dataset"]
        assert ds["doi"] and ds["licence"]
        assert ds["columns_dropped"]
        assert ds["defects"]

    def test_the_earlier_study_is_labelled_as_earlier(self, client):
        body = client.get("/api/hw/researcher").json()
        if body["earlier_study"] is not None:
            assert "earlier laboratory" in body["earlier_study"]["label"].lower()

    def test_the_page_renders(self, client):
        r = client.get("/hw/researcher")
        assert r.status_code == 200
        assert "Department of Computing and Technology" in r.text
        assert "<script" not in r.text.lower()

    def test_the_page_opens_on_a_node_that_has_sent(self, client):
        """The page used to default to a fixed id and say "nothing recorded".

        A node that had never posted made a working service look empty.  With an
        explicit ?node= the reader still gets what they asked for.
        """
        node = node_id("rv2")
        ingest(client, payload(node_id=node))
        page = client.get("/hw/researcher").text
        assert "has sent nothing yet" not in page
        assert 'href="/dashboard"' in page
        named = client.get(f"/hw/researcher?node={node}").text
        assert f"Node <b>{node}</b>" in named

    def test_the_quality_log_shows_why_a_reading_was_refused(self, client):
        node = node_id("rv")
        ingest(client, payload(node_id=node))
        log = client.get(f"/api/hw/researcher?node={node}").json()["quality_log"]
        assert log and "no_calibration_record" in log[0]["flags"]


# ---------------------------------------------------------------------------
# The word "framework" and the department name
# ---------------------------------------------------------------------------


class TestWording:
    def test_no_user_facing_page_says_framework(self):
        from pathlib import Path
        web = Path(__file__).resolve().parent.parent / "web"
        for page in web.glob("*.html"):
            assert "framework" not in page.read_text(
                encoding="utf-8", errors="ignore").lower(), page.name

    def test_the_new_pages_do_not_say_framework(self, client):
        for url in ("/hw", "/hw/researcher"):
            assert "framework" not in client.get(url).text.lower()
