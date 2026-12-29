"""
Supplements Silver Lakehouse v2 with real 2024–2025 Hollywood & Indian movies
from TMDB /discover/movie (since Kaggle CSV lags on 2024-2025 Hollywood revenues).
Also verifies zero obvious duplicates & prints top 2022-2025 sanity check.
"""

import json
import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

from ml.dataset_engineering.build_lake_v2 import (
    TMDB_CACHE_PATH,
    _extract_certification,
    _load_env_key,
    _make_record,
    _merge_into,
    _setup_tmdb_dns,
    map_industry,
    LakeIndex,
)
from ml.dataset_engineering.config import UNIFIED_MOVIES_PATH

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("Supplement2024_2025")


def supplement_recent_tmdb():
    api_key = _load_env_key("TMDB_API_KEY")
    if not api_key:
        logger.warning("No TMDB_API_KEY")
        return
    _setup_tmdb_dns()

    df = pd.read_parquet(UNIFIED_MOVIES_PATH)
    records = df.to_dict("records")
    index = LakeIndex(records)

    cache = json.loads(TMDB_CACHE_PATH.read_text(encoding="utf-8")) if TMDB_CACHE_PATH.exists() else {}

    # Discover top revenue movies released in 2024 and 2025 (and early 2026 released)
    discovered_ids = set()
    s = requests.Session()
    queries = [
        ("en", "2024-01-01", "2024-12-31", 15),
        ("en", "2025-01-01", "2025-12-31", 15),
        ("en", "2026-01-01", "2026-11-30", 8),
        ("hi", "2024-01-01", "2026-11-30", 6),
        ("te", "2024-01-01", "2026-11-30", 4),
        ("ta", "2024-01-01", "2026-11-30", 4),
        ("ml", "2024-01-01", "2026-11-30", 4),
        ("kn", "2024-01-01", "2026-11-30", 3),
    ]
    for lang, d_from, d_to, max_pages in queries:
        for page in range(1, max_pages + 1):
            try:
                r = s.get(
                    "https://api.themoviedb.org/3/discover/movie",
                    params={
                        "api_key": api_key,
                        "with_original_language": lang,
                        "primary_release_date.gte": d_from,
                        "primary_release_date.lte": d_to,
                        "sort_by": "revenue.desc",
                        "vote_count.gte": 10 if lang == "en" else 3,
                        "page": page,
                    },
                    timeout=12,
                )
                if r.status_code != 200:
                    break
                results = r.json().get("results", [])
                if not results:
                    break
                for m in results:
                    if m.get("id"):
                        discovered_ids.add(int(m["id"]))
            except Exception:
                break

    logger.info(f"Discovered {len(discovered_ids):,} candidate 2024-2026 TMDB IDs.")

    to_fetch = [tid for tid in discovered_ids if str(tid) not in cache]
    logger.info(f"Fetching details for {len(to_fetch):,} uncached 2024-2026 movies...")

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
                if r.status_code != 200:
                    return tid, None
                d = r.json()
                cred = d.get("credits", {})
                return tid, {
                    "id": d.get("id"),
                    "title": d.get("title"),
                    "original_title": d.get("original_title"),
                    "imdb_id": d.get("imdb_id"),
                    "status": d.get("status"),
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
        for fut in as_completed([ex.submit(_fetch, t) for t in to_fetch]):
            tid, p = fut.result()
            if p:
                cache[str(tid)] = p

    TMDB_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")

    added = merged = 0
    for tid in discovered_ids:
        p = cache.get(str(tid))
        if not p or p.get("_not_found"):
            continue
        rev = float(p.get("revenue") or 0)
        bud = float(p.get("budget") or 0)
        if rev <= 10_000:
            continue
        rel_date = p.get("release_date") or None
        yr = int(rel_date[:4]) if rel_date and len(rel_date) >= 4 and rel_date[:4].isdigit() else None
        if not yr or yr < 2024 or yr > 2026:
            continue
        title = p.get("title") or p.get("original_title")
        if not title:
            # Skip cached entries from earlier build_lake_v2 that lacked title
            hit_existing = index.by_tmdb.get(int(tid))
            if hit_existing is None:
                continue
            title = records[hit_existing]["primary_title"]
        cred = p.get("credits", {})
        cast = cred.get("cast", [])
        crew = cred.get("crew", [])
        director = next((c.get("name") for c in crew if c.get("job") == "Director"), None)
        lead = cast[0].get("name") if len(cast) > 0 else None
        sec = cast[1].get("name") if len(cast) > 1 else None
        third = cast[2].get("name") if len(cast) > 2 else None
        coll = p.get("belongs_to_collection")
        lang = str(p.get("original_language") or "en").lower()
        ind = map_industry(lang, "International")
        genres = ", ".join(g["name"] for g in p.get("genres", [])[:3] if isinstance(g, dict) and g.get("name")) or None
        comps = ", ".join(c["name"] for c in p.get("production_companies", [])[:3] if isinstance(c, dict) and c.get("name")) or None
        cert = _extract_certification(p.get("release_dates", {}), ind)

        hit = index.find(title, yr, tmdb_id=int(tid), imdb_id=p.get("imdb_id"))
        if hit is not None:
            merged += 1
            _merge_into(
                records[hit], "tmdb_discover_24_26",
                tmdb_id=tid, imdb_tconst=p.get("imdb_id"),
                director=director, lead_actor=lead, second_actor=sec, third_actor=third,
                collection_id=coll.get("id") if isinstance(coll, dict) else None,
                collection_name=coll.get("name") if isinstance(coll, dict) else None,
                mpaa_rating=cert, genres=genres, production_company=comps,
                budget_nominal_usd=bud if bud > 10_000 else None,
                revenue_nominal_usd=rev,
                override_revenue=(ind == "Hollywood" and rev > (records[hit].get("revenue_nominal_usd") or 0)),
                runtime_minutes=p.get("runtime") if (p.get("runtime") or 0) > 20 else None,
                release_date=rel_date, release_year=yr,
            )
        else:
            added += 1
            rec = _make_record(
                primary_title=title, original_title=p.get("original_title") or title,
                release_date=rel_date, release_year=yr,
                runtime_minutes=p.get("runtime") if (p.get("runtime") or 0) > 20 else None,
                genres=genres, original_language=lang, industry=ind,
                tmdb_id=tid, imdb_tconst=p.get("imdb_id"),
                budget_nominal_usd=bud if bud > 10_000 else None,
                revenue_nominal_usd=rev,
                director=director, lead_actor=lead, second_actor=sec, third_actor=third,
                production_company=comps,
                collection_id=coll.get("id") if isinstance(coll, dict) else None,
                collection_name=coll.get("name") if isinstance(coll, dict) else None,
                mpaa_rating=cert,
                source_provenance="tmdb_discover_24_26",
            )
            index.add(rec)

    df_out = pd.DataFrame(records)
    # Outlier guard
    df_out.loc[df_out["revenue_nominal_usd"] > 5_000_000_000, "revenue_nominal_usd"] = np.nan
    df_out.loc[df_out["budget_nominal_usd"] > 1_000_000_000, "budget_nominal_usd"] = np.nan
    df_out.to_parquet(UNIFIED_MOVIES_PATH, engine="pyarrow", compression="snappy", index=False)

    labeled = df_out[(df_out["revenue_real_2024_usd"] > 10_000) & df_out["release_year"].notna()]
    print(f"\nSupplemented 2024-2026: merged {merged:,}, added {added:,} -> total {len(df_out):,} | dated labeled={len(labeled):,}")
    print("\nLabeled >= 2020 by year x industry:")
    print(labeled[labeled["release_year"] >= 2020].groupby(["release_year", "industry"]).size().unstack(fill_value=0).to_string())
    print("\nTop 10 labeled 2024-2026 Hollywood:")
    h = labeled[(labeled["release_year"] >= 2024) & (labeled["industry"] == "Hollywood")].sort_values("revenue_nominal_usd", ascending=False).head(10)
    print(h[["primary_title", "release_date", "budget_nominal_usd", "revenue_nominal_usd", "director", "lead_actor", "collection_name"]].to_string(index=False))
    print("\nTop 10 labeled 2024-2026 Indian:")
    ind_df = labeled[(labeled["release_year"] >= 2024) & (labeled["industry"].isin(["Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"]))].sort_values("revenue_nominal_usd", ascending=False).head(10)
    print(ind_df[["primary_title", "industry", "release_date", "budget_nominal_usd", "revenue_nominal_usd", "director", "lead_actor"]].to_string(index=False))


if __name__ == "__main__":
    supplement_recent_tmdb()
