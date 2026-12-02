"""Model selection (training + validation) and the one-time frozen test replay.

    python -m pipeline.models select     # uses data up to the end of validation only
    python -m pipeline.models replay     # only after `config/frozen.json` is committed and tagged
"""
import argparse
import hashlib
import json
import os
import pathlib
import subprocess

import joblib
import numpy as np
import pandas as pd
import psycopg
from sklearn.metrics import average_precision_score
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .evaluate import alert_metrics, day_block_bootstrap, score_metrics
from .features import FEATURES, build_features, load_weather
from .labels import complete_grid, label_origins, load_observations, usable_at

ROOT = pathlib.Path(__file__).resolve().parent.parent
CAL = json.loads((ROOT / "config" / "calendar.json").read_text())
FROZEN = ROOT / "config" / "frozen.json"
MODEL_FILE = ROOT / "models" / "frozen_model.joblib"
NY = "America/New_York"


def ts(key):
    return pd.Timestamp(CAL[key], tz=NY).tz_convert("UTC")


def candidate_models(seed=0):
    return {
        "logistic": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                  LogisticRegression(max_iter=2000, C=1.0)),
        "gboost": HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05,
                                                 max_leaf_nodes=31, random_state=seed),
    }


def predict(name, model, X):
    return X["hist_rate"].to_numpy() if name == "baseline" else model.predict_proba(X[FEATURES])[:, 1]


def purge_boundary(df, end):
    """Drop origins whose 60-minute window crosses a period boundary."""
    return df[df["slot"] <= end - pd.Timedelta(minutes=60)]


def load_frame(conn, end, as_of):
    start = ts("collection_start")
    obs = load_observations(conn, start, end, as_of)
    with conn.cursor() as cur:
        cur.execute("SELECT station_id FROM cohort_stations")
        stations = [r[0] for r in cur.fetchall()]
    labelled = label_origins(complete_grid(obs, stations, start, end))
    return build_features(labelled, load_weather(conn, as_of))


def split(df, lo, hi):
    part = df[(df["slot"] >= lo) & (df["slot"] < hi) & df["eligible"]]
    return purge_boundary(part, hi)


def select(conn, out_dir="reports"):
    """Fit on training labels received by the end of training; compare on validation."""
    val_end = ts("validation_end")
    df = load_frame(conn, val_end, as_of=val_end)  # nothing after validation is read
    train = usable_at(split(df, ts("warmup_end"), ts("train_end")), ts("train_end"))
    val = split(df, ts("train_end"), val_end)
    val_known = val[val["y"].notna()]

    results, fitted = {}, {}
    for name, model in {"baseline": None, **candidate_models()}.items():
        if model is not None:
            model.fit(train[FEATURES], train["y"].astype(int))
        fitted[name] = model
        p = predict(name, model, val_known)
        val_known = val_known.assign(**{f"p_{name}": p})
        val = val.assign(**{f"p_{name}": predict(name, model, val)})
        m = score_metrics(val_known["y"], p)
        m["pr_auc_ci"] = day_block_bootstrap(val_known, "y", f"p_{name}", average_precision_score)
        m["alerts"] = {k: alert_metrics(val, f"p_{name}", k, tuple(CAL["decision_hours_et"]))
                       for k in CAL["dispatch_budgets"]}
        results[name] = m

    best = max(results, key=lambda n: (results[n]["pr_auc"] if not np.isnan(results[n]["pr_auc"]) else -1))
    pathlib.Path(out_dir).mkdir(exist_ok=True)
    pathlib.Path(out_dir, "validation_results.json").write_text(json.dumps(results, indent=2, default=str))
    return best, results, fitted


def freeze(best, conn):
    """Refit the chosen model on training + validation labels received by the freeze time,
    then write the frozen configuration. Commit and tag `test-freeze` before replay."""
    val_end = ts("validation_end")
    df = load_frame(conn, val_end, as_of=val_end)
    fit_rows = usable_at(split(df, ts("warmup_end"), val_end), val_end)
    model = candidate_models()[best] if best != "baseline" else None
    if model is not None:
        model.fit(fit_rows[FEATURES], fit_rows["y"].astype(int))
    MODEL_FILE.parent.mkdir(exist_ok=True)
    joblib.dump({"name": best, "model": model}, MODEL_FILE)
    config = {"model": best, "features": FEATURES, "fit_rows": len(fit_rows),
              "data_cutoff_utc": str(val_end), "primary_budget": CAL["primary_budget"],
              "model_sha256": hashlib.sha256(MODEL_FILE.read_bytes()).hexdigest()}
    FROZEN.write_text(json.dumps(config, indent=2))
    return config


def replay(conn, out_dir="reports"):
    """Offline chronological replay of the sealed test, run once from the tagged commit."""
    if not FROZEN.exists():
        raise SystemExit("config/frozen.json missing: run `select` and freeze first.")
    tags = subprocess.run(["git", "tag", "--points-at", "HEAD"], capture_output=True, text=True).stdout
    if "test-freeze" not in tags.split():
        raise SystemExit("HEAD is not tagged test-freeze; commit and tag the frozen config first.")
    frozen = json.loads(FROZEN.read_text())
    bundle = joblib.load(MODEL_FILE)
    cutoff = ts("outcome_cutoff")
    # Features: each row only uses inputs available by its own decision time (features.py).
    # Labels: only rows available by the outcome-retrieval cutoff.
    df = load_frame(conn, ts("test_end"), as_of=cutoff)
    last = pd.Timestamp(CAL["final_test_origin"], tz=NY).tz_convert("UTC")
    test = df[(df["slot"] >= ts("validation_end")) & (df["slot"] <= last) & df["eligible"]]
    test = test.assign(p=predict(bundle["name"], bundle["model"], test))
    known = test[test["y"].notna()]
    result = {
        "model": frozen["model"],
        "eligible_origins": len(test), "known": len(known), "unknown": int(test["y"].isna().sum()),
        "scores": score_metrics(known["y"], known["p"]),
        "alerts": {k: alert_metrics(test, "p", k, tuple(CAL["decision_hours_et"]))
                   for k in CAL["dispatch_budgets"]},
    }
    pathlib.Path(out_dir).mkdir(exist_ok=True)
    pathlib.Path(out_dir, "test_replay.json").write_text(json.dumps(result, indent=2, default=str))
    test[["slot", "station_id", "p", "y", "unknown_reason"]].to_csv(
        pathlib.Path(out_dir, "test_predictions.csv"), index=False)
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["select", "freeze", "replay"])
    a = p.parse_args()
    url = os.environ.get("DATABASE_URL", "postgresql://citibike:citibike@localhost:5432/citibike")
    with psycopg.connect(url) as conn:
        if a.command == "select":
            best, results, _ = select(conn)
            print(json.dumps({n: {k: r[k] for k in ("pr_auc", "roc_auc", "brier")} for n, r in results.items()},
                             indent=2, default=str))
            print("best on validation:", best)
        elif a.command == "freeze":
            best = json.loads(pathlib.Path("reports/validation_results.json").read_text())
            name = max(best, key=lambda n: best[n]["pr_auc"] or -1)
            print(json.dumps(freeze(name, conn), indent=2))
        else:
            print(json.dumps(replay(conn), indent=2, default=str))


if __name__ == "__main__":
    main()
