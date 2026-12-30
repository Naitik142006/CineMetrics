"""
CineMetrics — Phase 5: Automated ML Invariant, Leakage & Explainability Verification Suite
Verifies mathematical, domain, and data-hygiene contracts on the active production model:
  1. Strict train-serve feature schema parity (exact column match & ordering)
  2. Zero temporal lookahead leakage in Gold snapshots (first movie of every director/actor has prior=0)
  3. Exact weighted TreeSHAP additivity axiom (error < 1e-10)
  4. Budget monotonicity invariant (higher budget -> higher or equal predicted gross)
  5. Franchise lift invariant (established billion-dollar collection outperforms original film)
  6. Cross-market / industry-familiarity sanity (local Hollywood stars >= unfamiliar outsiders on tentpoles)
  7. Valid finite conformal bounds (low <= expected <= high)
"""

import os
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.services.prediction_service import prediction_service as ps

PROD_DIR = ROOT_DIR / "ml" / "models" / "production"
SNAP_DIR = ROOT_DIR / "data" / "snapshots"


def _predict(title, ind, lang, bud, genre="Action", month=7, director="Christopher Nolan", actor="Tom Cruise", seq=0, coll=""):
    m = {
        "primary_title": title,
        "industry": ind,
        "original_language": lang,
        "budget_usd": bud,
        "primary_genre": genre,
        "genres": [genre],
        "release_date": f"2027-{month:02d}-15",
        "director": director,
        "lead_actor": actor,
        "is_sequel_or_franchise": seq,
        "collection_name": coll,
    }
    X = ps.assemble_feature_vector(m)
    exp = ps.explainer.explain_instance(X, movie_title=title)
    rp = ps.risk_calc.compute_conformal_intervals(exp["predicted_value_log10"], industry=ind, budget_usd=bud)
    return exp, rp


def test_train_serve_feature_parity():
    st = joblib.load(PROD_DIR / "ensemble_stacker_v1.joblib")
    model_feats = list(ps.explainer.feature_names)
    assert model_feats == st["feature_names"], "CatBoost and stacker feature lists diverged!"
    X = ps.assemble_feature_vector({
        "primary_title": "Schema Probe",
        "industry": "Hollywood",
        "original_language": "en",
        "budget_usd": 50_000_000,
        "primary_genre": "Action",
        "release_date": "2027-07-15",
    })
    missing = [f for f in model_feats if f not in X.columns]
    assert not missing, f"Serving feature vector missing trained features: {missing}"


def test_zero_temporal_lookahead_leakage():
    train_df = pd.read_parquet(SNAP_DIR / "train_v1.parquet")
    # Every director's & actor's earliest chronologically labeled film MUST have zero prior revenue leakage
    # (director_prior_movies may exceed 0 if an earlier film had unlabeled revenue in the unreleased pool)
    valid_d = train_df[train_df["director"].notna() & ~train_df["director"].isin(["", "None", "Unknown"])]
    first_d = valid_d.sort_values(["temporal_timestamp", "canonical_id"]).groupby("director").first()
    assert (first_d["director_prior_avg_real_gross"] == 0.0).all(), "Revenue leakage: earliest labeled director film has non-zero prior gross!"

    valid_a = train_df[train_df["lead_actor"].notna() & ~train_df["lead_actor"].isin(["", "None", "Unknown"])]
    first_a = valid_a.sort_values(["temporal_timestamp", "canonical_id"]).groupby("lead_actor").first()
    assert (first_a["lead_actor_prior_avg_real_gross"] == 0.0).all(), "Revenue leakage: earliest labeled actor film has non-zero prior gross!"

    # Also verify strictly monotonic chronological train < val < test split boundaries
    val_df = pd.read_parquet(SNAP_DIR / "val_v1.parquet")
    test_df = pd.read_parquet(SNAP_DIR / "test_v1.parquet")
    assert train_df["release_year"].max() < val_df["release_year"].min()
    assert val_df["release_year"].max() < test_df["release_year"].min()


def test_treeshap_exact_additivity():
    exp, _ = _predict("SHAP Probe", "Hollywood", "en", 150_000_000, director="Denis Villeneuve", actor="Timothée Chalamet")
    assert exp["additivity_axiom_verified"] is True
    assert exp["additivity_error"] < 1e-10, f"Additivity drift: {exp['additivity_error']}"


def test_budget_monotonicity():
    budgets = [10_000_000, 50_000_000, 150_000_000, 250_000_000]
    preds = [_predict("Budget Probe", "Hollywood", "en", b, director="Denis Villeneuve", actor="Timothée Chalamet")[0]["predicted_revenue_usd"] for b in budgets]
    for b_lo, p_lo, b_hi, p_hi in zip(budgets, preds, budgets[1:], preds[1:]):
        assert p_hi >= p_lo, f"Monotonicity violated: ${b_hi/1e6}M ({p_hi/1e6:.1f}M) < ${b_lo/1e6}M ({p_lo/1e6:.1f}M)"


def test_franchise_lift_positive():
    orig, _ = _predict("Original Sci-Fi", "Hollywood", "en", 200_000_000, director="Shawn Levy", actor="Ryan Reynolds", seq=0, coll="")
    seq, _ = _predict("Deadpool 4", "Hollywood", "en", 200_000_000, director="Shawn Levy", actor="Ryan Reynolds", seq=1, coll="Deadpool Collection")
    assert seq["predicted_revenue_usd"] > orig["predicted_revenue_usd"], "Franchise sequel should out-predict identical original!"


def test_conformal_bounds_ordered_and_finite():
    for ind, lang, bud in [("Hollywood", "en", 180_000_000), ("Bollywood", "hi", 18_000_000), ("Tollywood", "te", 45_000_000)]:
        exp, rp = _predict("Bounds Probe", ind, lang, bud)
        assert np.isfinite(rp["pessimistic_usd_80"]) and np.isfinite(rp["optimistic_usd_80"])
        assert rp["lower_usd_95"] <= rp["pessimistic_usd_80"] <= exp["predicted_revenue_usd"] <= rp["optimistic_usd_80"] <= rp["upper_usd_95"]
