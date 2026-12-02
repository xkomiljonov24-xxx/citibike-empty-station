"""Primary hypothesis: weekday vs weekend daily morning empty share (exploratory).

Daily share = empty / (fresh, installed, renting) cohort observations at 07:00-09:50 NY time,
empty stations included. Holidays (26-27 Nov) are excluded in advance.

Dependence between days: regression on a weekend indicator with continuous-time AR(1) errors,
corr(e_i, e_j) = rho ** |day_i - day_j|, using actual calendar-day distances so that gaps from
excluded days are respected. rho is estimated by maximum likelihood (GLS). Sensitivity: OLS with
a HAC (Bartlett) covariance whose weights also use calendar-day distance.
Run only after the test-freeze tag exists (see docs/decisions.md D1).
"""
import numpy as np
import pandas as pd
from scipy import stats

NY = "America/New_York"
EXCLUDED = {pd.Timestamp("2026-11-26").date(), pd.Timestamp("2026-11-27").date()}

DAILY_SQL = """
SELECT (c.scheduled_slot AT TIME ZONE 'America/New_York')::date AS day_et,
       avg((c.num_bikes_available = 0)::int)::float AS empty_share, count(*) AS n
FROM canonical_observations c JOIN cohort_stations USING (station_id)
WHERE c.is_fresh AND c.is_installed AND c.is_renting
  AND c.available_at <= %(as_of)s
  AND extract(hour FROM c.scheduled_slot AT TIME ZONE 'America/New_York') BETWEEN 7 AND 9
GROUP BY 1 ORDER BY 1
"""


def daily_shares(conn, as_of) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(DAILY_SQL, {"as_of": as_of})
        df = pd.DataFrame(cur.fetchall(), columns=["day_et", "empty_share", "n"])
    df = df[~df["day_et"].isin(EXCLUDED)].reset_index(drop=True)
    df["weekend"] = pd.to_datetime(df["day_et"]).dt.dayofweek.ge(5).astype(int)
    return df


def _design(df):
    X = np.column_stack([np.ones(len(df)), df["weekend"].to_numpy()])
    t = (pd.to_datetime(df["day_et"]) - pd.to_datetime(df["day_et"]).min()).dt.days.to_numpy()
    return X, df["empty_share"].to_numpy(), t


def gls_ar1(df: pd.DataFrame, alpha=0.05) -> dict:
    X, y, t = _design(df)
    n, k = X.shape
    dist = np.abs(t[:, None] - t[None, :])
    best = None
    for rho in np.linspace(0.0, 0.95, 96):
        R = rho ** dist
        Ri = np.linalg.inv(R)
        XtRi = X.T @ Ri
        beta = np.linalg.solve(XtRi @ X, XtRi @ y)
        r = y - X @ beta
        sigma2 = (r @ Ri @ r) / n
        loglik = -0.5 * (n * np.log(sigma2) + np.linalg.slogdet(R)[1])
        if best is None or loglik > best[0]:
            best = (loglik, rho, beta, Ri, r)
    _, rho, beta, Ri, r = best
    sigma2 = (r @ Ri @ r) / (n - k)
    cov = sigma2 * np.linalg.inv(X.T @ Ri @ X)
    se = np.sqrt(cov[1, 1])
    df_t = n - k - 1  # one extra degree of freedom spent on rho
    tval = beta[1] / se
    q = stats.t.ppf(1 - alpha / 2, df_t)
    return {"method": "GLS with continuous-time AR(1) errors", "rho": float(rho),
            "weekend_effect": float(beta[1]), "se": float(se), "t": float(tval), "df": df_t,
            "p_value": float(2 * stats.t.sf(abs(tval), df_t)),
            "ci95": (float(beta[1] - q * se), float(beta[1] + q * se)),
            "n_days": n, "n_weekend_days": int(X[:, 1].sum())}


def ols_hac(df: pd.DataFrame, max_lag_days=2, alpha=0.05) -> dict:
    X, y, t = _design(df)
    n, k = X.shape
    beta = np.linalg.lstsq(X, y, rcond=None)[0]
    u = y - X @ beta
    dist = np.abs(t[:, None] - t[None, :])
    w = np.clip(1 - dist / (max_lag_days + 1), 0, None)  # Bartlett weights on calendar distance
    meat = (X * u[:, None]).T @ w @ (X * u[:, None])
    bread = np.linalg.inv(X.T @ X)
    cov = bread @ meat @ bread * n / (n - k)
    se = np.sqrt(cov[1, 1])
    tval = beta[1] / se
    q = stats.t.ppf(1 - alpha / 2, n - k)
    return {"method": f"OLS with calendar-distance HAC (Bartlett, {max_lag_days} days)",
            "weekend_effect": float(beta[1]), "se": float(se), "t": float(tval),
            "p_value": float(2 * stats.t.sf(abs(tval), n - k)),
            "ci95": (float(beta[1] - q * se), float(beta[1] + q * se))}
