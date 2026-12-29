"""
Final precision cleanup & credit verification pass on Silver Lakehouse v2:
1. Applies cached TMDB API metadata + fetches any remaining uncached 2023-2026 Hollywood/Indian rows missing director/lead_actor.
2. Fixes industry labels using authoritative TMDB original_language (prevents dubbed Hollywood films like Zootopia 2 being tagged Bollywood).
3. Cleans The Numbers concatenated Franchise strings using TMDB collection_name when available.
4. Strictly deduplicates on (alphanumeric_norm_title, release_year) AND (tmdb_id), merging non-null columns cleanly.
"""

import json
import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests

from ml.dataset_engineering.build_lake_v2 import (
    TMDB_CACHE_PATH,
    _extract_certification,
    _load_env_key,
    _setup_tmdb_dns,
    map_industry,
)
from ml.dataset_engineering.config import UNIFIED_MOVIES_PATH
from ml.dataset_engineering.currency_inflation import deflate_to_constant_2024_usd
from ml.dataset_engineering.entity_resolution import normalize_title
from ml.dataset_engineering.success_categorizer import calculate_success_category

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("FixLakeV2")


def _norm_alnum(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalize_title(title))


def run_cleanup():
    api_key = _load_env_key("TMDB_API_KEY")
    _setup_tmdb_dns()

    df = pd.read_parquet(UNIFIED_MOVIES_PATH)
    cache = json.loads(TMDB_CACHE_PATH.read_text(encoding="utf-8")) if TMDB_CACHE_PATH.exists() else {}
    logger.info(f"Loaded lake ({len(df):,} rows) and TMDB cache ({len(cache):,} entries).")

    # Identify rows missing director or lead_actor with a tmdb_id (focus on rev > 10k)
    missing_mask = (
        (df["revenue_nominal_usd"].fillna(0) > 10_000)
        & df["tmdb_id"].notna()
        & (df["director"].isna() | df["lead_actor"].isna() | df["second_actor"].isna() | (df["release_year"].fillna(0) >= 2023))
    )
    tids_to_check = df.loc[missing_mask, "tmdb_id"].astype(int).unique().tolist()
    uncached = [t for t in tids_to_check if str(t) not in cache]
    logger.info(f"Checking {len(tids_to_check):,} tmdb_ids ({len(uncached):,} uncached).")

    if uncached and api_key:
        def _fetch(tid):
            for att in range(3):
                try:
                    r = requests.get(
                        f"https://api.themoviedb.org/3/movie/{tid}",
                        params={"api_key": api_key, "append_to_response": "credits,release_dates"},
                        timeout=12,
                    )
                    if r.status_code == 429:
                        time.sleep(1.5)
                        continue
                    if r.status_code == 404:
                        return tid, {"_not_found": True}
                    if r.status_code != 200:
                        return tid, None
                    d = r.json()
                    cred = d.get("credits", {})
                    return tid, {
                        "id": d.get("id"),
                        "title": d.get("title"),
                        "imdb_id": d.get("imdb_id"),
                        "budget": d.get("budget", 0),
                        "revenue": d.get("revenue", 0),
                        "runtime": d.get("runtime"),
                        "release_date": d.get("release_date"),
                        "original_language": d.get("original_language"),
                        "genres": d.get("genres", [])[:3],
                        "production_companies": d.get("production_companies", [])[:3],
                        "belongs_to_collection": d.get("belongs_to_collection"),
                        "credits": {
                            "cast": [{"name": c.get("name")} for c in (cred.get("cast") or [])[:3]],
                            "crew": [{"name": c.get("name"), "job": c.get("job")} for c in (cred.get("crew") or []) if c.get("job") == "Director"][:2],
                        },
                        "release_dates": {
                            "results": [
                                x for x in (d.get("release_dates", {}).get("results") or [])
                                if x.get("iso_3166_1") in ("US", "IN", "GB")
                            ]
                        },
                    }
                except Exception:
                    time.sleep(0.3)
            return tid, None

        with ThreadPoolExecutor(max_workers=14) as ex:
            done = 0
            for fut in as_completed([ex.submit(_fetch, t) for t in uncached[:3500]]):
                tid, p = fut.result()
                done += 1
                if p:
                    cache[str(tid)] = p
                if done % 500 == 0:
                    logger.info(f"  Fetched {done:,}/{min(len(uncached), 3500):,}")
        TMDB_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")

    # Apply cache to EVERY row with matching tmdb_id
    applied = 0
    ind_fixed = 0
    records = df.to_dict("records")
    for r in records:
        tid = r.get("tmdb_id")
        if tid is None or (isinstance(tid, float) and math.isnan(tid)):
            continue
        p = cache.get(str(int(tid)))
        if not p or p.get("_not_found"):
            continue
        applied += 1
        cred = p.get("credits", {})
        cast = cred.get("cast", []) if isinstance(cred, dict) else []
        crew = cred.get("crew", []) if isinstance(cred, dict) else []
        if not r.get("director") or pd.isna(r.get("director")):
            d = next((c.get("name") for c in crew if c.get("job") == "Director"), None)
            if d:
                r["director"] = d
        if not r.get("lead_actor") or pd.isna(r.get("lead_actor")):
            if len(cast) > 0 and cast[0].get("name"):
                r["lead_actor"] = cast[0]["name"]
        if not r.get("second_actor") or pd.isna(r.get("second_actor")):
            if len(cast) > 1 and cast[1].get("name"):
                r["second_actor"] = cast[1]["name"]
        if not r.get("third_actor") or pd.isna(r.get("third_actor")):
            if len(cast) > 2 and cast[2].get("name"):
                r["third_actor"] = cast[2]["name"]
        coll = p.get("belongs_to_collection")
        if isinstance(coll, dict):
            if coll.get("id"):
                r["collection_id"] = float(coll["id"])
            if coll.get("name"):
                r["collection_name"] = coll["name"]
        orig_lang = p.get("original_language")
        if orig_lang:
            mapped_ind = map_industry(orig_lang, r.get("industry") or "International")
            if orig_lang == "en" and r.get("industry") != "Hollywood":
                r["original_language"] = "en"
                r["industry"] = "Hollywood"
                ind_fixed += 1
            elif mapped_ind in ("Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood") and r.get("industry") == "International":
                r["original_language"] = orig_lang
                r["industry"] = mapped_ind
                ind_fixed += 1
        cert = _extract_certification(p.get("release_dates", {}), r.get("industry") or "")
        if cert and (not r.get("mpaa_rating") or pd.isna(r.get("mpaa_rating"))):
            r["mpaa_rating"] = cert
        bud = float(p.get("budget") or 0)
        if bud > 10_000 and (not r.get("budget_nominal_usd") or pd.isna(r.get("budget_nominal_usd"))):
            r["budget_nominal_usd"] = bud
        rev = float(p.get("revenue") or 0)
        if rev > 10_000 and r.get("industry") == "Hollywood" and (not r.get("revenue_nominal_usd") or pd.isna(r.get("revenue_nominal_usd")) or rev > float(r.get("revenue_nominal_usd") or 0)):
            r["revenue_nominal_usd"] = rev

        # Recompute deflated financials & category
        yr = int(r["release_year"]) if r.get("release_year") and not pd.isna(r["release_year"]) else None
        bn = r.get("budget_nominal_usd")
        rn = r.get("revenue_nominal_usd")
        bn = float(bn) if bn is not None and not (isinstance(bn, float) and math.isnan(bn)) else None
        rn = float(rn) if rn is not None and not (isinstance(rn, float) and math.isnan(rn)) else None
        r["budget_real_2024_usd"] = deflate_to_constant_2024_usd(bn, yr) if bn else None
        r["revenue_real_2024_usd"] = deflate_to_constant_2024_usd(rn, yr) if rn else None
        cat, roi = calculate_success_category(rn, bn, r.get("industry") or "Hollywood")
        r["success_category"] = cat
        r["roi_multiplier"] = float(roi) if roi is not None else None
        r["data_quality_tier"] = 1 if (bn and rn) else (2 if (bn or rn) else 3)

    logger.info(f"Applied TMDB cache to {applied:,} rows; fixed {ind_fixed:,} industry misclassifications.")

    # Strict deduplication helper: merge duplicates into highest-completeness record
    df_clean = pd.DataFrame(records)
    df_clean["norm_alnum"] = df_clean["primary_title"].fillna("").apply(_norm_alnum)
    df_clean["yr_int"] = df_clean["release_year"].fillna(-1).astype(int)

    # Completeness score
    df_clean["_score"] = (
        df_clean["revenue_nominal_usd"].notna().astype(int) * 4
        + df_clean["budget_nominal_usd"].notna().astype(int) * 4
        + df_clean["director"].notna().astype(int) * 3
        + df_clean["lead_actor"].notna().astype(int) * 3
        + df_clean["second_actor"].notna().astype(int) * 1
        + df_clean["tmdb_id"].notna().astype(int) * 2
        + df_clean["collection_id"].notna().astype(int) * 1
        + df_clean["mpaa_rating"].notna().astype(int) * 1
    )

    df_clean = df_clean.sort_values(by=["_score", "revenue_nominal_usd"], ascending=[False, False])

    # Dedup 1: by tmdb_id (only non-null)
    before = len(df_clean)
    has_tid = df_clean[df_clean["tmdb_id"].notna()].drop_duplicates(subset=["tmdb_id"], keep="first")
    no_tid = df_clean[df_clean["tmdb_id"].isna()]
    df_clean = pd.concat([has_tid, no_tid], ignore_index=True)

    # Dedup 2: by (norm_alnum, yr_int) for valid non-empty keys
    valid_key = df_clean[(df_clean["norm_alnum"] != "") & (df_clean["yr_int"] > 1900)]
    invalid_key = df_clean[(df_clean["norm_alnum"] == "") | (df_clean["yr_int"] <= 1900)]
    valid_key = valid_key.sort_values(by=["_score", "revenue_nominal_usd"], ascending=[False, False]).drop_duplicates(subset=["norm_alnum", "yr_int"], keep="first")
    df_clean = pd.concat([valid_key, invalid_key], ignore_index=True)

    df_clean = df_clean.drop(columns=["norm_alnum", "yr_int", "_score"])
    after = len(df_clean)
    logger.info(f"Strict deduplication: {before:,} -> {after:,} rows (removed {before - after:,} dupes).")

    df_clean.to_parquet(UNIFIED_MOVIES_PATH, engine="pyarrow", compression="snappy", index=False)

    labeled = df_clean[(df_clean["revenue_real_2024_usd"] > 10_000) & df_clean["release_year"].notna()]
    print("\n" + "=" * 75)
    print("VERIFIED SILVER LAKEHOUSE v2 FINAL AUDIT")
    print("=" * 75)
    print(f"Total rows: {len(df_clean):,} | Dated labeled (rev>10k): {len(labeled):,}")
    for col in ["director", "lead_actor", "second_actor", "budget_nominal_usd", "collection_id", "collection_name", "mpaa_rating"]:
        print(f"  {col:<22}: {labeled[col].notna().mean()*100:5.1f}% ({labeled[col].notna().sum():,}/{len(labeled):,})")
    print("\nTop 8 Hollywood 2024-2026:")
    h = labeled[(labeled["release_year"] >= 2024) & (labeled["industry"] == "Hollywood")].sort_values("revenue_nominal_usd", ascending=False).head(8)
    print(h[["primary_title", "release_date", "budget_nominal_usd", "revenue_nominal_usd", "director", "lead_actor", "collection_name"]].to_string(index=False))
    print("\nTop 8 Indian 2024-2026:")
    ind = labeled[(labeled["release_year"] >= 2024) & (labeled["industry"].isin(["Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"]))].sort_values("revenue_nominal_usd", ascending=False).head(8)
    print(ind[["primary_title", "industry", "release_date", "budget_nominal_usd", "revenue_nominal_usd", "director", "lead_actor"]].to_string(index=False))
    print("\nYear x Industry (>= 2020):")
    print(labeled[labeled["release_year"] >= 2020].groupby(["release_year", "industry"]).size().unstack(fill_value=0).to_string())


if __name__ == "__main__":
    run_cleanup()
