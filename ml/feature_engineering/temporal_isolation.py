"""
CineMetrics — Strict Temporal Isolation & Point-in-Time Feature Engine (v2)
Calculates chronologically isolated (ZERO lookahead leakage) track records for:
  - Directors (+ industry familiarity)
  - Lead Actor (+ industry familiarity)
  - Top-3 Cast Weighted Star Power (lead 0.55, 2nd 0.28, 3rd 0.17)
  - True Franchise / Collection Prior Momentum (collection_id / collection_name)
  - Studio Prior Volume
  - Release Calendar Competition Clash Density (±7 days, same industry)
"""

import logging
import re
from collections import defaultdict
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("TemporalIsolation")


def _norm_key(val) -> str:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return ""
    s = str(val).strip().lower()
    if not s or s in ("nan", "none", "null", "unknown"):
        return ""
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def assign_point_in_time_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Ensures every movie has a robust datetime anchor for temporal ordering."""
    df = df.copy()

    def parse_date(row):
        d_str = str(row.get("release_date", "")).strip()
        if d_str and d_str not in ("nan", "None", "NaT"):
            dt = pd.to_datetime(d_str[:10], errors="coerce")
            if pd.notna(dt):
                return dt
        yr = row.get("release_year")
        if pd.notna(yr) and yr > 1800:
            return pd.to_datetime(f"{int(yr)}-07-01")
        return pd.to_datetime("2020-01-01")

    df["temporal_timestamp"] = df.apply(parse_date, axis=1)
    df["temporal_timestamp"] = pd.to_datetime(df["temporal_timestamp"]).fillna(pd.to_datetime("2020-01-01"))
    return df


def _shifted_group_expanding_mean(df: pd.DataFrame, group_col: str, value_col: str) -> pd.Series:
    """Strictly prior expanding mean WITHIN each group (zero cross-group or future leakage)."""
    return df.groupby(group_col)[value_col].transform(lambda s: s.shift(1).expanding().mean())


def _build_collection_key(row) -> str:
    cid = row.get("collection_id")
    if cid is not None and not (isinstance(cid, float) and np.isnan(cid)):
        try:
            return f"cid:{int(cid)}"
        except Exception:
            pass
    cname = _norm_key(row.get("collection_name"))
    if cname:
        return f"cname:{cname}"
    return ""


def _compute_clash_features(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    """
    Counts competing movies released within +/- 7 days in the SAME industry,
    and log10 sum of their budgets (zero target leakage: release calendar only).
    Uses fast binary search (searchsorted) per industry.
    """
    n = len(df)
    clash_counts = np.zeros(n, dtype=float)
    clash_bud_log = np.zeros(n, dtype=float)

    ts_days = (df["temporal_timestamp"].astype("int64") // 86_400_000_000_000).to_numpy()
    budgets = df["budget_real_2024_usd"].fillna(15_000_000.0).to_numpy(dtype=float)
    budgets = np.where(budgets > 10_000, budgets, 15_000_000.0)
    industries = df["industry"].fillna("Unknown").astype(str).to_numpy()

    unique_inds = np.unique(industries)
    for ind in unique_inds:
        mask = np.where(industries == ind)[0]
        if len(mask) <= 1:
            continue
        days_sub = ts_days[mask]
        bud_sub = budgets[mask]
        order = np.argsort(days_sub)
        days_sorted = days_sub[order]
        bud_sorted = bud_sub[order]
        bud_prefix = np.concatenate(([0.0], np.cumsum(bud_sorted)))

        left_idx = np.searchsorted(days_sorted, days_sorted - 7, side="left")
        right_idx = np.searchsorted(days_sorted, days_sorted + 7, side="right")

        counts = (right_idx - left_idx) - 1  # exclude self
        total_bud = (bud_prefix[right_idx] - bud_prefix[left_idx]) - bud_sorted
        total_bud = np.maximum(total_bud, 0.0)

        orig_idx = mask[order]
        clash_counts[orig_idx] = np.maximum(counts, 0)
        safe_bud = np.where(total_bud > 10_000, total_bud, 1.0)
        clash_bud_log[orig_idx] = np.where(total_bud > 10_000, np.log10(safe_bud), 0.0)

    return clash_counts, clash_bud_log


def calculate_prior_talent_track_records(df: pd.DataFrame) -> pd.DataFrame:
    """
    Computes strictly point-in-time expanding features ordered by release timestamp.
    """
    logger.info("Enforcing strict per-entity temporal isolation (v2)...")
    df = assign_point_in_time_dates(df)
    df = df.sort_values(by=["temporal_timestamp", "canonical_id"]).reset_index(drop=True)

    df["is_commercial_hit"] = df["success_category"].isin(["Blockbuster", "Super Hit", "Hit"]).astype(float)
    has_rev = df["revenue_real_2024_usd"].notna() & (df["revenue_real_2024_usd"] > 10_000)
    df["real_revenue_clean"] = df["revenue_real_2024_usd"].fillna(0.0)
    df["roi_clean"] = df["roi_multiplier"].fillna(1.0)
    df["industry_clean"] = df["industry"].fillna("Unknown").astype(str)

    # 1. Director Temporal Features
    logger.info("Computing point-in-time expanding metrics for Directors...")
    for col, val in [
        ("director_prior_movies", 0),
        ("director_prior_avg_real_gross", 0.0),
        ("director_prior_avg_roi", 1.0),
        ("director_prior_hit_rate", 0.0),
        ("director_industry_prior_movies", 0),
        ("director_industry_familiarity", 0.0),
    ]:
        df[col] = val

    valid_dirs = df[df["director"].notna() & ~df["director"].isin(["", "None", "Unknown"])].copy()
    if not valid_dirs.empty:
        dir_movies = valid_dirs.groupby("director").cumcount()
        dir_ind_movies = valid_dirs.groupby(["director", "industry_clean"]).cumcount()
        dir_avg_gross = _shifted_group_expanding_mean(valid_dirs, "director", "real_revenue_clean")
        dir_avg_roi = _shifted_group_expanding_mean(valid_dirs, "director", "roi_clean")
        dir_hit_rate = _shifted_group_expanding_mean(valid_dirs, "director", "is_commercial_hit")

        df.loc[valid_dirs.index, "director_prior_movies"] = dir_movies.fillna(0).astype(int)
        df.loc[valid_dirs.index, "director_industry_prior_movies"] = dir_ind_movies.fillna(0).astype(int)
        df.loc[valid_dirs.index, "director_prior_avg_real_gross"] = dir_avg_gross.fillna(0.0)
        df.loc[valid_dirs.index, "director_prior_avg_roi"] = dir_avg_roi.fillna(1.0)
        df.loc[valid_dirs.index, "director_prior_hit_rate"] = dir_hit_rate.fillna(0.0)
        df.loc[valid_dirs.index, "director_industry_familiarity"] = np.where(
            dir_movies > 0, dir_ind_movies / np.maximum(dir_movies, 1), 1.0
        )

    # 2. Lead Actor Temporal Features
    logger.info("Computing point-in-time expanding metrics for Lead Actors...")
    for col, val in [
        ("lead_actor_prior_movies", 0),
        ("lead_actor_prior_avg_real_gross", 0.0),
        ("lead_actor_prior_avg_roi", 1.0),
        ("lead_actor_prior_hit_rate", 0.0),
        ("lead_actor_industry_prior_movies", 0),
        ("lead_actor_industry_familiarity", 0.0),
    ]:
        df[col] = val

    valid_actors = df[df["lead_actor"].notna() & ~df["lead_actor"].isin(["", "None", "Unknown"])].copy()
    if not valid_actors.empty:
        act_movies = valid_actors.groupby("lead_actor").cumcount()
        act_ind_movies = valid_actors.groupby(["lead_actor", "industry_clean"]).cumcount()
        act_avg_gross = _shifted_group_expanding_mean(valid_actors, "lead_actor", "real_revenue_clean")
        act_avg_roi = _shifted_group_expanding_mean(valid_actors, "lead_actor", "roi_clean")
        act_hit_rate = _shifted_group_expanding_mean(valid_actors, "lead_actor", "is_commercial_hit")

        df.loc[valid_actors.index, "lead_actor_prior_movies"] = act_movies.fillna(0).astype(int)
        df.loc[valid_actors.index, "lead_actor_industry_prior_movies"] = act_ind_movies.fillna(0).astype(int)
        df.loc[valid_actors.index, "lead_actor_prior_avg_real_gross"] = act_avg_gross.fillna(0.0)
        df.loc[valid_actors.index, "lead_actor_prior_avg_roi"] = act_avg_roi.fillna(1.0)
        df.loc[valid_actors.index, "lead_actor_prior_hit_rate"] = act_hit_rate.fillna(0.0)
        df.loc[valid_actors.index, "lead_actor_industry_familiarity"] = np.where(
            act_movies > 0, act_ind_movies / np.maximum(act_movies, 1), 1.0
        )

    # 3. Unified Top-3 Cast Prior Average Real Gross (strictly chronological pass!)
    logger.info("Computing strictly prior Top-3 Cast weighted star power...")
    a1_col = df["lead_actor"].fillna("").astype(str).tolist()
    a2_col = df["second_actor"].fillna("").astype(str).tolist() if "second_actor" in df.columns else [""] * len(df)
    a3_col = df["third_actor"].fillna("").astype(str).tolist() if "third_actor" in df.columns else [""] * len(df)
    rev_vals = df["real_revenue_clean"].to_numpy()
    has_rev_vals = has_rev.to_numpy()

    actor_sum: Dict[str, float] = defaultdict(float)
    actor_cnt: Dict[str, int] = defaultdict(int)
    top3_prior = np.zeros(len(df), dtype=float)
    weights = (0.55, 0.28, 0.17)

    for i in range(len(df)):
        names = (a1_col[i].strip(), a2_col[i].strip(), a3_col[i].strip())
        w_sum = 0.0
        val_sum = 0.0
        for name, w in zip(names, weights):
            if name and name not in ("None", "Unknown", "nan"):
                c = actor_cnt.get(name, 0)
                if c > 0:
                    val_sum += w * (actor_sum[name] / c)
                    w_sum += w
        if w_sum > 0:
            top3_prior[i] = val_sum / w_sum

        # Update AFTER scoring movie i (zero lookahead!)
        if has_rev_vals[i]:
            rv = float(rev_vals[i])
            for name in names:
                if name and name not in ("None", "Unknown", "nan"):
                    actor_sum[name] += rv
                    actor_cnt[name] += 1

    df["cast_top3_prior_avg_real_gross"] = top3_prior

    # 4. True Franchise / Collection Momentum (strictly chronological!)
    logger.info("Computing strictly prior Franchise/Collection momentum & recency...")
    df["collection_key"] = df.apply(_build_collection_key, axis=1)
    df["franchise_prior_movies"] = 0
    df["franchise_prior_avg_real_gross"] = 0.0
    df["franchise_last_real_gross"] = 0.0
    df["years_since_last_franchise_film"] = 0.0
    valid_fr = df[df["collection_key"] != ""].copy()
    if not valid_fr.empty:
        fr_cnt = valid_fr.groupby("collection_key").cumcount()
        fr_avg = _shifted_group_expanding_mean(valid_fr, "collection_key", "real_revenue_clean")
        fr_last = valid_fr.groupby("collection_key")["real_revenue_clean"].shift(1)
        prev_ts = valid_fr.groupby("collection_key")["temporal_timestamp"].shift(1)
        gap_yrs = ((valid_fr["temporal_timestamp"] - prev_ts).dt.days / 365.25).clip(lower=0.0, upper=40.0)
        df.loc[valid_fr.index, "franchise_prior_movies"] = fr_cnt.fillna(0).astype(int)
        df.loc[valid_fr.index, "franchise_prior_avg_real_gross"] = fr_avg.fillna(0.0)
        df.loc[valid_fr.index, "franchise_last_real_gross"] = fr_last.fillna(0.0)
        df.loc[valid_fr.index, "years_since_last_franchise_film"] = gap_yrs.fillna(0.0)

    # 5. Studio Prior Movies
    logger.info("Computing point-in-time prior movie counts for Studios...")
    df["studio_prior_movies"] = 0
    valid_studios = df[df["production_company"].notna() & ~df["production_company"].isin(["", "None", "Unknown"])].copy()
    if not valid_studios.empty:
        df.loc[valid_studios.index, "studio_prior_movies"] = (
            valid_studios.groupby("production_company").cumcount().fillna(0).astype(int)
        )

    # 6. Same-Window Competition Clash Density (±7 days, same industry)
    logger.info("Computing +/- 7 day same-industry competition clash features...")
    clash_cnt, clash_bud = _compute_clash_features(df)
    df["clash_count_14d"] = clash_cnt
    df["clash_budget_log_14d"] = clash_bud

    df = df.drop(columns=["is_commercial_hit", "real_revenue_clean", "roi_clean", "industry_clean"])
    logger.info("Per-entity temporal isolation v2 successfully computed.")
    return df
