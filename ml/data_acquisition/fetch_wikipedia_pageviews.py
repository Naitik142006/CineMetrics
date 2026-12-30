"""
CineMetrics — Phase 3: Strictly Pre-Release Wikipedia Pageviews Harvester
Fetches daily English Wikipedia pageviews strictly for [release_date - 30 days, release_date - 1 day]
(ZERO post-release lookahead leakage!) for films released >= 2016-01-01 using the free
Wikimedia REST API (cached locally in data/raw/wiki/pageviews_cache.json).
"""

import json
import logging
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional

import numpy as np
import pandas as pd
import requests

from ml.dataset_engineering.config import BASE_DIR, UNIFIED_MOVIES_PATH

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger("WikiHarvester")

WIKI_CACHE_DIR = BASE_DIR / "data" / "raw" / "wiki"
WIKI_CACHE_DIR.mkdir(parents=True, exist_ok=True)
WIKI_CACHE_PATH = WIKI_CACHE_DIR / "pageviews_cache.json"
WIKI_PARQUET_PATH = WIKI_CACHE_DIR / "wiki_pre_release_buzz.parquet"

HEADERS = {"User-Agent": "CineMetricsAcademicProject/2.0 (https://github.com/Naitik142006/CineMetrics)"}


def _candidate_articles(title: str, year: int) -> list:
    t = str(title).strip().replace(" ", "_")
    return [
        f"{t}_({year}_film)",
        f"{t}_(film)",
        t,
    ]


def _fetch_pre_release_views(title: str, release_date_str: str, year: int) -> Dict:
    try:
        rd = datetime.strptime(str(release_date_str)[:10], "%Y-%m-%d").date()
    except Exception:
        return {"found": False}
    if rd < datetime(2016, 1, 1).date():
        return {"found": False}
    start_d = (rd - timedelta(days=30)).strftime("%Y%m%d")
    end_d = (rd - timedelta(days=1)).strftime("%Y%m%d")

    for article in _candidate_articles(title, year):
        enc = urllib.parse.quote(article, safe="")
        url = f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/{enc}/daily/{start_d}/{end_d}"
        try:
            time.sleep(0.05)
            r = requests.get(url, headers=HEADERS, timeout=8)
            if r.status_code == 200:
                items = r.json().get("items", [])
                if items:
                    views = [int(it.get("views", 0)) for it in items]
                    t30 = sum(views)
                    t7 = sum(views[-7:]) if len(views) >= 7 else sum(views)
                    if t30 > 0:
                        return {
                            "found": True,
                            "article": article,
                            "wiki_views_t30": t30,
                            "wiki_views_t7": t7,
                            "wiki_momentum": round(t7 / max(t30, 1), 4),
                        }
            elif r.status_code == 429:
                time.sleep(2.0)
                return {"found": False, "_rate_limited": True}
        except Exception:
            pass
    return {"found": False}


def run_wiki_harvest(max_titles: int = 1200):
    df = pd.read_parquet(UNIFIED_MOVIES_PATH)
    # Prioritize 2018-2026 mainstream/observed-budget movies so Train (2018-21), Val (2022-23), AND Test (2024-26) get balanced coverage!
    sub = df[
        (df["release_year"].fillna(0) >= 2018)
        & (df["revenue_real_2024_usd"].fillna(0) >= 500_000)
        & df["release_date"].notna()
    ].copy()
    sub["_prio"] = (
        sub["budget_real_2024_usd"].notna().astype(int) * 4
        + (sub["release_year"].fillna(0) >= 2022).astype(int) * 2
        + (sub["industry"].isin(["Hollywood", "Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"])).astype(int) * 2
    )
    sub = sub.sort_values(["_prio", "revenue_real_2024_usd"], ascending=[False, False]).head(max_titles)

    cache: Dict[str, Dict] = json.loads(WIKI_CACHE_PATH.read_text(encoding="utf-8")) if WIKI_CACHE_PATH.exists() else {}
    todo = []
    for _, r in sub.iterrows():
        cid = str(r["canonical_id"])
        if cid not in cache or cache[cid].get("_rate_limited"):
            todo.append((cid, str(r["primary_title"]), str(r["release_date"]), int(r["release_year"])))

    logger.info(f"Wiki harvest (polite 4 workers): {len(sub):,} candidates | {len(cache):,} cached | {len(todo):,} to fetch.")

    done = hits = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(_fetch_pre_release_views, t, rd, yr): cid for cid, t, rd, yr in todo}
        for fut in as_completed(futs):
            cid = futs[fut]
            res = fut.result()
            if not res.get("_rate_limited"):
                cache[cid] = res
            done += 1
            if res.get("found"):
                hits += 1
            if done % 150 == 0:
                logger.info(f"  Wiki progress: {done:,}/{len(todo):,} ({hits:,} found, {time.time()-t0:.1f}s)")
                WIKI_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")

    WIKI_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")
    rows = []
    for cid, d in cache.items():
        if d.get("found"):
            rows.append({
                "canonical_id": cid,
                "wiki_views_t30": d["wiki_views_t30"],
                "wiki_views_t7": d["wiki_views_t7"],
                "wiki_momentum": d["wiki_momentum"],
                "wiki_article": d.get("article"),
            })
    out_df = pd.DataFrame(rows)
    out_df.to_parquet(WIKI_PARQUET_PATH, index=False)
    logger.info(f"Saved {len(out_df):,} verified pre-release Wikipedia buzz rows to {WIKI_PARQUET_PATH}.")
    return out_df


if __name__ == "__main__":
    run_wiki_harvest(max_titles=1200)
