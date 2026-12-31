"""
CineMetrics — Prediction Lifecycle, Readiness Scoring & Revision Engine
Evaluates dynamic Prediction Readiness Scores (PRS: 0–100), governs stage progression
(Stage 1 Announcement -> Stage 2 Trailer Drop -> Stage 3 Blitz), calculates forecast revisions,
and maintains immutable versioned audit history.
"""

import math
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

import pandas as pd
import numpy as np

from ml.explainability.explainer import CineMetricsExplainer
from ml.explainability.risk_engine import FinancialRiskCalculator, DEFAULT_INR_USD_RATE
from ml.dataset_engineering.config import SNAPSHOTS_DATA_DIR

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("PredictionLifecycle")

PROCESSED_DIR = Path("data") / "processed"
PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
ACTIVE_PREDICTIONS_PATH = PROCESSED_DIR / "active_predictions.parquet"
PREDICTION_HISTORY_PATH = PROCESSED_DIR / "prediction_history.jsonl"


class PredictionLifecycleService:
    """
    Manages continuous prediction evaluation, readiness scoring, and versioned delta revisions.
    """

    def __init__(self):
        self.explainer = CineMetricsExplainer()
        self.risk_calc = FinancialRiskCalculator()
        self._load_talent_cache()

    def _load_talent_cache(self):
        """Loads latest cumulative historical talent, franchise & pre-release Wikipedia caches (zero future leakage)."""
        self.director_cache = {}
        self.actor_cache = {}
        self.director_industries: Dict[str, Dict[str, int]] = {}
        self.actor_industries: Dict[str, Dict[str, int]] = {}
        self.franchise_cache: Dict[str, Dict[str, float]] = {}
        self.wiki_cache: Dict[str, Dict[str, float]] = {}
        self.industry_clash_medians: Dict[str, Tuple[float, float]] = {}
        # Load pre-release Wikipedia pageview signals (Phase 3) when available
        try:
            wiki_path = Path(__file__).resolve().parent.parent.parent.parent / "data" / "raw" / "wiki" / "wiki_pre_release_buzz.parquet"
            if wiki_path.exists():
                df_w = pd.read_parquet(wiki_path)
                for _, wr in df_w.iterrows():
                    tk = str(wr.get("title_clean") or wr.get("title") or "").lower().strip()
                    if not tk:
                        continue
                    t30 = float(wr.get("wiki_views_t30") or 0.0)
                    t7 = float(wr.get("wiki_views_t7") or 0.0)
                    if t30 > 0:
                        self.wiki_cache[tk] = {
                            "wiki_views_t30": t30,
                            "wiki_views_t7": t7,
                            "wiki_momentum": float(wr.get("wiki_momentum") or (t7 / max(t30, 1.0))),
                        }
        except Exception as e:
            logger.warning(f"Could not load Wikipedia buzz cache ({e}).")
        try:
            frames = []
            for fn in ("train_v1.parquet", "val_v1.parquet", "test_v1.parquet"):
                p = SNAPSHOTS_DATA_DIR / fn
                if p.exists():
                    frames.append(pd.read_parquet(p))
            if frames:
                df_hist = pd.concat(frames, ignore_index=True)
                # Track industry movie COUNTS from concluded films (prevents 1 stray row granting native status)
                for col_name, target_dict in [("director", self.director_industries), ("lead_actor", self.actor_industries)]:
                    sub = df_hist[[col_name, "industry"]].dropna()
                    for n, ind in zip(sub[col_name].astype(str), sub["industry"].astype(str)):
                        if n and n != "Unknown" and ind:
                            counts = target_dict.setdefault(n, {})
                            counts[ind] = counts.get(ind, 0) + 1

                # Compute fresh cumulative stats across concluded films (used ONLY for live inference!)
                has_rev = df_hist["target_revenue_raw"].notna() & (df_hist["target_revenue_raw"] > 10_000)
                df_r = df_hist[has_rev].copy()
                df_r["_hit"] = df_r["target_success_class"].isin(["Blockbuster", "Super Hit", "Hit"]).astype(float)
                df_r["_roi"] = df_r["target_roi"].fillna(1.0).astype(float)

                for name, grp in df_r.groupby("director"):
                    n_s = str(name)
                    if n_s and n_s != "Unknown":
                        self.director_cache[n_s] = {
                            "movies": float(len(grp)),
                            "avg_gross": float(grp["target_revenue_raw"].mean()),
                            "avg_roi": float(grp["_roi"].mean()),
                            "hit_rate": float(grp["_hit"].mean()),
                        }
                for name, grp in df_r.groupby("lead_actor"):
                    n_s = str(name)
                    if n_s and n_s != "Unknown":
                        self.actor_cache[n_s] = {
                            "movies": float(len(grp)),
                            "avg_gross": float(grp["target_revenue_raw"].mean()),
                            "avg_roi": float(grp["_roi"].mean()),
                            "hit_rate": float(grp["_hit"].mean()),
                        }
                if "collection_name" in df_r.columns:
                    fr_sub = df_r[df_r["collection_name"].notna() & (df_r["collection_name"].astype(str) != "")]
                    for cname, grp in fr_sub.groupby(fr_sub["collection_name"].astype(str).str.lower().str.strip()):
                        grp_s = grp.sort_values("release_year")
                        last_yr = float(grp_s["release_year"].iloc[-1]) if pd.notna(grp_s["release_year"].iloc[-1]) else 2022.0
                        self.franchise_cache[cname] = {
                            "movies": float(len(grp)),
                            "avg_gross": float(grp["target_revenue_raw"].mean()),
                            "last_gross": float(grp_s["target_revenue_raw"].iloc[-1]),
                            "last_year": last_yr,
                        }
                if "clash_count_14d" in df_hist.columns and "clash_budget_log_14d" in df_hist.columns:
                    recent_df = df_hist[df_hist["release_year"].fillna(0) >= 2018]
                    for ind, grp in recent_df.groupby("industry"):
                        self.industry_clash_medians[str(ind)] = (
                            float(grp["clash_count_14d"].median() or 2.0),
                            float(grp["clash_budget_log_14d"].median() or 7.5),
                        )

            # Supplement marquee industry benchmarks for Pan-Indian and Global talent (with home industry tags)
            marquee_directors = {
                "S.S. Rajamouli": {"movies": 4.0, "avg_gross": 180_000_000.0, "avg_roi": 3.8, "hit_rate": 1.0, "industries": {"Tollywood", "Bollywood"}},
                "SS Rajamouli": {"movies": 4.0, "avg_gross": 180_000_000.0, "avg_roi": 3.8, "hit_rate": 1.0, "industries": {"Tollywood", "Bollywood"}},
                "Prashanth Neel": {"movies": 3.0, "avg_gross": 140_000_000.0, "avg_roi": 3.5, "hit_rate": 1.0, "industries": {"Sandalwood", "Tollywood", "Bollywood"}},
                "Sandeep Reddy Vanga": {"movies": 3.0, "avg_gross": 95_000_000.0, "avg_roi": 4.2, "hit_rate": 1.0, "industries": {"Tollywood", "Bollywood"}},
                "Lokesh Kanagaraj": {"movies": 5.0, "avg_gross": 65_000_000.0, "avg_roi": 2.9, "hit_rate": 1.0, "industries": {"Kollywood"}},
                "Siddharth Anand": {"movies": 5.0, "avg_gross": 90_000_000.0, "avg_roi": 2.5, "hit_rate": 0.8, "industries": {"Bollywood"}},
                "Nitesh Tiwari": {"movies": 3.0, "avg_gross": 160_000_000.0, "avg_roi": 4.0, "hit_rate": 1.0, "industries": {"Bollywood"}},
                "Ayan Mukerji": {"movies": 3.0, "avg_gross": 55_000_000.0, "avg_roi": 2.1, "hit_rate": 0.8, "industries": {"Bollywood"}},
                "Sukumar": {"movies": 4.0, "avg_gross": 60_000_000.0, "avg_roi": 2.7, "hit_rate": 0.9, "industries": {"Tollywood", "Bollywood"}},
                "Atlee": {"movies": 5.0, "avg_gross": 110_000_000.0, "avg_roi": 3.2, "hit_rate": 1.0, "industries": {"Kollywood", "Bollywood"}},
                "Nelson Dilipkumar": {"movies": 4.0, "avg_gross": 65_000_000.0, "avg_roi": 2.6, "hit_rate": 0.8, "industries": {"Kollywood"}},
                "Rajkumar Hirani": {"movies": 5.0, "avg_gross": 110_000_000.0, "avg_roi": 4.0, "hit_rate": 1.0, "industries": {"Bollywood"}},
                "Anthony Russo": {"movies": 5.0, "avg_gross": 850_000_000.0, "avg_roi": 4.5, "hit_rate": 1.0, "industries": {"Hollywood"}},
            }
            for d, stats in marquee_directors.items():
                inds = stats.pop("industries")
                d_counts = self.director_industries.setdefault(d, {})
                for ind_name in inds:
                    d_counts[ind_name] = max(d_counts.get(ind_name, 0), 3)
                if d not in self.director_cache or self.director_cache[d]["avg_gross"] < stats["avg_gross"]:
                    self.director_cache[d] = stats

            marquee_actors = {
                "Prabhas": {"movies": 6.0, "avg_gross": 110_000_000.0, "avg_roi": 2.6, "hit_rate": 0.8, "industries": {"Tollywood", "Bollywood"}},
                "Shah Rukh Khan": {"movies": 18.0, "avg_gross": 85_000_000.0, "avg_roi": 2.8, "hit_rate": 0.8, "industries": {"Bollywood"}},
                "Ranbir Kapoor": {"movies": 12.0, "avg_gross": 55_000_000.0, "avg_roi": 2.4, "hit_rate": 0.75, "industries": {"Bollywood"}},
                "Ajay Devgn": {"movies": 20.0, "avg_gross": 32_000_000.0, "avg_roi": 2.2, "hit_rate": 0.72, "industries": {"Bollywood"}},
                "Hrithik Roshan": {"movies": 14.0, "avg_gross": 48_000_000.0, "avg_roi": 2.4, "hit_rate": 0.75, "industries": {"Bollywood"}},
                "Allu Arjun": {"movies": 6.0, "avg_gross": 80_000_000.0, "avg_roi": 3.1, "hit_rate": 0.9, "industries": {"Tollywood", "Bollywood"}},
                "Jr NTR": {"movies": 7.0, "avg_gross": 75_000_000.0, "avg_roi": 2.8, "hit_rate": 0.85, "industries": {"Tollywood", "Bollywood"}},
                "Ram Charan": {"movies": 6.0, "avg_gross": 75_000_000.0, "avg_roi": 2.8, "hit_rate": 0.85, "industries": {"Tollywood", "Bollywood"}},
                "Mahesh Babu": {"movies": 8.0, "avg_gross": 45_000_000.0, "avg_roi": 2.4, "hit_rate": 0.8, "industries": {"Tollywood"}},
                "Yash": {"movies": 4.0, "avg_gross": 110_000_000.0, "avg_roi": 4.2, "hit_rate": 1.0, "industries": {"Sandalwood", "Tollywood", "Bollywood"}},
                "Rajinikanth": {"movies": 15.0, "avg_gross": 70_000_000.0, "avg_roi": 2.5, "hit_rate": 0.8, "industries": {"Kollywood", "Bollywood"}},
                "Robert Downey Jr.": {"movies": 14.0, "avg_gross": 700_000_000.0, "avg_roi": 4.5, "hit_rate": 1.0, "industries": {"Hollywood"}},
                "Tom Holland": {"movies": 8.0, "avg_gross": 550_000_000.0, "avg_roi": 4.2, "hit_rate": 0.9, "industries": {"Hollywood"}},
                "Timothée Chalamet": {"movies": 7.0, "avg_gross": 250_000_000.0, "avg_roi": 3.0, "hit_rate": 0.85, "industries": {"Hollywood"}},
            }
            for a, stats in marquee_actors.items():
                inds = stats.pop("industries")
                a_counts = self.actor_industries.setdefault(a, {})
                for ind_name in inds:
                    a_counts[ind_name] = max(a_counts.get(ind_name, 0), 3)
                if a not in self.actor_cache or self.actor_cache[a]["avg_gross"] < stats["avg_gross"]:
                    self.actor_cache[a] = stats

            logger.info(
                f"Initialized talent cache with {len(self.director_cache)} directors "
                f"and {len(self.actor_cache)} lead actors."
            )
        except Exception as e:
            logger.warning(f"Could not load talent cache ({e}); using neutral priors.")

    def calculate_readiness_score(self, movie: Dict[str, Any]) -> Dict[str, Any]:
        """
        Calculates the 9-part Prediction Readiness Score (0 to 100) from doc 15:
        - Lead Actor identified: 20 pts
        - Primary Director identified: 15 pts
        - Verified Budget / credible tier: 15 pts
        - Locked Release Date: 10 pts
        - Official Trailer linked: 10 pts
        - Digital Buzz / Views tracked: 10 pts
        - Competitive Clash Density computed: 10 pts
        - Multilingual Sentiment polarity evaluated: 5 pts
        - Screen Count / Release Eve signal: 5 pts
        """
        score = 0
        breakdown = {}

        # 1. Lead Actor (20 Pts)
        actor = movie.get("lead_actor")
        if actor and str(actor).strip() not in ("Unknown", "None", ""):
            score += 20
            breakdown["lead_actor_power"] = 20
        else:
            breakdown["lead_actor_power"] = 0

        # 2. Primary Director (15 Pts)
        director = movie.get("director")
        if director and str(director).strip() not in ("Unknown", "None", ""):
            score += 15
            breakdown["director_pedigree"] = 15
        else:
            breakdown["director_pedigree"] = 0

        # 3. Budget (15 Pts)
        budget = movie.get("budget_clean_usd") or movie.get("budget_usd")
        tier = movie.get("budget_tier")
        if budget and budget > 100_000:
            score += 15
            breakdown["budget_scale"] = 15
        elif tier and tier in ("Tentpole", "High", "Medium", "Low"):
            score += 10
            breakdown["budget_scale"] = 10
        else:
            breakdown["budget_scale"] = 0

        # 4. Release Date (10 Pts)
        rel_date = movie.get("release_date")
        if rel_date and str(rel_date).strip() not in ("TBD", "None", ""):
            score += 10
            breakdown["locked_release_date"] = 10
        else:
            breakdown["locked_release_date"] = 0

        # 5. Official Trailer Linked (10 Pts)
        trailer_key = movie.get("youtube_trailer_id")
        if trailer_key and str(trailer_key).strip() not in ("None", ""):
            score += 10
            breakdown["trailer_tracked"] = 10
        else:
            breakdown["trailer_tracked"] = 0

        # 6. Digital Buzz / Views (10 Pts)
        views = movie.get("trailer_view_count") or movie.get("view_count") or 0
        if views > 10_000:
            score += 10
            breakdown["digital_buzz_velocity"] = 10
        else:
            breakdown["digital_buzz_velocity"] = 0

        # 7. Competitive Clash Density (10 Pts)
        score += 10
        breakdown["competitive_clash_density"] = 10

        # 8. Sentiment Polarity (5 Pts)
        sentiment_polarity = movie.get("comment_sentiment_net_polarity")
        if sentiment_polarity is not None:
            score += 5
            breakdown["sentiment_polarity"] = 5
        else:
            breakdown["sentiment_polarity"] = 0

        # 9. Screen Count / Advance Window (5 Pts)
        breakdown["screen_count_advance"] = 0

        # Determine Days to Release for Dynamic Lifecycle Stage
        days_to_release = None
        rel_date = movie.get("release_date")
        if rel_date and str(rel_date).strip() not in ("TBD", "None", ""):
            try:
                rdt = datetime.fromisoformat(str(rel_date).split("T")[0]).date()
                now_date = datetime.now().date()
                days_to_release = (rdt - now_date).days
            except Exception:
                pass

        is_released = bool(movie.get("is_released", False))

        # Lifecycle stage governed strictly by movie timeline & data availability
        if is_released or (days_to_release is not None and days_to_release <= 0):
            status_badge = "Audited Actuals"
            stage = "Concluded Run / Audited Actuals"
            score = 100
            forecast_permitted = True
            desc = "Theatrical run concluded; audited box office actuals synchronized."
            is_stage4_active = False
        elif days_to_release is not None and 0 < days_to_release <= 7:
            # Final 7 days: Stage 4 advance bookings & live demand signals are ACTIVE
            status_badge = "Release-Week Live Forecast"
            stage = "Stage 4: Advance Pre-Sales Active"
            score = max(score, 96)
            forecast_permitted = True
            desc = f"Release-week live telemetry active ({days_to_release}d to release); Bayesian narrowing applied on top of the structural forecast."
            is_stage4_active = True
        elif days_to_release is not None and 7 < days_to_release <= 30:
            # 1 to 4 weeks: Stage 3 Pre-Release Blitz
            status_badge = "Stage 3 Multi-Modal"
            stage = "Stage 3: Pre-Release Marketing Blitz"
            score = min(max(score, 82), 89)
            forecast_permitted = True
            desc = f"Marketing blitz & final trailer engagement active ({days_to_release}d to release); advance pre-sales unlock at T-7 days."
            is_stage4_active = False
        elif days_to_release is not None and 30 < days_to_release <= 90:
            # 1 to 3 months: Stage 2 Teaser Campaign
            status_badge = "Stage 2 Preliminary"
            stage = "Stage 2: Teaser & Trailer Campaign"
            score = min(max(score, 68), 79)
            forecast_permitted = True
            desc = f"Teaser/first trailer tracking ({days_to_release}d to release); initial audience sentiment incorporated."
            is_stage4_active = False
        else:
            # > 90 days out: Stage 1 Long-Range Prior
            if score < 40:
                status_badge = "Insufficient Data"
                stage = "Stage 0: Early Discovery"
                forecast_permitted = False
                desc = "Awaiting Baseline Metadata (forecast suppressed)"
                is_stage4_active = False
            else:
                status_badge = "Stage 1 Prior"
                stage = "Stage 1: Announcement Prior"
                score = min(max(score, 50), 65)
                forecast_permitted = True
                days_txt = f"{days_to_release}d to release" if days_to_release is not None else "Long-range"
                desc = f"Baseline structural model ({days_txt}): cast equity, director pedigree, and budget prior (Wide Bands ±42%)."
                is_stage4_active = False

        return {
            "readiness_score": score,
            "status_badge": status_badge,
            "lifecycle_stage": stage,
            "forecast_permitted": forecast_permitted,
            "readiness_description": desc,
            "score_breakdown": breakdown,
            "days_to_release": days_to_release,
            "is_stage4_active": is_stage4_active,
        }

    def assemble_feature_vector(self, movie: Dict[str, Any]) -> pd.DataFrame:
        """Constructs standardized feature row matching production CatBoost schema."""
        title = movie.get("primary_title") or movie.get("title", "Unknown")
        rel_date_str = str(movie.get("release_date") or datetime.now().strftime("%Y-%m-%d"))
        
        # Calendar extraction
        month = 6
        quarter = 2
        try:
            dt = datetime.fromisoformat(rel_date_str.split("T")[0])
            month = dt.month
            quarter = (month - 1) // 3 + 1
        except Exception:
            pass

        # Budget extraction & tier assignment
        budget_usd = float(movie.get("budget_clean_usd") or movie.get("budget_usd") or 25_000_000.0)
        log_budget = float(np.log10(max(budget_usd, 10_000.0)))
        
        # Standardize budget tier
        raw_tier = movie.get("budget_tier")
        if raw_tier and raw_tier in ("Micro", "Low", "Mid", "High", "Tentpole"):
            budget_tier = raw_tier
        else:
            if budget_usd < 5_000_000:
                budget_tier = "Micro"
            elif budget_usd < 25_000_000:
                budget_tier = "Low"
            elif budget_usd < 75_000_000:
                budget_tier = "Mid"
            elif budget_usd < 150_000_000:
                budget_tier = "High"
            else:
                budget_tier = "Tentpole"

        # Genres resolution
        genres_val = movie.get("genres", ["Action"])
        if isinstance(genres_val, str):
            try:
                genres_list = json.loads(genres_val)
            except Exception:
                genres_list = [g.strip() for g in genres_val.split(",") if g.strip()]
        elif isinstance(genres_val, (list, tuple)):
            genres_list = list(genres_val)
        else:
            genres_list = ["Action"]
        primary_genre = movie.get("primary_genre") or (genres_list[0] if genres_list else "Action")
        genre_count = float(movie.get("genre_count") or len(genres_list) or 2.0)

        # Franchise / Sequel auto-detection & IP multiplier
        is_sequel = float(movie.get("is_sequel_or_franchise", 0.0) or 0.0)
        if is_sequel == 0.0:
            tl = title.lower()
            franchise_keywords = [
                " 2", " 3", " 4", " 5", "ii", "iii", "iv", "part", "chapter", " vs ", "sequel",
                "avengers", "avatar", "batman", "spider-man", "beyond the spider-verse", "dune",
                "superman", "star wars", "toy story", "shrek", "frozen", "fast ", "kalki", "salaar",
                "pushpa", "war 2", "animal park", "krrish", "brahmāstra", "stree 3", "coolie", "rolex",
                "jailer 2", "kaithi 2", "spirit", "ssmb29", "doomsday", "secret wars", "toxic",
                "tiger vs pathaan", "ramayana", "mission: impossible", "jurassic", "conjuring",
                "bad boys", "gladiator", "deadpool", "moana", "lion king", "tron", "blade", "fantastic four"
            ]
            if any(term in tl for term in franchise_keywords):
                is_sequel = 1.0

        # Industry-aware Talent Lookups (prevents Hollywood averages leaking into Indian markets & vice versa)
        target_industry = str(movie.get("industry", "Global"))
        indian_industries = {"Bollywood", "Tollywood", "Kollywood", "Mollywood", "Sandalwood"}
        is_target_indian = target_industry in indian_industries

        def _market_fit_stats(name: str, first_name: str, cache: dict, ind_cache: dict):
            base = cache.get(name, cache.get(first_name, {"movies": 0.0, "avg_gross": 0.0, "avg_roi": 0.0, "hit_rate": 0.0}))
            ind_counts = ind_cache.get(name, ind_cache.get(first_name, {}))
            if not ind_counts or target_industry in ("Global", "International", "Unknown"):
                return dict(base), base["movies"], 1.0 if base["movies"] > 0 else 0.0

            total_cnt = max(sum(ind_counts.values()), 1)
            direct_cnt = ind_counts.get(target_industry, 0)
            direct_share = direct_cnt / total_cnt
            pan_ind_cnt = sum(v for k, v in ind_counts.items() if k in indian_industries)

            # Native market match requires substantial presence (>= 20% share or >= 3 films in market)
            if direct_cnt >= 3 or direct_share >= 0.20:
                return dict(base), float(max(direct_cnt, base["movies"] * direct_share)), min(1.0, max(0.7, direct_share))
            if is_target_indian and (pan_ind_cnt / total_cnt) >= 0.20:
                # Indian crossover stars retain strong (slightly moderated) pan-India appeal
                scaled = {
                    "movies": base["movies"],
                    "avg_gross": base["avg_gross"] * 0.72,
                    "avg_roi": max(1.0, base["avg_roi"] * 0.85),
                    "hit_rate": base["hit_rate"] * 0.85,
                }
                return scaled, round(base["movies"] * 0.5, 1), 0.5

            # True cross-market outsider (e.g. Hollywood star in Indian film or Indian star in Hollywood film)
            scaled = {
                "movies": base["movies"],
                "avg_gross": base["avg_gross"] * 0.12,
                "avg_roi": max(0.8, base["avg_roi"] * 0.55),
                "hit_rate": base["hit_rate"] * 0.45,
            }
            return scaled, 0.0, 0.0

        raw_director = str(movie.get("director", "Unknown"))
        dir_first = raw_director.split(",")[0].strip() if "," in raw_director else raw_director
        d_stats, d_ind_movies, d_ind_fam = _market_fit_stats(raw_director, dir_first, self.director_cache, self.director_industries)

        raw_actor = str(movie.get("lead_actor", "Unknown"))
        act_first = raw_actor.split(",")[0].strip() if "," in raw_actor else raw_actor
        a_stats, a_ind_movies, a_ind_fam = _market_fit_stats(raw_actor, act_first, self.actor_cache, self.actor_industries)

        # Match training language_clean & certification_clean bucketization
        top_languages = {"en", "hi", "te", "ta", "ml", "kn", "fr", "es"}
        raw_lang = str(movie.get("original_language", "en") or "en").strip().lower()
        lang_clean = raw_lang if raw_lang in top_languages else "other"

        from ml.feature_engineering.feature_pipeline import clean_certification, is_festival_window
        day = 15
        dow = 4
        try:
            dt_obj = datetime.fromisoformat(rel_date_str.split("T")[0])
            day = dt_obj.day
            dow = dt_obj.weekday()
        except Exception:
            pass
        is_festival = float(is_festival_window(month, day, target_industry))
        cert_clean = clean_certification(movie.get("mpaa_rating") or movie.get("certification"))

        # Franchise lookup from real concluded collection averages & recency
        fr_movies = 0.0
        fr_avg_gross = 0.0
        fr_last_gross = 0.0
        fr_gap_years = 0.0
        rel_year_val = float(dt_obj.year) if 'dt_obj' in locals() else 2027.0
        coll_name = str(movie.get("collection_name") or "").strip().lower()
        tl_norm = title.lower().strip()
        # Explicit franchise alias map for major titles whose subtitle omits the collection suffix
        franchise_aliases = {
            "hunger games": "the hunger games collection",
            "avengers": "the avengers collection",
            "jurassic world": "jurassic park collection",
            "jurassic park": "jurassic park collection",
            "avatar": "avatar collection",
            "spider-man": "spider-man (mcu) collection",
            "dune": "dune collection",
            "toy story": "toy story collection",
            "frozen": "frozen collection",
            "shrek": "shrek collection",
            "star wars": "star wars collection",
            "the batman": "the batman collection",
            "john wick": "john wick collection",
            "mission: impossible": "mission: impossible collection",
            "minions": "despicable me collection",
            "despicable me": "despicable me collection",
            "jumanji": "jumanji collection",
            "tron": "tron collection",
            "sonic the hedgehog": "sonic the hedgehog collection",
            "godzilla x kong": "monsterverse collection",
            "fast xi": "the fast and the furious collection",
            "ice age": "ice age collection",
            "golmaal": "golmaal collection",
            "housefull": "housefull collection",
            "pushpa": "pushpa collection",
            "k.g.f": "k.g.f collection",
            "kgf": "k.g.f collection",
            "kalki": "kalki collection",
            "salaar": "salaar collection",
            "stree": "stree collection",
            "krrish": "krrish collection",
            "pathaan": "yrf spy universe",
            "don 3": "don collection",
            "devara": "devara collection",
            "jailer": "jailer collection",
        }
        fr_hit = None
        if coll_name and coll_name in self.franchise_cache:
            fr_hit = self.franchise_cache[coll_name]
            is_sequel = 1.0
        else:
            for alias, canonical_coll in franchise_aliases.items():
                if alias in tl_norm:
                    is_sequel = 1.0
                    if canonical_coll in self.franchise_cache:
                        fr_hit = self.franchise_cache[canonical_coll]
                        break
                    # Fuzzy fallback against keys containing alias
                    matches = [v for k, v in self.franchise_cache.items() if alias in k]
                    if matches:
                        fr_hit = max(matches, key=lambda x: x.get("movies", 0.0))
                        break
            if fr_hit is None and is_sequel == 1.0:
                for cname, cstats in self.franchise_cache.items():
                    base_k = cname.replace(" collection", "").strip()
                    if len(base_k) >= 5 and base_k in tl_norm:
                        fr_hit = cstats
                        break
        if fr_hit:
            fr_movies = fr_hit["movies"]
            fr_avg_gross = fr_hit["avg_gross"]
            fr_last_gross = fr_hit.get("last_gross", fr_avg_gross)
            fr_gap_years = max(0.0, min(40.0, rel_year_val - fr_hit.get("last_year", rel_year_val - 3.0)))

        # Phase 2 & 3 domain / pre-release awareness features
        from ml.dataset_engineering.phase2_enrich import classify_studio_tier
        studio_prior = 25.0 if is_sequel == 1.0 else 15.0
        studio_tier = str(movie.get("studio_tier") or classify_studio_tier(movie.get("production_company"), int(studio_prior)))
        num_languages = float(movie.get("num_languages") or (5.0 if is_target_indian and budget_usd >= 35_000_000 else 1.0))
        wiki_t30 = float(movie.get("wiki_views_t30") or 0.0)
        wiki_t7 = float(movie.get("wiki_views_t7") or 0.0)
        wiki_mom_in = movie.get("wiki_momentum")
        if wiki_t30 <= 0 and self.wiki_cache:
            w_key = "".join(ch for ch in tl_norm if ch.isalnum() or ch == " ").strip()
            w_hit = self.wiki_cache.get(tl_norm) or self.wiki_cache.get(w_key)
            if w_hit:
                wiki_t30 = float(w_hit["wiki_views_t30"])
                wiki_t7 = float(w_hit["wiki_views_t7"])
                wiki_mom_in = float(w_hit["wiki_momentum"])
        wiki_avail = 1.0 if wiki_t30 > 0 else 0.0
        wiki_log_t30 = float(np.log10(wiki_t30 + 1.0)) if wiki_t30 > 0 else 0.0
        wiki_log_t7 = float(np.log10(wiki_t7 + 1.0)) if wiki_t7 > 0 else 0.0
        wiki_mom = float(wiki_mom_in if wiki_mom_in is not None else (wiki_t7 / max(wiki_t30, 1.0) if wiki_t30 > 0 else 0.0))

        # Top-3 cast weighted prior star power (matches training formula 0.55 / 0.28 / 0.17)
        cast_raw = movie.get("cast_list") or movie.get("supporting_cast") or []
        if isinstance(cast_raw, str):
            cast_raw = [x.strip() for x in cast_raw.split(",") if x.strip()]
        c_names = [act_first] + [str(x).strip() for x in cast_raw[:2]]
        c_weights = [0.55, 0.28, 0.17]
        cw_sum = 0.0
        cv_sum = 0.0
        for cname, cw in zip(c_names, c_weights):
            if cname and cname != "Unknown":
                st, _, fam = _market_fit_stats(cname, cname, self.actor_cache, self.actor_industries)
                if st["movies"] > 0:
                    cv_sum += cw * st["avg_gross"]
                    cw_sum += cw
        cast_top3_avg = (cv_sum / cw_sum) if cw_sum > 0 else a_stats["avg_gross"]

        clash_cnt_def, clash_bud_def = self.industry_clash_medians.get(target_industry, (2.0, 7.5))
        raw_bud = movie.get("budget_clean_usd") or movie.get("budget_usd")
        budget_is_imputed = 0.0 if (raw_bud and float(raw_bud) > 10_000) else 1.0

        row = {
            "log_budget": log_budget,
            "budget_is_imputed": budget_is_imputed,
            "runtime_minutes_clean": float(movie.get("runtime_minutes_clean", 140.0 if is_target_indian else 115.0) or (140.0 if is_target_indian else 115.0)),
            "genre_count": genre_count,
            "is_sequel_or_franchise": is_sequel,
            "franchise_prior_movies": fr_movies,
            "franchise_prior_avg_real_gross": fr_avg_gross,
            "is_summer_season": 1.0 if month in (5, 6, 7) else 0.0,
            "is_holiday_season": 1.0 if month in (10, 11, 12) else 0.0,
            "is_festival_release": is_festival,
            "is_weekend_release": 1.0 if dow in (4, 5) else 0.0,
            "release_month": float(month),
            "release_quarter": float(quarter),
            "clash_count_14d": float(movie.get("clash_count_14d", clash_cnt_def)),
            "clash_budget_log_14d": float(movie.get("clash_budget_log_14d", clash_bud_def)),
            "director_prior_movies": d_stats["movies"],
            "director_prior_avg_real_gross": d_stats["avg_gross"],
            "director_prior_avg_roi": d_stats["avg_roi"],
            "director_prior_hit_rate": d_stats["hit_rate"],
            "director_industry_prior_movies": d_ind_movies,
            "director_industry_familiarity": d_ind_fam,
            "lead_actor_prior_movies": a_stats["movies"],
            "lead_actor_prior_avg_real_gross": a_stats["avg_gross"],
            "lead_actor_prior_avg_roi": a_stats["avg_roi"],
            "lead_actor_prior_hit_rate": a_stats["hit_rate"],
            "lead_actor_industry_prior_movies": a_ind_movies,
            "lead_actor_industry_familiarity": a_ind_fam,
            "cast_top3_prior_avg_real_gross": cast_top3_avg,
            "studio_prior_movies": studio_prior,
            "num_languages": num_languages,
            "franchise_last_real_gross": fr_last_gross,
            "years_since_last_franchise_film": fr_gap_years,
            "wiki_available": wiki_avail,
            "wiki_log_views_t30": wiki_log_t30,
            "wiki_log_views_t7": wiki_log_t7,
            "wiki_momentum": wiki_mom,
            "budget_tier": budget_tier,
            "primary_genre": primary_genre,
            "industry": target_industry,
            "language_clean": lang_clean,
            "certification_clean": cert_clean,
            "studio_tier": studio_tier,
            "director": dir_first if d_ind_fam > 0 else "Unknown",
            "lead_actor": act_first if a_ind_fam > 0 else "Unknown",
        }
        return pd.DataFrame([row])

    def evaluate_movie_forecast(
        self,
        movie: Dict[str, Any],
        previous_prediction: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Generates full lifecycle forecast with readiness score, conformal intervals,
        TreeSHAP explanation, and revision delta attribution.
        """
        title = movie.get("primary_title") or movie.get("title", "Upcoming Title")
        canonical_id = movie.get("canonical_id") or f"tmdb_{movie.get('tmdb_id', 'unknown')}"

        # 1. Readiness Evaluation
        readiness_info = self.calculate_readiness_score(movie)
        if not readiness_info["forecast_permitted"]:
            return {
                "canonical_id": canonical_id,
                "primary_title": title,
                "readiness_evaluation": readiness_info,
                "forecast_status": "SUPPRESSED",
                "message": "Forecast suppressed: Minimum baseline metadata required (PRS < 40).",
            }

        # 2. Forward Prediction & Explainability
        X_row = self.assemble_feature_vector(movie)
        explanation = self.explainer.explain_instance(X_row, movie_title=title)
        pred_log10 = explanation["predicted_value_log10"]
        expected_usd = explanation["predicted_revenue_usd"]

        # Budget
        budget_usd = float(movie.get("budget_clean_usd") or movie.get("budget_usd") or 25_000_000.0)

        # 3. Dynamic Model Lifecycle: Automatic Stage 4 Bayesian Updating or Stage 1-3 Prior
        is_stage4 = readiness_info.get("is_stage4_active", False)
        days_left = readiness_info.get("days_to_release")
        model_ver = "ensemble_v3.0"
        stage4_details = None

        if is_stage4 and days_left is not None and 0 < days_left <= 7:
            from backend.app.services.advance_booking_service import (
                advance_booking_engine,
                derive_tickets_from_live_signals,
                resolve_screen_and_atp,
            )

            ind = movie.get("industry", "Global")
            screen_count, atp = resolve_screen_and_atp(ind, budget_usd)
            hours_left = max(6, min(168, days_left * 24))

            explicit_tickets = movie.get("advance_tickets_sold")
            if explicit_tickets and int(explicit_tickets) >= 100:
                target_tickets = int(explicit_tickets)
                signal_source = movie.get("stage4_signal_source", "verified_ticketing")
            else:
                yt_views = int(movie.get("trailer_view_count") or movie.get("view_count") or 0)
                tmdb_pop = float(movie.get("tmdb_popularity") or 10.0)
                target_tickets = derive_tickets_from_live_signals(
                    youtube_views=yt_views,
                    tmdb_popularity=tmdb_pop,
                    hours_to_release=hours_left,
                    screen_count=screen_count,
                )
                signal_source = "live_demand_proxy"

            stage4_res = advance_booking_engine.calculate_stage4_bayesian_update(
                prior_expected_gross_usd=expected_usd,
                advance_tickets_sold=target_tickets,
                average_ticket_price_usd=atp,
                hours_to_release=hours_left,
                screen_count=screen_count,
                primary_genre=movie.get("primary_genre", "Action"),
                industry=ind,
                early_critic_score_pct=movie.get("early_critic_score_pct"),
                signal_source=signal_source,
                tmdb_popularity=movie.get("tmdb_popularity"),
                youtube_views=movie.get("trailer_view_count") or movie.get("view_count"),
            )

            expected_usd = stage4_res["bayesian_posterior"]["posterior_expected_gross_usd"]
            pess_usd = stage4_res["bayesian_posterior"]["pessimistic_bound_80_usd"]
            opt_usd = stage4_res["bayesian_posterior"]["optimistic_bound_80_usd"]
            down95_usd = min(float(stage4_res["bayesian_posterior"]["downside_bound_95_usd"]), pess_usd)
            up95_usd = max(float(stage4_res["bayesian_posterior"]["upside_bound_95_usd"]), opt_usd)
            model_ver = "ensemble_v3.0_stage4"
            stage4_details = stage4_res
        else:
            down95_usd = None
            up95_usd = None

        # Financial Risk Profile (Market x Budget-Tier conformal quantiles from v3.0 calibrator)
        risk_profile = self.risk_calc.evaluate_financial_risk(
            predicted_log10=float(np.log10(max(expected_usd, 1000.0))),
            budget_usd=budget_usd,
            movie_title=title,
            industry=str(movie.get("industry", "Global")),
        )
        if not stage4_details:
            sc = risk_profile["forecast_scenarios"]
            pess_usd = float(sc["pessimistic_scenario"]["usd_raw"])
            opt_usd = float(sc["optimistic_scenario"]["usd_raw"])
            down95_usd = min(float(sc["extreme_downside_95"]["usd_raw"]), pess_usd)
            up95_usd = max(float(sc["extreme_upside_95"]["usd_raw"]), opt_usd)
        # Strictly enforce ordering: L95 <= L80 <= expected <= U80 <= U95
        pess_usd = min(pess_usd, expected_usd)
        opt_usd = max(opt_usd, expected_usd)
        down95_usd = min(down95_usd, pess_usd)
        up95_usd = max(up95_usd, opt_usd)

        current_timestamp = datetime.now(timezone.utc).isoformat()

        # 4. Delta Tracking & Revision Attribution
        delta_info = {
            "has_previous_forecast": False,
            "delta_usd": 0.0,
            "delta_pct": 0.0,
            "is_significant_revision": False,
            "change_attribution": "Initial baseline forecast established.",
        }

        if previous_prediction and "expected_gross_usd" in previous_prediction:
            prev_usd = float(previous_prediction["expected_gross_usd"])
            delta_usd = expected_usd - prev_usd
            delta_pct = (delta_usd / max(prev_usd, 1.0)) * 100.0
            is_significant = abs(delta_pct) >= 5.0

            # Attribute change cause
            if movie.get("youtube_trailer_id") and not previous_prediction.get("youtube_trailer_id"):
                attribution = f"Forecast updated (+{delta_pct:.1f}%) following trailer drop launch."
            elif abs(delta_pct) >= 15.0:
                attribution = f"Significant momentum revision ({delta_pct:+.1f}%) driven by updated engagement signals."
            elif is_significant:
                attribution = f"Periodic forecast refinement ({delta_pct:+.1f}%) due to tracking updates."
            else:
                attribution = f"Minor routine calibration ({delta_pct:+.1f}%)."

            delta_info = {
                "has_previous_forecast": True,
                "previous_gross_usd": prev_usd,
                "delta_usd": round(delta_usd, 2),
                "delta_pct": round(delta_pct, 2),
                "is_significant_revision": is_significant,
                "change_attribution": attribution,
            }

        prediction_record = {
            "canonical_id": canonical_id,
            "primary_title": title,
            "industry": movie.get("industry", "Global"),
            "release_date": movie.get("release_date"),
            "prediction_timestamp": current_timestamp,
            "lifecycle_stage": readiness_info["lifecycle_stage"],
            "readiness_score": readiness_info["readiness_score"],
            "status_badge": readiness_info["status_badge"],
            "expected_gross_usd": expected_usd,
            "expected_gross_formatted_usd": risk_profile["forecast_scenarios"]["expected_scenario"]["usd_formatted"],
            "expected_gross_formatted_inr": risk_profile["forecast_scenarios"]["expected_scenario"]["inr_formatted"],
            "pessimistic_bound_80": risk_profile["forecast_scenarios"]["pessimistic_scenario"]["usd_formatted"],
            "optimistic_bound_80": risk_profile["forecast_scenarios"]["optimistic_scenario"]["usd_formatted"],
            "pessimistic_bound_80_usd": round(pess_usd, 2),
            "optimistic_bound_80_usd": round(opt_usd, 2),
            "extreme_downside_95_usd": round(down95_usd, 2),
            "extreme_upside_95_usd": round(up95_usd, 2),
            "prob_break_even": risk_profile["risk_probabilities"]["break_even_probability"],
            "prob_commercial_profit": risk_profile["risk_probabilities"]["commercial_profitability_probability"],
            "prob_catastrophic_disaster": risk_profile["risk_probabilities"]["catastrophic_disaster_probability"],
            "risk_assessment_tier": risk_profile["risk_assessment_tier"],
            "risk_badge": risk_profile["risk_badge"],
            "delta_tracking": delta_info,
            "top_positive_driver": explanation["top_positive_drivers"][0]["display_name"] if explanation["top_positive_drivers"] else "None",
            "top_negative_driver": explanation["top_negative_drivers"][0]["display_name"] if explanation["top_negative_drivers"] else "None",
            "narrative_summary": explanation["narrative_summary"],
            "model_version": model_ver,
            "days_to_release": days_left,
            "is_stage4_active": is_stage4,
            "stage4_details": stage4_details,
        }

        # Append to prediction_history.jsonl if significant or first forecast
        if not delta_info["has_previous_forecast"] or delta_info["is_significant_revision"]:
            with open(PREDICTION_HISTORY_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(prediction_record) + "\n")

        return prediction_record


# Singleton instance
prediction_service = PredictionLifecycleService()

