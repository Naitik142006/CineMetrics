"""
Scrubs verified non-movie broadcasts and INR-entered-as-USD currency typos from
Silver Lakehouse v2 before rebuilding Gold Feature Store snapshots.
"""
import logging
import re
import numpy as np
import pandas as pd
from ml.dataset_engineering.config import UNIFIED_MOVIES_PATH
from ml.dataset_engineering.success_categorizer import calculate_success_category

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("ScrubLakeV2")

INDIAN = {"Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"}
NON_MOVIE_RE = re.compile(
    r"\b(t20\s+world\s+cup|ipl\s+\d{4}|world\s+cup\s+\d{4}|live\s+concert|mehfil[- ]e[- ]sufi\s+live|"
    r"music\s+awards|film\s+awards|cricket\s+match|test\s+match|wwe\s+|ufc\s+\d+)\b",
    re.IGNORECASE,
)

def scrub():
    df = pd.read_parquet(UNIFIED_MOVIES_PATH)
    before = len(df)

    # 1. Remove obvious non-movie live sports/concerts/awards broadcasts
    non_movie_mask = df["primary_title"].fillna("").apply(lambda t: bool(NON_MOVIE_RE.search(str(t))))
    removed_non_movies = int(non_movie_mask.sum())
    if removed_non_movies:
        logger.info(f"Removing {removed_non_movies} non-movie broadcast rows: {df.loc[non_movie_mask, 'primary_title'].head(8).tolist()}")
    df = df[~non_movie_mask].reset_index(drop=True)

    # 2. Scrub obvious INR-as-USD / corrupt budget typos on Indian films
    #    (Indian film with reported budget > $25M USD AND revenue < 2% of budget)
    bad_ind_bud = (
        df["industry"].isin(INDIAN)
        & (df["budget_nominal_usd"].fillna(0) > 25_000_000)
        & (df["revenue_nominal_usd"].fillna(0) > 0)
        & (df["revenue_nominal_usd"].fillna(0) < df["budget_nominal_usd"].fillna(0) * 0.02)
    )
    # Also scrub extreme impossible global budget typos (> $20M budget with < $50k revenue)
    extreme_typo = (
        (df["budget_nominal_usd"].fillna(0) > 20_000_000)
        & (df["revenue_nominal_usd"].fillna(0) > 0)
        & (df["revenue_nominal_usd"].fillna(0) < 50_000)
    )
    bud_fix_mask = bad_ind_bud | extreme_typo
    n_bud_fixed = int(bud_fix_mask.sum())
    if n_bud_fixed:
        logger.info(f"Clearing {n_bud_fixed} corrupt/INR-as-USD budgets: {df.loc[bud_fix_mask, ['primary_title','industry','budget_nominal_usd','revenue_nominal_usd']].head(8).to_dict('records')}")
        df.loc[bud_fix_mask, ["budget_nominal_usd", "budget_real_2024_usd", "roi_multiplier"]] = np.nan
        df.loc[bud_fix_mask, "success_category"] = "Unknown"
        df.loc[bud_fix_mask, "data_quality_tier"] = 2

    df.to_parquet(UNIFIED_MOVIES_PATH, engine="pyarrow", compression="snappy", index=False)
    logger.info(f"Scrubbed lake saved: {before:,} -> {len(df):,} rows ({removed_non_movies} non-movies dropped, {n_bud_fixed} corrupt budgets cleared).")

if __name__ == "__main__":
    scrub()
