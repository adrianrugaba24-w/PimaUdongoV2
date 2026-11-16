"""Train the SOC model, the way the specification asks and the data allows.

What is trained: `soc_pct` from `ph` and `ec_dsm`, on the 2,109 measured rows of the
iSDA open export.  Two of the node's four channels have no labels in any open data
reached here (see `data/processed/data_card.json`), so a four-channel model is not
attempted.

The protocol, in the order it runs:

1. Spatial block CV: `GroupKFold` on 0.25 degree cells, so no cell is in both the
   training and the test half of a fold.
2. Random 5-fold CV, run beside it, because the gap between the two is the size of
   the leak a random split introduces.  The random number is reported, never used.
3. Baselines inside every fold: the training mean and the training median.  A model
   that cannot beat a constant is not a model.
4. Nested tuning: the hyper-parameters are chosen by an inner grouped search on the
   training part of each outer fold, so the outer score is not selected on.
5. Controls: label shuffle, a learning curve, a duplicate audit, and a comparison of
   training against validation scores.
6. Split-conformal intervals: a grouped calibration slice inside each training part
   supplies the interval width, and coverage is measured on the untouched outer fold.
7. Sensor noise sweep: Gaussian noise in standardised units on the test features, to
   find the noise level at which the model is no better than the baseline.

Every number written to `ml/artifacts/metrics_report.json` is produced by this run.
Nothing is typed in by hand.

    python ml/train_soc.py
"""
from __future__ import annotations

import json
import math
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import GroupKFold, GridSearchCV, KFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "data" / "processed" / "soc_training.csv"
CARD = ROOT / "data" / "processed" / "data_card.json"
ART = ROOT / "ml" / "artifacts"
REPORT = ART / "metrics_report.json"
MODEL = ART / "soc_model.joblib"
FOLDS_CSV = ART / "cv_folds.csv"
NOISE_CSV = ART / "noise_sweep.csv"

FEATURES = ["ph", "ec_dsm"]
TARGET = "soc_pct"
GROUP = "cell_id"
SEED = 20261116
N_OUTER = 5
NOISE_LEVELS = [0.0, 0.05, 0.10, 0.20, 0.35, 0.50]


def _json_safe(node):
    """NaN and infinity are not JSON, and the artifact is read by a web server.

    A baseline regressor has no training score, so its `train_rmse` arrives as
    NaN.  That is written as `null` here rather than as the bare token `NaN`
    (which `json.dumps` allows and every strict parser, including FastAPI's,
    rejects).
    """
    if isinstance(node, dict):
        return {k: _json_safe(v) for k, v in node.items()}
    if isinstance(node, (list, tuple)):
        return [_json_safe(v) for v in node]
    if isinstance(node, float) and not math.isfinite(node):
        return None
    return node


def load() -> pd.DataFrame:
    df = pd.read_csv(TABLE)
    missing = [c for c in FEATURES + [TARGET, GROUP] if c not in df.columns]
    if missing:
        raise SystemExit(f"{TABLE} lacks {missing}; run ml/build_dataset.py first")
    if df[FEATURES + [TARGET]].isna().any().any():
        raise SystemExit("the training table carries missing values; rebuild it")
    return df


def candidates() -> dict[str, tuple[Pipeline, dict]]:
    """The models, and the grids the inner search chooses from."""
    return {
        "ridge": (
            Pipeline([("scale", StandardScaler()), ("model", Ridge())]),
            {"model__alpha": [0.01, 0.1, 1.0, 10.0, 100.0]},
        ),
        "random_forest": (
            Pipeline([("model", RandomForestRegressor(random_state=SEED, n_jobs=-1))]),
            {"model__n_estimators": [300, 500],
             "model__min_samples_leaf": [1, 3, 5],
             "model__max_features": [1.0, "sqrt"]},
        ),
    }


def scores(y_true, y_pred) -> dict:
    return {
        "r2": float(r2_score(y_true, y_pred)),
        "rmse": float(np.sqrt(mean_squared_error(y_true, y_pred))),
        "mae": float(mean_absolute_error(y_true, y_pred)),
    }


def baseline_scores(y_train, y_test) -> dict:
    """Constant predictors, fitted on the training part of the fold."""
    out = {}
    for name, value in (("train_mean", float(np.mean(y_train))),
                        ("train_median", float(np.median(y_train)))):
        pred = np.full(len(y_test), value)
        out[f"baseline_{name}"] = scores(y_test, pred)
    return out


def fold_rows(model_name: str, split_name: str, fold: int, s: dict,
              n_train: int, n_test: int) -> dict:
    return {"split": split_name, "model": model_name, "fold": fold,
            "n_train": n_train, "n_test": n_test, **s}


def run_split(X, y, groups, splitter, split_name: str, tune: bool = True,
              require_groups: bool = True) -> list[dict]:
    """One full pass of one splitter.  Returns one row per model per fold.

    `require_groups` is the guard that makes the grouped split meaningful: it fails
    loudly if a group lands in both halves.  The random split sets it False on
    purpose, because sharing groups between halves is the defect it exists to
    measure; the check on that run is the distance between the two tables, not an
    assertion.
    """
    rows: list[dict] = []
    folds = (splitter.split(X, y, groups) if require_groups else splitter.split(X, y))
    for fold, (tr, te) in enumerate(folds, start=1):
        if require_groups:
            shared = set(groups[tr]) & set(groups[te])
            assert not shared, f"{len(shared)} groups appear in both halves"
        y_tr, y_te = y[tr], y[te]

        fold_baselines = baseline_scores(y_tr, y_te)
        for name, s in fold_baselines.items():
            rows.append(fold_rows(name, split_name, fold, s, len(tr), len(te)))

        for name, (pipe, grid) in candidates().items():
            if tune:
                inner = GroupKFold(n_splits=3)
                search = GridSearchCV(pipe, grid, cv=inner.split(X[tr], y_tr, groups[tr]),
                                      scoring="neg_root_mean_squared_error", n_jobs=-1)
                search.fit(X[tr], y_tr)
                fitted = search.best_estimator_
                best = search.best_params_
            else:
                fitted = pipe.fit(X[tr], y_tr)
                best = {}
            pred = fitted.predict(X[te])
            row = fold_rows(name, split_name, fold, scores(y_te, pred), len(tr), len(te))
            row["train_rmse"] = float(np.sqrt(mean_squared_error(
                y_tr, fitted.predict(X[tr]))))
            if best:
                row["params"] = json.dumps(best, sort_keys=True)
            rows.append(row)
    return rows


def summarise(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    keep = [c for c in ("r2", "rmse", "mae", "train_rmse") if c in df.columns]
    out = (df.groupby(["split", "model"], sort=False)[keep]
             .agg(["mean", "std"]))
    out.columns = [f"{a}_{b}" for a, b in out.columns]
    return out.reset_index()


def conformal(X, y, groups) -> dict:
    """Split-conformal intervals, grouped at every step.

    For each outer fold: the training groups are split again, one part fits the
    model, the other supplies the residual quantile.  Coverage is then measured on
    the outer fold, which the width never saw.
    """
    outer = GroupKFold(n_splits=N_OUTER)
    widths, covered = [], []
    for tr, te in outer.split(X, y, groups):
        g_tr = groups[tr]
        inner = GroupKFold(n_splits=3)
        fit_idx, cal_idx = next(iter(inner.split(X[tr], y[tr], g_tr)))
        pipe, grid = candidates()["ridge"]
        fitted = pipe.fit(X[tr][fit_idx], y[tr][fit_idx])
        cal_resid = np.abs(y[tr][cal_idx] - fitted.predict(X[tr][cal_idx]))
        q = float(np.quantile(cal_resid, 0.8))
        pred = fitted.predict(X[te])
        widths.append(q)
        covered.append(float(np.mean(np.abs(y[te] - pred) <= q)))
    return {"method": "split conformal, 80 percent, grouped calibration",
            "width_mean": float(np.mean(widths)),
            "coverage_mean": float(np.mean(covered)),
            "folds": len(widths)}


def label_shuffle(X, y, groups, runs: int = 20) -> dict:
    """Shuffle the target inside the grouped CV, so any signal left is leakage."""
    out = []
    rng = np.random.default_rng(SEED)
    pipe, _ = candidates()["ridge"]
    outer = GroupKFold(n_splits=N_OUTER)
    for _ in range(runs):
        y_shuffled = rng.permutation(y)
        r2s = []
        for tr, te in outer.split(X, y_shuffled, groups):
            fitted = pipe.fit(X[tr], y_shuffled[tr])
            r2s.append(r2_score(y_shuffled[te], fitted.predict(X[te])))
        out.append(float(np.mean(r2s)))
    return {"runs": runs, "r2_mean": float(np.mean(out)), "r2_sd": float(np.std(out))}


def learning_curve(X, y, groups) -> list[dict]:
    """Validation score as groups are added, in group order so no group splits."""
    order = pd.unique(groups)
    pipe, _ = candidates()["ridge"]
    outer = GroupKFold(n_splits=N_OUTER)
    curve = []
    for k in (2, 4, 6, 8, 12, len(order) - 2):
        k = min(k, len(order) - 2)
        if k < 2:
            continue
        keep = set(order[:k])
        mask = np.array([g in keep for g in groups])
        if mask.sum() < 40:
            continue
        # A small slice holds few groups, so the fold count follows the slice.
        n_splits = min(N_OUTER, int(pd.unique(groups[mask]).size))
        if n_splits < 2:
            continue
        tr_r, te_r = [], []
        for tr, te in GroupKFold(n_splits=n_splits).split(X[mask], y[mask], groups[mask]):
            fitted = pipe.fit(X[mask][tr], y[mask][tr])
            tr_r.append(np.sqrt(mean_squared_error(y[mask][tr],
                                                   fitted.predict(X[mask][tr]))))
            pred = fitted.predict(X[mask][te])
            te_r.append(np.sqrt(mean_squared_error(y[mask][te], pred)))
        curve.append({"groups_used": int(k), "n_train": int(mask.sum()),
                      "train_rmse": float(np.mean(tr_r)),
                      "test_rmse": float(np.mean(te_r))})
    return curve


def noise_sweep(X, y, groups, baseline_rmse: float) -> dict:
    """Add Gaussian noise to the test features and watch the error rise.

    The noise is in standardised units, so 0.5 means half a training standard
    deviation on each channel.  Break-even is the first level at which the model is
    no better than the baseline it had to beat.
    """
    pipe, _ = candidates()["ridge"]
    outer = GroupKFold(n_splits=N_OUTER)
    rng = np.random.default_rng(SEED)
    rows = []
    for level in NOISE_LEVELS:
        per_fold = []
        for tr, te in outer.split(X, y, groups):
            scaler = StandardScaler().fit(X[tr])
            fitted = pipe.fit(X[tr], y[tr])
            X_te = X[te]
            if level > 0:
                X_te = X_te + rng.normal(0.0, level, size=X_te.shape) * scaler.scale_
            per_fold.append(float(np.sqrt(mean_squared_error(
                y[te], fitted.predict(X_te)))))
        rows.append({"sigma_std": level, "rmse_mean": float(np.mean(per_fold)),
                     "rmse_sd": float(np.std(per_fold))})
    break_even = next((r["sigma_std"] for r in rows
                       if r["rmse_mean"] >= baseline_rmse), None)
    return {"baseline_rmse": baseline_rmse, "levels": rows,
            "break_even_sigma_std": break_even,
            "note": "the level at which the model stops being better than the "
                    "baseline it is compared against; none reached means the model "
                    "is already at or below baseline"}


def band_placement(X, y, groups, width: float) -> dict:
    """How often a three-band statement can be made at all.

    The farmer card names a band only when the whole conformal interval stays
    inside it.  This measures how often that happens, out of fold, so the answer
    is not an artefact of the rows the model was fitted on.  If the fraction is
    low, the honest card is the one that says it cannot place this soil, and the
    count is the evidence for saying so.
    """
    preds = np.zeros_like(y)
    pipe, _ = candidates()["ridge"]
    for tr, te in GroupKFold(n_splits=N_OUTER).split(X, y, groups):
        preds[te] = pipe.fit(X[tr], y[tr]).predict(X[te])
    q1, q2 = (float(v) for v in np.quantile(y, [1 / 3, 2 / 3]))
    lo, hi = preds - width, preds + width
    below = hi < q1
    middle = (lo >= q1) & (hi < q2)
    above = lo >= q2
    placeable = below | middle | above
    return {"out_of_fold": True, "rows": int(len(y)), "width": round(width, 4),
            "edges": [round(q1, 4), round(q2, 4)],
            "placeable_fraction": round(float(placeable.mean()), 4),
            "below_third": int(below.sum()), "middle_third": int(middle.sum()),
            "upper_third": int(above.sum()),
            "cannot_place": int((~placeable).sum()),
            "note": "a band is named only when the whole 80 percent interval sits "
                    "inside it; a low fraction means the card must say it cannot "
                    "place this soil with confidence"}


def nutrient_check(df: pd.DataFrame) -> dict:
    """Can pH and EC carry any signal about extractable phosphorus?

    The specification proposes reporting an inferred NPK status.  That is only
    honest if the two channels carry information about a nutrient measurement, so
    it is tested here on the 2,111 rows that have a Mehlich-3 phosphorus value.
    """
    sub = df.dropna(subset=["phosphorus_extractable"]).copy()
    sub = sub[sub["phosphorus_extractable"].between(0.1, 200.0)]
    if len(sub) < 100:
        return {"tested": False, "reason": "too few rows with a phosphorus value"}
    X = sub[FEATURES].to_numpy(float)
    y = sub["phosphorus_extractable"].to_numpy(float)
    g = sub[GROUP].to_numpy()
    pipe = Pipeline([("scale", StandardScaler()), ("model", Ridge())])
    r2s, base_r2 = [], []
    for tr, te in GroupKFold(n_splits=N_OUTER).split(X, y, g):
        fitted = pipe.fit(X[tr], y[tr])
        r2s.append(r2_score(y[te], fitted.predict(X[te])))
        dummy = DummyRegressor(strategy="mean").fit(X[tr], y[tr])
        base_r2.append(r2_score(y[te], dummy.predict(X[te])))
    return {"tested": True, "rows": len(sub),
            "r2_mean": float(np.mean(r2s)), "r2_sd": float(np.std(r2s)),
            "baseline_r2_mean": float(np.mean(base_r2)),
            "verdict": ("no signal: pH and EC do not predict extractable phosphorus "
                        "better than its own mean" if np.mean(r2s) <= 0 else
                        "some signal, but not enough to name a nutrient status "
                        "without a cited threshold")}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    started = time.time()
    df = load()
    X = df[FEATURES].to_numpy(float)
    y = df[TARGET].to_numpy(float)
    groups = df[GROUP].to_numpy()

    rows = run_split(X, y, groups, GroupKFold(n_splits=N_OUTER), "spatial_cv")
    rows += run_split(X, y, groups,
                      KFold(n_splits=N_OUTER, shuffle=True, random_state=SEED),
                      "random_cv", require_groups=False)
    folds = pd.DataFrame(rows)
    summary = summarise(rows)

    spatial = summary[summary["split"] == "spatial_cv"].set_index("model")
    base_floor = float(min(spatial.loc["baseline_train_mean", "rmse_mean"],
                           spatial.loc["baseline_train_median", "rmse_mean"]))
    floor_name = ("baseline_train_mean"
                  if spatial.loc["baseline_train_mean", "rmse_mean"] <=
                  spatial.loc["baseline_train_median", "rmse_mean"]
                  else "baseline_train_median")
    model_names = [m for m in spatial.index if not m.startswith("baseline_")]
    best = min(model_names, key=lambda m: spatial.loc[m, "rmse_mean"])
    best_rmse = float(spatial.loc[best, "rmse_mean"])
    best_r2 = float(spatial.loc[best, "r2_mean"])
    fold_wins = int((folds[(folds.split == "spatial_cv") & (folds.model == best)]
                     .reset_index(drop=True)["rmse"].to_numpy()
                     < folds[(folds.split == "spatial_cv")
                             & (folds.model == floor_name)]
                     .reset_index(drop=True)["rmse"].to_numpy()).sum())
    beats = bool(best_rmse < base_floor and best_r2 > 0)

    # Final model: the winner, tuned on all the data.
    pipe, grid = candidates()[best]
    final_search = GridSearchCV(pipe, grid,
                                cv=GroupKFold(n_splits=4).split(X, y, groups),
                                scoring="neg_root_mean_squared_error", n_jobs=-1)
    final_search.fit(X, y)
    final = final_search.best_estimator_

    ART.mkdir(parents=True, exist_ok=True)
    joblib.dump(final, MODEL)
    folds.to_csv(FOLDS_CSV, index=False)
    noise = noise_sweep(X, y, groups, base_floor)
    pd.DataFrame(noise["levels"]).to_csv(NOISE_CSV, index=False)

    card = json.loads(CARD.read_text(encoding="utf-8"))
    interval = conformal(X, y, groups)
    report = {
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "environment": {"python": platform.python_version(),
                        "sklearn": sklearn.__version__,
                        "numpy": np.__version__, "pandas": pd.__version__},
        "dataset": {
            "name": "iSDA open soil data, measured subset",
            "rows": int(len(df)), "features": FEATURES, "target": TARGET,
            "groups": int(pd.unique(groups).size), "grouping": GROUP,
            "unit_note": card["target"]["unit_note"],
            "extrapolation_km": card["distance_from_mukono_km"],
            "absent_channels": card["features_absent"],
        },
        "protocol": {
            "outer_splits": {"spatial_cv": "GroupKFold on 0.25 degree cells",
                             "random_cv": "KFold, shuffled, reported for contrast only"},
            "inner_tuning": "GridSearchCV with grouped 3-fold inside each outer fold",
            "baselines": "training mean and training median of the fold",
            "verdict_bar": "beat the stronger baseline and reach R2 above zero",
            "seed": SEED,
        },
        "verdict": {
            "beats_baseline": beats, "best_model": best,
            "best_rmse": round(best_rmse, 4), "best_r2": round(best_r2, 4),
            "floor_baseline": floor_name, "floor_rmse": round(base_floor, 4),
            "fold_wins": fold_wins, "folds": N_OUTER,
            "statement": (
                f"{best} reached RMSE {best_rmse:.3f} against the stronger baseline "
                f"{floor_name} at {base_floor:.3f}, R2 {best_r2:.3f}, winning "
                f"{fold_wins} of {N_OUTER} folds. "
                + ("It clears the baseline." if beats else
                   "It does not clear the baseline, so the farmer view reports the "
                   "model output as a band with no precision claim, and the "
                   "researcher page says so beside the numbers.")),
        },
        "results": {"folds": rows, "summary": summary.to_dict(orient="records")},
        "controls": {
            "label_shuffle": label_shuffle(X, y, groups),
            "learning_curve": learning_curve(X, y, groups),
            "duplicate_audit": {
                "identical_rows_in_table": int(df.duplicated().sum()),
                "duplicate_cells": int(df.groupby(GROUP).size().duplicated().sum()),
                "note": "duplicate locations are expected: a site is sampled at more "
                        "than one depth, and the cell grouping keeps them together",
            },
            "band_placement": band_placement(X, y, groups,
                                             interval["width_mean"]),
        },
        "interval": interval,
        "noise": noise,
        "nutrient_check": nutrient_check(df),
        "model": {"file": MODEL.name, "params": final_search.best_params_,
                  "features": FEATURES},
        "runtime_seconds": round(time.time() - started, 1),
    }
    REPORT.write_text(json.dumps(_json_safe(report), indent=2,
                                 ensure_ascii=False, allow_nan=False) + "\n",
                      encoding="utf-8")

    print(json.dumps({"verdict": report["verdict"],
                      "interval": report["interval"],
                      "noise_break_even": noise["break_even_sigma_std"],
                      "nutrient_check": report["nutrient_check"]["verdict"]},
                     indent=2))
    print(summary.to_string(index=False))
    print(f"\nwrote {MODEL.relative_to(ROOT)}, {REPORT.relative_to(ROOT)}, "
          f"{FOLDS_CSV.relative_to(ROOT)}, {NOISE_CSV.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
