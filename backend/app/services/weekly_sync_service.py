"""
CineMetrics — Automated Daily Data Synchronization Pipeline
Automatically keeps upcoming AND released movies up to date with:
- Official posters & backdrops (TMDB first, OMDb fallback for released titles)
- Official YouTube trailers & teasers (as soon as published on TMDB)
- Release date shifts & automatic transition to released catalog
- Worldwide box-office actuals (TMDB worldwide revenue; prevents US-domestic overwrites)
- Live YouTube trailer view counts & automatic Stage 1-4 forecast recalibration
"""

import json
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import or_

from backend.app.core.config import settings
from backend.app.db.models import Movie, Prediction, DigitalBuzzObservation, PredictionHistoryRecord
from backend.app.services.omdb_service import omdb_service
from backend.app.services.prediction_service import prediction_service
from backend.app.services.tmdb_client import ProductionTMDBClient

logger = logging.getLogger("WeeklySyncService")

SYNC_STATUS_FILE = settings.PROCESSED_DIR / "sync_status.json"
SYNC_INTERVAL_DAYS = 1


def _pick_official_youtube_trailer(videos: List[Dict[str, Any]]) -> Optional[str]:
    """Selects the best verified official YouTube Trailer or Teaser key from TMDB videos."""
    if not videos:
        return None
    candidates = [
        v for v in videos
        if (v.get("site") or "").lower() == "youtube"
        and (v.get("type") or "").lower() in ("trailer", "teaser")
        and v.get("key")
    ]
    if not candidates:
        return None

    def rank(v: Dict[str, Any]):
        vtype = (v.get("type") or "").lower()
        official = 1 if v.get("official") else 0
        type_score = 3 if vtype == "trailer" else 2
        return (type_score, official, v.get("published_at") or "")

    candidates.sort(key=rank, reverse=True)
    return str(candidates[0]["key"]).strip()


def _resolve_tmdb_details(tmdb: ProductionTMDBClient, movie: Movie) -> Optional[Dict[str, Any]]:
    """Fetches authoritative TMDB details with strict year & title similarity guards."""
    if movie.tmdb_id:
        details = tmdb.get_movie_details(int(movie.tmdb_id))
        if details:
            d_year = (details.get("release_date") or "")[:4]
            if d_year.isdigit() and movie.release_year and abs(int(d_year) - int(movie.release_year)) > 2:
                logger.info(
                    f"Skipping mismatched TMDB ID {movie.tmdb_id} for '{movie.primary_title}': "
                    f"TMDB year {d_year} vs tracked year {movie.release_year}"
                )
                return None
            return details

    clean_query = (movie.primary_title or "").split("(")[0].strip()
    if not clean_query:
        return None

    res = tmdb._get("/search/movie", {"query": clean_query})
    candidates = (res or {}).get("results") or []
    norm_target = clean_query.lower().replace(":", "").replace("-", "").replace("–", "").strip()

    for c in candidates[:5]:
        ctitle = (c.get("title") or "").lower().replace(":", "").replace("-", "").replace("–", "").strip()
        cdate = (c.get("release_date") or "")[:4]
        year_ok = (not cdate) or (not movie.release_year) or (abs(int(cdate) - int(movie.release_year)) <= 2)
        if not year_ok or len(ctitle) < 3 or len(norm_target) < 3:
            continue
        is_match = ctitle == norm_target or (
            (norm_target in ctitle or ctitle in norm_target)
            and (len(min(norm_target, ctitle, key=len)) / max(len(norm_target), len(ctitle)) >= 0.7)
        )
        if is_match:
            details = tmdb.get_movie_details(int(c["id"]))
            if details:
                return details
    return None


class WeeklySyncService:
    def __init__(self):
        self.is_running: bool = False
        self._ensure_status_file()

    def _ensure_status_file(self):
        """Initializes sync status file if not already present."""
        if not SYNC_STATUS_FILE.exists():
            default_status = {
                "last_sync_timestamp": None,
                "next_scheduled_sync": datetime.now(timezone.utc).isoformat(),
                "sync_interval_days": SYNC_INTERVAL_DAYS,
                "status": "IDLE",
                "total_movies_checked": 0,
                "movies_updated": 0,
                "posters_updated": 0,
                "trailers_updated": 0,
                "dates_updated": 0,
                "box_office_actuals_updated": 0,
                "predictions_recalibrated": 0,
                "recent_events": [
                    {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "event": "Pipeline initialized with automatic daily synchronization cadence.",
                    }
                ],
            }
            with open(SYNC_STATUS_FILE, "w", encoding="utf-8") as f:
                json.dump(default_status, f, indent=2)

    def get_sync_status(self) -> Dict[str, Any]:
        """Reads current sync status metadata."""
        self._ensure_status_file()
        try:
            with open(SYNC_STATUS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            data["sync_interval_days"] = SYNC_INTERVAL_DAYS
            data["is_running"] = self.is_running
            return data
        except Exception as e:
            logger.error(f"Error reading sync status file: {e}")
            return {
                "last_sync_timestamp": None,
                "next_scheduled_sync": None,
                "sync_interval_days": SYNC_INTERVAL_DAYS,
                "status": "ERROR",
                "error": str(e),
                "is_running": self.is_running,
            }

    def _save_sync_status(self, status_data: Dict[str, Any]):
        """Persists updated sync status."""
        try:
            with open(SYNC_STATUS_FILE, "w", encoding="utf-8") as f:
                json.dump(status_data, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving sync status: {e}")

    def run_sync(self, db: Session, force: bool = False, max_titles: int = 50) -> Dict[str, Any]:
        """
        Executes an automatic synchronization cycle:
        1. Runs if SYNC_INTERVAL_DAYS elapsed (or force=True).
        2. Scans upcoming movies (nearest release + missing poster/trailer) and recently released movies
           (plus released titles missing poster, trailer, or box-office actuals).
        3. Queries TMDB for official posters, backdrops, YouTube trailers, release dates, metadata,
           and worldwide box-office actuals (with OMDb fallback only when TMDB lacks a figure).
        4. Tracks live YouTube trailer view counts and recalibrates predictions when information changes.
        """
        if self.is_running:
            return {"status": "SKIPPED", "message": "Sync cycle already currently in progress."}

        current_status = self.get_sync_status()
        now = datetime.now(timezone.utc)

        last_str = current_status.get("last_sync_timestamp")
        if not force and last_str:
            try:
                last_dt = datetime.fromisoformat(last_str)
                if now - last_dt < timedelta(days=SYNC_INTERVAL_DAYS):
                    remaining_hours = round(
                        (timedelta(days=SYNC_INTERVAL_DAYS) - (now - last_dt)).total_seconds() / 3600.0,
                        1,
                    )
                    return {
                        "status": "IDLE",
                        "message": f"Auto-sync not due yet. Next scheduled run in {remaining_hours} hours.",
                        "last_sync": last_str,
                        "next_sync": current_status.get("next_scheduled_sync"),
                    }
            except Exception:
                pass

        self.is_running = True
        logger.info(f"Starting CineMetrics automatic data synchronization (force={force})...")

        posters_updated = 0
        trailers_updated = 0
        dates_updated = 0
        actuals_updated = 0
        predictions_recalibrated = 0
        movies_scanned = 0
        events: List[Dict[str, Any]] = []

        tmdb_client: Optional[ProductionTMDBClient] = None
        try:
            tmdb_client = ProductionTMDBClient()
        except Exception as e:
            logger.warning(f"TMDB client unavailable during sync (falling back to OMDb only): {e}")

        try:
            today_iso = datetime.now().strftime("%Y-%m-%d")

            # Candidate 1: Upcoming movies (release-week / nearest dated first)
            upcoming_movies = (
                db.query(Movie)
                .filter(Movie.is_released == False)
                .order_by(Movie.release_date.is_(None), Movie.release_date)
                .limit(max_titles)
                .all()
            )

            # Candidate 2: Recently released movies + released titles missing poster/trailer/actuals
            recent_released = (
                db.query(Movie)
                .filter(Movie.is_released == True)
                .order_by(Movie.release_date.desc())
                .limit(15)
                .all()
            )
            incomplete_released = (
                db.query(Movie)
                .filter(
                    Movie.is_released == True,
                    or_(
                        Movie.poster_path.is_(None),
                        Movie.poster_path == "",
                        Movie.youtube_trailer_id.is_(None),
                        Movie.youtube_trailer_id == "",
                        Movie.box_office_gross_usd.is_(None),
                        Movie.box_office_gross_usd <= 0,
                    ),
                )
                .order_by(Movie.release_date.desc())
                .limit(max(5, min(max_titles, 15)))
                .all()
            )

            seen_ids = set()
            candidate_movies: List[Movie] = []
            for m in upcoming_movies + recent_released + incomplete_released:
                if m.id not in seen_ids:
                    seen_ids.add(m.id)
                    candidate_movies.append(m)

            for movie in candidate_movies:
                movies_scanned += 1
                movie_changed = False
                change_notes: List[str] = []
                tmdb_found_revenue = False

                # Transition past-dated movies to released automatically
                if not movie.is_released and movie.release_date and str(movie.release_date).split("T")[0] <= today_iso:
                    movie.is_released = True
                    movie_changed = True
                    change_notes.append("Moved to released catalog on release date")

                # 1. Primary authoritative source: TMDB (posters, backdrops, trailers, dates, WW gross, metadata)
                if tmdb_client:
                    try:
                        details = _resolve_tmdb_details(tmdb_client, movie)
                    except Exception as e:
                        logger.debug(f"TMDB lookup failed for '{movie.primary_title}': {e}")
                        details = None

                    if details:
                        if not movie.tmdb_id and details.get("id"):
                            movie.tmdb_id = int(details["id"])
                            movie_changed = True

                        # Official poster (for BOTH upcoming and released movies)
                        tmdb_poster = details.get("poster_path")
                        if tmdb_poster:
                            full_poster = f"https://image.tmdb.org/t/p/w500{tmdb_poster}"
                            if not movie.poster_path or movie.poster_path != full_poster:
                                # Prefer official TMDB poster when missing or replacing empty value
                                if not movie.poster_path:
                                    movie.poster_path = full_poster
                                    posters_updated += 1
                                    movie_changed = True
                                    change_notes.append("Official poster added")

                        # Official backdrop
                        tmdb_backdrop = details.get("backdrop_path")
                        if tmdb_backdrop and not movie.backdrop_path:
                            movie.backdrop_path = f"https://image.tmdb.org/t/p/w1280{tmdb_backdrop}"
                            movie_changed = True

                        # Official YouTube trailer or teaser (upcoming AND released)
                        if not movie.youtube_trailer_id:
                            videos = (details.get("videos") or {}).get("results") or []
                            yt_key = _pick_official_youtube_trailer(videos)
                            if yt_key:
                                movie.youtube_trailer_id = yt_key
                                trailers_updated += 1
                                movie_changed = True
                                change_notes.append("Official trailer linked")

                        # Overview / runtime / budget / cast backfill
                        if not movie.overview and details.get("overview"):
                            movie.overview = details["overview"]
                            movie_changed = True
                        if not movie.runtime_minutes and details.get("runtime"):
                            movie.runtime_minutes = int(details["runtime"])
                            movie_changed = True
                        tmdb_budget = float(details.get("budget") or 0.0)
                        if tmdb_budget > 0 and (not movie.budget_usd or movie.budget_usd <= 0):
                            movie.budget_usd = tmdb_budget
                            movie.budget_inr_crores = round(tmdb_budget * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2)
                            movie_changed = True

                        credits = details.get("credits") or {}
                        if not movie.director or movie.director in ("None", "Unknown"):
                            crew = credits.get("crew") or []
                            director = next((c.get("name") for c in crew if c.get("job") == "Director"), None)
                            if director:
                                movie.director = director
                                movie_changed = True
                        if not movie.lead_actor or movie.lead_actor in ("None", "Unknown"):
                            cast = credits.get("cast") or []
                            if cast and cast[0].get("name"):
                                movie.lead_actor = cast[0]["name"]
                                movie_changed = True

                        # Release date updates (only if close to tracked year)
                        tmdb_date = (details.get("release_date") or "").strip()
                        if tmdb_date and len(tmdb_date) >= 10:
                            parsed_year = int(tmdb_date[:4]) if tmdb_date[:4].isdigit() else None
                            if parsed_year and (not movie.release_year or abs(parsed_year - int(movie.release_year)) <= 2):
                                if not movie.is_released and tmdb_date != movie.release_date:
                                    old_d = movie.release_date
                                    movie.release_date = tmdb_date
                                    movie.release_year = parsed_year
                                    dates_updated += 1
                                    movie_changed = True
                                    change_notes.append(f"Release date updated from {old_d} to {tmdb_date}")
                                if not movie.is_released and tmdb_date <= today_iso:
                                    movie.is_released = True
                                    movie_changed = True
                                    change_notes.append("Moved to released catalog on release date")

                        # Worldwide box-office actuals from TMDB (never overwrite larger figure with smaller)
                        tmdb_rev = float(details.get("revenue") or 0.0)
                        if movie.is_released and tmdb_rev > 0:
                            tmdb_found_revenue = True
                            current_gross = float(movie.box_office_gross_usd or 0.0)
                            if current_gross <= 0 or tmdb_rev > current_gross + 100_000:
                                movie.box_office_gross_usd = tmdb_rev
                                movie.box_office_gross_inr_crores = round(
                                    tmdb_rev * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2
                                )
                                actuals_updated += 1
                                movie_changed = True
                                change_notes.append(f"Worldwide box office updated: ${tmdb_rev / 1_000_000:.1f}M USD")

                # 2. Secondary fallback: OMDb (only for gaps TMDB did not fill)
                needs_omdb = (
                    (not movie.overview)
                    or (movie.is_released and not movie.poster_path)
                    or (movie.is_released and not tmdb_found_revenue and (not movie.box_office_gross_usd or movie.box_office_gross_usd <= 0))
                )
                if needs_omdb:
                    omdb_info = omdb_service.fetch_movie_by_title(movie.primary_title, movie.release_year)
                    if omdb_info:
                        raw_omdb_year = str(omdb_info.get("year") or "")[:4]
                        if raw_omdb_year.isdigit() and movie.release_year and abs(int(raw_omdb_year) - int(movie.release_year)) > 2:
                            omdb_info = None

                    if omdb_info:
                        if movie.is_released and not movie.poster_path and omdb_info.get("poster_url"):
                            movie.poster_path = omdb_info["poster_url"]
                            posters_updated += 1
                            movie_changed = True
                            change_notes.append("Official poster added")

                        if not movie.overview and omdb_info.get("plot"):
                            movie.overview = omdb_info["plot"]
                            movie_changed = True

                        # Guard: OMDb BoxOffice is US-domestic only — only backfill when no gross exists yet
                        if movie.is_released and not tmdb_found_revenue and omdb_info.get("box_office_usd"):
                            omdb_gross = float(omdb_info["box_office_usd"])
                            if not movie.box_office_gross_usd or movie.box_office_gross_usd <= 0:
                                movie.box_office_gross_usd = omdb_gross
                                movie.box_office_gross_inr_crores = round(
                                    omdb_gross * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2
                                )
                                actuals_updated += 1
                                movie_changed = True
                                change_notes.append(f"Box office figure added: ${omdb_gross / 1_000_000:.1f}M USD")

                # 3. Update Real YouTube Trailer Views (when valid 11-char ID exists)
                buzz = db.query(DigitalBuzzObservation).filter(DigitalBuzzObservation.movie_id == movie.id).first()
                if movie.youtube_trailer_id:
                    from backend.app.services.advance_booking_service import fetch_youtube_view_count
                    live_views = fetch_youtube_view_count(movie.youtube_trailer_id)
                    if live_views is not None and live_views > 0:
                        if buzz:
                            prev_views = int(buzz.view_count or 0)
                            # Guard against transient partial counts / huge negative resets
                            if live_views >= prev_views or prev_views == 0:
                                if live_views != prev_views:
                                    view_delta = live_views - prev_views
                                    buzz.view_count = live_views
                                    buzz.observed_at = now
                                    change_notes.append(f"Trailer views updated ({view_delta:+,})")
                                    movie_changed = True
                        else:
                            buzz = DigitalBuzzObservation(
                                movie_id=movie.id,
                                youtube_video_id=movie.youtube_trailer_id,
                                view_count=live_views,
                                observed_at=now,
                            )
                            db.add(buzz)
                            change_notes.append(f"Live trailer tracking started ({live_views:,} views)")
                            movie_changed = True

                # 4. Stage 4 release-week automatic recalibration (1..7 days to release)
                days_to_rel = None
                if not movie.is_released and movie.release_date and str(movie.release_date).strip() not in ("None", "TBD", ""):
                    try:
                        rdt = datetime.fromisoformat(str(movie.release_date).split("T")[0]).date()
                        days_to_rel = (rdt - datetime.now().date()).days
                    except Exception:
                        days_to_rel = None

                if not movie.is_released and days_to_rel is not None and 0 < days_to_rel <= 7:
                    from backend.app.services.advance_booking_service import sync_stage4_for_movie
                    pred_record = db.query(Prediction).filter(Prediction.movie_id == movie.id).first()
                    sync_stage4_for_movie(db, movie, prediction=pred_record, fetch_live=True, persist=True)
                    change_notes.append(f"Release-week forecast refreshed ({days_to_rel}d to release)")
                    predictions_recalibrated += 1
                elif movie_changed or not movie.is_released:
                    pred_record = db.query(Prediction).filter(Prediction.movie_id == movie.id).first()

                    movie_dict = {
                        "canonical_id": movie.canonical_id,
                        "primary_title": movie.primary_title,
                        "release_date": movie.release_date,
                        "release_year": movie.release_year,
                        "industry": movie.industry,
                        "original_language": movie.original_language,
                        "runtime_minutes_clean": movie.runtime_minutes,
                        "production_company": movie.production_company,
                        "genres": movie.genres,
                        "director": movie.director,
                        "lead_actor": movie.lead_actor,
                        "budget_usd": movie.budget_usd,
                        "youtube_trailer_id": movie.youtube_trailer_id,
                        "trailer_view_count": buzz.view_count if buzz else 0,
                        "comment_sentiment_net_polarity": buzz.sentiment_net_polarity if buzz else 0.5,
                    }

                    prev_pred_dict = {
                        "expected_gross_usd": pred_record.expected_gross_usd if pred_record else None,
                        "youtube_trailer_id": movie.youtube_trailer_id,
                    } if pred_record else None

                    new_forecast = prediction_service.evaluate_movie_forecast(movie_dict, previous_prediction=prev_pred_dict)

                    if new_forecast.get("expected_gross_usd"):
                        exp_usd = float(new_forecast["expected_gross_usd"])
                        exp_inr = round(exp_usd * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2)
                        pess_usd = float(new_forecast.get("pessimistic_bound_80_usd") or round(exp_usd * 0.58, 2))
                        opt_usd = float(new_forecast.get("optimistic_bound_80_usd") or round(exp_usd * 1.42, 2))
                        down95_usd = min(float(new_forecast.get("extreme_downside_95_usd") or round(exp_usd * 0.40, 2)), pess_usd)
                        up95_usd = max(float(new_forecast.get("extreme_upside_95_usd") or round(exp_usd * 2.10, 2)), opt_usd)
                        model_ver = new_forecast.get("model_version", "ensemble_v3.0")

                        if pred_record:
                            pred_record.prediction_stage = new_forecast["lifecycle_stage"]
                            pred_record.model_version = model_ver
                            pred_record.expected_gross_usd = exp_usd
                            pred_record.expected_gross_inr_crores = exp_inr
                            pred_record.pessimistic_bound_80_usd = pess_usd
                            pred_record.optimistic_bound_80_usd = opt_usd
                            pred_record.pessimistic_bound_80_inr = round(pess_usd * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2)
                            pred_record.optimistic_bound_80_inr = round(opt_usd * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2)
                            pred_record.extreme_downside_95_usd = down95_usd
                            pred_record.extreme_upside_95_usd = up95_usd
                            pred_record.prob_break_even = new_forecast.get("prob_break_even", pred_record.prob_break_even)
                            pred_record.prob_commercial_profit = new_forecast.get("prob_commercial_profit", pred_record.prob_commercial_profit)
                            pred_record.prob_catastrophic_disaster = new_forecast.get("prob_catastrophic_disaster", pred_record.prob_catastrophic_disaster)
                            pred_record.risk_assessment_tier = new_forecast.get("risk_assessment_tier", pred_record.risk_assessment_tier)
                            pred_record.risk_badge = new_forecast.get("risk_badge", pred_record.risk_badge)
                            pred_record.readiness_score = new_forecast["readiness_score"]
                            pred_record.status_badge = new_forecast["status_badge"]
                            pred_record.evaluated_at = now
                        else:
                            pred_record = Prediction(
                                movie_id=movie.id,
                                prediction_stage=new_forecast["lifecycle_stage"],
                                readiness_score=new_forecast["readiness_score"],
                                status_badge=new_forecast["status_badge"],
                                model_version=model_ver,
                                expected_gross_usd=exp_usd,
                                expected_gross_inr_crores=exp_inr,
                                pessimistic_bound_80_usd=pess_usd,
                                optimistic_bound_80_usd=opt_usd,
                                pessimistic_bound_80_inr=round(pess_usd * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2),
                                optimistic_bound_80_inr=round(opt_usd * settings.DEFAULT_INR_USD_RATE / 10_000_000.0, 2),
                                extreme_downside_95_usd=down95_usd,
                                extreme_upside_95_usd=up95_usd,
                                prob_break_even=new_forecast.get("prob_break_even", 0.5),
                                prob_commercial_profit=new_forecast.get("prob_commercial_profit", 0.25),
                                prob_catastrophic_disaster=new_forecast.get("prob_catastrophic_disaster", 0.1),
                                success_category="Hit",
                                risk_assessment_tier=new_forecast.get("risk_assessment_tier", "Moderate Risk"),
                                risk_badge=new_forecast.get("risk_badge", "Commercially Favorable"),
                            )
                            db.add(pred_record)

                        if change_notes:
                            delta_usd = new_forecast["delta_tracking"]["delta_usd"] if "delta_tracking" in new_forecast else 0.0
                            delta_pct = new_forecast["delta_tracking"]["delta_pct"] if "delta_tracking" in new_forecast else 0.0
                            attr_text = "; ".join(change_notes)
                            # Prevent duplicate identical same-day history entries
                            latest_hist = (
                                db.query(PredictionHistoryRecord)
                                .filter(PredictionHistoryRecord.movie_id == movie.id)
                                .order_by(PredictionHistoryRecord.evaluated_at.desc())
                                .first()
                            )
                            same_day_dup = (
                                latest_hist is not None
                                and latest_hist.evaluated_at is not None
                                and latest_hist.evaluated_at.date() == now.date()
                                and (latest_hist.change_attribution or "") == attr_text
                            )
                            if not same_day_dup:
                                hist = PredictionHistoryRecord(
                                    movie_id=movie.id,
                                    prediction_stage=new_forecast["lifecycle_stage"],
                                    readiness_score=new_forecast["readiness_score"],
                                    expected_gross_usd=exp_usd,
                                    delta_usd=delta_usd,
                                    delta_pct=delta_pct,
                                    change_attribution=attr_text,
                                    evaluated_at=now,
                                )
                                db.add(hist)
                        predictions_recalibrated += 1

                if change_notes:
                    events.append({
                        "title": movie.primary_title,
                        "timestamp": now.isoformat(),
                        "notes": change_notes,
                    })

            db.commit()

            updated_status = {
                "last_sync_timestamp": now.isoformat(),
                "next_scheduled_sync": (now + timedelta(days=SYNC_INTERVAL_DAYS)).isoformat(),
                "sync_interval_days": SYNC_INTERVAL_DAYS,
                "status": "SUCCESS",
                "total_movies_checked": movies_scanned,
                "movies_updated": len(events),
                "posters_updated": posters_updated,
                "trailers_updated": trailers_updated,
                "dates_updated": dates_updated,
                "box_office_actuals_updated": actuals_updated,
                "predictions_recalibrated": predictions_recalibrated,
                "recent_events": events[:20] if events else current_status.get("recent_events", []),
            }
            self._save_sync_status(updated_status)
            logger.info(
                f"Auto-sync completed: {movies_scanned} scanned, {len(events)} updated, "
                f"{posters_updated} posters, {trailers_updated} trailers, {dates_updated} dates, "
                f"{actuals_updated} actuals, {predictions_recalibrated} forecasts recalibrated."
            )

            return {
                "status": "SUCCESS",
                "summary": {
                    "movies_scanned": movies_scanned,
                    "movies_updated": len(events),
                    "posters_updated": posters_updated,
                    "trailers_updated": trailers_updated,
                    "dates_updated": dates_updated,
                    "box_office_actuals_updated": actuals_updated,
                    "predictions_recalibrated": predictions_recalibrated,
                    "completed_at": now.isoformat(),
                    "next_sync": (now + timedelta(days=SYNC_INTERVAL_DAYS)).isoformat(),
                },
                "events_sample": events[:5],
            }

        except Exception as e:
            db.rollback()
            logger.error(f"Auto-sync failed with error: {e}", exc_info=True)
            current_status["status"] = "ERROR"
            current_status["last_error"] = str(e)
            current_status["last_error_time"] = now.isoformat()
            self._save_sync_status(current_status)
            return {"status": "ERROR", "error": str(e)}

        finally:
            self.is_running = False


# Singleton instance
weekly_sync_service = WeeklySyncService()
