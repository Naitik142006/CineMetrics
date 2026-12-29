"""
CineMetrics — Silver Lakehouse v2 Builder (Verified Multi-Source + Modern 2014–2026 + Indian Cinema)
STRICTLY excludes synthetic/corrupted datasets. Integrates:
  1. TMDB 5000 (movies + credits)
  2. Kaggle Movie Industry Financials
  3. The Numbers Ultimate (Top Movies Cleaned Data, 6,036 real films, century-bug fixed)
  4. TMDB Full 1M (filtered: adult=False, status=Released, rev>10k, vote_count>=5)
  5. Indian Box Office 2017–2025 (deduplicated, Sacnilk-grade WW gross in Cr -> USD)
  6. Bollywood Release SLM (1950–2023 exact dates & lifetime Cr)
  7. Bollywood Movies Rishi (director, lead star, budget/revenue INR, franchise flag)
  8. Legacy Top 1000 Bollywood (backfill only, dated via SLM/Rishi/TMDB)
  9. Existing TMDB Upcoming Catalog (for unreleased radar pool)
 10. Parallel TMDB API Enrichment (cached in data/raw/tmdb/enrichment_cache.json) for
     missing director, top-3 cast, belongs_to_collection, certification, budget, and tmdb_id.
"""

import json
import logging
import math
import os
import pathlib
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import httpx
import numpy as np
import pandas as pd
import requests

from ml.dataset_engineering.config import (
    BASE_DIR,
    BOLLYWOOD_1000_PATH,
    MOVIE_INDUSTRY_PATH,
    TMDB_5000_CREDITS_PATH,
    TMDB_5000_MOVIES_PATH,
    TMDB_UPCOMING_PATH,
    UNIFIED_MOVIES_PATH,
)
from ml.dataset_engineering.currency_inflation import (
    convert_inr_to_usd,
    deflate_to_constant_2024_usd,
    parse_inr_amount,
)
from ml.dataset_engineering.entity_resolution import (
    build_title_year_key,
    generate_canonical_id,
    normalize_title,
)
from ml.dataset_engineering.success_categorizer import calculate_success_category

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("BuildLakeV2")

KAGGLE_V2 = BASE_DIR / "data" / "raw" / "kaggle_v2"
TMDB_CACHE_PATH = BASE_DIR / "data" / "raw" / "tmdb" / "enrichment_cache.json"
TMDB_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
LAKE_V2_BACKUP = BASE_DIR / "data" / "unified" / "unified_movies_v1_backup.parquet"

LANG_TO_INDUSTRY = {
    "en": "Hollywood",
    "hi": "Bollywood",
    "te": "Tollywood",
    "ta": "Kollywood",
    "ml": "Mollywood",
    "kn": "Sandalwood",
}

INDUSTRY_TO_LANG = {
    "hindi": ("Bollywood", "hi"),
    "telugu": ("Tollywood", "te"),
    "tamil": ("Kollywood", "ta"),
    "malayalam": ("Mollywood", "ml"),
    "kannada": ("Sandalwood", "kn"),
    "english": ("Hollywood", "en"),
    "marathi": ("International", "mr"),
    "gujarati": ("International", "gu"),
    "punjabi": ("International", "pa"),
    "bengali": ("International", "bn"),
    "odia": ("International", "or"),
    "japanese": ("International", "ja"),
}


def _load_env_key(name: str) -> str:
    env_path = BASE_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    return os.environ.get(name, "")


def _setup_tmdb_dns():
    ips = ["13.224.245.47", "13.224.245.92", "13.224.245.44", "13.224.245.63"]
    try:
        with httpx.Client(timeout=3.0) as client:
            r = client.get("https://dns.google/resolve?name=api.themoviedb.org")
            if r.status_code == 200:
                ans = [a["data"] for a in r.json().get("Answer", []) if a.get("type") == 1]
                if ans:
                    ips = ans
    except Exception:
        pass
    orig = socket.getaddrinfo

    def custom(host, port, *args, **kwargs):
        if host in ("api.themoviedb.org", "themoviedb.org"):
            return orig(ips[0], port, *args, **kwargs)
        return orig(host, port, *args, **kwargs)

    socket.getaddrinfo = custom


def parse_tmdb_json_field(val, key="name", limit=3) -> Optional[str]:
    if not val or pd.isna(val):
        return None
    try:
        data = json.loads(val) if isinstance(val, str) else val
        if isinstance(data, list):
            items = [x.get(key) for x in data if isinstance(x, dict) and x.get(key)]
            return ", ".join(items[:limit]) if items else None
    except Exception:
        pass
    return None


def parse_date_safe(val) -> Tuple[Optional[str], Optional[int]]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None, None
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return None, None
    dt = pd.to_datetime(s, errors="coerce", dayfirst=bool(re.match(r"^\d{2}-\d{2}-\d{2}$", s)))
    if pd.isna(dt):
        m = re.search(r"\b(19\d\d|20\d\d)\b", s)
        return (None, int(m.group(1))) if m else (None, None)
    yr = int(dt.year)
    if yr > 2026:
        # Fix 2-digit century wrap bug (e.g., 1965 parsed as 2065)
        yr -= 100
        dt = dt.replace(year=yr)
    if yr < 1915 or yr > 2026:
        return None, None
    return dt.strftime("%Y-%m-%d"), yr


def parse_cr_string(val) -> Optional[float]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    s = str(val).strip().lower()
    if not s or "n.a" in s or "nan" in s or s == "-":
        return None
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    v = float(m.group(1))
    return v * 10_000_000 if v > 0 else None


def map_industry(lang: Optional[str], default: str = "International") -> str:
    l = str(lang or "").strip().lower()
    return LANG_TO_INDUSTRY.get(l, default)


def clean_str(val) -> Optional[str]:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return None
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "null", "unknown", "n/a"):
        return None
    return s


def _make_record(**kw) -> Dict:
    year = kw.get("release_year")
    bud = kw.get("budget_nominal_usd")
    rev = kw.get("revenue_nominal_usd")
    ind = kw.get("industry") or "Hollywood"
    real_bud = deflate_to_constant_2024_usd(bud, year) if bud else None
    real_rev = deflate_to_constant_2024_usd(rev, year) if rev else None
    cat, roi = calculate_success_category(rev, bud, ind)
    tier = 1 if (bud and rev) else (2 if (bud or rev) else 3)
    return {
        "canonical_id": generate_canonical_id(),
        "primary_title": str(kw.get("primary_title", "")).strip(),
        "original_title": str(kw.get("original_title") or kw.get("primary_title", "")).strip(),
        "release_year": float(year) if year else None,
        "release_date": kw.get("release_date"),
        "runtime_minutes": float(kw["runtime_minutes"]) if kw.get("runtime_minutes") else None,
        "genres": clean_str(kw.get("genres")),
        "original_language": str(kw.get("original_language") or "en").strip().lower(),
        "industry": ind,
        "imdb_tconst": clean_str(kw.get("imdb_tconst")),
        "imdb_rating": kw.get("imdb_rating"),
        "imdb_vote_count": kw.get("imdb_vote_count"),
        "tmdb_id": float(kw["tmdb_id"]) if kw.get("tmdb_id") else None,
        "budget_nominal_usd": float(bud) if bud else None,
        "revenue_nominal_usd": float(rev) if rev else None,
        "budget_real_2024_usd": real_bud,
        "revenue_real_2024_usd": real_rev,
        "roi_multiplier": float(roi) if roi is not None else None,
        "success_category": cat,
        "director": clean_str(kw.get("director")),
        "lead_actor": clean_str(kw.get("lead_actor")),
        "second_actor": clean_str(kw.get("second_actor")),
        "third_actor": clean_str(kw.get("third_actor")),
        "production_company": clean_str(kw.get("production_company")),
        "collection_id": float(kw["collection_id"]) if kw.get("collection_id") else None,
        "collection_name": clean_str(kw.get("collection_name")),
        "mpaa_rating": clean_str(kw.get("mpaa_rating")),
        "source_provenance": kw.get("source_provenance", ""),
        "data_quality_tier": tier,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


def _recompute_financials(rec: Dict):
    yr = int(rec["release_year"]) if rec.get("release_year") and not math.isnan(rec["release_year"]) else None
    bud = rec.get("budget_nominal_usd")
    rev = rec.get("revenue_nominal_usd")
    rec["budget_real_2024_usd"] = deflate_to_constant_2024_usd(bud, yr) if bud else None
    rec["revenue_real_2024_usd"] = deflate_to_constant_2024_usd(rev, yr) if rev else None
    cat, roi = calculate_success_category(rev, bud, rec.get("industry") or "Hollywood")
    rec["success_category"] = cat
    rec["roi_multiplier"] = float(roi) if roi is not None else None
    rec["data_quality_tier"] = 1 if (bud and rev) else (2 if (bud or rev) else 3)


def _merge_into(rec: Dict, prov: str, **kw):
    if prov and prov not in rec["source_provenance"]:
        rec["source_provenance"] = (rec["source_provenance"] + "+" + prov).strip("+")
    if not rec.get("release_year") and kw.get("release_year"):
        rec["release_year"] = float(kw["release_year"])
    if not rec.get("release_date") and kw.get("release_date"):
        rec["release_date"] = kw["release_date"]
    elif kw.get("release_date") and len(str(kw["release_date"])) == 10 and len(str(rec.get("release_date") or "")) < 10:
        rec["release_date"] = kw["release_date"]
    if not rec.get("runtime_minutes") and kw.get("runtime_minutes"):
        rec["runtime_minutes"] = float(kw["runtime_minutes"])
    if not rec.get("genres") and kw.get("genres"):
        rec["genres"] = clean_str(kw["genres"])
    if not rec.get("imdb_tconst") and kw.get("imdb_tconst"):
        rec["imdb_tconst"] = clean_str(kw["imdb_tconst"])
    if not rec.get("tmdb_id") and kw.get("tmdb_id"):
        rec["tmdb_id"] = float(kw["tmdb_id"])
    if not rec.get("director") and kw.get("director"):
        rec["director"] = clean_str(kw["director"])
    if not rec.get("lead_actor") and kw.get("lead_actor"):
        rec["lead_actor"] = clean_str(kw["lead_actor"])
    if not rec.get("second_actor") and kw.get("second_actor"):
        rec["second_actor"] = clean_str(kw["second_actor"])
    if not rec.get("third_actor") and kw.get("third_actor"):
        rec["third_actor"] = clean_str(kw["third_actor"])
    if not rec.get("production_company") and kw.get("production_company"):
        rec["production_company"] = clean_str(kw["production_company"])
    if not rec.get("collection_id") and kw.get("collection_id"):
        rec["collection_id"] = float(kw["collection_id"])
    if not rec.get("collection_name") and kw.get("collection_name"):
        rec["collection_name"] = clean_str(kw["collection_name"])
    if not rec.get("mpaa_rating") and kw.get("mpaa_rating"):
        rec["mpaa_rating"] = clean_str(kw["mpaa_rating"])
    if kw.get("force_industry"):
        rec["industry"] = kw["force_industry"]
    if kw.get("force_lang"):
        rec["original_language"] = kw["force_lang"]
    # Financials: prefer filling missing or upgrading from authoritative source
    if kw.get("budget_nominal_usd") and (not rec.get("budget_nominal_usd") or kw.get("override_budget")):
        rec["budget_nominal_usd"] = float(kw["budget_nominal_usd"])
    if kw.get("revenue_nominal_usd") and (not rec.get("revenue_nominal_usd") or kw.get("override_revenue")):
        rec["revenue_nominal_usd"] = float(kw["revenue_nominal_usd"])
    _recompute_financials(rec)


class LakeIndex:
    def __init__(self, records: List[Dict]):
        self.records = records
        self.by_key: Dict[str, int] = {}
        self.by_tmdb: Dict[int, int] = {}
        self.by_imdb: Dict[str, int] = {}
        self.by_title: Dict[str, List[int]] = {}

    def register(self, idx: int):
        r = self.records[idx]
        nt = normalize_title(r["primary_title"])
        yr = int(r["release_year"]) if r.get("release_year") and not math.isnan(r["release_year"]) else None
        if nt:
            self.by_key[build_title_year_key(nt, yr)] = idx
            self.by_title.setdefault(nt, []).append(idx)
        if r.get("tmdb_id") and not math.isnan(r["tmdb_id"]):
            self.by_tmdb[int(r["tmdb_id"])] = idx
        if r.get("imdb_tconst"):
            self.by_imdb[str(r["imdb_tconst"])] = idx

    def find(self, title: str, year: Optional[int], tmdb_id: Optional[int] = None, imdb_id: Optional[str] = None, match_undated: bool = False) -> Optional[int]:
        if tmdb_id and int(tmdb_id) in self.by_tmdb:
            return self.by_tmdb[int(tmdb_id)]
        if imdb_id and str(imdb_id) in self.by_imdb:
            return self.by_imdb[str(imdb_id)]
        nt = normalize_title(title)
        if not nt:
            return None
        if year:
            for dy in (0, -1, 1):
                k = build_title_year_key(nt, year + dy)
                if k in self.by_key:
                    return self.by_key[k]
        if match_undated and nt in self.by_title:
            cands = self.by_title[nt]
            # Match undated or single unambiguous match
            for ci in cands:
                cy = self.records[ci].get("release_year")
                if cy is None or math.isnan(cy):
                    return ci
            if len(cands) == 1:
                cy = self.records[cands[0]].get("release_year")
                if year is None or (cy and abs(int(cy) - year) <= 2):
                    return cands[0]
        return None

    def add(self, rec: Dict) -> int:
        idx = len(self.records)
        self.records.append(rec)
        self.register(idx)
        return idx


def _extract_certification(rd_payload: Dict, industry: str) -> Optional[str]:
    results = rd_payload.get("results", []) if isinstance(rd_payload, dict) else []
    target_countries = ["IN", "US"] if industry in ("Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood") else ["US", "GB", "IN"]
    for cc in target_countries:
        for entry in results:
            if entry.get("iso_3166_1") == cc:
                for rel in entry.get("release_dates", []):
                    cert = str(rel.get("certification") or "").strip()
                    if cert:
                        return cert
    return None


def enrich_with_tmdb_api(records: List[Dict], index: LakeIndex, max_calls: int = 8000):
    api_key = _load_env_key("TMDB_API_KEY")
    if not api_key:
        logger.warning("No TMDB_API_KEY found; skipping TMDB enrichment.")
        return

    _setup_tmdb_dns()

    cache: Dict[str, Dict] = {}
    if TMDB_CACHE_PATH.exists():
        try:
            cache = json.loads(TMDB_CACHE_PATH.read_text(encoding="utf-8"))
            logger.info(f"Loaded {len(cache):,} cached TMDB enrichments.")
        except Exception:
            cache = {}

    # Priority queue: labeled films (rev > 10k) missing credits, collection, or budget
    # Prioritize ALL Indian films & ALL >=2014 films first!
    indian_set = {"Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"}
    need_by_id: List[int] = []
    need_search: List[int] = []

    for idx, r in enumerate(records):
        rev = r.get("revenue_nominal_usd") or 0
        if rev <= 10_000:
            continue
        missing_core = (
            not r.get("director")
            or not r.get("lead_actor")
            or not r.get("second_actor")
            or not r.get("budget_nominal_usd")
            or not r.get("collection_id")
            or not r.get("mpaa_rating")
        )
        # Skip older Hollywood films that already have director + lead_actor + budget
        yr = r.get("release_year") or 0
        is_modern = yr >= 2014
        is_indian = r.get("industry") in indian_set
        has_basics = bool(r.get("director") and r.get("lead_actor") and r.get("budget_nominal_usd"))
        if not missing_core:
            continue
        if not (is_modern or is_indian or not has_basics):
            continue

        if r.get("tmdb_id") and not math.isnan(r["tmdb_id"]):
            need_by_id.append(idx)
        elif is_indian or is_modern:
            need_search.append(idx)

    # Sort so modern & Indian get enriched first
    def _prio(idx):
        r = records[idx]
        is_ind = 0 if r.get("industry") in indian_set else 1
        no_cred = 0 if (not r.get("director") or not r.get("lead_actor")) else 1
        yr = -(r.get("release_year") or 0)
        return (no_cred, is_ind, yr)

    need_by_id.sort(key=_prio)
    need_search.sort(key=_prio)
    # Apply cached entries first before counting API calls
    def _apply_payload(idx: int, payload: Dict):
        r = records[idx]
        if not payload or payload.get("_not_found"):
            return
        cred = payload.get("credits", {})
        cast = cred.get("cast", []) if isinstance(cred, dict) else []
        crew = cred.get("crew", []) if isinstance(cred, dict) else []
        director = next((c.get("name") for c in crew if c.get("job") == "Director"), None)
        lead = cast[0].get("name") if len(cast) > 0 else None
        second = cast[1].get("name") if len(cast) > 1 else None
        third = cast[2].get("name") if len(cast) > 2 else None
        coll = payload.get("belongs_to_collection")
        coll_id = coll.get("id") if isinstance(coll, dict) else None
        coll_name = coll.get("name") if isinstance(coll, dict) else None
        cert = _extract_certification(payload.get("release_dates", {}), r.get("industry", ""))
        bud = float(payload.get("budget") or 0)
        rev = float(payload.get("revenue") or 0)
        genres_list = payload.get("genres", [])
        genres_str = ", ".join(g["name"] for g in genres_list[:3] if isinstance(g, dict) and g.get("name")) if genres_list else None
        comps = payload.get("production_companies", [])
        comp_str = ", ".join(c["name"] for c in comps[:3] if isinstance(c, dict) and c.get("name")) if comps else None
        rel_date = payload.get("release_date") or None
        rel_yr = int(rel_date[:4]) if rel_date and len(rel_date) >= 4 and rel_date[:4].isdigit() else None
        orig_lang = payload.get("original_language")
        _merge_into(
            r,
            "tmdb_api",
            tmdb_id=payload.get("id"),
            imdb_tconst=payload.get("imdb_id"),
            director=director,
            lead_actor=lead,
            second_actor=second,
            third_actor=third,
            collection_id=coll_id,
            collection_name=coll_name,
            mpaa_rating=cert,
            budget_nominal_usd=bud if bud > 10_000 else None,
            revenue_nominal_usd=rev if rev > 10_000 and not r.get("revenue_nominal_usd") else None,
            genres=genres_str,
            production_company=comp_str,
            runtime_minutes=payload.get("runtime") if (payload.get("runtime") or 0) > 20 else None,
            release_date=rel_date,
            release_year=rel_yr,
            force_lang=orig_lang if orig_lang and not r.get("original_language") else None,
        )

    uncached_ids = []
    for idx in need_by_id:
        tid = str(int(records[idx]["tmdb_id"]))
        if tid in cache:
            _apply_payload(idx, cache[tid])
        else:
            uncached_ids.append(idx)

    uncached_search = []
    for idx in need_search:
        skey = f"s::{normalize_title(records[idx]['primary_title'])}::{int(records[idx]['release_year'] or 0)}"
        if skey in cache:
            _apply_payload(idx, cache[skey])
        else:
            uncached_search.append(idx)

    logger.info(
        f"TMDB Enrichment queue: {len(uncached_ids):,} uncached by ID, "
        f"{len(uncached_search):,} uncached by search (max_calls={max_calls:,})."
    )

    to_fetch_id = uncached_ids[: int(max_calls * 0.72)]
    to_fetch_search = uncached_search[: max(0, max_calls - len(to_fetch_id))]

    lock = threading.Lock()
    tls = threading.local()

    def _get_session():
        if not hasattr(tls, "s"):
            tls.s = requests.Session()
            tls.s.headers.update({"Accept": "application/json"})
        return tls.s

    def _fetch_movie(tid: int) -> Optional[Dict]:
        s = _get_session()
        url = f"https://api.themoviedb.org/3/movie/{tid}"
        for attempt in range(3):
            try:
                r = s.get(
                    url,
                    params={"api_key": api_key, "append_to_response": "credits,release_dates"},
                    timeout=12,
                )
                if r.status_code == 404:
                    return {"_not_found": True}
                if r.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                r.raise_for_status()
                d = r.json()
                # Store compact payload to keep cache small & fast
                cred = d.get("credits", {})
                return {
                    "id": d.get("id"),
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
                if attempt == 2:
                    return None
                time.sleep(0.4 * (attempt + 1))
        return None

    def _search_and_fetch(idx: int) -> Tuple[str, int, Optional[Dict]]:
        r = records[idx]
        title = r["primary_title"]
        yr = int(r["release_year"]) if r.get("release_year") and not math.isnan(r["release_year"]) else None
        skey = f"s::{normalize_title(title)}::{yr or 0}"
        s = _get_session()
        params = {"api_key": api_key, "query": title}
        if yr:
            params["year"] = yr
        try:
            resp = s.get("https://api.themoviedb.org/3/search/movie", params=params, timeout=12)
            if resp.status_code == 429:
                time.sleep(1.5)
                resp = s.get("https://api.themoviedb.org/3/search/movie", params=params, timeout=12)
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if not results:
                return skey, idx, {"_not_found": True}
            # Prefer exact language match if Indian film
            orig_lang = r.get("original_language", "")
            chosen = next((x for x in results[:5] if x.get("original_language") == orig_lang), results[0])
            tid = chosen.get("id")
            if not tid:
                return skey, idx, {"_not_found": True}
            payload = _fetch_movie(int(tid))
            return skey, idx, payload or {"_not_found": True}
        except Exception:
            return skey, idx, None

    done = 0
    hits = 0
    t0 = time.time()

    with ThreadPoolExecutor(max_workers=14) as ex:
        futs = {}
        for idx in to_fetch_id:
            tid = int(records[idx]["tmdb_id"])
            futs[ex.submit(_fetch_movie, tid)] = ("id", str(tid), idx)
        for idx in to_fetch_search:
            futs[ex.submit(_search_and_fetch, idx)] = ("search", None, idx)

        for fut in as_completed(futs):
            kind, key, idx = futs[fut]
            try:
                res = fut.result()
            except Exception:
                res = None
            if kind == "search" and isinstance(res, tuple):
                key, idx, payload = res
            else:
                payload = res
            done += 1
            if payload:
                with lock:
                    cache[key] = payload
                if not payload.get("_not_found"):
                    _apply_payload(idx, payload)
                    hits += 1
            if done % 500 == 0:
                elapsed = time.time() - t0
                logger.info(f"  TMDB enrich progress: {done:,}/{len(futs):,} ({hits:,} hits, {elapsed:.1f}s)")
                with lock:
                    TMDB_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")

    TMDB_CACHE_PATH.write_text(json.dumps(cache), encoding="utf-8")
    logger.info(f"TMDB enrichment done: {done:,} calls, {hits:,} enriched, cache size={len(cache):,}.")


def build_silver_lake_v2(enrich_tmdb: bool = True, max_tmdb_calls: int = 8500) -> pd.DataFrame:
    logger.info("=" * 72)
    logger.info("BUILDING CINEMETRICS SILVER LAKEHOUSE v2 (ZERO SYNTHETIC DATA)")
    logger.info("=" * 72)

    records: List[Dict] = []
    index = LakeIndex(records)

    # 1. TMDB 5000 (movies + credits)
    if TMDB_5000_MOVIES_PATH.exists():
        credits_map = {}
        if TMDB_5000_CREDITS_PATH.exists():
            dfc = pd.read_parquet(TMDB_5000_CREDITS_PATH)
            for _, row in dfc.iterrows():
                mid = row.get("movie_id")
                cast_names = []
                cv = row.get("cast")
                if cv and not pd.isna(cv):
                    try:
                        cast_names = [c.get("name") for c in json.loads(cv)[:3] if c.get("name")]
                    except Exception:
                        pass
                director = None
                crv = row.get("crew")
                if crv and not pd.isna(crv):
                    try:
                        director = next((c.get("name") for c in json.loads(crv) if c.get("job") == "Director"), None)
                    except Exception:
                        pass
                credits_map[int(mid)] = (director, cast_names)

        df5k = pd.read_parquet(TMDB_5000_MOVIES_PATH)
        for _, row in df5k.iterrows():
            title = clean_str(row.get("title") or row.get("original_title"))
            if not title:
                continue
            rel_date, yr = parse_date_safe(row.get("release_date"))
            mid = int(row["id"]) if pd.notna(row.get("id")) else None
            d, cast = credits_map.get(mid, (None, []))
            lang = str(row.get("original_language") or "en").lower()
            bud = float(row.get("budget") or 0)
            rev = float(row.get("revenue") or 0)
            rec = _make_record(
                primary_title=title,
                original_title=row.get("original_title"),
                release_date=rel_date,
                release_year=yr,
                runtime_minutes=row.get("runtime") if pd.notna(row.get("runtime")) else None,
                genres=parse_tmdb_json_field(row.get("genres")),
                original_language=lang,
                industry=map_industry(lang, "International"),
                tmdb_id=mid,
                budget_nominal_usd=bud if bud > 10_000 else None,
                revenue_nominal_usd=rev if rev > 10_000 else None,
                director=d,
                lead_actor=cast[0] if len(cast) > 0 else None,
                second_actor=cast[1] if len(cast) > 1 else None,
                third_actor=cast[2] if len(cast) > 2 else None,
                production_company=parse_tmdb_json_field(row.get("production_companies")),
                source_provenance="tmdb_5000",
            )
            index.add(rec)
        logger.info(f"[1/8] TMDB 5000 loaded: {len(records):,} total records.")

    # 2. Movie Industry Financials (Hollywood + Director/Star)
    if MOVIE_INDUSTRY_PATH.exists():
        df_mi = pd.read_parquet(MOVIE_INDUSTRY_PATH)
        m_cnt = a_cnt = 0
        for _, row in df_mi.iterrows():
            title = clean_str(row.get("name"))
            if not title:
                continue
            yr = int(row["year"]) if pd.notna(row.get("year")) else None
            if yr and (yr < 1915 or yr > 2026):
                yr = None
            bud = float(row["budget"]) if pd.notna(row.get("budget")) and float(row["budget"]) > 10_000 else None
            rev = float(row["gross"]) if pd.notna(row.get("gross")) and float(row["gross"]) > 10_000 else None
            hit = index.find(title, yr)
            if hit is not None:
                m_cnt += 1
                _merge_into(
                    records[hit], "movie_industry",
                    budget_nominal_usd=bud, revenue_nominal_usd=rev,
                    director=row.get("director"), lead_actor=row.get("star"),
                    production_company=row.get("company"),
                    runtime_minutes=row.get("runtime") if pd.notna(row.get("runtime")) else None,
                )
            else:
                a_cnt += 1
                rec = _make_record(
                    primary_title=title, release_year=yr,
                    runtime_minutes=row.get("runtime") if pd.notna(row.get("runtime")) else None,
                    genres=row.get("genre"), original_language="en", industry="Hollywood",
                    budget_nominal_usd=bud, revenue_nominal_usd=rev,
                    director=row.get("director"), lead_actor=row.get("star"),
                    production_company=row.get("company"),
                    source_provenance="movie_industry",
                )
                index.add(rec)
        logger.info(f"[2/8] Movie Industry: merged {m_cnt:,}, added {a_cnt:,} -> {len(records):,} total.")

    # 3. The Numbers Ultimate (real budget, WW gross, franchise, MPAA rating, runtime)
    tn_path = KAGGLE_V2 / "the-numbers-ultimate" / "Top Movies (Cleaned Data).csv"
    if tn_path.exists():
        df_tn = pd.read_csv(tn_path, low_memory=False)
        m_cnt = a_cnt = 0
        for _, row in df_tn.iterrows():
            title = clean_str(row.get("Movie Name"))
            if not title:
                continue
            rel_date, yr = parse_date_safe(row.get("Release Date"))
            bud = float(row["Production Budget (USD)"]) if pd.notna(row.get("Production Budget (USD)")) and float(row["Production Budget (USD)"]) > 10_000 else None
            rev = float(row["Worldwide Gross (USD)"]) if pd.notna(row.get("Worldwide Gross (USD)")) and float(row["Worldwide Gross (USD)"]) > 10_000 else None
            if not (bud or rev):
                continue
            lang_raw = str(row.get("Languages") or "").lower()
            lang = "hi" if "hindi" in lang_raw else ("te" if "telugu" in lang_raw else ("ta" if "tamil" in lang_raw else "en"))
            ind = map_industry(lang, "Hollywood")
            hit = index.find(title, yr)
            if hit is not None:
                m_cnt += 1
                _merge_into(
                    records[hit], "the_numbers",
                    release_date=rel_date, release_year=yr,
                    budget_nominal_usd=bud, revenue_nominal_usd=rev,
                    runtime_minutes=row.get("Running Time (minutes)") if pd.notna(row.get("Running Time (minutes)")) else None,
                    genres=row.get("Genre"),
                    production_company=row.get("Production/Financing Companies"),
                    collection_name=row.get("Franchise"),
                    mpaa_rating=row.get("MPAA Rating"),
                )
            else:
                a_cnt += 1
                rec = _make_record(
                    primary_title=title, release_date=rel_date, release_year=yr,
                    runtime_minutes=row.get("Running Time (minutes)") if pd.notna(row.get("Running Time (minutes)")) else None,
                    genres=row.get("Genre"), original_language=lang, industry=ind,
                    budget_nominal_usd=bud, revenue_nominal_usd=rev,
                    production_company=row.get("Production/Financing Companies"),
                    collection_name=row.get("Franchise"),
                    mpaa_rating=row.get("MPAA Rating"),
                    source_provenance="the_numbers",
                )
                index.add(rec)
        logger.info(f"[3/8] The Numbers Ultimate: merged {m_cnt:,}, added {a_cnt:,} -> {len(records):,} total.")

    # 4. TMDB Full 1M (filtered: non-adult, Released, rev > 10k, vote_count >= 5)
    tmdb_1m_path = KAGGLE_V2 / "tmdb-full-1m" / "TMDB_movie_dataset_v11.csv"
    if tmdb_1m_path.exists():
        usecols = [
            "id", "title", "original_title", "release_date", "status", "runtime",
            "budget", "revenue", "original_language", "genres", "production_companies",
            "imdb_id", "vote_average", "vote_count", "adult",
        ]
        m_cnt = a_cnt = 0
        for chunk in pd.read_csv(tmdb_1m_path, usecols=usecols, chunksize=250000, low_memory=False):
            c = chunk[
                (chunk["adult"] == False)
                & (chunk["status"] == "Released")
                & (chunk["revenue"] > 10_000)
                & (chunk["vote_count"] >= 5)
            ]
            for _, row in c.iterrows():
                title = clean_str(row.get("title") or row.get("original_title"))
                if not title:
                    continue
                rel_date, yr = parse_date_safe(row.get("release_date"))
                if not yr:
                    continue
                tid = int(row["id"]) if pd.notna(row.get("id")) else None
                imdb_id = clean_str(row.get("imdb_id"))
                bud = float(row["budget"]) if pd.notna(row.get("budget")) and float(row["budget"]) > 10_000 else None
                rev = float(row["revenue"]) if pd.notna(row.get("revenue")) and float(row["revenue"]) > 10_000 else None
                lang = str(row.get("original_language") or "en").strip().lower()
                ind = map_industry(lang, "International")
                genres = clean_str(row.get("genres"))
                comp = clean_str(row.get("production_companies"))
                rt = float(row["runtime"]) if pd.notna(row.get("runtime")) and float(row["runtime"]) > 20 else None
                hit = index.find(title, yr, tmdb_id=tid, imdb_id=imdb_id)
                if hit is not None:
                    m_cnt += 1
                    _merge_into(
                        records[hit], "tmdb_1m",
                        tmdb_id=tid, imdb_tconst=imdb_id,
                        release_date=rel_date, release_year=yr,
                        runtime_minutes=rt, genres=genres,
                        production_company=comp,
                        budget_nominal_usd=bud, revenue_nominal_usd=rev,
                        force_industry=ind if ind in ("Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood") else None,
                        force_lang=lang if ind in ("Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood") else None,
                    )
                else:
                    a_cnt += 1
                    rec = _make_record(
                        primary_title=title, original_title=row.get("original_title"),
                        release_date=rel_date, release_year=yr,
                        runtime_minutes=rt, genres=genres,
                        original_language=lang, industry=ind,
                        tmdb_id=tid, imdb_tconst=imdb_id,
                        budget_nominal_usd=bud, revenue_nominal_usd=rev,
                        production_company=comp,
                        source_provenance="tmdb_1m",
                    )
                    index.add(rec)
        logger.info(f"[4/8] TMDB Full 1M (filtered): merged {m_cnt:,}, added {a_cnt:,} -> {len(records):,} total.")

    # 5. Indian Box Office 2017–2025 (Sacnilk-grade, deduplicated!)
    ind_path = KAGGLE_V2 / "indian-box-office-2017-25" / "movies.csv"
    if ind_path.exists():
        df_ind = pd.read_csv(ind_path)
        df_ind["norm_t"] = df_ind["title"].apply(normalize_title)
        df_ind = df_ind.sort_values("worldwide_collection_cr", ascending=False).drop_duplicates(subset=["norm_t", "release_year"])
        m_cnt = a_cnt = 0
        for _, row in df_ind.iterrows():
            title = clean_str(row.get("title"))
            if not title:
                continue
            ww_cr = float(row.get("worldwide_collection_cr") or 0)
            if ww_cr <= 0.05:
                continue
            rel_date, yr = parse_date_safe(row.get("release_date"))
            if not yr and pd.notna(row.get("release_year")):
                yr = int(row["release_year"])
            if not yr or yr < 2015 or yr > 2025:
                continue
            ind_raw = str(row.get("industry") or "").strip().lower()
            industry, lang = INDUSTRY_TO_LANG.get(ind_raw, ("International", "hi"))
            if industry == "Hollywood":
                # Skip English entries in Indian BO CSV so we don't overwrite WW Hollywood grosses with India-only grosses
                continue
            rev_usd = convert_inr_to_usd(ww_cr * 10_000_000, yr)
            genres = str(row.get("genre") or "").replace("|", ", ") if pd.notna(row.get("genre")) else None
            hit = index.find(title, yr)
            if hit is not None:
                m_cnt += 1
                # Prefer Indian trade WW gross for Indian films if higher or missing
                is_indian_hit = records[hit]["industry"] in ("Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood")
                override_rev = is_indian_hit and (
                    not records[hit].get("revenue_nominal_usd")
                    or (rev_usd and rev_usd > records[hit]["revenue_nominal_usd"] * 0.9)
                )
                _merge_into(
                    records[hit], "indian_bo_2017_25",
                    release_date=rel_date, release_year=yr,
                    revenue_nominal_usd=rev_usd,
                    override_revenue=override_rev,
                    genres=genres,
                    force_industry=industry if not is_indian_hit and records[hit]["industry"] == "International" else None,
                )
            else:
                a_cnt += 1
                rec = _make_record(
                    primary_title=title, release_date=rel_date, release_year=yr,
                    genres=genres, original_language=lang, industry=industry,
                    revenue_nominal_usd=rev_usd,
                    source_provenance="indian_bo_2017_25",
                )
                index.add(rec)
        logger.info(f"[5/8] Indian BO 2017-2025: merged {m_cnt:,}, added {a_cnt:,} -> {len(records):,} total.")

    # 6. Bollywood Release SLM (1950–2023 dated lifetime Cr)
    slm_path = KAGGLE_V2 / "bollywood-release-slm" / "movie_data.csv"
    if slm_path.exists():
        df_slm = pd.read_csv(slm_path)
        m_cnt = a_cnt = 0
        for _, row in df_slm.iterrows():
            title = clean_str(row.get("Movie Name"))
            if not title:
                continue
            rel_date, yr = parse_date_safe(row.get("Release Date"))
            if not yr or yr < 1980:
                continue
            life_inr = parse_cr_string(row.get("Lifetime"))
            if not life_inr or life_inr < 5_000_000:
                continue
            rev_usd = convert_inr_to_usd(life_inr, yr)
            hit = index.find(title, yr, match_undated=True)
            if hit is not None:
                m_cnt += 1
                _merge_into(
                    records[hit], "bolly_slm",
                    release_date=rel_date, release_year=yr,
                    revenue_nominal_usd=rev_usd,
                )
            else:
                a_cnt += 1
                rec = _make_record(
                    primary_title=title, release_date=rel_date, release_year=yr,
                    original_language="hi", industry="Bollywood",
                    revenue_nominal_usd=rev_usd,
                    source_provenance="bolly_slm",
                )
                index.add(rec)
        logger.info(f"[6/8] Bollywood SLM (1980-2023): merged {m_cnt:,}, added {a_cnt:,} -> {len(records):,} total.")

    # 7. Bollywood Rishi (Director, Lead Star, Budget(INR), Revenue(INR), Franchise)
    rishi_path = KAGGLE_V2 / "bollywood-movies-rishi" / "Data for repository.csv"
    if rishi_path.exists():
        df_r = pd.read_csv(rishi_path)
        m_cnt = 0
        for _, row in df_r.iterrows():
            title = clean_str(row.get("Movie Name"))
            if not title:
                continue
            nt = normalize_title(title)
            cands = index.by_title.get(nt, [])
            bolly_cands = [ci for ci in cands if records[ci]["industry"] == "Bollywood"]
            if not bolly_cands:
                continue
            ci = bolly_cands[0]
            yr = int(records[ci]["release_year"]) if records[ci].get("release_year") and not math.isnan(records[ci]["release_year"]) else 2012
            bud_inr = float(row["Budget(INR)"]) if pd.notna(row.get("Budget(INR)")) and float(row["Budget(INR)"]) > 100_000 else None
            rev_inr = float(row["Revenue(INR)"]) if pd.notna(row.get("Revenue(INR)")) and float(row["Revenue(INR)"]) > 100_000 else None
            m_cnt += 1
            _merge_into(
                records[ci], "bolly_rishi",
                director=row.get("Director"),
                lead_actor=row.get("Lead Star"),
                genres=str(row.get("Genre")).title() if pd.notna(row.get("Genre")) else None,
                budget_nominal_usd=convert_inr_to_usd(bud_inr, yr) if bud_inr else None,
                revenue_nominal_usd=convert_inr_to_usd(rev_inr, yr) if rev_inr else None,
            )
        logger.info(f"[7/8] Bollywood Rishi: enriched {m_cnt:,} existing Bollywood films with director/star/budget.")

    # 8. Legacy Top 1000 Bollywood (only match existing dated records or backfill budget/revenue)
    if BOLLYWOOD_1000_PATH.exists():
        df_b1k = pd.read_parquet(BOLLYWOOD_1000_PATH)
        m_cnt = 0
        for _, row in df_b1k.iterrows():
            title = clean_str(row.get("Movie"))
            if not title:
                continue
            nt = normalize_title(title)
            cands = index.by_title.get(nt, [])
            bolly_cands = [ci for ci in cands if records[ci]["industry"] == "Bollywood"]
            if not bolly_cands:
                continue
            ci = bolly_cands[0]
            yr = int(records[ci]["release_year"]) if records[ci].get("release_year") and not math.isnan(records[ci]["release_year"]) else 2015
            usd_rev = convert_inr_to_usd(parse_inr_amount(row.get("Worldwide") or row.get("India Gross")), yr)
            usd_bud = convert_inr_to_usd(parse_inr_amount(row.get("Budget")), yr)
            m_cnt += 1
            _merge_into(
                records[ci], "bolly_1000",
                budget_nominal_usd=usd_bud,
                revenue_nominal_usd=usd_rev,
                override_revenue=bool(usd_rev and (not records[ci].get("revenue_nominal_usd") or usd_rev > records[ci]["revenue_nominal_usd"])),
            )
        logger.info(f"[8/8] Legacy Top 1000 Bollywood: enriched {m_cnt:,} dated Bollywood records.")

    # Also keep TMDB Upcoming records for unreleased radar pool
    if TMDB_UPCOMING_PATH.exists():
        df_up = pd.read_parquet(TMDB_UPCOMING_PATH)
        up_cnt = 0
        for _, row in df_up.iterrows():
            title = clean_str(row.get("title") or row.get("original_title"))
            if not title:
                continue
            rel_date, yr = parse_date_safe(row.get("release_date"))
            tid = int(row["id"]) if pd.notna(row.get("id")) else None
            if index.find(title, yr, tmdb_id=tid) is not None:
                continue
            lang = str(row.get("original_language") or "en").lower()
            rec = _make_record(
                primary_title=title, release_date=rel_date, release_year=yr,
                original_language=lang, industry=map_industry(lang, "International"),
                tmdb_id=tid, source_provenance="tmdb_upcoming",
            )
            index.add(rec)
            up_cnt += 1
        logger.info(f"Appended {up_cnt:,} unreleased upcoming records for radar pool.")

    # Enrich missing director/cast/budget/collection/certification via TMDB API
    if enrich_tmdb:
        enrich_with_tmdb_api(records, index, max_calls=max_tmdb_calls)

    df = pd.DataFrame(records)
    # Remove impossible/corrupt outliers (revenue > $5B or budget > $1B)
    df.loc[df["revenue_nominal_usd"] > 5_000_000_000, "revenue_nominal_usd"] = np.nan
    df.loc[df["budget_nominal_usd"] > 1_000_000_000, "budget_nominal_usd"] = np.nan
    df.loc[df["revenue_real_2024_usd"] > 6_000_000_000, "revenue_real_2024_usd"] = np.nan
    df.loc[df["budget_real_2024_usd"] > 1_500_000_000, "budget_real_2024_usd"] = np.nan

    # Backup v1 lake once before overwriting
    if UNIFIED_MOVIES_PATH.exists() and not LAKE_V2_BACKUP.exists():
        UNIFIED_MOVIES_PATH.rename(LAKE_V2_BACKUP)
        logger.info(f"Backed up v1 lake to {LAKE_V2_BACKUP.name}.")

    df.to_parquet(UNIFIED_MOVIES_PATH, engine="pyarrow", compression="snappy", index=False)
    logger.info(f"Saved Silver Lakehouse v2 to {UNIFIED_MOVIES_PATH} ({len(df):,} rows, {df.shape[1]} cols).")

    # Print comprehensive audit summary
    labeled = df[(df["revenue_real_2024_usd"] > 10_000) & df["release_year"].notna()]
    both = labeled[labeled["budget_real_2024_usd"] > 10_000]
    print("\n" + "=" * 75)
    print("SILVER LAKEHOUSE v2 AUDIT SUMMARY")
    print("=" * 75)
    print(f"Total rows: {len(df):,} | Dated w/ rev>10k: {len(labeled):,} | w/ rev+bud>10k: {len(both):,}")
    print("\nLabeled (rev>10k) by industry:")
    print(labeled["industry"].value_counts().to_string())
    print("\nBoth rev+bud>10k by industry:")
    print(both["industry"].value_counts().to_string())
    print("\nLabeled (rev>10k) >= 2014 by industry:")
    print(labeled[labeled["release_year"] >= 2014].groupby(["release_year", "industry"]).size().unstack(fill_value=0).to_string())
    print("\nCredit & metadata completeness among labeled rows:")
    for col in ["release_year", "director", "lead_actor", "second_actor", "budget_nominal_usd", "collection_id", "collection_name", "mpaa_rating"]:
        pct = labeled[col].notna().mean() * 100
        print(f"  {col:<24}: {pct:5.1f}% ({labeled[col].notna().sum():,}/{len(labeled):,})")
    print("=" * 75)
    return df


if __name__ == "__main__":
    build_silver_lake_v2(enrich_tmdb=True, max_tmdb_calls=9000)
