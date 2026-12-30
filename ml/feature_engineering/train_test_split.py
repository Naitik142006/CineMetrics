"""
CineMetrics — Chronological Out-of-Time Train / Validation / Test Splitting Engine (v3)
Stores all Phase 2 domain economics features and Phase 3 strictly pre-release Wikipedia
awareness features alongside the canonical v2 baseline features so ablation experiments
share the exact same train/val/test rows:
  - Train:      release_year <= 2021
  - Validation: 2022 <= release_year <= 2023
  - Test:       release_year >= 2024 (2024–2026 true out-of-time holdout)
  - Unreleased: missing revenue target
"""

import json
import logging
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

from ml.dataset_engineering.config import SNAPSHOTS_DATA_DIR
from ml.feature_engineering.feature_pipeline import build_feature_matrix

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("TrainTestSplit")

BASE_V2_NUMERICAL: List[str] = [
    "log_budget",
    "budget_is_imputed",
    "runtime_minutes_clean",
    "genre_count",
    "is_sequel_or_franchise",
    "franchise_prior_movies",
    "franchise_prior_avg_real_gross",
    "is_summer_season",
    "is_holiday_season",
    "is_festival_release",
    "is_weekend_release",
    "release_month",
    "release_quarter",
    "clash_count_14d",
    "clash_budget_log_14d",
    "director_prior_movies",
    "director_prior_avg_real_gross",
    "director_prior_avg_roi",
    "director_prior_hit_rate",
    "director_industry_prior_movies",
    "director_industry_familiarity",
    "lead_actor_prior_movies",
    "lead_actor_prior_avg_real_gross",
    "lead_actor_prior_avg_roi",
    "lead_actor_prior_hit_rate",
    "lead_actor_industry_prior_movies",
    "lead_actor_industry_familiarity",
    "cast_top3_prior_avg_real_gross",
    "studio_prior_movies",
]

BASE_V2_CATEGORICAL: List[str] = [
    "budget_tier",
    "primary_genre",
    "industry",
    "language_clean",
    "certification_clean",
    "director",
    "lead_actor",
]

PHASE2_NUMERICAL: List[str] = [
    "num_languages",
    "franchise_last_real_gross",
    "years_since_last_franchise_film",
]

PHASE2_CATEGORICAL: List[str] = [
    "studio_tier",
]

PHASE3_WIKI_NUMERICAL: List[str] = [
    "wiki_available",
    "wiki_log_views_t30",
    "wiki_log_views_t7",
    "wiki_momentum",
]

# Full candidate feature schema stored in Gold snapshots
NUMERICAL_FEATURES: List[str] = BASE_V2_NUMERICAL + PHASE2_NUMERICAL + PHASE3_WIKI_NUMERICAL
CATEGORICAL_FEATURES: List[str] = BASE_V2_CATEGORICAL + PHASE2_CATEGORICAL
FEATURE_COLUMNS: List[str] = NUMERICAL_FEATURES + CATEGORICAL_FEATURES

TARGET_COLUMNS: List[str] = [
    "target_revenue_log10",
    "target_revenue_raw",
    "target_success_class",
    "target_roi",
]

METADATA_COLUMNS: List[str] = [
    "canonical_id",
    "primary_title",
    "release_year",
    "release_date",
    "temporal_timestamp",
    "imdb_tconst",
    "tmdb_id",
    "budget_clean_usd",
    "second_actor",
    "third_actor",
    "collection_key",
    "collection_name",
    "data_quality_tier",
    "source_provenance",
]

ALL_SNAPSHOT_COLUMNS: List[str] = METADATA_COLUMNS + FEATURE_COLUMNS + TARGET_COLUMNS


def execute_chronological_split(df_matrix: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    logger.info("Executing v3 chronological temporal train/val/test split...")
    cols_to_keep = [c for c in ALL_SNAPSHOT_COLUMNS if c in df_matrix.columns]
    df = df_matrix[cols_to_keep].copy()

    unreleased_mask = df["target_revenue_log10"].isna() | df["release_year"].isna()
    df_unreleased = df[unreleased_mask].copy()
    df_labeled = df[~unreleased_mask].copy()
    df_labeled["split_year"] = df_labeled["release_year"].astype(int)

    train_df = df_labeled[df_labeled["split_year"] <= 2021].drop(columns=["split_year"]).reset_index(drop=True)
    val_df = df_labeled[(df_labeled["split_year"] >= 2022) & (df_labeled["split_year"] <= 2023)].drop(columns=["split_year"]).reset_index(drop=True)
    test_df = df_labeled[df_labeled["split_year"] >= 2024].drop(columns=["split_year"]).reset_index(drop=True)

    logger.info(f"  Train (<= 2021):      {len(train_df):,} ({len(train_df)/len(df_labeled):.1%})")
    logger.info(f"  Validation (2022-23): {len(val_df):,} ({len(val_df)/len(df_labeled):.1%})")
    logger.info(f"  Test (2024-2026):     {len(test_df):,} ({len(test_df)/len(df_labeled):.1%})")
    logger.info(f"  Unreleased / Radar:   {len(df_unreleased):,}")
    return train_df, val_df, test_df, df_unreleased


def save_gold_feature_snapshots() -> Dict[str, Path]:
    df_matrix = build_feature_matrix()
    train_df, val_df, test_df, unreleased_df = execute_chronological_split(df_matrix)

    paths = {
        "train": SNAPSHOTS_DATA_DIR / "train_v1.parquet",
        "val": SNAPSHOTS_DATA_DIR / "val_v1.parquet",
        "test": SNAPSHOTS_DATA_DIR / "test_v1.parquet",
        "unreleased": SNAPSHOTS_DATA_DIR / "unreleased_v1.parquet",
        "metadata": SNAPSHOTS_DATA_DIR / "feature_metadata.json",
    }

    for name, path, split_df in [
        ("Train", paths["train"], train_df),
        ("Validation", paths["val"], val_df),
        ("Test", paths["test"], test_df),
        ("Unreleased", paths["unreleased"], unreleased_df),
    ]:
        split_df.to_parquet(path, engine="pyarrow", compression="snappy", index=False)
        logger.info(f"Saved {name}: {path.name} ({len(split_df):,} rows, {path.stat().st_size/1024:.1f} KB)")

    metadata = {
        "version": "v3.0",
        "numerical_features": NUMERICAL_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "base_v2_features": BASE_V2_NUMERICAL + BASE_V2_CATEGORICAL,
        "phase2_features": PHASE2_NUMERICAL + PHASE2_CATEGORICAL,
        "phase3_wiki_features": PHASE3_WIKI_NUMERICAL,
        "feature_count": len(FEATURE_COLUMNS),
        "target_columns": TARGET_COLUMNS,
        "metadata_columns": METADATA_COLUMNS,
        "split_boundaries": {"train": "<= 2021", "val": "2022-2023", "test": ">= 2024"},
        "splits": {
            "train_count": len(train_df),
            "val_count": len(val_df),
            "test_count": len(test_df),
            "unreleased_count": len(unreleased_df),
        },
    }
    with open(paths["metadata"], "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)
    return paths


if __name__ == "__main__":
    snapshots = save_gold_feature_snapshots()
    for name in ("train", "val", "test"):
        d = pd.read_parquet(snapshots[name])
        wiki_n = int((d["wiki_available"] == 1).sum()) if "wiki_available" in d.columns else 0
        print(f"[{name.upper()}] {len(d):,} rows | wiki_buzz={wiki_n:,}")
