"""Metrics: PR-AUC, ROC-AUC, Brier, and hourly top-K alert metrics with unknown labels."""
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score


def score_metrics(y, p) -> dict:
    y = np.asarray(y)
    if len(np.unique(y)) < 2:
        return {"pr_auc": np.nan, "roc_auc": np.nan, "brier": np.nan, "n": len(y), "positives": int(y.sum())}
    return {"pr_auc": average_precision_score(y, p), "roc_auc": roc_auc_score(y, p),
            "brier": brier_score_loss(y, p), "n": len(y), "positives": int(y.sum())}


def decision_rows(df: pd.DataFrame, hours=(6, 22)) -> pd.DataFrame:
    """Eligible origins at hourly decision slots (:00, NY time, hours[0]..hours[1])."""
    local = df["slot"].dt.tz_convert("America/New_York")
    mask = (local.dt.minute == 0) & local.dt.hour.between(*hours) & df["eligible"]
    return df[mask]


def alert_metrics(df: pd.DataFrame, score_col: str, k: int, hours=(6, 22)) -> dict:
    """Per hourly decision: alert the top-k eligible stations by score.
    Precision uses known labels; bounds treat unknown alerts as 0 (lower) or 1 (upper).
    Recall = alerted positives / all known positives among eligible stations at that time.
    Each upcoming empty episode can be alerted at most once per decision, and already-empty
    stations are not eligible, so repeated alerts for an ongoing episode cannot occur."""
    rows = []
    for t, d in decision_rows(df, hours).groupby("slot"):
        top = d.nlargest(k, score_col)
        known = top["y"].notna()
        tp = int((top["y"] == 1).sum())
        positives = int((d["y"] == 1).sum())
        rows.append({
            "decision_time": t, "eligible": len(d), "alerts": len(top),
            "known": int(known.sum()), "unknown": int((~known).sum()),
            "unknown_closure": int((top["unknown_reason"] == "closure").sum()),
            "unknown_incomplete": int((top["unknown_reason"] == "incomplete follow-up").sum()),
            "precision": tp / known.sum() if known.sum() else np.nan,
            "precision_lower": tp / len(top) if len(top) else np.nan,
            "precision_upper": (tp + (~known).sum()) / len(top) if len(top) else np.nan,
            "recall": tp / positives if positives else np.nan,
        })
    per = pd.DataFrame(rows)
    if per.empty:
        return {"decisions": 0}
    return {
        "k": k, "decisions": len(per),
        "eligible_mean": per["eligible"].mean(),
        "known_alerts": int(per["known"].sum()), "unknown_alerts": int(per["unknown"].sum()),
        "unknown_alert_share": per["unknown"].sum() / per["alerts"].sum(),
        "unknown_closure": int(per["unknown_closure"].sum()),
        "unknown_incomplete": int(per["unknown_incomplete"].sum()),
        "precision": per["precision"].mean(), "precision_lower": per["precision_lower"].mean(),
        "precision_upper": per["precision_upper"].mean(), "recall": per["recall"].mean(),
    }


def day_block_bootstrap(df: pd.DataFrame, y_col: str, p_col: str, metric, n_boot=500, seed=0):
    """95% CI for a metric, resampling whole NY days."""
    rng = np.random.default_rng(seed)
    days = df["slot"].dt.tz_convert("America/New_York").dt.date
    groups = {d: g for d, g in df.groupby(days)}
    keys = list(groups)
    vals = []
    for _ in range(n_boot):
        sample = pd.concat([groups[k] for k in rng.choice(keys, size=len(keys), replace=True)])
        if sample[y_col].nunique() == 2:
            vals.append(metric(sample[y_col], sample[p_col]))
    return (np.percentile(vals, 2.5), np.percentile(vals, 97.5)) if vals else (np.nan, np.nan)
