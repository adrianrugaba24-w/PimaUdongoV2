"""Training protocol for the hardware forecast: leakage-safe, small-data, honest.

What it does, in the order the brief asks for it:

  1. Splits by group, never by row.  A group is a plot-crop series, so a held
     out series is a plot the model has never seen.
  2. Baselines before models.  Persistence ("next week is like this week") and
     the training mean.  If a model cannot beat persistence, the report says so
     and the farmer card falls back to plain interpretation.
  3. Simple models first: ridge, a shallow tree, small boosting.  One grid per
     family, tuned inside the training groups only (nested), never on the fold
     that scores it.
  4. Controls: label shuffle, duplicate audit, learning curve, train-versus-
     validation scores.
  5. Mean +- SD across folds, and an interval by split-conformal on grouped
     calibration groups.

It writes to ``export_hw/`` and refuses to write anywhere that already holds a
``results.json`` from a different run - old results are never overwritten.

    python hw_train.py [--out export_hw]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeRegressor

import hw_schema
import datasets.registry as registry

SEED = 20261116
N_OUTER = 5
N_INNER = 3
SHUFFLE_RUNS = 20
INTERVAL_LEVELS = (0.80, 0.90)

GRID = {
    "ridge": [{"alpha": a} for a in (0.1, 1.0, 10.0, 100.0)],
    "tree": [{"max_depth": d, "min_samples_leaf": m}
             for d in (2, 3, 4) for m in (1, 3)],
    "boosting": [{"n_estimators": n, "max_depth": d}
                 for n in (50, 100, 200) for d in (2, 3)],
}

MODEL_NAMES = ("baseline_persistence", "baseline_train_mean",
               "ridge", "tree", "boosting")


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


def build(name: str, params: dict | None = None):
    p = {"alpha": 1.0, "max_depth": 3, "min_samples_leaf": 3, "n_estimators": 100}
    p.update(params or {})
    if name == "ridge":
        return make_pipeline(StandardScaler(), Ridge(alpha=float(p["alpha"])))
    if name == "tree":
        return DecisionTreeRegressor(max_depth=int(p["max_depth"]),
                                     min_samples_leaf=int(p["min_samples_leaf"]),
                                     random_state=SEED)
    if name == "boosting":
        return GradientBoostingRegressor(
            n_estimators=int(p["n_estimators"]), max_depth=int(p["max_depth"]),
            learning_rate=0.05, random_state=SEED)
    raise KeyError(f"no such model family: {name}")


def is_baseline(name: str) -> bool:
    return name.startswith("baseline_")


def predict_with(name: str, fitted, X: pd.DataFrame) -> np.ndarray:
    if name == "baseline_persistence":
        return X["moisture_pct"].to_numpy(float)
    if name == "baseline_train_mean":
        return np.full(len(X), float(fitted))
    return np.asarray(fitted.predict(X), dtype=float)


def fit_one(name: str, params: dict | None, X: pd.DataFrame, y: np.ndarray):
    if name == "baseline_train_mean":
        return float(np.mean(y))
    if name == "baseline_persistence":
        return None
    model = build(name, params)
    model.fit(X, y)
    return model


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def metrics(y: np.ndarray, pred: np.ndarray) -> dict:
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    err = pred - y
    rmse = float(np.sqrt(np.mean(err ** 2)))
    mae = float(np.mean(np.abs(err)))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = float(1.0 - np.sum(err ** 2) / ss_tot) if ss_tot > 0 else None
    return {"r2": r2, "rmse": rmse, "mae": mae, "n": int(len(y)),
            "bias": float(np.mean(err))}


def _score(name, fitted, X, y) -> dict:
    pred = predict_with(name, fitted, X)
    return metrics(y, pred)


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------


def grouped_folds(meta: pd.DataFrame, k: int = N_OUTER):
    """Fold masks that keep every series whole.  No group in train and test."""
    groups = meta["plot_id"].to_numpy()
    n_groups = len(set(groups))
    k = min(k, n_groups)
    if k < 2:
        raise ValueError(f"{n_groups} group(s): a grouped split needs at least 2")
    idx = np.arange(len(meta))
    return [(tr, te) for tr, te in
            GroupKFold(n_splits=k).split(idx, groups=groups)]


def ordered_split(meta: pd.DataFrame):
    """Forward-in-time split: score each series' last pair, fit on its past.

    Whole-series grouping and time ordering pull in opposite directions when
    every series covers every week.  This split keeps the time order honest
    (every fitted pair sits earlier than the pair it is scored on) and reports
    the group overlap rather than pretending it is absent.
    """
    meta = meta.reset_index(drop=True)
    last = meta.groupby("plot_id")["to_week"].idxmax().to_numpy()
    test = np.sort(last)
    train = np.setdiff1d(np.arange(len(meta)), test)
    return train, test


# ---------------------------------------------------------------------------
# Nested tuning
# ---------------------------------------------------------------------------


def tune(name: str, X: pd.DataFrame, y: np.ndarray, groups: np.ndarray) -> dict:
    """Pick hyper-parameters inside the training groups only."""
    grid = GRID[name]
    if len(grid) == 1:
        return grid[0]
    uniq = len(set(groups))
    if uniq < N_INNER:
        return grid[len(grid) // 2]
    best, best_rmse = grid[0], np.inf
    for params in grid:
        scores = []
        for tr, va in GroupKFold(n_splits=min(N_INNER, uniq)).split(
                np.arange(len(y)), groups=groups):
            if len(va) == 0:
                continue
            try:
                fitted = build(name, params).fit(X.iloc[tr], y[tr])
            except (ValueError, np.linalg.LinAlgError):
                scores.append(np.inf)
                continue
            scores.append(metrics(y[va], fitted.predict(X.iloc[va]))["rmse"])
        mean = float(np.mean(scores)) if scores else np.inf
        if mean < best_rmse:
            best, best_rmse = params, mean
    return best


# ---------------------------------------------------------------------------
# Conformal
# ---------------------------------------------------------------------------


def conformal(train_idx, meta, groups, k_calib: int):
    """Split a fold's training rows into fit and calibration, by group."""
    uniq = list(pd.unique(groups[train_idx]))
    n_cal = max(1, min(len(uniq) - 1, k_calib))
    cal_groups = set(uniq[-n_cal:])
    is_cal = np.array([g in cal_groups for g in groups[train_idx]])
    return train_idx[~is_cal], train_idx[is_cal]


def quantile(values: np.ndarray, level: float) -> float:
    """Finite-sample conformal quantile: the ceil((n+1)*level)-th smallest."""
    v = np.sort(np.asarray(values, float))
    if len(v) == 0:
        return float("nan")
    k = int(np.ceil((len(v) + 1) * level)) - 1
    return float(v[min(max(k, 0), len(v) - 1)])


# ---------------------------------------------------------------------------
# One protocol run
# ---------------------------------------------------------------------------


def run_split(split_name: str, folds, X, y, meta, audit_dupes=True) -> list[dict]:
    groups = meta["plot_id"].to_numpy()
    rows: list[dict] = []
    for fold, (tr, te) in enumerate(folds, start=1):
        Xtr, ytr, Xte, yte = X.iloc[tr], y[tr], X.iloc[te], y[te]
        gtr = groups[tr]
        for name in MODEL_NAMES:
            params = tune(name, Xtr, ytr, gtr) if not is_baseline(name) else {}
            fitted = fit_one(name, params, Xtr, ytr)
            val = _score(name, fitted, Xte, yte)
            train_score = _score(name, fitted, Xtr, ytr)
            row = {"split": split_name, "fold": fold, "model": name,
                   "params": json.dumps(params, sort_keys=True),
                   "n_train": int(len(tr)), "n_test": int(len(te)),
                   "train_rmse": train_score["rmse"],
                   "train_r2": train_score["r2"],
                   **{f"test_{k}": v for k, v in val.items()}}
            if not is_baseline(name):
                fit_idx, cal_idx = conformal(tr, meta, groups, k_calib=2)
                fitted_c = fit_one(name, params, X.iloc[fit_idx], y[fit_idx])
                resid = np.abs(y[cal_idx] - predict_with(name, fitted_c,
                                                         X.iloc[cal_idx]))
                half = {lv: quantile(resid, lv) for lv in INTERVAL_LEVELS}
                pred = predict_with(name, fitted_c, Xte)
                for lv in INTERVAL_LEVELS:
                    cover = float(np.mean(np.abs(yte - pred) <= half[lv]))
                    row[f"coverage_{int(lv * 100)}"] = cover
                    row[f"halfwidth_{int(lv * 100)}"] = half[lv]
                row["n_calibration"] = int(len(cal_idx))
            if audit_dupes:
                key_tr = set(map(tuple, Xtr.to_numpy()))
                row["test_rows_seen_in_train"] = int(
                    sum(tuple(r) in key_tr for r in Xte.to_numpy()))
            rows.append(row)
    return rows


def summarise(runs: pd.DataFrame) -> pd.DataFrame:
    """Mean +- SD across folds, per split and model."""
    g = runs.groupby(["split", "model"])
    out = g.agg(
        folds=("fold", "nunique"),
        r2_mean=("test_r2", "mean"), r2_sd=("test_r2", "std"),
        rmse_mean=("test_rmse", "mean"), rmse_sd=("test_rmse", "std"),
        mae_mean=("test_mae", "mean"), mae_sd=("test_mae", "std"),
        bias_mean=("test_bias", "mean"),
        coverage80_mean=("coverage_80", "mean"),
        coverage90_mean=("coverage_90", "mean"),
        halfwidth80_mean=("halfwidth_80", "mean"),
        halfwidth90_mean=("halfwidth_90", "mean"),
        train_rmse_mean=("train_rmse", "mean"),
        leaked_rows=("test_rows_seen_in_train", "sum"),
    ).reset_index()
    return out.round(4)


def learning_curve(X, y, meta, name: str, params: dict) -> list[dict]:
    """Score the first fold's test on a growing share of its training groups."""
    folds = grouped_folds(meta, N_OUTER)
    tr, te = folds[0]
    groups = meta["plot_id"].to_numpy()
    order = list(pd.unique(groups[tr]))
    out = []
    for frac in (0.25, 0.5, 0.75, 1.0):
        take = max(1, int(round(frac * len(order))))
        keep = set(order[:take])
        rows = tr[np.array([g in keep for g in groups[tr]])]
        if len(rows) < 4:
            continue
        fitted = fit_one(name, params, X.iloc[rows], y[rows])
        val = _score(name, fitted, X.iloc[te], y[te])
        out.append({"groups_used": take, "n_train": int(len(rows)),
                    "train_rmse": _score(name, fitted, X.iloc[rows], y[rows])["rmse"],
                    "test_rmse": val["rmse"], "test_r2": val["r2"]})
    return out


def label_shuffle(X, y, meta, name, params) -> dict:
    """Fit on shuffled targets.  A real signal cannot survive this."""
    rng = np.random.default_rng(SEED)
    groups = meta["plot_id"].to_numpy()
    folds = grouped_folds(meta, N_OUTER)
    r2s, rmses = [], []
    for _ in range(SHUFFLE_RUNS):
        ys = y.to_numpy(float).copy()
        rng.shuffle(ys)
        fold_r2, fold_rmse = [], []
        for tr, te in folds:
            fitted = fit_one(name, params, X.iloc[tr], ys[tr])
            m = metrics(ys[te], predict_with(name, fitted, X.iloc[te]))
            fold_rmse.append(m["rmse"])
            if m["r2"] is not None:
                fold_r2.append(m["r2"])
        r2s.append(float(np.mean(fold_r2)) if fold_r2 else float("nan"))
        rmses.append(float(np.mean(fold_rmse)))
    return {"runs": SHUFFLE_RUNS, "r2_mean": float(np.nanmean(r2s)),
            "r2_sd": float(np.nanstd(r2s)), "rmse_mean": float(np.mean(rmses))}


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------


def _records(df: pd.DataFrame) -> list[dict]:
    """JSON-native records: pandas scalars are boxed, NaN becomes null."""
    return json.loads(df.to_json(orient="records"))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default="export_hw")
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--force", action="store_true",
                    help="write into an output directory that already holds results")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    out = Path(args.out)
    results_path = out / "results.json"
    if results_path.exists() and not args.force:
        raise SystemExit(f"{results_path} already exists; pass --force to replace it. "
                         "Old results are never overwritten silently.")
    out.mkdir(parents=True, exist_ok=True)

    adapter = registry.get(args.dataset)
    X, y, meta, features = adapter.supervised()
    X = X[list(features)]
    y_arr = y.to_numpy(float)
    print(f"dataset {adapter.NAME}: {len(y_arr)} pairs, "
          f"{meta['plot_id'].nunique()} series, features {features}")

    # 1. grouped folds (the main report)
    folds = grouped_folds(meta, N_OUTER)
    runs = pd.DataFrame(run_split("grouped", folds, X, y_arr, meta))
    # 2. forward-in-time single fold (the forecast check)
    tr, te = ordered_split(meta)
    runs = pd.concat([runs, pd.DataFrame(
        run_split("ordered", [(tr, te)], X, y_arr, meta))], ignore_index=True)

    summary = summarise(runs)
    grouped = summary[summary["split"] == "grouped"].set_index("model")

    # 3. verdict against BOTH baselines.  Beating persistence is not enough: a
    #    model that also loses to the constant training mean has learned
    #    nothing, because the mean is the answer it would give with no data at
    #    all.  A model must also score above zero, or it explains none of the
    #    week-to-week variation it is being asked about.
    base_names = ("baseline_persistence", "baseline_train_mean")
    base_rmse = {m: float(grouped.loc[m, "rmse_mean"]) for m in base_names}
    floor_name = min(base_names, key=lambda m: base_rmse[m])
    floor_rmse = base_rmse[floor_name]
    candidates = [m for m in MODEL_NAMES if not is_baseline(m)]
    best = min(candidates, key=lambda m: float(grouped.loc[m, "rmse_mean"]))
    best_rmse = float(grouped.loc[best, "rmse_mean"])
    best_r2 = float(grouped.loc[best, "r2_mean"])
    n_folds = int(grouped.loc[best, "folds"])
    fold_wins = int(sum(
        runs[(runs.split == "grouped") & (runs.model == best)]["test_rmse"].to_numpy()
        < runs[(runs.split == "grouped")
               & (runs.model == floor_name)]["test_rmse"].to_numpy()))
    beats = bool(best_rmse < floor_rmse and fold_wins > n_folds / 2
                 and best_r2 > 0)

    # 4. controls, on the winning family
    best_params = json.loads(
        runs[(runs.split == "grouped") & (runs.model == best)].iloc[0]["params"])
    shuffle = label_shuffle(X, y, meta, best, best_params)
    curve = learning_curve(X, y, meta, best, best_params)

    # 5. full fit + bands
    final = fit_one(best, best_params, X, y_arr)
    joblib.dump(final, out / "model.joblib")
    cuts = np.quantile(y_arr, [1 / 3, 2 / 3]).round(4).tolist()
    bands = {
        "kind": "next_week_soil_water",
        "unit": "percent",
        "cuts": cuts,
        "derived_from": "training target distribution (terciles)",
        "n": int(len(y_arr)),
        "note": ("A position in this week's spread of soil-water readings, not "
                 "a quality grade and not a plant-available-water threshold."),
    }
    (out / "bands.json").write_text(json.dumps(bands, indent=2) + "\n",
                                    encoding="utf-8", newline="\n")

    # A forecast is quoted with an interval or not at all.  The width is the
    # fold-average conformal half-width, because a single serving-time
    # calibration set would be a number the folds never tested.
    interval = {
        "method": "split-conformal, two calibration groups held out of each fit",
        "halfwidth_80_mean": float(grouped.loc[best, "halfwidth80_mean"]),
        "coverage_80_mean": float(grouped.loc[best, "coverage80_mean"]),
        "halfwidth_90_mean": float(grouped.loc[best, "halfwidth90_mean"]),
        "coverage_90_mean": float(grouped.loc[best, "coverage90_mean"]),
        "note": ("Fold averages. The farmer card quotes a forecast only when "
                 "verdict.beats_baseline is true, so while this is false the "
                 "interval is shown to the researcher and nowhere else."),
    }

    # The gate interprets a reading, so its cuts come from the readings, not
    # from the targets the model was scored on.
    reading_cuts = np.quantile(X["moisture_pct"].to_numpy(float),
                               [1 / 3, 2 / 3]).round(4).tolist()
    reading_bands = {
        "moisture_pct": {
            "cuts": reading_cuts,
            "unit": "percent",
            "derived_from": "terciles of the training readings",
            "n": int(len(X)),
            "note": ("A position in the spread of readings the model was "
                     "trained beside. Not a crop-water threshold and not a "
                     "quality grade: no source for such a threshold is "
                     "recorded yet (SOURCES_NEEDED.md)."),
        }
    }
    (out / "reading_bands.json").write_text(
        json.dumps(reading_bands, indent=2) + "\n", encoding="utf-8", newline="\n")

    results = {
        "dataset": adapter.card(),
        "schema": hw_schema.describe(),
        "protocol": {
            "task": "forecast soil water one recorded week ahead",
            "features": list(features),
            "target": adapter.TARGET,
            "groups": "plot-crop series (Plot_ID, crop)",
            "outer_splits": {"grouped": N_OUTER, "ordered": 1},
            "inner_splits": N_INNER,
            "seed": SEED,
            "no_random_row_splits": True,
            "baselines": ["baseline_persistence", "baseline_train_mean"],
            "interval": "split-conformal, calibration groups held out of the fit",
            "shuffle_runs": SHUFFLE_RUNS,
        },
        "verdict": {
            "beats_baseline": beats,
            "bar": ("both baselines, and R2 above zero"),
            "floor_baseline": floor_name,
            "floor_rmse": floor_rmse,
            "baseline_rmse": base_rmse,
            "baseline_r2": {m: float(grouped.loc[m, "r2_mean"]) for m in base_names},
            "best_model": best,
            "best_rmse": best_rmse,
            "best_r2": best_r2,
            "rmse_relative_to_floor": (best_rmse / floor_rmse
                                      if floor_rmse else None),
            "fold_wins": fold_wins,
            "folds": n_folds,
            "statement": (
                f"{best} does not clear the stronger baseline ({floor_name}, "
                f"RMSE {floor_rmse:.3f}): it reached RMSE {best_rmse:.3f} and "
                f"R2 {best_r2:+.3f}, winning {fold_wins} of {n_folds} folds. "
                f"The farmer view therefore reports the reading and its "
                f"position in the range, and no forecast."
                if not beats else
                f"{best} beats the stronger baseline ({floor_name}) in "
                f"{fold_wins} of {n_folds} folds, R2 {best_r2:+.3f}."),
        },
        "summary": _records(summary),
        "controls": {
            "label_shuffle": shuffle,
            "learning_curve": curve,
            "leaked_test_rows": int(runs["test_rows_seen_in_train"].sum()),
            "train_vs_validation": {
                m: {"train_rmse": float(grouped.loc[m, "train_rmse_mean"]),
                    "test_rmse": float(grouped.loc[m, "rmse_mean"])}
                for m in MODEL_NAMES},
        },
        "bands": bands,
        "interval": interval,
        "reading_bands": reading_bands,
        "models": {
            "chosen": best,
            "params": best_params,
            "families": {m: GRID[m] for m in ("ridge", "tree", "boosting")},
            "not_used": {"baseline_train_mean":
                         "kept as a floor, not fitted; a series mean is undefined "
                         "for a plot the model has never seen"},
        },
        "training_week": {"from": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        "environment": {"python": platform.python_version(),
                        "scikit_learn": sklearn.__version__,
                        "numpy": np.__version__, "pandas": pd.__version__},
    }
    results_path.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8", newline="\n")
    runs.to_csv(out / "results_runs.csv", index=False, lineterminator="\n")
    summary.to_csv(out / "results_summary.csv", index=False, lineterminator="\n")
    pd.DataFrame(curve).to_csv(out / "learning_curve.csv", index=False,
                               lineterminator="\n")
    pd.DataFrame([shuffle]).to_csv(out / "label_shuffle.csv", index=False,
                                  lineterminator="\n")

    model_sha = _sha256(out / "model.joblib")
    meta_out = {
        "model_version": f"sha256:{model_sha}",
        "model_sha256": model_sha,
        "results_sha256": _sha256(results_path),
        "feature_order": list(features),
        "target": adapter.TARGET,
        "task": "forecast",
        "dataset": {"name": adapter.NAME, "doi": adapter.DOI,
                    "licence": adapter.LICENCE,
                    "file_sha256": results["dataset"]["files"][0]["sha256"]},
        "bands": bands,
        "interval": interval,
        "reading_bands": reading_bands,
        "beats_baseline": beats,
        "chosen_model": best,
        "params": best_params,
        "environment": results["environment"],
        "trained_at": results["training_week"]["from"],
    }
    (out / "model_meta.json").write_text(json.dumps(meta_out, indent=2) + "\n",
                                         encoding="utf-8", newline="\n")

    print(f"\nverdict: beats_baseline={beats}  best={best}  "
          f"rmse {best_rmse:.3f} vs floor {floor_name} {floor_rmse:.3f}  "
          f"(R2 {results['verdict']['best_r2']:+.3f})")
    print(summary[["split", "model", "r2_mean", "rmse_mean", "coverage80_mean"]]
          .to_string(index=False))
    print(f"\nwrote {out}/ results.json results_runs.csv results_summary.csv "
          f"model.joblib model_meta.json bands.json reading_bands.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
