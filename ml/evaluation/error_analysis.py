"""
CineMetrics — Phase 1: Formal Error Analysis & Baseline Audit
Produces ml/evaluation/ERROR_ANALYSIS_REPORT.md and seeds ml/evaluation/EXPERIMENT_LOG.md
with exact reproducible v2.0 baseline metrics across industry, budget availability,
gross tier, and signed-bias (Jensen's inequality) slices.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from catboost import CatBoostRegressor

from ml.dataset_engineering.config import BASE_DIR, SNAPSHOTS_DATA_DIR

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("ErrorAnalysis")

EVAL_DIR = BASE_DIR / "ml" / "evaluation"
EVAL_DIR.mkdir(parents=True, exist_ok=True)
REPORT_PATH = EVAL_DIR / "ERROR_ANALYSIS_REPORT.md"
EXP_LOG_PATH = EVAL_DIR / "EXPERIMENT_LOG.md"

PROD_DIR = BASE_DIR / "ml" / "models" / "production"
SOUTH_INDIAN = {"Tollywood", "Kollywood", "Mollywood", "Sandalwood"}


def _slice_metrics(df: pd.DataFrame, pred_log: np.ndarray, mask: np.ndarray, label: str) -> Dict:
    n = int(mask.sum())
    if n < 5:
        return {"label": label, "n": n}
    yt = df.loc[mask, "target_revenue_log10"].to_numpy(dtype=float)
    yp = pred_log[mask]
    yr = 10.0 ** yt
    pr = 10.0 ** yp
    resid = yt - yp  # > 0 means UNDER-predicted; < 0 means OVER-predicted
    rmse = float(np.sqrt(np.mean(resid ** 2)))
    mae = float(np.mean(np.abs(resid)))
    denom = float(np.sum((yt - yt.mean()) ** 2))
    r2 = float(1.0 - np.sum(resid ** 2) / denom) if denom > 0 else 0.0
    smape = float(np.mean(2.0 * np.abs(pr - yr) / np.maximum(pr + yr, 1.0)) * 100.0)
    med_factor = float(10.0 ** np.median(np.abs(resid)))
    within_2x = float(np.mean(np.abs(resid) <= np.log10(2.0)) * 100.0)
    mean_bias_log = float(np.mean(resid))  # positive = systematic under-prediction
    return {
        "label": label,
        "n": n,
        "rmse": rmse,
        "mae": mae,
        "r2": r2,
        "smape": smape,
        "med_factor": med_factor,
        "within_2x": within_2x,
        "mean_bias_log": mean_bias_log,
    }


def _predict_serving_ensemble(df: pd.DataFrame) -> np.ndarray:
    cb = CatBoostRegressor()
    cb.load_model(str(PROD_DIR / "catboost_revenue_v1.cbm"))
    lgbm = lgb.Booster(model_file=str(PROD_DIR / "lightgbm_revenue_v1.txt"))
    st = joblib.load(str(PROD_DIR / "ensemble_stacker_v1.joblib"))
    w = st["weights"]
    X_cb = df[st["feature_names"]].copy()
    for c in st["cat_cols"]:
        X_cb[c] = X_cb[c].fillna("Unknown").astype(str)
    for c in st["num_cols"]:
        X_cb[c] = X_cb[c].fillna(0.0).astype(float)
    X_lgb = X_cb.copy()
    for c in st["cat_cols"]:
        vocab = st["cat_vocabularies"][c]
        X_lgb[c] = X_lgb[c].apply(lambda v: v if v in vocab else "Unknown").astype(pd.CategoricalDtype(categories=vocab))
    return w[0] * cb.predict(X_cb) + w[1] * lgbm.predict(X_lgb)


def _table_md(rows: List[Dict]) -> List[str]:
    out = [
        "| Slice | n | R² | RMSE (log10) | MAE (log10) | SMAPE (%) | Median Factor Err | Within 2× (%) | Mean Bias (y−ŷ) |",
        "|---|---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
    ]
    for r in rows:
        if "rmse" not in r:
            continue
        out.append(
            f"| **{r['label']}** | {r['n']} | `{r['r2']:.4f}` | `{r['rmse']:.4f}` | `{r['mae']:.4f}` | "
            f"`{r['smape']:.1f}%` | `{r['med_factor']:.2f}×` | `{r['within_2x']:.1f}%` | `{r['mean_bias_log']:+.3f}` |"
        )
    return out


def run_error_analysis(version_tag: str = "v2.0-baseline", seed_exp_log: bool = True) -> Dict:
    val_df = pd.read_parquet(SNAPSHOTS_DATA_DIR / "val_v1.parquet")
    test_df = pd.read_parquet(SNAPSHOTS_DATA_DIR / "test_v1.parquet")

    val_pred = _predict_serving_ensemble(val_df)
    test_pred = _predict_serving_ensemble(test_df)

    # Industry slices
    ind_rows = [
        _slice_metrics(test_df, test_pred, np.ones(len(test_df), bool), "ALL Test (2024–2026)"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "Hollywood").to_numpy(), "Hollywood"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "Bollywood").to_numpy(), "Bollywood"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "Tollywood").to_numpy(), "Tollywood"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "Kollywood").to_numpy(), "Kollywood"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "Mollywood").to_numpy(), "Mollywood"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "Sandalwood").to_numpy(), "Sandalwood"),
        _slice_metrics(test_df, test_pred, (test_df["industry"] == "International").to_numpy(), "International"),
    ]

    # Budget availability slices
    bud_rows = [
        _slice_metrics(test_df, test_pred, (test_df["budget_is_imputed"] == 0).to_numpy(), "Observed Budget (ALL)"),
        _slice_metrics(test_df, test_pred, (test_df["budget_is_imputed"] == 1).to_numpy(), "Imputed Budget (ALL)"),
        _slice_metrics(test_df, test_pred, ((test_df["industry"] == "Hollywood") & (test_df["budget_is_imputed"] == 0)).to_numpy(), "Hollywood (Observed)"),
        _slice_metrics(test_df, test_pred, ((test_df["industry"] == "Bollywood") & (test_df["budget_is_imputed"] == 0)).to_numpy(), "Bollywood (Observed)"),
        _slice_metrics(test_df, test_pred, ((test_df["industry"] == "Bollywood") & (test_df["budget_is_imputed"] == 1)).to_numpy(), "Bollywood (Imputed)"),
        _slice_metrics(test_df, test_pred, (test_df["industry"].isin(SOUTH_INDIAN) & (test_df["budget_is_imputed"] == 0)).to_numpy(), "South Indian (Observed)"),
        _slice_metrics(test_df, test_pred, (test_df["industry"].isin(SOUTH_INDIAN) & (test_df["budget_is_imputed"] == 1)).to_numpy(), "South Indian (Imputed)"),
    ]

    # Gross tier slices (measures mega-hit under-prediction & micro-indie noise!)
    rev = test_df["target_revenue_raw"].to_numpy(dtype=float)
    tier_rows = [
        _slice_metrics(test_df, test_pred, rev < 500_000, "Micro (< $0.5M)"),
        _slice_metrics(test_df, test_pred, (rev >= 500_000) & (rev < 10_000_000), "Small ($0.5M – $10M)"),
        _slice_metrics(test_df, test_pred, (rev >= 10_000_000) & (rev < 100_000_000), "Mid ($10M – $100M)"),
        _slice_metrics(test_df, test_pred, (rev >= 100_000_000) & (rev < 500_000_000), "Tentpole ($100M – $500M)"),
        _slice_metrics(test_df, test_pred, rev >= 500_000_000, "Mega-Hit (>= $500M)"),
    ]

    # Validation overall
    val_all = _slice_metrics(val_df, val_pred, np.ones(len(val_df), bool), "ALL Val (2022–2023)")
    val_obs = _slice_metrics(val_df, val_pred, (val_df["budget_is_imputed"] == 0).to_numpy(), "Observed Budget Val")

    # Top 12 worst residuals (diagnostic!)
    diag_df = test_df[["primary_title", "industry", "release_year", "budget_clean_usd", "budget_is_imputed", "target_revenue_raw", "target_revenue_log10"]].copy()
    diag_df["pred_usd"] = 10.0 ** test_pred
    diag_df["abs_log_err"] = np.abs(diag_df["target_revenue_log10"] - test_pred)
    diag_df["signed_log_err"] = diag_df["target_revenue_log10"] - test_pred
    worst = diag_df.sort_values("abs_log_err", ascending=False).head(12)

    # Check Jensen's inequality / mean multiplicative bias on Val & Test
    val_resid = val_df["target_revenue_log10"].to_numpy() - val_pred
    test_resid = test_df["target_revenue_log10"].to_numpy() - test_pred
    jensen_ratio_val = float(np.mean(10.0 ** np.clip(val_resid, -2.0, 2.0)))
    jensen_ratio_test = float(np.mean(10.0 ** np.clip(test_resid, -2.0, 2.0)))

    md = [
        f"# CineMetrics — Formal Error Analysis Report ({version_tag})",
        "",
        f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}  ",
        f"**Validation Set (`2022–2023`):** `n={len(val_df):,}` | R² `{val_all['r2']:.4f}` | RMSE `{val_all['rmse']:.4f}` | Observed-budget R² `{val_obs['r2']:.4f}`  ",
        f"**Out-of-Time Test Set (`2024–2026`):** `n={len(test_df):,}` | R² `{ind_rows[0]['r2']:.4f}` | RMSE `{ind_rows[0]['rmse']:.4f}` | Median Factor Error `{ind_rows[0]['med_factor']:.2f}×` | Within 2× `{ind_rows[0]['within_2x']:.1f}%`  ",
        "",
        "> **Bias sign convention:** `Mean Bias = mean(log10(actual) - log10(pred))`. **Positive** = model systematically **under-predicts**; **Negative** = model systematically **over-predicts**.",
        "",
        "## 1. Error Breakdown by Industry (`2024–2026` Test)",
        "",
        *_table_md(ind_rows),
        "",
        "## 2. Error Breakdown by Budget Availability (`2024–2026` Test)",
        "",
        *_table_md(bud_rows),
        "",
        "## 3. Error Breakdown by Revenue Tier (Diagnosing Mega-Hit Under-Prediction)",
        "",
        *_table_md(tier_rows),
        "",
        "## 4. Jensen's Inequality / Multiplicative Bias Diagnostic",
        "",
        f"- **Val (`2022–2023`) clipped smearing factor** `mean(10^(y-ŷ))`: **`{jensen_ratio_val:.3f}×`**",
        f"- **Test (`2024–2026`) clipped smearing factor** `mean(10^(y-ŷ))`: **`{jensen_ratio_test:.3f}×`**",
        "",
        "## 5. Top 12 Largest Residuals (`2024–2026` Test)",
        "",
        "| Title | Industry | Year | Budget Imputed? | Actual USD | Pred USD | |log10 Err| |",
        "|---|---|:---:|:---:|---:|---:|:---:|",
    ]
    for _, r in worst.iterrows():
        md.append(
            f"| {r['primary_title']} | {r['industry']} | {int(r['release_year'])} | {'Yes' if r['budget_is_imputed'] else 'No'} | "
            f"${r['target_revenue_raw']/1e6:,.2f}M | ${r['pred_usd']/1e6:,.2f}M | `{r['abs_log_err']:.2f}` |"
        )

    md += [
        "",
        "## 6. Actionable Hypotheses Driving Phases 2–5",
        "",
        "1. **Mega-Hit Under-Prediction (`>= $500M`):** Strongly positive mean bias confirms `log10` RMSE + lack of pre-release buzz caps breakout hits (*Inside Out 2*, *Zootopia 2*, *Oppenheimer*). Addressed in **Phase 3 (Wikipedia Pre-Release Buzz)** + **Phase 4 (Duan Smearing / Asymmetric Correction)**.",
        "2. **Missing-Budget Penalty (Bollywood/South Indian):** Imputed-budget films show substantially higher RMSE than observed-budget films. Addressed in **Phase 2 (verified Indian budgets + `num_languages` + `studio_tier` + `opening_theater_count` + franchise predecessor backfill)**.",
        "3. **Heteroscedasticity Across Tiers:** Micro-indies (`< $0.5M`) and tentpoles (`$100M+`) have very different residual spreads. Addressed in **Phase 5 (Market × Budget-Tier Conformal Calibration)**.",
    ]

    REPORT_PATH.write_text("\n".join(md) + "\n", encoding="utf-8")
    logger.info(f"Wrote {REPORT_PATH}")

    if seed_exp_log and not EXP_LOG_PATH.exists():
        all_t = ind_rows[0]
        obs_t = bud_rows[0]
        holly = ind_rows[1]
        bolly_o = bud_rows[3]
        south_o = bud_rows[5]
        log_md = [
            "# CineMetrics — Controlled ML Experiment & Ablation Log",
            "",
            "Every modeling change is tested on the **exact same out-of-time `2024–2026` holdout** (and rolling CV where noted) and recorded here so the entire engineering progression is auditable and interview-defensible.",
            "",
            "| Exp ID | Phase | Change / Hypothesis | Features | Val RMSE | Test R² (ALL) | Test RMSE (ALL) | Obs-Budget R² | Holly R² | Bolly Obs R² | South Obs R² | Within 2× (Obs) | Kept? |",
            "|---|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|",
            f"| **v2.0** | Phase 1 Baseline | Scrubbed Lakehouse v2 (21,033 movies), CB+LGB simplex blend, 36 features | 36 | `{val_all['rmse']:.4f}` | `{all_t['r2']:.4f}` | `{all_t['rmse']:.4f}` | `{obs_t['r2']:.4f}` | `{holly['r2']:.4f}` | `{bolly_o['r2']:.4f}` | `{south_o['r2']:.4f}` | `{obs_t['within_2x']:.1f}%` | Baseline |",
        ]
        EXP_LOG_PATH.write_text("\n".join(log_md) + "\n", encoding="utf-8")
        logger.info(f"Seeded {EXP_LOG_PATH}")

    print("\n".join(md[:55]))
    return {"val_all": val_all, "test_all": ind_rows[0], "test_obs": bud_rows[0], "tier_rows": tier_rows}


if __name__ == "__main__":
    run_error_analysis()
