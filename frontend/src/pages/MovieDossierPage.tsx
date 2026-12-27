import React, { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import {
  Calendar,
  User,
  Film,
  DollarSign,
  TrendingUp,
  ShieldAlert,
  Play,
  ArrowLeft,
  CheckCircle,
  HelpCircle,
  History,
  Sparkles,
  ShieldCheck,
  Award,
  Ticket,
  Zap,
  Gauge,
  RefreshCw,
  ChevronDown,
  ChevronUp,
  SlidersHorizontal,
} from 'lucide-react';
import { apiService } from '../services/api';
import {
  MovieDetail,
  ActivePredictionResponse,
  SHAPWaterfallResponse,
  SimilarMovie,
} from '../types';
import { useCurrency } from '../context/CurrencyContext';
import { formatCurrency, getRiskBadgeClass, getSuccessCategoryBadge, getPosterUrl, getDisplayYear, getYoutubeTrailerUrl } from '../utils/format';
import { PredictionIntervalBar } from '../components/PredictionIntervalBar';
import { SHAPWaterfall } from '../components/SHAPWaterfall';

export const MovieDossierPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const { currency } = useCurrency();

  const [movie, setMovie] = useState<MovieDetail | null>(null);
  const [prediction, setPrediction] = useState<ActivePredictionResponse | null>(null);
  const [explanation, setExplanation] = useState<SHAPWaterfallResponse | null>(null);
  const [similarMovies, setSimilarMovies] = useState<SimilarMovie[]>([]);
  const [history, setHistory] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [posterError, setPosterError] = useState(false);

  // Stage 4 Advance Booking & Live Release-Week Velocity State
  const [advanceTickets, setAdvanceTickets] = useState<number>(350000);
  const [hoursToRelease, setHoursToRelease] = useState<number>(24);
  const [ticketPrice, setTicketPrice] = useState<number>(14.50);
  const [earlyCriticScore, setEarlyCriticScore] = useState<number>(82);
  const [stage4Result, setStage4Result] = useState<any | null>(null);
  const [calculatingStage4, setCalculatingStage4] = useState<boolean>(false);
  const [syncingStage4, setSyncingStage4] = useState<boolean>(false);
  const [stage4Saved, setStage4Saved] = useState<boolean>(false);
  const [showManualStage4, setShowManualStage4] = useState<boolean>(false);

  const handleSyncLiveStage4 = async () => {
    if (!movie) return;
    try {
      setSyncingStage4(true);
      const isActiveWindow =
        prediction?.is_stage4_active ||
        (prediction?.days_to_release !== undefined && prediction.days_to_release <= 7);
      const res = await apiService.syncStage4Telemetry(movie.id, Boolean(isActiveWindow));
      setStage4Result(res);
      if (isActiveWindow) {
        const [updatedPred, updatedHist] = await Promise.all([
          apiService.getMoviePrediction(movie.id),
          apiService.getPredictionHistory(movie.id),
        ]);
        setPrediction(updatedPred);
        setHistory(updatedHist || []);
      }
    } catch (e) {
      console.error('Automatic Stage 4 live sync failed:', e);
    } finally {
      setSyncingStage4(false);
    }
  };

  const handleCalculateStage4 = async (persist: boolean = false) => {
    if (!id || !movie) return;
    try {
      setCalculatingStage4(true);
      const res = await apiService.updateAdvanceBooking(movie.id, {
        advance_tickets_sold: Number(advanceTickets),
        average_ticket_price_usd: Number(ticketPrice),
        hours_to_release: Number(hoursToRelease),
        screen_count: movie.industry === 'Hollywood' ? 4200 : 3200,
        early_critic_score_pct: Number(earlyCriticScore),
        persist_update: persist,
      });
      setStage4Result(res);
      if (persist) {
        setStage4Saved(true);
        const updatedPred = await apiService.getMoviePrediction(movie.id);
        setPrediction(updatedPred);
        const updatedHist = await apiService.getPredictionHistory(movie.id);
        setHistory(updatedHist || []);
      }
    } catch (e) {
      console.error('Stage 4 calculation failed:', e);
    } finally {
      setCalculatingStage4(false);
    }
  };

  useEffect(() => {
    if (!id) return;

    async function loadDossier() {
      try {
        setLoading(true);
        setError(null);

        // Fetch movie details
        const movieData = await apiService.getMovieDetail(id!);
        setMovie(movieData);

        // Fetch prediction
        try {
          const predData = await apiService.getMoviePrediction(id!);
          setPrediction(predData);
        } catch (e) {
          console.warn('Prediction unavailable or suppressed:', e);
        }

        // Fetch SHAP explanation
        try {
          const explData = await apiService.getMovieExplanation(id!);
          setExplanation(explData);
        } catch (e) {
          console.warn('SHAP explanation unavailable:', e);
        }

        // Fetch similar movies
        try {
          const simData = await apiService.getSimilarMovies(id!, 4);
          setSimilarMovies(simData);
        } catch (e) {
          console.warn('Similar movies unavailable:', e);
        }

        // Fetch prediction revision history
        try {
          const histData = await apiService.getPredictionHistory(id!);
          setHistory(histData || []);
        } catch (e) {
          console.warn('History unavailable:', e);
        }
      } catch (err: any) {
        console.error('Failed to load movie dossier:', err);
        setError('Movie record could not be found.');
      } finally {
        setLoading(false);
      }
    }

    loadDossier();
  }, [id]);

  if (loading) {
    return (
      <div className="min-h-[70vh] flex flex-col items-center justify-center gap-3">
        <div className="w-10 h-10 border-4 border-[#6C63FF] border-t-transparent rounded-full animate-spin" />
        <p className="text-sm font-mono text-[#9090AA]">Assembling Movie Intelligence Dossier...</p>
      </div>
    );
  }

  if (error || !movie) {
    return (
      <div className="max-w-2xl mx-auto py-16 text-center space-y-4">
        <div className="glass-card rounded-2xl p-8 border border-rose-500/30">
          <p className="text-rose-400 font-semibold mb-2">{error || 'Movie not found'}</p>
          <Link to="/" className="text-xs text-[#6C63FF] hover:underline">
            Return to Dashboard
          </Link>
        </div>
      </div>
    );
  }

  const riskClass = getRiskBadgeClass(
    prediction?.financial_risk.risk_assessment_tier || 'Moderate Risk'
  );

  const confidenceScore = prediction?.readiness_score || 75;
  const confidenceBadge =
    confidenceScore >= 80
      ? 'High Confidence (80%+)'
      : confidenceScore >= 60
      ? 'Moderate Confidence'
      : 'Early Estimate';

  const posterUrl = !posterError ? getPosterUrl(movie.poster_path) : null;

  return (
    <div className="space-y-8 pb-20">
      {/* Back button */}
      <Link
        to={movie.is_released ? '/' : '/upcoming'}
        className="inline-flex items-center gap-2 text-xs font-semibold text-[#9090AA] hover:text-white transition-colors"
      >
        <ArrowLeft className="w-4 h-4" />
        <span>{movie.is_released ? 'Back to Dashboard' : 'Back to Upcoming Radar'}</span>
      </Link>

      {/* Dossier Header Banner */}
      <div className="relative glass-panel rounded-3xl p-6 lg:p-8 border border-[#2A2A3A] overflow-hidden">
        <div className="absolute top-0 right-0 w-80 h-80 bg-gradient-to-br from-[#E8B74A]/15 to-[#6C63FF]/20 blur-3xl pointer-events-none" />

        <div className="relative z-10 flex flex-col md:flex-row md:items-start gap-6 lg:gap-8 justify-between">
          {/* Theatrical Poster */}
          <div className="w-40 sm:w-48 lg:w-52 aspect-[2/3] rounded-2xl overflow-hidden border border-[#2A2A3A] shadow-2xl flex-shrink-0 bg-[#12121A] relative group">
            {posterUrl ? (
              <img
                src={posterUrl}
                alt={movie.primary_title}
                onError={() => setPosterError(true)}
                className="w-full h-full object-cover object-center"
              />
            ) : (
              <div className="w-full h-full flex flex-col items-center justify-center p-4 text-center bg-gradient-to-b from-[#1A1A28] to-[#0D0D14]">
                <Film className="w-12 h-12 text-zinc-600 mb-2" />
                <span className="text-xs font-semibold text-zinc-400 line-clamp-2">{movie.primary_title}</span>
                <span className="text-[10px] text-zinc-600 mt-1 uppercase tracking-wider">{movie.industry}</span>
              </div>
            )}
            <div className="absolute inset-0 bg-gradient-to-t from-black/60 via-transparent to-transparent pointer-events-none" />
          </div>

          {/* Dossier Core Info */}
          <div className="space-y-3 flex-1 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-semibold px-3 py-1 rounded-full bg-[#1A1A26] border border-[#2A2A3A] text-zinc-300">
                {movie.industry}
              </span>
              <span className="text-xs font-bold px-3 py-1 rounded-full bg-[#E8B74A]/15 text-[#E8B74A] border border-[#E8B74A]/30">
                {getDisplayYear(movie.release_year, movie.release_date)} Release
              </span>
              {movie.is_released ? (
                <span className="text-xs font-semibold px-3 py-1 rounded-full bg-emerald-950/60 border border-emerald-500/40 text-emerald-400">
                  Released Film
                </span>
              ) : (
                <span className="text-xs font-semibold px-3 py-1 rounded-full bg-blue-950/60 border border-blue-500/40 text-blue-400">
                  Theatrical Pre-Release
                </span>
              )}
              {prediction && !movie.is_released && (
                <span
                  title={`${prediction.prediction_stage} • Confidence: ${confidenceScore}%`}
                  className={`text-xs font-mono font-bold px-3 py-1 rounded-full border flex items-center gap-1.5 ${
                    prediction.is_stage4_active || (prediction.days_to_release !== undefined && prediction.days_to_release > 0 && prediction.days_to_release <= 7)
                      ? 'bg-purple-950/80 border-purple-500/60 text-purple-300 shadow-md shadow-purple-500/20'
                      : prediction.days_to_release !== undefined && prediction.days_to_release > 0 && prediction.days_to_release <= 30
                      ? 'bg-blue-950/80 border-blue-500/50 text-blue-300'
                      : prediction.days_to_release !== undefined && prediction.days_to_release > 0 && prediction.days_to_release <= 90
                      ? 'bg-amber-950/80 border-amber-500/50 text-amber-300'
                      : 'bg-zinc-900 border-zinc-700 text-zinc-300'
                  }`}
                >
                  <Sparkles className="w-3 h-3" />
                  <span>
                    {prediction.prediction_stage}
                    {prediction.days_to_release !== undefined && prediction.days_to_release > 0
                      ? ` • Opens in ${prediction.days_to_release}d`
                      : ''}
                  </span>
                </span>
              )}
            </div>

            <h1 className="text-3xl sm:text-5xl font-extrabold text-white tracking-tight">
              {movie.primary_title}
            </h1>

            {movie.overview && (
              <p className="text-sm text-[#9090AA] leading-relaxed max-w-2xl">{movie.overview}</p>
            )}

            {/* Metadata Pills */}
            <div className="flex flex-wrap items-center gap-4 text-xs text-[#9090AA] pt-2">
              <div className="flex items-center gap-1.5">
                <Calendar className="w-4 h-4 text-[#5A5A72]" />
                <span>{movie.release_date || `${movie.release_year}`}</span>
              </div>
              <div className="flex items-center gap-1.5">
                <User className="w-4 h-4 text-[#5A5A72]" />
                <Link
                  to={`/talent/director/${encodeURIComponent(movie.director || '')}`}
                  className="hover:text-[#E8B74A] underline decoration-dotted"
                >
                  {movie.director || 'Unknown Director'}
                </Link>
              </div>
              <div className="flex items-center gap-1.5">
                <Film className="w-4 h-4 text-[#5A5A72]" />
                <Link
                  to={`/talent/actor/${encodeURIComponent(movie.lead_actor || '')}`}
                  className="hover:text-[#E8B74A] underline decoration-dotted"
                >
                  {movie.lead_actor || 'Unknown Lead'}
                </Link>
              </div>
            </div>
          </div>

          {/* Quick Action / Budget Highlight */}
          <div className="bg-[#15151E] rounded-2xl p-5 border border-[#2A2A3A] min-w-[200px] text-right space-y-3 self-start flex-shrink-0">
            <div>
              <p className="text-[11px] text-[#9090AA] uppercase font-mono">Reported Budget</p>
              <p className="text-xl font-bold font-mono text-white">
                {formatCurrency(movie.budget_usd, currency)}
              </p>
            </div>

            {(() => {
              const trailerUrl = getYoutubeTrailerUrl(movie.youtube_trailer_id);
              return trailerUrl ? (
                <a
                  href={trailerUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="w-full flex items-center justify-center gap-2 px-4 py-2 rounded-xl bg-red-600/20 hover:bg-red-600/30 border border-red-500/40 text-red-400 text-xs font-semibold transition-colors"
                >
                  <Play className="w-4 h-4 fill-current" />
                  <span>Watch Trailer</span>
                </a>
              ) : null;
            })()}
          </div>
        </div>
      </div>

      {/* Prominent Executive Summary Box */}
      {prediction && (
        <div className="glass-card rounded-2xl p-5 sm:p-6 border border-[#E8B74A]/40 bg-gradient-to-r from-[#1A1A26] to-[#15151E] space-y-3">
          <div className="flex items-center gap-2 text-sm font-bold text-[#E8B74A]">
            <Award className="w-4 h-4 text-[#E8B74A]" />
            <span>{movie.is_released ? 'Released Film Summary' : 'Forecast Summary'}</span>
          </div>
          <p className="text-sm text-zinc-200 leading-relaxed">
            {movie.is_released ? (
              movie.box_office_gross_usd && movie.box_office_gross_usd > 0 ? (
                <>
                  <strong className="text-white">{movie.primary_title}</strong> has been released in theaters with a reported box-office gross of{' '}
                  <strong className="text-[#E8B74A]">
                    {formatCurrency(movie.box_office_gross_usd, currency)}
                  </strong>
                  {movie.budget_usd > 0
                    ? ` against a reported budget of ${formatCurrency(movie.budget_usd, currency)}.`
                    : '.'}
                </>
              ) : (
                <>
                  <strong className="text-white">{movie.primary_title}</strong> has concluded its theatrical release date. Verified final box-office actuals are currently pending.
                </>
              )
            ) : prediction.forecast.expected_gross_usd > movie.budget_usd * 2.5 ? (
              <>
                <strong className="text-white">{movie.primary_title}</strong> is projected to be a{' '}
                <span className="text-[#E8B74A] font-bold">strong commercial performer</span>,
                with an estimated worldwide box office of{' '}
                <strong className="text-white">
                  {formatCurrency(prediction.forecast.expected_gross_usd, currency)}
                </strong>
                . Against an estimated budget of {formatCurrency(movie.budget_usd, currency)}, it is
                positioned to comfortably generate healthy theatrical returns.
              </>
            ) : (
              <>
                <strong className="text-white">{movie.primary_title}</strong> is projected to reach{' '}
                <strong className="text-white">
                  {formatCurrency(prediction.forecast.expected_gross_usd, currency)}
                </strong>{' '}
                worldwide against a budget of {formatCurrency(movie.budget_usd, currency)}. Meeting its
                break-even target will depend heavily on opening-weekend word of mouth and audience reception.
              </>
            )}
          </p>
          <div className="flex flex-wrap items-center gap-4 text-xs text-[#9090AA] pt-1">
            {movie.budget_usd > 0 && (
              <span>
                <strong className="text-zinc-300">Estimated Break-Even:</strong> {formatCurrency(movie.budget_usd * 2.2, currency)}
              </span>
            )}
            <span>
              <strong className="text-zinc-300">Break-Even Chance:</strong>{' '}
              <span className="text-emerald-400 font-bold">
                {(prediction.financial_risk.prob_break_even * 100).toFixed(0)}%
              </span>
            </span>
            <span>
              <strong className="text-zinc-300">{movie.is_released ? 'Commercial Tier:' : 'Most Likely Outcome:'}</strong>{' '}
              <span className="text-[#E8B74A] font-bold">
                {prediction.success_classification.predicted_category}
              </span>
            </span>
          </div>
        </div>
      )}

      {/* Conformal Prediction Range & Financial Risk Pillars */}
      {prediction && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          {/* Main Conformal Forecast (2 columns) */}
          <div className="lg:col-span-2 space-y-6">
            <PredictionIntervalBar
              expectedUsd={prediction.forecast.expected_gross_usd}
              pessimisticUsd={prediction.forecast.pessimistic_bound_80_usd}
              optimisticUsd={prediction.forecast.optimistic_bound_80_usd}
              confidenceLevel={0.8}
            />

            {/* Likely Box Office Verdict Probabilities */}
            <div className="glass-card rounded-2xl p-5 border border-[#2A2A3A]">
              <div className="flex items-center justify-between mb-4">
                <div>
                  <h4 className="text-sm font-semibold text-white tracking-wide">
                    Likely Box Office Verdict (Outcome Probabilities)
                  </h4>
                  <p className="text-[11px] text-[#9090AA] mt-0.5">
                    How likely this film will achieve each commercial classification tier.
                  </p>
                </div>
                <span className="text-xs px-2.5 py-0.5 rounded-full bg-[#E8B74A]/15 text-[#E8B74A] border border-[#E8B74A]/30 font-semibold">
                  Most Likely: {prediction.success_classification.predicted_category}
                </span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                {Object.entries(prediction.success_classification.probabilities).map(
                  ([tier, prob]) => {
                    const badge = getSuccessCategoryBadge(tier);
                    return (
                      <div
                        key={tier}
                        className={`rounded-xl p-3 border ${badge.bg} ${badge.border} flex flex-col justify-between`}
                      >
                        <p className={`text-xs font-semibold ${badge.text}`}>{tier}</p>
                        <p className="text-lg font-bold font-mono text-white mt-1">
                          {(prob * 100).toFixed(0)}%
                        </p>
                      </div>
                    );
                  }
                )}
              </div>
            </div>
          </div>

          {/* Financial Safety & Profitability Odds (1 column) */}
          <div className="glass-card rounded-2xl p-6 border border-[#2A2A3A] space-y-5">
            <div className="flex items-center gap-2">
              <ShieldAlert className="w-5 h-5 text-amber-400" />
              <h3 className="text-sm font-bold text-white tracking-wide">
                Financial Safety & Profit Odds
              </h3>
            </div>

            <div className={`rounded-xl p-4 border ${riskClass.bg} ${riskClass.border} space-y-1`}>
              <p className="text-[11px] text-[#9090AA] uppercase font-mono">Investment Safety Rating</p>
              <p className={`text-base font-bold ${riskClass.text}`}>
                {prediction.financial_risk.risk_assessment_tier}
              </p>
              <p className="text-xs text-[#9090AA] pt-1">
                {prediction.financial_risk.break_even_status}
              </p>
            </div>

            <div className="space-y-3 pt-2">
              <div className="flex justify-between items-center text-xs">
                <span className="text-[#9090AA]">Chance to Break Even:</span>
                <span className="font-mono font-bold text-emerald-400">
                  {(prediction.financial_risk.prob_break_even * 100).toFixed(0)}%
                </span>
              </div>

              <div className="flex justify-between items-center text-xs">
                <span className="text-[#9090AA]">Chance to Double Budget (&gt;2.5x):</span>
                <span className="font-mono font-bold text-[#E8B74A]">
                  {(prediction.financial_risk.prob_commercial_profit * 100).toFixed(0)}%
                </span>
              </div>

              <div className="flex justify-between items-center text-xs">
                <span className="text-[#9090AA]">Risk of Severe Box Office Loss:</span>
                <span className="font-mono font-bold text-rose-400">
                  {(prediction.financial_risk.prob_catastrophic_disaster * 100).toFixed(0)}%
                </span>
              </div>
            </div>

            <Link
              to="/simulate"
              className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl bg-[#6C63FF]/20 hover:bg-[#6C63FF]/30 border border-[#6C63FF]/40 text-xs font-bold text-white transition-all cursor-pointer block text-center"
            >
              <Sparkles className="w-3.5 h-3.5 text-[#E8B74A]" />
              <span>🧪 Run What-If Budget & Cast Simulator</span>
            </Link>
          </div>
        </div>
      )}

      {/* Factor Explainability Section */}
      {explanation && (
        <SHAPWaterfall
          baseRevenueUsd={explanation.base_value_usd}
          finalRevenueUsd={explanation.final_predicted_revenue_usd}
          displayedExpectedUsd={prediction?.forecast.expected_gross_usd}
          positiveFactors={explanation.top_positive_factors}
          negativeFactors={explanation.top_negative_factors}
          narrativeSummary={explanation.narrative_summary}
        />
      )}

      {/* Trade Comparables: Similar Historical Films */}
      {similarMovies.length > 0 && (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Film className="w-5 h-5 text-[#E8B74A]" />
            <h3 className="text-base font-bold text-white tracking-wide">
              Similar Historical Movies (Box Office Benchmarks)
            </h3>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {similarMovies.map((sim) => {
              const simPosterUrl = getPosterUrl(sim.poster_path);
              return (
                <div
                  key={sim.id}
                  className="bg-[#15151E] rounded-xl p-4 border border-[#2A2A3A] space-y-3 hover:border-[#6C63FF]/50 transition-colors flex flex-col justify-between"
                >
                  <div className="flex items-start gap-3">
                    <div className="w-12 h-18 rounded-lg overflow-hidden bg-[#0D0D14] border border-[#2A2A3A] flex items-center justify-center flex-shrink-0">
                      {simPosterUrl ? (
                        <img
                          src={simPosterUrl}
                          alt={sim.primary_title}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <Film className="w-4 h-4 text-zinc-600" />
                      )}
                    </div>
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex items-center justify-between text-xs text-[#9090AA]">
                        <span>{sim.release_year}</span>
                        <span className="font-mono text-emerald-400">
                          {(sim.similarity_score * 100).toFixed(0)}% match
                        </span>
                      </div>

                      <Link
                        to={`/movies/${sim.id}`}
                        className="font-bold text-sm text-white hover:text-[#E8B74A] line-clamp-2 block leading-snug"
                      >
                        {sim.primary_title}
                      </Link>

                      <p className="text-xs text-[#9090AA] truncate">{sim.director || 'Unknown'}</p>
                    </div>
                  </div>

                  <div className="pt-2 border-t border-[#2A2A3A]/60 flex justify-between items-baseline">
                    <span className="text-[10px] text-[#9090AA] uppercase font-mono">Grossed</span>
                    <span className="font-mono font-bold text-white text-xs">
                      {formatCurrency(sim.gross_usd, currency)}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Stage 4: Automatic Release-Week Velocity & Pre-Sales Recalibration (For Upcoming Titles) */}
      {!movie.is_released && (() => {
        const activeStage4 = stage4Result || prediction?.stage4_details;
        const isStage4Window =
          Boolean(prediction?.is_stage4_active) ||
          (prediction?.days_to_release !== undefined && prediction.days_to_release <= 7);
        const telemetry = activeStage4?.signal_telemetry;
        const criticScore = activeStage4?.critical_wom_factor?.early_critic_score_pct ?? telemetry?.early_critic_score_pct;

        return (
          <div className="glass-card rounded-2xl p-6 border border-[#6C63FF]/40 bg-gradient-to-br from-[#1A1A26] via-[#15151E] to-[#0A0A0F] space-y-5">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#2A2A3A]/80 pb-4">
              <div className="flex items-center gap-2.5">
                <div className="w-9 h-9 rounded-xl bg-[#6C63FF]/20 border border-[#6C63FF]/40 flex items-center justify-center">
                  <Ticket className="w-5 h-5 text-[#E8B74A]" />
                </div>
                <div>
                  <h3 className="text-base font-bold text-white flex flex-wrap items-center gap-2">
                    <span>Release-Week Live Forecast Engine</span>
                    <span className="text-[10px] uppercase font-mono px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
                      {isStage4Window ? 'Live Active' : 'Auto-Starts 7 Days Before Release'}
                    </span>
                  </h3>
                  <p className="text-xs text-[#9090AA]">
                    Automatically updates the forecast during release week using live trailer views, online buzz, positive critic reviews, and synced advance ticket feeds.
                  </p>
                </div>
              </div>

              <button
                onClick={handleSyncLiveStage4}
                disabled={syncingStage4}
                className="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-[#6C63FF]/20 hover:bg-[#6C63FF]/35 border border-[#6C63FF]/40 text-xs font-bold text-white transition-all cursor-pointer disabled:opacity-50 shrink-0"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${syncingStage4 ? 'animate-spin' : ''}`} />
                <span>{syncingStage4 ? 'Refreshing Live Signals...' : 'Refresh Live Signals'}</span>
              </button>
            </div>

            {/* Temporal Lifecycle Status Indicator */}
            <div className="p-3.5 rounded-xl border flex items-start sm:items-center justify-between gap-3 text-xs bg-[#111118]/80 border-[#2A2A3A]">
              <div className="flex items-center gap-2.5">
                <span className={`w-2.5 h-2.5 rounded-full shrink-0 ${
                  isStage4Window ? 'bg-purple-400 animate-pulse' : 'bg-blue-400'
                }`} />
                <div>
                  <span className="font-bold text-white">
                    {isStage4Window
                      ? 'Live Release-Week Updates Active'
                      : `Scheduled for Release Week — Currently ${prediction?.prediction_stage || 'Early Outlook'}`}
                  </span>
                  <p className="text-[11px] text-[#9090AA] mt-0.5">
                    {isStage4Window
                      ? 'Live release-week buzz and any verified advance ticket feeds are automatically narrowing the forecast range.'
                      : `This title is ${prediction?.days_to_release !== undefined && prediction.days_to_release > 0 ? `${prediction.days_to_release} days` : 'scheduled'} from release. Automatic updates activate 7 days before opening (or click "Refresh Live Signals" to preview current interest).`}
                  </p>
                </div>
              </div>
              {prediction?.days_to_release !== undefined && prediction.days_to_release > 0 && (
                <span className="text-[10px] font-mono font-semibold px-2 py-0.5 rounded bg-[#1A1A26] border border-[#2A2A3A] text-zinc-300 shrink-0">
                  {prediction.days_to_release} Days Away
                </span>
              )}
            </div>

            {/* Live Automatic Release-Week Telemetry & Results */}
            {activeStage4 && (
              <div className="bg-[#111118] p-4 sm:p-5 rounded-xl border border-[#2A2A3A] space-y-4 transition-all">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="font-mono text-[#9090AA] uppercase tracking-wider">
                    Data Source:{' '}
                    <strong className="text-emerald-400">
                      {telemetry?.signal_source_label || 'Live Release-Week Signals'}
                    </strong>
                  </span>
                  <div className="flex flex-wrap items-center gap-2 font-mono text-zinc-300">
                    {telemetry?.youtube_views ? (
                      <span className="px-2 py-0.5 rounded bg-[#1A1A26] border border-[#2A2A3A]">
                        Trailer Views: {(telemetry.youtube_views / 1_000_000).toFixed(2)}M
                      </span>
                    ) : null}
                    {telemetry?.tmdb_popularity != null ? (
                      <span className="px-2 py-0.5 rounded bg-[#1A1A26] border border-[#2A2A3A]">
                        Online Interest: {telemetry.tmdb_popularity}
                      </span>
                    ) : null}
                    <span className="px-2 py-0.5 rounded bg-[#1A1A26] border border-[#2A2A3A]">
                      Tickets Indexed: {activeStage4.advance_tickets_sold?.toLocaleString()}
                    </span>
                    {criticScore != null ? (
                      <span className="px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/30 text-emerald-300">
                        Critic Reviews: {criticScore}% positive
                      </span>
                    ) : null}
                  </div>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-center">
                  <div className="p-3 rounded-lg bg-[#15151E] border border-[#2A2A3A]">
                    <p className="text-[10px] uppercase text-[#9090AA] font-mono">Updated Forecast</p>
                    <p className="text-base sm:text-lg font-bold font-mono text-[#E8B74A] mt-1">
                      {formatCurrency(activeStage4.bayesian_posterior.posterior_expected_gross_usd, currency)}
                    </p>
                  </div>

                  <div className="p-3 rounded-lg bg-[#15151E] border border-[#2A2A3A]">
                    <p className="text-[10px] uppercase text-[#9090AA] font-mono">Range Narrowed</p>
                    <p className="text-base sm:text-lg font-bold font-mono text-emerald-400 mt-1">
                      {activeStage4.bayesian_posterior.uncertainty_reduction_pct}% tighter
                    </p>
                  </div>

                  <div className="p-3 rounded-lg bg-[#15151E] border border-[#2A2A3A]">
                    <p className="text-[10px] uppercase text-[#9090AA] font-mono">Day 1 Occupancy</p>
                    <p className="text-base sm:text-lg font-bold font-mono text-blue-400 mt-1">
                      {activeStage4.opening_day_occupancy_pct}%
                    </p>
                  </div>

                  <div className="p-3 rounded-lg bg-[#15151E] border border-[#2A2A3A]">
                    <p className="text-[10px] uppercase text-[#9090AA] font-mono">Signal Confidence</p>
                    <p className="text-base sm:text-lg font-bold font-mono text-purple-400 mt-1">
                      {activeStage4.readiness_score || 94}%
                    </p>
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-[#15151E]/70 border border-[#2A2A3A] text-xs text-zinc-300 leading-relaxed">
                  <p>
                    <strong className="text-white">Release-Week Summary:</strong> {activeStage4.summary_narrative}
                  </p>
                </div>
              </div>
            )}

            {/* Collapsible Optional Manual What-If Ticket Override */}
            <div className="border-t border-[#2A2A3A]/70 pt-3">
              <button
                type="button"
                onClick={() => setShowManualStage4((prev) => !prev)}
                className="flex items-center justify-between w-full text-xs font-semibold text-[#9090AA] hover:text-white transition-colors cursor-pointer"
              >
                <span className="flex items-center gap-2">
                  <SlidersHorizontal className="w-3.5 h-3.5 text-[#6C63FF]" />
                  <span>Optional: What-If / Manual Ticket Override (if you have confirmed cinema pre-sale numbers)</span>
                </span>
                {showManualStage4 ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
              </button>

              {showManualStage4 && (
                <div className="mt-4 space-y-4">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="text-[#9090AA] font-semibold text-[11px] uppercase tracking-wider">Quick Presets:</span>
                    <button
                      onClick={() => {
                        setAdvanceTickets(600000);
                        setTicketPrice(16.50);
                        setHoursToRelease(24);
                        setEarlyCriticScore(88);
                      }}
                      className="px-2.5 py-1 rounded-lg bg-[#2A2A3A]/70 hover:bg-[#6C63FF]/30 border border-[#2A2A3A] text-zinc-300 hover:text-white transition-all cursor-pointer text-[11px]"
                    >
                      🌟 Mega-Blockbuster (600k Pre-Sales)
                    </button>
                    <button
                      onClick={() => {
                        setAdvanceTickets(300000);
                        setTicketPrice(14.50);
                        setHoursToRelease(24);
                        setEarlyCriticScore(82);
                      }}
                      className="px-2.5 py-1 rounded-lg bg-[#2A2A3A]/70 hover:bg-[#6C63FF]/30 border border-[#2A2A3A] text-zinc-300 hover:text-white transition-all cursor-pointer text-[11px]"
                    >
                      🔥 Strong Tentpole (300k Pre-Sales)
                    </button>
                    <button
                      onClick={() => {
                        setAdvanceTickets(100000);
                        setTicketPrice(13.00);
                        setHoursToRelease(48);
                        setEarlyCriticScore(74);
                      }}
                      className="px-2.5 py-1 rounded-lg bg-[#2A2A3A]/70 hover:bg-[#6C63FF]/30 border border-[#2A2A3A] text-zinc-300 hover:text-white transition-all cursor-pointer text-[11px]"
                    >
                      🎯 Mid-Scale Release (100k Pre-Sales)
                    </button>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
                    <div className="bg-[#111118] p-3 rounded-xl border border-[#2A2A3A] space-y-1.5">
                      <label className="text-[#9090AA] block font-semibold">Advance Tickets Sold</label>
                      <input
                        type="number"
                        value={advanceTickets}
                        onChange={(e) => setAdvanceTickets(Math.max(100, Number(e.target.value)))}
                        step="25000"
                        className="w-full bg-[#1A1A26] border border-[#2A2A3A] rounded-lg px-2.5 py-1.5 text-white font-mono text-sm focus:outline-none focus:border-[#6C63FF]"
                      />
                      <span className="text-[10px] text-[#5A5A72] block">Confirmed multiplex admissions</span>
                    </div>

                    <div className="bg-[#111118] p-3 rounded-xl border border-[#2A2A3A] space-y-1.5">
                      <label className="text-[#9090AA] block font-semibold">Hours Before Release</label>
                      <select
                        value={hoursToRelease}
                        onChange={(e) => setHoursToRelease(Number(e.target.value))}
                        className="w-full bg-[#1A1A26] border border-[#2A2A3A] rounded-lg px-2.5 py-1.5 text-white font-mono text-sm focus:outline-none focus:border-[#6C63FF]"
                      >
                        <option value={72}>72 Hours (3 Days Before)</option>
                        <option value={48}>48 Hours (2 Days Before)</option>
                        <option value={24}>24 Hours (Release Eve)</option>
                        <option value={12}>12 Hours (Final Rush)</option>
                        <option value={6}>6 Hours (Pre-Show)</option>
                      </select>
                      <span className="text-[10px] text-[#5A5A72] block">Pre-sale tracking window</span>
                    </div>

                    <div className="bg-[#111118] p-3 rounded-xl border border-[#2A2A3A] space-y-1.5">
                      <label className="text-[#9090AA] block font-semibold">Avg Ticket Price (USD)</label>
                      <input
                        type="number"
                        value={ticketPrice}
                        onChange={(e) => setTicketPrice(Math.max(1, Number(e.target.value)))}
                        step="0.5"
                        className="w-full bg-[#1A1A26] border border-[#2A2A3A] rounded-lg px-2.5 py-1.5 text-white font-mono text-sm focus:outline-none focus:border-[#6C63FF]"
                      />
                      <span className="text-[10px] text-[#5A5A72] block">Average price across screens</span>
                    </div>

                    <div className="bg-[#111118] p-3 rounded-xl border border-[#2A2A3A] space-y-1.5">
                      <label className="text-[#9090AA] block font-semibold">Positive Critic Reviews (%)</label>
                      <input
                        type="number"
                        value={earlyCriticScore}
                        onChange={(e) => setEarlyCriticScore(Math.min(100, Math.max(0, Number(e.target.value))))}
                        step="5"
                        className="w-full bg-[#1A1A26] border border-[#2A2A3A] rounded-lg px-2.5 py-1.5 text-white font-mono text-sm focus:outline-none focus:border-[#6C63FF]"
                      />
                      <span className="text-[10px] text-[#5A5A72] block">% of critics who liked the movie</span>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-3 pt-1">
                    <button
                      onClick={() => handleCalculateStage4(false)}
                      disabled={calculatingStage4}
                      className="flex items-center gap-2 px-4 py-2 rounded-xl bg-[#6C63FF] hover:bg-[#584fe0] text-white font-bold text-xs transition-all cursor-pointer disabled:opacity-50"
                    >
                      <Zap className={`w-3.5 h-3.5 ${calculatingStage4 ? 'animate-spin' : ''}`} />
                      <span>{calculatingStage4 ? 'Recalibrating...' : 'Preview Manual Override'}</span>
                    </button>

                    <button
                      onClick={() => handleCalculateStage4(true)}
                      disabled={calculatingStage4}
                      className="flex items-center gap-2 px-4 py-2 rounded-xl bg-emerald-600/30 hover:bg-emerald-600/40 border border-emerald-500/50 text-emerald-400 font-bold text-xs transition-all cursor-pointer disabled:opacity-50"
                    >
                      <CheckCircle className="w-3.5 h-3.5" />
                      <span>{stage4Saved ? 'Saved to Audit History!' : 'Lock & Save Override'}</span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        );
      })()}

      {/* Forecast Revisions Timeline */}
      {history.length > 0 && (
        <div className="glass-card rounded-2xl p-6 border border-[#2A2A3A] space-y-4">
          <div className="flex items-center gap-2 text-white font-bold text-sm">
            <History className="w-4 h-4 text-[#E8B74A]" />
            <span>Forecast Evolution & Revision History</span>
          </div>

          <div className="space-y-2.5">
            {history.map((h, idx) => {
              const rawNote = h.change_attribution || 'Scheduled forecast refresh';
              const cleanNote = rawNote
                .replace(/^Weekly Sync:\s*/i, 'Auto-update: ')
                .replace(/Official IMDb theatrical poster linked/gi, 'Poster updated')
                .replace(/OMDb/gi, 'movie database');
              const cleanStage = (h.lifecycle_stage || '')
                .replace(/Concluded Run \/ Audited Actuals/gi, 'Released')
                .replace(/Stage 4: Advance Booking Velocity \(Release Eve\)/gi, 'Release Week (Pre-Sales)')
                .replace(/Stage 4: Advance Pre-Sales Active/gi, 'Release Week (Pre-Sales)')
                .replace(/Stage 3: Pre-Release Marketing Blitz/gi, 'Final Month Campaign')
                .replace(/Stage 2: Teaser \/ Trailer Drop/gi, 'Trailer & Buzz Phase')
                .replace(/Stage 1: Pre-Trailer Announcement/gi, 'Early Outlook');
              const dateLabel = h.evaluated_at ? new Date(h.evaluated_at).toLocaleDateString() : '';

              return (
                <div
                  key={idx}
                  className="flex items-center justify-between gap-4 p-3 rounded-xl bg-[#15151E] border border-[#2A2A3A]/60 text-xs"
                >
                  <div className="space-y-0.5 min-w-0">
                    <span className="font-semibold text-white block">
                      {cleanStage}
                      {dateLabel ? <span className="text-[#5A5A72] font-normal ml-2">{dateLabel}</span> : null}
                    </span>
                    <span className="text-[11px] text-[#9090AA] line-clamp-2">
                      {cleanNote}
                    </span>
                  </div>
                  <div className="text-right font-mono shrink-0">
                    <span className="text-white font-bold block">{formatCurrency(h.expected_gross_usd, currency)}</span>
                    {h.delta_pct !== 0 && (
                      <span
                        className={`text-[10px] ${
                          h.delta_pct > 0 ? 'text-emerald-400' : 'text-rose-400'
                        }`}
                      >
                        {h.delta_pct > 0 ? `+${h.delta_pct}%` : `${h.delta_pct}%`}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
};
