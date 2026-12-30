"""
CineMetrics — Production Feature Pipeline Engine (v2)
Constructs the 36-feature Gold Feature Matrix (29 numerical + 7 categorical).
"""

import logging
import re
from typing import Optional

import numpy as np
import pandas as pd

from ml.dataset_engineering.config import UNIFIED_MOVIES_PATH
from ml.feature_engineering.temporal_isolation import calculate_prior_talent_track_records

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("FeaturePipeline")

RECOGNIZED_GENRES = [
    "Action", "Adventure", "Animation", "Comedy", "Crime",
    "Documentary", "Drama", "Family", "Fantasy", "History",
    "Horror", "Music", "Mystery", "Romance", "Science Fiction",
    "Thriller", "War", "Western",
]

INDIAN_INDUSTRIES = {"Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"}


def extract_primary_genre(genres_str: str) -> str:
    if not genres_str or pd.isna(genres_str):
        return "Drama"
    parts = [g.strip() for g in str(genres_str).split(",")]
    for p in parts:
        if p in RECOGNIZED_GENRES:
            return p
    return parts[0] if parts else "Drama"


def detect_sequel_or_franchise(title: str, collection_key: str = "") -> int:
    if collection_key and str(collection_key).strip():
        return 1
    if not title or pd.isna(title):
        return 0
    pattern = r"\b(part\s+\d+|chapter\s+\d+|vol(ume)?\s+\d+|\d+|ii|iii|iv|v|vi|vii|returns|reloaded|revolution|awakens|forever|legacy|homecoming|infinity|endgame)\b"
    return 1 if bool(re.search(pattern, str(title), re.IGNORECASE)) else 0


def assign_budget_tier(budget_real_usd: float) -> str:
    if pd.isna(budget_real_usd) or budget_real_usd <= 0:
        return "Mid"
    if budget_real_usd < 5_000_000:
        return "Micro"
    elif budget_real_usd < 25_000_000:
        return "Low"
    elif budget_real_usd < 75_000_000:
        return "Mid"
    elif budget_real_usd < 150_000_000:
        return "High"
    else:
        return "Tentpole"


def clean_certification(val: Optional[str]) -> str:
    if val is None or pd.isna(val):
        return "Unknown"
    s = str(val).strip().upper()
    if s in ("G", "U"):
        return "G"
    if s in ("PG",):
        return "PG"
    if s in ("PG-13", "UA", "U/A", "UA 13+", "UA 16+", "12A", "12"):
        return "PG-13"
    if s in ("R", "A", "NC-17", "15", "18"):
        return "R"
    if "NOT RATED" in s or s == "NR":
        return "NR"
    return "Unknown"


def is_festival_window(month: int, day: int, industry: str) -> int:
    """Major global & Indian theatrical festival release windows."""
    if industry in INDIAN_INDUSTRIES:
        # Sankranti/Pongal (Jan 10-16), Eid/Summer (Apr-May peaks), Independence Day (Aug 12-18),
        # Gandhi Jayanti/Dussehra (Oct 1-25), Diwali (Oct 20 - Nov 15), Christmas (Dec 20-28)
        if month == 1 and 10 <= day <= 17:
            return 1
        if month == 8 and 11 <= day <= 18:
            return 1
        if month == 10 and day >= 1:
            return 1
        if month == 11 and day <= 15:
            return 1
        if month == 12 and day >= 20:
            return 1
        return 0
    # Hollywood: Memorial Day (May 20-31), July 4th (Jun 28 - Jul 7),
    # Thanksgiving (Nov 20-30), Christmas/NYE (Dec 15-31)
    if month == 5 and day >= 20:
        return 1
    if (month == 6 and day >= 28) or (month == 7 and day <= 7):
        return 1
    if month == 11 and day >= 20:
        return 1
    if month == 12 and day >= 15:
        return 1
    return 0


def build_feature_matrix(df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    if df is None:
        logger.info(f"Loading Silver Lakehouse from {UNIFIED_MOVIES_PATH}...")
        df = pd.read_parquet(UNIFIED_MOVIES_PATH)

    logger.info(f"Building v2 feature matrix for {len(df):,} movies...")

    # 1. Strict point-in-time temporal features
    df = calculate_prior_talent_track_records(df)

    # 2. Financial & Budget Features (+ explicit imputed flag!)
    industry_median_budgets = (
        df[df["budget_real_2024_usd"] > 10_000]
        .groupby("industry")["budget_real_2024_usd"]
        .median()
        .to_dict()
    )
    default_median = float(df.loc[df["budget_real_2024_usd"] > 10_000, "budget_real_2024_usd"].median() or 20_000_000)

    is_observed = df["budget_real_2024_usd"].notna() & (df["budget_real_2024_usd"] > 10_000)
    df["budget_is_imputed"] = (~is_observed).astype(int)
    df["budget_clean_usd"] = np.where(
        is_observed,
        df["budget_real_2024_usd"].astype(float),
        df["industry"].map(industry_median_budgets).fillna(default_median).astype(float),
    )
    df["log_budget"] = np.log10(np.maximum(df["budget_clean_usd"], 10_000.0))
    df["budget_tier"] = df["budget_clean_usd"].apply(assign_budget_tier)

    # 3. Calendar & Seasonality Features
    df["release_month"] = df["temporal_timestamp"].dt.month.astype(int)
    df["release_day"] = df["temporal_timestamp"].dt.day.astype(int)
    df["release_quarter"] = df["temporal_timestamp"].dt.quarter.astype(int)
    df["release_dayofweek"] = df["temporal_timestamp"].dt.dayofweek.astype(int)
    df["release_year_num"] = df["temporal_timestamp"].dt.year.astype(int)

    df["is_summer_season"] = df["release_month"].isin([5, 6, 7]).astype(int)
    df["is_holiday_season"] = df["release_month"].isin([10, 11, 12]).astype(int)
    df["is_weekend_release"] = df["release_dayofweek"].isin([4, 5]).astype(int)
    df["is_festival_release"] = [
        is_festival_window(int(m), int(d), str(ind))
        for m, d, ind in zip(df["release_month"], df["release_day"], df["industry"].fillna("Hollywood"))
    ]

    # 4. Content & Metadata Features
    df["primary_genre"] = df["genres"].apply(extract_primary_genre)
    df["genre_count"] = df["genres"].fillna("").apply(lambda s: len(str(s).split(",")) if s else 1)
    df["is_sequel_or_franchise"] = [
        detect_sequel_or_franchise(t, ck)
        for t, ck in zip(df["primary_title"], df["collection_key"].fillna(""))
    ]
    df["runtime_minutes_clean"] = df["runtime_minutes"].fillna(
        df["industry"].apply(lambda x: 140.0 if x in INDIAN_INDUSTRIES else 105.0)
    )
    df["certification_clean"] = df["mpaa_rating"].apply(clean_certification) if "mpaa_rating" in df.columns else "Unknown"

    top_languages = ["en", "hi", "te", "ta", "ml", "kn", "fr", "es"]
    df["language_clean"] = df["original_language"].apply(lambda l: l if l in top_languages else "other")

    # 4b. Phase 2 Domain Economics Features
    df["num_languages"] = df["num_languages"].fillna(1).astype(float) if "num_languages" in df.columns else 1.0
    if "studio_tier" in df.columns:
        df["studio_tier"] = df["studio_tier"].fillna("Indie_Unknown").astype(str)
    else:
        df["studio_tier"] = "Indie_Unknown"
    # Upgrade Indie_Unknown to Mid_Studio when studio has >= 8 prior movies
    df.loc[(df["studio_tier"] == "Indie_Unknown") & (df["studio_prior_movies"] >= 8), "studio_tier"] = "Mid_Studio"

    # 4c. Phase 3 Strictly Pre-Release Wikipedia Awareness Features (zero leakage: T-30 to T-1!)
    from ml.dataset_engineering.config import BASE_DIR
    wiki_path = BASE_DIR / "data" / "raw" / "wiki" / "wiki_pre_release_buzz.parquet"
    if wiki_path.exists():
        wdf = pd.read_parquet(wiki_path)[["canonical_id", "wiki_views_t30", "wiki_views_t7", "wiki_momentum"]]
        df = df.merge(wdf, on="canonical_id", how="left")
        df["wiki_available"] = df["wiki_views_t30"].notna().astype(float)
        df["wiki_log_views_t30"] = np.log10(df["wiki_views_t30"].fillna(0.0) + 1.0)
        df["wiki_log_views_t7"] = np.log10(df["wiki_views_t7"].fillna(0.0) + 1.0)
        df["wiki_momentum"] = df["wiki_momentum"].fillna(0.0).astype(float)
        df = df.drop(columns=["wiki_views_t30", "wiki_views_t7"])
    else:
        df["wiki_available"] = 0.0
        df["wiki_log_views_t30"] = 0.0
        df["wiki_log_views_t7"] = 0.0
        df["wiki_momentum"] = 0.0

    # 5. Targets
    df["target_revenue_raw"] = df["revenue_real_2024_usd"]
    df["target_revenue_log10"] = np.where(
        df["revenue_real_2024_usd"].notna() & (df["revenue_real_2024_usd"] > 10_000),
        np.log10(df["revenue_real_2024_usd"]),
        np.nan,
    )
    df["target_success_class"] = df["success_category"]
    df["target_roi"] = df["roi_multiplier"]

    logger.info("Production feature matrix v2 successfully constructed.")
    return df
