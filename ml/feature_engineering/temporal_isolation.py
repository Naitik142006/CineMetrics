"""
CineMetrics — Strict Temporal Isolation & Point-in-Time Feature Engine
Calculates talent track records (directors, lead actors, production companies)
AND industry-specific familiarity strictly using historical data prior to each
film's release date (zero lookahead leakage, true per-entity grouping).
"""

import logging
import numpy as np
import pandas as pd

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("TemporalIsolation")


def assign_point_in_time_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Ensures every movie has a robust datetime anchor for temporal ordering."""
    df = df.copy()

    def parse_date(row):
        d_str = str(row.get("release_date", "")).strip()
        if d_str and d_str != "nan" and d_str != "None":
            try:
                return pd.to_datetime(d_str[:10], errors="coerce")
            except Exception:
                pass
        yr = row.get("release_year")
        if pd.notna(yr) and yr > 1800:
            return pd.to_datetime(f"{int(yr)}-07-01")
        return pd.to_datetime("2020-01-01")

    df["temporal_timestamp"] = df.apply(parse_date, axis=1)
    df["temporal_timestamp"] = pd.to_datetime(df["temporal_timestamp"]).fillna(pd.to_datetime("2020-01-01"))
    return df


def _shifted_group_expanding_mean(df: pd.DataFrame, group_col: str, value_col: str) -> pd.Series:
    """Computes strictly prior expanding mean WITHIN each group (zero cross-group or future leakage)."""
    return df.groupby(group_col)[value_col].transform(lambda s: s.shift(1).expanding().mean())


def calculate_prior_talent_track_records(df: pd.DataFrame) -> pd.DataFrame:
    """
    Computes expanding historical performance for Directors and Lead Actors chronologically,
    PLUS industry-specific prior experience and market familiarity.
    Guarantees: Feature at film i uses ONLY films released strictly before film i.
    """
    logger.info("Enforcing strict per-entity temporal isolation on talent track records...")
    df = assign_point_in_time_dates(df)

    # Sort strictly chronologically
    df = df.sort_values(by=["temporal_timestamp", "canonical_id"]).reset_index(drop=True)

    df["is_commercial_hit"] = df["success_category"].isin(["Blockbuster", "Super Hit", "Hit"]).astype(float)
    df["real_revenue_clean"] = df["revenue_real_2024_usd"].fillna(0.0)
    df["roi_clean"] = df["roi_multiplier"].fillna(1.0)
    df["industry_clean"] = df["industry"].fillna("Unknown").astype(str)

    # 1. Director Temporal Features (true per-director grouping)
    logger.info("Computing point-in-time expanding metrics for Directors...")
    df["director_prior_movies"] = 0
    df["director_prior_avg_real_gross"] = 0.0
    df["director_prior_avg_roi"] = 1.0
    df["director_prior_hit_rate"] = 0.0
    df["director_industry_prior_movies"] = 0
    df["director_industry_familiarity"] = 0.0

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
            dir_movies > 0,
            dir_ind_movies / np.maximum(dir_movies, 1),
            1.0,
        )

    # 2. Lead Actor Temporal Features (true per-actor grouping)
    logger.info("Computing point-in-time expanding metrics for Lead Actors...")
    df["lead_actor_prior_movies"] = 0
    df["lead_actor_prior_avg_real_gross"] = 0.0
    df["lead_actor_prior_avg_roi"] = 1.0
    df["lead_actor_prior_hit_rate"] = 0.0
    df["lead_actor_industry_prior_movies"] = 0
    df["lead_actor_industry_familiarity"] = 0.0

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
            act_movies > 0,
            act_ind_movies / np.maximum(act_movies, 1),
            1.0,
        )

    # 3. Production Company Prior Movies
    logger.info("Computing point-in-time prior movie counts for Studios...")
    df["studio_prior_movies"] = 0
    valid_studios = df[df["production_company"].notna() & ~df["production_company"].isin(["", "None", "Unknown"])].copy()
    if not valid_studios.empty:
        df.loc[valid_studios.index, "studio_prior_movies"] = (
            valid_studios.groupby("production_company").cumcount().fillna(0).astype(int)
        )

    df = df.drop(columns=["is_commercial_hit", "real_revenue_clean", "roi_clean", "industry_clean"])
    logger.info("Per-entity temporal isolation & industry familiarity successfully computed.")
    return df


if __name__ == "__main__":
    from ml.dataset_engineering.config import UNIFIED_MOVIES_PATH
    df = pd.read_parquet(UNIFIED_MOVIES_PATH)
    res = calculate_prior_talent_track_records(df)
    sample_dir = res[res["director"] == "Steven Spielberg"][
        ["primary_title", "release_year", "director_prior_movies", "director_industry_prior_movies", "director_prior_avg_real_gross", "director_prior_hit_rate"]
    ].head(6)
    print("\nSteven Spielberg Chronological Track Record Verification:")
    print(sample_dir.to_string(index=False))
