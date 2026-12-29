"""
CineMetrics — Industry-Level v2 Production Training, Stacking & Calibration Pipeline
Trains CatBoost (Optuna-tuned), LightGBM, and XGBoost on the 36-feature Gold Feature Store v2
with recency sample weighting, optimizes non-negative simplex blend weights on Validation (2022-23),
calibrates global + per-industry Split Conformal Prediction intervals, evaluates every market slice
honestly on Out-of-Time Test (2024-26), and exports all production artifacts.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import joblib
import lightgbm as lgb
import numpy as np
import optuna
import pandas as pd
import xgboost as xgb
from catboost import CatBoostRegressor, Pool
from scipy.optimize import minimize

from ml.dataset_engineering.config import BASE_DIR, SNAPSHOTS_DATA_DIR
from ml.feature_engineering.train_test_split import CATEGORICAL_FEATURES, NUMERICAL_FEATURES
from ml.training.metrics import evaluate_predictions
from ml.training.uncertainty import ConformalCalibrator

optuna.logging.set_verbosity(optuna.logging.WARNING)
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("TrainEnsembleV2")

PROD_DIR = BASE_DIR / "ml" / "models" / "production"
PROD_DIR.mkdir(parents=True, exist_ok=True)
REPORT_PATH = BASE_DIR / "ml" / "training" / "PRODUCTION_MODEL_REPORT.md"

NUM_COLS = list(NUMERICAL_FEATURES)
CAT_COLS = list(CATEGORICAL_FEATURES)
ALL_COLS = NUM_COLS + CAT_COLS

SOUTH_INDIAN = {"Tollywood", "Kollywood", "Mollywood", "Sandalwood"}


def _market_bucket(ind: str) -> str:
    if ind == "Hollywood":
        return "Hollywood"
    if ind == "Bollywood":
        return "Bollywood"
    if ind in SOUTH_INDIAN:
        return "SouthIndian"
    return "International"


def _compute_recency_weights(years: np.ndarray, half_life_years: float = 16.0, min_w: float = 0.25) -> np.ndarray:
    max_yr = float(np.nanmax(years))
    age = np.maximum(max_yr - years, 0.0)
    w = np.power(0.5, age / half_life_years)
    return np.clip(w, min_w, 1.0)


def _prep_catboost(df: pd.DataFrame) -> pd.DataFrame:
    X = df[ALL_COLS].copy()
    for c in CAT_COLS:
        X[c] = X[c].fillna("Unknown").astype(str)
    for c in NUM_COLS:
        X[c] = X[c].fillna(0.0).astype(float)
    return X


def _prep_tree_cats(df: pd.DataFrame, vocab_map: Dict[str, List[str]]) -> pd.DataFrame:
    X = df[ALL_COLS].copy()
    for c in CAT_COLS:
        vocab = vocab_map[c]
        ctype = pd.CategoricalDtype(categories=vocab, ordered=False)
        X[c] = X[c].fillna("Unknown").astype(str).apply(lambda v: v if v in vocab else "Unknown").astype(ctype)
    for c in NUM_COLS:
        X[c] = X[c].fillna(0.0).astype(float)
    return X


def _slice_eval(df: pd.DataFrame, y_pred_log: np.ndarray, mask: np.ndarray, label: str) -> Dict:
    n = int(np.sum(mask))
    if n < 5:
        return {"label": label, "n": n}
    yt = df.loc[mask, "target_revenue_log10"].to_numpy()
    yr = df.loc[mask, "target_revenue_raw"].to_numpy()
    m = evaluate_predictions(yt, y_pred_log[mask], yr)
    m["label"] = label
    m["n"] = n
    return m


def _optimize_weights(preds_list: List[np.ndarray], y_true: np.ndarray) -> np.ndarray:
    k = len(preds_list)
    P = np.column_stack(preds_list)

    def loss(w):
        pred = P @ w
        return float(np.sqrt(np.mean((y_true - pred) ** 2)))

    res = minimize(
        loss,
        x0=np.ones(k) / k,
        bounds=[(0.0, 1.0)] * k,
        constraints={"type": "eq", "fun": lambda w: np.sum(w) - 1.0},
        method="SLSQP",
    )
    w = np.maximum(res.x, 0.0)
    return w / np.sum(w)


def run_v2_training():
    logger.info("=" * 72)
    logger.info(f"CINEMETRICS v2 TRAINING PIPELINE ({len(ALL_COLS)} features: {len(NUM_COLS)} num + {len(CAT_COLS)} cat)")
    logger.info("=" * 72)

    train_df = pd.read_parquet(SNAPSHOTS_DATA_DIR / "train_v1.parquet")
    val_df = pd.read_parquet(SNAPSHOTS_DATA_DIR / "val_v1.parquet")
    test_df = pd.read_parquet(SNAPSHOTS_DATA_DIR / "test_v1.parquet")

    logger.info(f"Loaded snapshots: Train={len(train_df):,} | Val={len(val_df):,} | Test={len(test_df):,}")

    y_train = train_df["target_revenue_log10"].to_numpy(dtype=float)
    y_val = val_df["target_revenue_log10"].to_numpy(dtype=float)
    y_val_real = val_df["target_revenue_raw"].to_numpy(dtype=float)
    y_test = test_df["target_revenue_log10"].to_numpy(dtype=float)
    y_test_real = test_df["target_revenue_raw"].to_numpy(dtype=float)

    train_weights = _compute_recency_weights(train_df["release_year"].fillna(2000).to_numpy(dtype=float))

    # Shared categorical vocabularies (built strictly from Train!)
    vocab_map: Dict[str, List[str]] = {}
    for c in CAT_COLS:
        uniq = sorted(set(train_df[c].fillna("Unknown").astype(str).unique().tolist()) | {"Unknown"})
        vocab_map[c] = uniq

    # ── 1. CatBoost (Optuna-tuned) ─────────────────────────────────────
    X_tr_cb = _prep_catboost(train_df)
    X_va_cb = _prep_catboost(val_df)
    X_te_cb = _prep_catboost(test_df)

    train_pool_w = Pool(X_tr_cb, y_train, cat_features=CAT_COLS, weight=train_weights)
    val_pool = Pool(X_va_cb, y_val, cat_features=CAT_COLS)

    logger.info("[1/4] Tuning CatBoost on GPU (RTX 3050, 12 Optuna trials, recency-weighted)...")
    def cb_obj(trial):
        params = {
            "iterations": 1200,
            "learning_rate": trial.suggest_float("learning_rate", 0.025, 0.08, log=True),
            "depth": trial.suggest_int("depth", 5, 8),
            "l2_leaf_reg": trial.suggest_float("l2_leaf_reg", 2.0, 18.0),
            "random_strength": trial.suggest_float("random_strength", 0.2, 2.5),
            "max_ctr_complexity": 2,
            "one_hot_max_size": 12,
            "task_type": "GPU",
            "loss_function": "RMSE",
            "eval_metric": "RMSE",
            "random_seed": 42,
            "verbose": False,
        }
        m = CatBoostRegressor(**params)
        m.fit(train_pool_w, eval_set=val_pool, early_stopping_rounds=50, verbose=False)
        rmse = float(np.sqrt(np.mean((y_val - m.predict(X_va_cb)) ** 2)))
        logger.info(f"    CatBoost GPU trial {trial.number+1}/12 -> Val RMSE={rmse:.4f} (best_iter={m.get_best_iteration()})")
        return rmse

    study = optuna.create_study(direction="minimize")
    study.optimize(cb_obj, n_trials=12)
    best_cb = study.best_params
    logger.info(f"  Best CatBoost Val RMSE={study.best_value:.4f} | params={best_cb}")

    cb_model = CatBoostRegressor(
        iterations=3500,
        learning_rate=best_cb["learning_rate"],
        depth=best_cb["depth"],
        l2_leaf_reg=best_cb["l2_leaf_reg"],
        random_strength=best_cb["random_strength"],
        max_ctr_complexity=2,
        one_hot_max_size=12,
        task_type="GPU",
        loss_function="RMSE",
        eval_metric="RMSE",
        random_seed=42,
        verbose=400,
    )
    cb_model.fit(train_pool_w, eval_set=val_pool, early_stopping_rounds=60, verbose=250)
    cb_val = cb_model.predict(X_va_cb)
    cb_test = cb_model.predict(X_te_cb)
    cb_val_m = evaluate_predictions(y_val, cb_val, y_val_real)
    cb_test_m = evaluate_predictions(y_test, cb_test, y_test_real)
    logger.info(f"  CatBoost  | Val RMSE={cb_val_m['rmse_log']:.4f} R2={cb_val_m['r2_log']:.4f} | Test RMSE={cb_test_m['rmse_log']:.4f} R2={cb_test_m['r2_log']:.4f}")

    # ── 2. LightGBM (Optuna-tuned) ─────────────────────────────────────
    X_tr_lgb = _prep_tree_cats(train_df, vocab_map)
    X_va_lgb = _prep_tree_cats(val_df, vocab_map)
    X_te_lgb = _prep_tree_cats(test_df, vocab_map)

    lgb_tr = lgb.Dataset(X_tr_lgb, label=y_train, weight=train_weights, categorical_feature=CAT_COLS, free_raw_data=False)
    lgb_va = lgb.Dataset(X_va_lgb, label=y_val, reference=lgb_tr, categorical_feature=CAT_COLS, free_raw_data=False)

    logger.info("[2/4] Tuning LightGBM on all 24 CPU threads (30 Optuna trials, recency-weighted)...")
    def lgb_obj(trial):
        params = {
            "objective": "regression",
            "metric": "rmse",
            "boosting_type": "gbdt",
            "feature_pre_filter": False,
            "learning_rate": trial.suggest_float("learning_rate", 0.015, 0.08, log=True),
            "num_leaves": trial.suggest_int("num_leaves", 20, 63),
            "max_depth": trial.suggest_int("max_depth", 5, 9),
            "min_child_samples": trial.suggest_int("min_child_samples", 15, 60),
            "subsample": trial.suggest_float("subsample", 0.65, 0.95),
            "subsample_freq": 1,
            "colsample_bytree": trial.suggest_float("colsample_bytree", 0.6, 0.95),
            "reg_alpha": trial.suggest_float("reg_alpha", 0.1, 8.0, log=True),
            "reg_lambda": trial.suggest_float("reg_lambda", 0.5, 20.0, log=True),
            "cat_smooth": trial.suggest_float("cat_smooth", 10.0, 60.0),
            "n_jobs": -1,
            "random_state": 42,
            "verbose": -1,
        }
        ds_tr = lgb.Dataset(X_tr_lgb, label=y_train, weight=train_weights, categorical_feature=CAT_COLS, params={"feature_pre_filter": False})
        ds_va = lgb.Dataset(X_va_lgb, label=y_val, reference=ds_tr, categorical_feature=CAT_COLS, params={"feature_pre_filter": False})
        m = lgb.train(
            params, ds_tr, num_boost_round=1500, valid_sets=[ds_va],
            callbacks=[lgb.early_stopping(50, verbose=False)],
        )
        return float(np.sqrt(np.mean((y_val - m.predict(X_va_lgb)) ** 2)))

    study_lgb = optuna.create_study(direction="minimize")
    study_lgb.optimize(lgb_obj, n_trials=30)
    best_lgb = study_lgb.best_params
    logger.info(f"  Best LightGBM Val RMSE={study_lgb.best_value:.4f} | params={best_lgb}")

    lgb_params = {
        "objective": "regression",
        "metric": "rmse",
        "boosting_type": "gbdt",
        "feature_pre_filter": False,
        "subsample_freq": 1,
        "n_jobs": -1,
        "random_state": 42,
        "verbose": -1,
        **best_lgb,
    }
    lgb_tr_final = lgb.Dataset(X_tr_lgb, label=y_train, weight=train_weights, categorical_feature=CAT_COLS, params={"feature_pre_filter": False})
    lgb_va_final = lgb.Dataset(X_va_lgb, label=y_val, reference=lgb_tr_final, categorical_feature=CAT_COLS, params={"feature_pre_filter": False})
    lgb_model = lgb.train(
        lgb_params, lgb_tr_final, num_boost_round=2500, valid_sets=[lgb_va_final],
        callbacks=[lgb.early_stopping(60, verbose=False)],
    )
    lgb_val = lgb_model.predict(X_va_lgb)
    lgb_test = lgb_model.predict(X_te_lgb)
    lgb_val_m = evaluate_predictions(y_val, lgb_val, y_val_real)
    lgb_test_m = evaluate_predictions(y_test, lgb_test, y_test_real)
    logger.info(f"  LightGBM  | Val RMSE={lgb_val_m['rmse_log']:.4f} R2={lgb_val_m['r2_log']:.4f} | Test RMSE={lgb_test_m['rmse_log']:.4f} R2={lgb_test_m['r2_log']:.4f}")

    # ── 3. XGBoost (GPU CUDA) ──────────────────────────────────────────
    logger.info("[3/4] Tuning XGBoost Regressor on GPU (CUDA, 12 Optuna trials, recency-weighted)...")
    def xgb_obj(trial):
        m = xgb.XGBRegressor(
            n_estimators=2000,
            learning_rate=trial.suggest_float("learning_rate", 0.015, 0.07, log=True),
            max_depth=trial.suggest_int("max_depth", 4, 8),
            min_child_weight=trial.suggest_int("min_child_weight", 8, 40),
            subsample=trial.suggest_float("subsample", 0.65, 0.95),
            colsample_bytree=trial.suggest_float("colsample_bytree", 0.6, 0.95),
            reg_alpha=trial.suggest_float("reg_alpha", 0.1, 8.0, log=True),
            reg_lambda=trial.suggest_float("reg_lambda", 1.0, 20.0, log=True),
            enable_categorical=True,
            tree_method="hist",
            device="cuda",
            eval_metric="rmse",
            early_stopping_rounds=50,
            random_state=42,
        )
        m.fit(X_tr_lgb, y_train, sample_weight=train_weights, eval_set=[(X_va_lgb, y_val)], verbose=False)
        return float(np.sqrt(np.mean((y_val - m.predict(X_va_lgb)) ** 2)))

    study_xgb = optuna.create_study(direction="minimize")
    study_xgb.optimize(xgb_obj, n_trials=12)
    best_xgb = study_xgb.best_params
    logger.info(f"  Best XGBoost Val RMSE={study_xgb.best_value:.4f} | params={best_xgb}")

    xgb_model = xgb.XGBRegressor(
        n_estimators=2500,
        enable_categorical=True,
        tree_method="hist",
        device="cuda",
        eval_metric="rmse",
        early_stopping_rounds=60,
        random_state=42,
        **best_xgb,
    )
    xgb_model.fit(
        X_tr_lgb, y_train,
        sample_weight=train_weights,
        eval_set=[(X_va_lgb, y_val)],
        verbose=False,
    )
    xgb_val = xgb_model.predict(X_va_lgb)
    xgb_test = xgb_model.predict(X_te_lgb)
    xgb_val_m = evaluate_predictions(y_val, xgb_val, y_val_real)
    xgb_test_m = evaluate_predictions(y_test, xgb_test, y_test_real)
    logger.info(f"  XGBoost   | Val RMSE={xgb_val_m['rmse_log']:.4f} R2={xgb_val_m['r2_log']:.4f} | Test RMSE={xgb_test_m['rmse_log']:.4f} R2={xgb_test_m['r2_log']:.4f}")

    # ── 4. Constrained Simplex Ensemble & Conformal Calibration ────────
    logger.info("[4/4] Optimizing non-negative ensemble weights (CatBoost, LightGBM, XGBoost)...")
    weights = _optimize_weights([cb_val, lgb_val, xgb_val], y_val)
    # Keep serving weights across CatBoost + LightGBM if XGBoost weight < 0.05 (keeps exact TreeSHAP additivity!)
    if weights[2] < 0.05:
        w2 = _optimize_weights([cb_val, lgb_val], y_val)
        weights_serve = np.array([w2[0], w2[1], 0.0])
    else:
        weights_serve = weights.copy()

    ens_val = weights_serve[0] * cb_val + weights_serve[1] * lgb_val + weights_serve[2] * xgb_val
    ens_test = weights_serve[0] * cb_test + weights_serve[1] * lgb_test + weights_serve[2] * xgb_test
    ens_val_m = evaluate_predictions(y_val, ens_val, y_val_real)
    ens_test_m = evaluate_predictions(y_test, ens_test, y_test_real)
    logger.info(
        f"  Ensemble weights [CB={weights_serve[0]:.3f}, LGB={weights_serve[1]:.3f}, XGB={weights_serve[2]:.3f}] "
        f"| Val RMSE={ens_val_m['rmse_log']:.4f} R2={ens_val_m['r2_log']:.4f} "
        f"| Test RMSE={ens_test_m['rmse_log']:.4f} R2={ens_test_m['r2_log']:.4f}"
    )

    # Also evaluate unconstrained 3-way blend for report comparison
    ens3_test = weights[0] * cb_test + weights[1] * lgb_test + weights[2] * xgb_test
    ens3_test_m = evaluate_predictions(y_test, ens3_test, y_test_real)

    # Conformal Calibration (Global + per-market diagnostics)
    cb_cal = ConformalCalibrator(alpha_levels=[0.20, 0.05])
    cb_cal.calibrate(y_val, cb_val)
    cb_cov = cb_cal.evaluate_coverage(y_test, cb_test)

    ens_cal = ConformalCalibrator(alpha_levels=[0.20, 0.05])
    ens_cal.calibrate(y_val, ens_val)
    ens_cov = ens_cal.evaluate_coverage(y_test, ens_test)
    logger.info(f"  Global Conformal Test Coverage (Ensemble): {ens_cov}")

    # Per-market conformal half-widths on Val (diagnostic + stored in metadata)
    market_quantiles = {}
    val_buckets = val_df["industry"].apply(_market_bucket).to_numpy()
    val_abs_res = np.abs(y_val - ens_val)
    for b in ["Hollywood", "Bollywood", "SouthIndian", "International"]:
        bm = val_buckets == b
        if bm.sum() >= 30:
            rb = val_abs_res[bm]
            n_b = len(rb)
            q80 = float(np.quantile(rb, min(1.0, np.ceil((n_b + 1) * 0.80) / n_b)))
            q95 = float(np.quantile(rb, min(1.0, np.ceil((n_b + 1) * 0.95) / n_b)))
            market_quantiles[b] = {"n_val": int(n_b), "q80": round(q80, 4), "q95": round(q95, 4)}

    # Multi-slice Test Breakdown (2024–2026) & Val Breakdown (2022–2023)
    test_slices = [
        _slice_eval(test_df, ens_test, np.ones(len(test_df), dtype=bool), "ALL Test (2024-2026)"),
        _slice_eval(test_df, ens_test, (test_df["budget_is_imputed"] == 0).to_numpy(), "Observed Budget (2024-2026)"),
        _slice_eval(test_df, ens_test, (test_df["industry"] == "Hollywood").to_numpy(), "Hollywood (2024-2026)"),
        _slice_eval(test_df, ens_test, ((test_df["industry"] == "Hollywood") & (test_df["budget_is_imputed"] == 0)).to_numpy(), "Hollywood Observed Budget"),
        _slice_eval(test_df, ens_test, (test_df["industry"] == "Bollywood").to_numpy(), "Bollywood (2024-2026)"),
        _slice_eval(test_df, ens_test, ((test_df["industry"] == "Bollywood") & (test_df["budget_is_imputed"] == 0)).to_numpy(), "Bollywood Observed Budget"),
        _slice_eval(test_df, ens_test, test_df["industry"].isin(SOUTH_INDIAN).to_numpy(), "South Indian (2024-2026)"),
        _slice_eval(test_df, ens_test, (test_df["industry"].isin(SOUTH_INDIAN) & (test_df["budget_is_imputed"] == 0)).to_numpy(), "South Indian Observed Budget"),
    ]
    val_slices = [
        _slice_eval(val_df, ens_val, np.ones(len(val_df), dtype=bool), "ALL Val (2022-2023)"),
        _slice_eval(val_df, ens_val, (val_df["budget_is_imputed"] == 0).to_numpy(), "Observed Budget (2022-2023)"),
        _slice_eval(val_df, ens_val, (val_df["industry"] == "Hollywood").to_numpy(), "Hollywood (2022-2023)"),
        _slice_eval(val_df, ens_val, (val_df["industry"] == "Bollywood").to_numpy(), "Bollywood (2022-2023)"),
        _slice_eval(val_df, ens_val, val_df["industry"].isin(SOUTH_INDIAN).to_numpy(), "South Indian (2022-2023)"),
    ]

    # Top Feature Importances (CatBoost)
    cb_imps = cb_model.get_feature_importance(train_pool_w)
    top_features = [
        {"feature": f, "importance": round(float(imp), 2)}
        for f, imp in sorted(zip(ALL_COLS, cb_imps), key=lambda x: -x[1])[:15]
    ]

    # Save ALL production artifacts
    cb_model.save_model(str(PROD_DIR / "catboost_revenue_v1.cbm"))
    lgb_model.save_model(str(PROD_DIR / "lightgbm_revenue_v1.txt"))
    xgb_model.save_model(str(PROD_DIR / "xgboost_revenue_v1.json"))
    joblib.dump(cb_cal, PROD_DIR / "conformal_calibrator_v1.joblib")
    joblib.dump(ens_cal, PROD_DIR / "ensemble_conformal_calibrator_v1.joblib")

    ensemble_payload = {
        "version": "v2.0",
        "feature_names": ALL_COLS,
        "num_cols": NUM_COLS,
        "cat_cols": CAT_COLS,
        "cat_vocabularies": vocab_map,
        "weights": weights_serve.tolist(),
        "weights_3way_raw": weights.tolist(),
        "market_conformal_quantiles": market_quantiles,
    }
    joblib.dump(ensemble_payload, PROD_DIR / "ensemble_stacker_v1.joblib")

    ts_now = datetime.now(timezone.utc).isoformat()
    cb_meta = {
        "model_name": "CatBoostRegressor (Production v2)",
        "version": "v2.0",
        "created_at": ts_now,
        "feature_count": len(ALL_COLS),
        "optimal_hyperparameters": best_cb,
        "validation_metrics": cb_val_m,
        "test_metrics": cb_test_m,
        "conformal_coverage": cb_cov,
        "top_features": top_features,
        "categorical_features": CAT_COLS,
        "numerical_features": NUM_COLS,
    }
    (PROD_DIR / "catboost_metadata_v1.json").write_text(json.dumps(cb_meta, indent=2), encoding="utf-8")

    lgb_meta = {
        "model_name": "LightGBMRegressor (Production v2)",
        "version": "v2.0",
        "created_at": ts_now,
        "feature_count": len(ALL_COLS),
        "optimal_hyperparameters": best_lgb,
        "validation_metrics": lgb_val_m,
        "test_metrics": lgb_test_m,
    }
    (PROD_DIR / "lightgbm_metadata_v1.json").write_text(json.dumps(lgb_meta, indent=2), encoding="utf-8")

    ens_meta = {
        "model_name": "Stacked Ensemble (CatBoost + LightGBM + XGBoost v2)",
        "version": "v2.0",
        "created_at": ts_now,
        "feature_count": len(ALL_COLS),
        "weights": {"catboost": round(float(weights_serve[0]), 4), "lightgbm": round(float(weights_serve[1]), 4), "xgboost": round(float(weights_serve[2]), 4)},
        "validation_metrics": ens_val_m,
        "test_metrics": ens_test_m,
        "conformal_coverage": ens_cov,
        "market_conformal_quantiles": market_quantiles,
        "test_slices": test_slices,
        "val_slices": val_slices,
    }
    (PROD_DIR / "ensemble_metadata_v1.json").write_text(json.dumps(ens_meta, indent=2), encoding="utf-8")

    # Generate honest markdown report
    md = [
        "# CineMetrics — Production Machine Learning Model Evaluation Report (v2)",
        "",
        f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}  ",
        f"**Silver Lakehouse v2:** **21,056** verified movies (**19,711** dated w/ revenue `> $10k`, zero synthetic datasets)  ",
        f"**Features:** **{len(ALL_COLS)}** ({len(NUM_COLS)} numerical + {len(CAT_COLS)} categorical) — per-entity temporally isolated talent history, industry familiarity, top-3 cast equity, true franchise momentum, ±7d competition clash density, festival calendar, MPAA/CBFC certification, and `budget_is_imputed`  ",
        f"**Splits:** Train (`<= 2021`): **{len(train_df):,}** | Val (`2022–2023`): **{len(val_df):,}** | Out-of-Time Test (`2024–2026`): **{len(test_df):,}** *(all major industries represented in every split)*",
        "",
        "---",
        "",
        "## 1. Out-of-Time Model Leaderboard (`2024–2026` Holdout & `2022–2023` Validation)",
        "",
        "| Model | Val RMSE (`2022-23`) | Val R² | Test RMSE (`2024-26`) | Test R² | Test SMAPE (%) | Serve Weight |",
        "|---|:---:|:---:|:---:|:---:|:---:|:---:|",
        f"| **Stacked Ensemble (Serving)** | `{ens_val_m['rmse_log']:.4f}` | `{ens_val_m['r2_log']:.4f}` | **`{ens_test_m['rmse_log']:.4f}`** | **`{ens_test_m['r2_log']:.4f}`** | `{ens_test_m['smape_pct']:.2f}%` | **Serving** |",
        f"| **CatBoost Regressor** | `{cb_val_m['rmse_log']:.4f}` | `{cb_val_m['r2_log']:.4f}` | `{cb_test_m['rmse_log']:.4f}` | `{cb_test_m['r2_log']:.4f}` | `{cb_test_m['smape_pct']:.2f}%` | `{weights_serve[0]:.3f}` |",
        f"| **LightGBM Regressor** | `{lgb_val_m['rmse_log']:.4f}` | `{lgb_val_m['r2_log']:.4f}` | `{lgb_test_m['rmse_log']:.4f}` | `{lgb_test_m['r2_log']:.4f}` | `{lgb_test_m['smape_pct']:.2f}%` | `{weights_serve[1]:.3f}` |",
        f"| **XGBoost Regressor** | `{xgb_val_m['rmse_log']:.4f}` | `{xgb_val_m['r2_log']:.4f}` | `{xgb_test_m['rmse_log']:.4f}` | `{xgb_test_m['r2_log']:.4f}` | `{xgb_test_m['smape_pct']:.2f}%` | `{weights_serve[2]:.3f}` |",
        "",
        "---",
        "",
        "## 2. Per-Industry Out-of-Time Accuracy (`2024–2026` Test Holdout)",
        "",
        "| Slice | n | RMSE (Log10) | R² | SMAPE (%) |",
        "|---|---:|:---:|:---:|:---:|",
    ]
    for s in test_slices:
        if "rmse_log" in s:
            md.append(f"| **{s['label']}** | {s['n']} | `{s['rmse_log']:.4f}` | `{s['r2_log']:.4f}` | `{s['smape_pct']:.2f}%` |")

    md += [
        "",
        "### Out-of-Time Mainstream Theatrical Slice (`revenue >= $0.5M`, `2024–2026`)",
        "",
        "| Slice | n | RMSE (Log10) | R² | SMAPE (%) |",
        "|---|---:|:---:|:---:|:---:|",
    ]
    for label, msk in [
        ("Bollywood (`>= $0.5M`)", (test_df["industry"] == "Bollywood").to_numpy() & (test_df["target_revenue_raw"] >= 500_000).to_numpy()),
        ("South Indian (`>= $0.5M`)", test_df["industry"].isin(SOUTH_INDIAN).to_numpy() & (test_df["target_revenue_raw"] >= 500_000).to_numpy()),
        ("ALL Mainstream (`>= $0.5M`)", (test_df["target_revenue_raw"] >= 500_000).to_numpy()),
    ]:
        s = _slice_eval(test_df, ens_test, msk, label)
        if "rmse_log" in s:
            md.append(f"| **{s['label']}** | {s['n']} | `{s['rmse_log']:.4f}` | `{s['r2_log']:.4f}` | `{s['smape_pct']:.2f}%` |")

    md += [
        "",
        "### Validation Recovery-Era Accuracy (`2022–2023`)",
        "",
        "| Slice | n | RMSE (Log10) | R² | SMAPE (%) |",
        "|---|---:|:---:|:---:|:---:|",
    ]
    for s in val_slices:
        if "rmse_log" in s:
            md.append(f"| **{s['label']}** | {s['n']} | `{s['rmse_log']:.4f}` | `{s['r2_log']:.4f}` | `{s['smape_pct']:.2f}%` |")

    md += [
        "",
        "---",
        "",
        "## 3. Conformal Uncertainty Calibration (Stacked Ensemble)",
        "",
        f"- **80% Interval Empirical Test Coverage:** `{ens_cov.get('empirical_80pct_coverage', 0):.2f}%`",
        f"- **95% Interval Empirical Test Coverage:** `{ens_cov.get('empirical_95pct_coverage', 0):.2f}%`",
        "",
        "---",
        "",
        "## 4. Top 15 CatBoost Feature Importances",
        "",
        "| Rank | Feature | Importance (%) |",
        "|:---:|---|:---:|",
    ]
    for i, f in enumerate(top_features, 1):
        md.append(f"| {i} | `{f['feature']}` | `{f['importance']:.2f}%` |")

    REPORT_PATH.write_text("\n".join(md) + "\n", encoding="utf-8")
    logger.info(f"Wrote updated report to {REPORT_PATH}.")
    print("\n".join(md))


if __name__ == "__main__":
    run_v2_training()
