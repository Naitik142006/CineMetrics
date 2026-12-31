import React from 'react';
import { useCurrency } from '../context/CurrencyContext';
import { formatCurrency } from '../utils/format';
import { SHAPFactor } from '../types';
import { TrendingUp, TrendingDown, Sparkles } from 'lucide-react';

interface SHAPWaterfallProps {
  baseRevenueUsd: number;
  finalRevenueUsd: number;
  displayedExpectedUsd?: number;
  positiveFactors: SHAPFactor[];
  negativeFactors: SHAPFactor[];
  additivityVerified?: boolean;
  additivityError?: number;
  narrativeSummary?: string;
}

// Plain-English translations for box-office driver names
function humanizeFeatureLabel(label: string, name?: string): string {
  const combined = `${name || ''} ${label || ''}`.toLowerCase();
  if (combined.includes('director_prior_hit_rate') || (combined.includes('director') && combined.includes('hit rate')))
    return "Director's Hit Consistency";
  if (combined.includes('director_prior_avg_roi') || (combined.includes('director') && combined.includes('roi')))
    return "Director's Return on Budget";
  if (combined.includes('director_prior_avg_real_gross') || (combined.includes('director') && combined.includes('avg')))
    return "Director's Average Past Gross";
  if (combined.includes('director_prior_movies') || (combined.includes('director') && combined.includes('filmography')))
    return "Director's Experience Level";
  if (combined.includes('director')) return "Director's Track Record";

  if (combined.includes('actor_prior_hit_rate') || (combined.includes('actor') && combined.includes('hit rate')))
    return 'Lead Star Hit Consistency';
  if (combined.includes('actor_prior_avg_roi') || (combined.includes('actor') && combined.includes('roi')))
    return 'Lead Star Return on Budget';
  if (combined.includes('actor_prior_avg_real_gross') || (combined.includes('actor') && combined.includes('avg')))
    return 'Lead Star Average Past Gross';
  if (combined.includes('actor_prior_movies') || (combined.includes('actor') && combined.includes('filmography')))
    return 'Lead Star Experience Level';
  if (combined.includes('lead actor') || combined.includes('lead_actor')) return 'Lead Star Power';

  if (combined.includes('budget_tier') || combined.includes('capital expenditure')) return 'Release Scale & Tier';
  if (combined.includes('budget')) return 'Production Budget Size';
  if (combined.includes('sequel') || combined.includes('franchise')) return 'Sequel / Franchise Appeal';
  if (combined.includes('buzz') || combined.includes('trailer') || combined.includes('view')) return 'Trailer Momentum & Buzz';
  if (combined.includes('holiday') || combined.includes('summer') || combined.includes('season')) return 'Release Timing & Season';
  if (combined.includes('sentiment') || combined.includes('polarity')) return 'Audience Mood & Reception';
  if (combined.includes('studio')) return 'Studio Distribution Strength';
  if (combined.includes('runtime')) return 'Movie Runtime';
  if (combined.includes('genre_count') || combined.includes('blend')) return 'Genre Breadth';
  if (combined.includes('genre')) return 'Genre Audience Appeal';
  if (combined.includes('industry') || combined.includes('language')) return 'Market & Language Reach';
  if (combined.includes('month') || combined.includes('quarter') || combined.includes('weekend')) return 'Release Date Window';
  return label || 'Market Factor';
}

export const SHAPWaterfall: React.FC<SHAPWaterfallProps> = ({
  baseRevenueUsd,
  finalRevenueUsd,
  displayedExpectedUsd,
  positiveFactors,
  negativeFactors,
  narrativeSummary,
}) => {
  const { currency } = useCurrency();

  // Net impacts across all features sharing the same plain-English label so the same
  // label never appears simultaneously under both "+" and "-".
  const netMap = new Map<string, number>();
  for (const f of [...positiveFactors, ...negativeFactors]) {
    const label = humanizeFeatureLabel(f.feature_label, f.feature_name);
    netMap.set(label, (netMap.get(label) || 0) + (f.shap_impact_usd || 0));
  }
  const groupedPos = Array.from(netMap.entries())
    .filter(([, impactUsd]) => impactUsd > 0)
    .map(([label, impactUsd]) => ({ label, impactUsd }))
    .sort((a, b) => b.impactUsd - a.impactUsd);
  const groupedNeg = Array.from(netMap.entries())
    .filter(([, impactUsd]) => impactUsd < 0)
    .map(([label, impactUsd]) => ({ label, impactUsd }))
    .sort((a, b) => Math.abs(b.impactUsd) - Math.abs(a.impactUsd));

  const maxImpact = Math.max(
    1,
    ...groupedPos.map((f) => Math.abs(f.impactUsd)),
    ...groupedNeg.map((f) => Math.abs(f.impactUsd))
  );

  const hasDiffFromDisplay =
    displayedExpectedUsd != null &&
    displayedExpectedUsd > 0 &&
    Math.abs(displayedExpectedUsd - finalRevenueUsd) / displayedExpectedUsd > 0.08;

  // Clean up technical wording & convert USD figures to INR when INR mode is active
  const convertNarrativeCurrency = (text: string): string => {
    if (currency !== 'INR') return text;
    return text.replace(/([+-]?)\$([0-9,]+(?:\.[0-9]+)?)(B|M|K)?/g, (_match, sign: string, numStr: string, unit?: string) => {
      const n = parseFloat(numStr.replace(/,/g, ''));
      if (isNaN(n)) return _match;
      const mult = unit === 'B' ? 1_000_000_000 : unit === 'M' ? 1_000_000 : unit === 'K' ? 1_000 : 1;
      return `${sign}${formatCurrency(n * mult, 'INR')}`;
    });
  };

  const cleanNarrative = narrativeSummary
    ? convertNarrativeCurrency(
        narrativeSummary
          .replace(/Production Budget Scale/gi, 'Production Budget')
          .replace(/Capital Expenditure Tier/gi, 'Release Scale')
          .replace(/Studio Scale & Track Record/gi, 'Studio Distribution Strength')
          .replace(/Franchise & Sequel IP Recognition/gi, 'Sequel / Franchise Appeal')
          .replace(/Director Brand Equity/gi, "Director's Track Record")
          .replace(/Director Career Hit Rate/gi, "Director's Hit Consistency")
          .replace(/Lead Actor Star Power/gi, 'Lead Star Power')
          .replace(/Lead Actor Filmography Volume/gi, 'Lead Star Experience')
          .replace(/Lead Star In-Market Experience/gi, 'Lead Star Market Experience')
          .replace(/Lead Star Market Familiarity/gi, 'Lead Star Market Fit')
          .replace(/Director In-Market Experience/gi, 'Director Market Experience')
          .replace(/Director Market Familiarity/gi, 'Director Market Fit')
          .replace(/Genre Blend Breadth/gi, 'Genre Breadth')
      )
    : undefined;

  return (
    <div className="glass-card rounded-2xl p-6 border border-[#2A2A3A] space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-[#2A2A3A]/60">
        <div className="flex items-center gap-2.5">
          <Sparkles className="w-5 h-5 text-[#E8B74A]" />
          <div>
            <h3 className="text-base font-bold text-white tracking-wide">
              What Drives This Box Office Forecast?
            </h3>
            <p className="text-xs text-[#9090AA]">
              Key factors pushing this film&apos;s baseline estimate up or down.
            </p>
          </div>
        </div>
      </div>

      {/* Comparison Cards: Baseline vs Factor Estimate */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div className="bg-[#15151E] rounded-xl p-4 border border-[#2A2A3A]/70 flex items-center justify-between">
          <div>
            <p className="text-xs text-[#9090AA] uppercase font-mono">Average Film Baseline</p>
            <p className="text-lg font-bold font-mono text-zinc-300 mt-0.5">
              {formatCurrency(baseRevenueUsd, currency)}
            </p>
            <p className="text-[10px] text-[#9090AA] mt-1">
              Typical benchmark across past theatrical releases
            </p>
          </div>
          <span className="text-[11px] px-2.5 py-1 rounded-lg bg-[#2A2A3A] text-zinc-300 font-mono text-center">
            Baseline
          </span>
        </div>

        <div className="bg-[#1A1A26] rounded-xl p-4 border border-[#E8B74A]/40 flex items-center justify-between relative overflow-hidden">
          <div className="absolute top-0 left-0 right-0 h-0.5 bg-gradient-to-r from-[#E8B74A] to-transparent" />
          <div>
            <p className="text-xs text-[#E8B74A] uppercase font-mono font-semibold">
              {hasDiffFromDisplay ? 'Core Profile Estimate' : 'Resulting Forecast'}
            </p>
            <p className="text-xl font-extrabold font-mono text-[#E8B74A] mt-0.5">
              {formatCurrency(finalRevenueUsd, currency)}
            </p>
            <p className="text-[10px] text-[#E8B74A]/80 mt-1">
              {hasDiffFromDisplay
                ? 'Based on cast, budget, genre & date before live buzz adjustments'
                : 'After combining budget, cast, genre & timing'}
            </p>
          </div>
          <span className="text-[11px] px-2.5 py-1 rounded-lg bg-[#E8B74A]/20 text-[#E8B74A] font-bold">
            Estimate
          </span>
        </div>
      </div>

      {/* Feature Contributions Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
        {/* Positive Drivers */}
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-emerald-400 uppercase tracking-wider">
            <TrendingUp className="w-4 h-4" />
            <span>What Boosts the Forecast (+)</span>
          </div>
          <div className="space-y-2.5">
            {groupedPos.length > 0 ? (
              groupedPos.map((factor) => {
                const widthPct = Math.min(100, Math.max(10, (Math.abs(factor.impactUsd) / maxImpact) * 100));
                return (
                  <div key={factor.label} className="bg-[#15151E]/90 rounded-xl p-3 border border-[#2A2A3A]/60">
                    <div className="flex justify-between items-center text-xs mb-1.5">
                      <span className="text-zinc-200 font-medium truncate pr-2">{factor.label}</span>
                      <span className="font-mono font-bold text-emerald-400 shrink-0">
                        +{formatCurrency(factor.impactUsd, currency)}
                      </span>
                    </div>
                    <div className="h-2 w-full bg-[#0A0A0F] rounded-full overflow-hidden">
                      <div
                        className="h-full bg-gradient-to-r from-emerald-600 to-emerald-400 rounded-full transition-all duration-500"
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })
            ) : (
              <p className="text-xs text-[#9090AA] italic">No major positive lifts identified.</p>
            )}
          </div>
        </div>

        {/* Negative Drags */}
        <div className="space-y-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-rose-400 uppercase tracking-wider">
            <TrendingDown className="w-4 h-4" />
            <span>What Holds It Back (-)</span>
          </div>
          <div className="space-y-2.5">
            {groupedNeg.length > 0 ? (
              groupedNeg.map((factor) => {
                const widthPct = Math.min(100, Math.max(10, (Math.abs(factor.impactUsd) / maxImpact) * 100));
                return (
                  <div key={factor.label} className="bg-[#15151E]/90 rounded-xl p-3 border border-[#2A2A3A]/60">
                    <div className="flex justify-between items-center text-xs mb-1.5">
                      <span className="text-zinc-200 font-medium truncate pr-2">{factor.label}</span>
                      <span className="font-mono font-bold text-rose-400 shrink-0">
                        -{formatCurrency(Math.abs(factor.impactUsd), currency)}
                      </span>
                    </div>
                    <div className="h-2 w-full bg-[#0A0A0F] rounded-full overflow-hidden">
                      <div
                        className="h-full bg-gradient-to-r from-rose-600 to-rose-400 rounded-full transition-all duration-500"
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </div>
                );
              })
            ) : (
              <p className="text-xs text-[#9090AA] italic">No major downside drags identified.</p>
            )}
          </div>
        </div>
      </div>

      {/* Note when live headline differs from base profile */}
      {hasDiffFromDisplay && (
        <div className="text-[11px] text-[#9090AA] bg-[#15151E]/70 border border-[#2A2A3A] rounded-xl px-4 py-2.5">
          Note: The headline forecast above ({formatCurrency(displayedExpectedUsd!, currency)}) also incorporates live campaign updates, buzz, and franchise adjustments beyond the core film profile ({formatCurrency(finalRevenueUsd, currency)}).
        </div>
      )}

      {/* Narrative Synthesis */}
      {cleanNarrative && (
        <div className="bg-[#111118] rounded-xl p-4 border border-[#2A2A3A] text-xs text-[#9090AA] leading-relaxed">
          <span className="font-semibold text-white block mb-1">Key Takeaway</span>
          {cleanNarrative}
        </div>
      )}
    </div>
  );
};
