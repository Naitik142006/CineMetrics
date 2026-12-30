"""
CineMetrics — Phase 2: Data Completeness & Domain Economics Enrichment
Adds strictly verified, zero-leakage domain features onto unified_movies.parquet:
  1. num_languages (pan-India reach from indian-box-office-2017-25/movies.csv)
  2. studio_tier (Major_Hollywood / Top_Indian / Mid_Studio / Indie_Unknown)
  3. TMDB backfill of missing budget & collection_id for major hits (rev >= $10M)
  4. Saves cleanly back to unified_movies.parquet
"""

import json
import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Optional

import numpy as np
import pandas as pd
import requests

from ml.dataset_engineering.build_lake_v2 import TMDB_CACHE_PATH, _load_env_key, _setup_tmdb_dns
from ml.dataset_engineering.config import BASE_DIR, UNIFIED_MOVIES_PATH
from ml.dataset_engineering.currency_inflation import deflate_to_constant_2024_usd
from ml.dataset_engineering.entity_resolution import normalize_title
from ml.dataset_engineering.success_categorizer import calculate_success_category

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("Phase2Enrich")

MAJOR_HOLLYWOOD_KW = (
    "walt disney", "pixar", "marvel studios", "lucasfilm", "universal pictures",
    "dreamworks", "illumination", "warner bros", "new line cinema", "dc studios", "dc films",
    "columbia pictures", "sony pictures", "paramount", "20th century", "twentieth century",
    "metro-goldwyn-mayer", "mgm", "lionsgate", "legendary pictures", "amblin", "syncopy",
    "bad robot", "blumhouse", "a24", "focus features", "searchlight", "netflix", "apple studios",
)

TOP_INDIAN_KW = (
    "yash raj", "yrf", "dharma productions", "red chillies", "maddock films", "t-series",
    "super cassettes", "sajid nadiadwala", "nadiadwala", "eros", "viacom18", "jio studios",
    "mythri movie", "hombale", "geetha arts", "sri venkateswara", "lyca", "sun pictures",
    "red giant", "seven screen", "dvv entertainment", "arka media", "bhansali", "rajkumar hirani",
    "excel entertainment", "aamir khan productions", "salman khan films", "svf", "zee studios",
    "pen studios", "vyjayanthi", "annapurna", "sithara", "ashirvad", "aashirvad", "prithviraj",
)


def classify_studio_tier(prod_company: Optional[str], studio_prior_movies: int = 0) -> str:
    if not prod_company or (isinstance(prod_company, float) and math.isnan(prod_company)):
        return "Indie_Unknown"
    s = str(prod_company).lower()
    if any(k in s for k in MAJOR_HOLLYWOOD_KW):
        return "Major_Hollywood"
    if any(k in s for k in TOP_INDIAN_KW):
        return "Top_Indian"
    if studio_prior_movies >= 8:
        return "Mid_Studio"
    return "Indie_Unknown"


def run_phase2_enrichment():
    df = pd.read_parquet(UNIFIED_MOVIES_PATH)
    logger.info(f"Loaded Silver Lakehouse v2: {len(df):,} rows.")

    # 1. Join num_languages from indian-box-office-2017-25/movies.csv
    ind_csv = BASE_DIR / "data" / "raw" / "kaggle_v2" / "indian-box-office-2017-25" / "movies.csv"
    lang_map: Dict[tuple, int] = {}
    if ind_csv.exists():
        di = pd.read_csv(ind_csv)
        di["norm_t"] = di["title"].apply(normalize_title)
        for _, r in di.iterrows():
            k = (r["norm_t"], int(r["release_year"]) if pd.notna(r["release_year"]) else -1)
            nl = int(r["num_languages"]) if pd.notna(r["num_languages"]) else 1
            lang_map[k] = max(lang_map.get(k, 1), nl)
    df["num_languages"] = [
        lang_map.get((normalize_title(t), int(y) if pd.notna(y) else -1), 1)
        for t, y in zip(df["primary_title"], df["release_year"])
    ]
    pan_india = int((df["num_languages"] >= 2).sum())
    logger.info(f"Mapped num_languages (pan-India >=2 languages: {pan_india:,} films).")

    # 2. Classify studio_tier
    df["studio_tier"] = df["production_company"].apply(classify_studio_tier)
    logger.info(f"studio_tier distribution: {df['studio_tier'].value_counts().to_dict()}")

    # 3. TMDB backfill of missing budget / collection for major hits (rev >= $10M)
    api_key = _load_env_key("TMDB_API_KEY")
    if api_key:
        _setup_tmdb_dns()
        cache = json.loads(TMDB_CACHE_PATH.read_text(encoding="utf-8")) if TMDB_CACHE_PATH.exists() else {}
        mask = (df["revenue_nominal_usd"].fillna(0) >= 10_000_000) & (df["budget_nominal_usd"].isna() | df["collection_id"].isna())
        cand_idxs = df[mask].index.tolist()
        logger.info(f"Backfilling missing budget/collection on {len(cand_idxs):,} major hits (rev >= $10M)...")

        def _fetch(idx):
            row = df.loc[idx]
            tid = int(row["tmdb_id"]) if pd.notna(row["tmdb_id"]) else None
            if tid and str(tid) in cache and not cache[str(tid)].get("_not_found"):
                return idx, cache[str(tid)]
            try:
                if not tid:
                    yr = int(row["release_year"]) if pd.notna(row["release_year"]) else None
                    params = {"api_key": api_key, "query": str(row["primary_title"])}
                    if yr:
                        params["year"] = yr
                    r = requests.get("https://api.themoviedb.org/3/search/movie", params=params, timeout=10)
                    res = r.json().get("results", []) if r.status_code == 200 else []
                    if not res:
                        return idx, None
                    tid = res[0].get("id")
                r = requests.get(f"https://api.themoviedb.org/3/movie/{tid}", params={"api_key": api_key}, timeout=10)
                if r.status_code != 200:
                    return idx, None
                d = r.json()
                return idx, {
                    "id": d.get("id"),
                    "budget": d.get("budget", 0),
                    "revenue": d.get("revenue", 0),
                    "belongs_to_collection": d.get("belongs_to_collection"),
                    "production_companies": d.get("production_companies", [])[:3],
                }
            except Exception:
                return idx, None

        filled_bud = filled_col = 0
        with ThreadPoolExecutor(max_workers=12) as ex:
            for fut in as_completed([ex.submit(_fetch, i) for i in cand_idxs[:1200]]):
                idx, p = fut.result()
                if not p or p.get("_not_found"):
                    continue
                if p.get("id") and pd.isna(df.at[idx, "tmdb_id"]):
                    df.at[idx, "tmdb_id"] = float(p["id"])
                bud = float(p.get("budget") or 0)
                rev = float(df.at[idx, "revenue_nominal_usd"] or 0)
                if bud > 10_000 and pd.isna(df.at[idx, "budget_nominal_usd"]):
                    yr = int(df.at[idx, "release_year"]) if pd.notna(df.at[idx, "release_year"]) else 2020
                    df.at[idx, "budget_nominal_usd"] = bud
                    df.at[idx, "budget_real_2024_usd"] = deflate_to_constant_2024_usd(bud, yr)
                    cat, roi = calculate_success_category(rev, bud, str(df.at[idx, "industry"]))
                    df.at[idx, "success_category"] = cat
                    df.at[idx, "roi_multiplier"] = float(roi) if roi is not None else np.nan
                    filled_bud += 1
                coll = p.get("belongs_to_collection")
                if isinstance(coll, dict) and coll.get("id") and pd.isna(df.at[idx, "collection_id"]):
                    df.at[idx, "collection_id"] = float(coll["id"])
                    df.at[idx, "collection_name"] = coll.get("name")
                    filled_col += 1
        logger.info(f"TMDB backfill complete: +{filled_bud:,} budgets, +{filled_col:,} collection IDs on major hits.")

    df.to_parquet(UNIFIED_MOVIES_PATH, engine="pyarrow", compression="snappy", index=False)
    logger.info(f"Saved enriched Silver Lakehouse to {UNIFIED_MOVIES_PATH} ({len(df):,} rows, {df.shape[1]} cols).")


if __name__ == "__main__":
    run_phase2_enrichment()
