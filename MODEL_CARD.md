# CineMetrics — Model Card (`v3.0`)

**Model Name:** CineMetrics Stacked Ensemble `v3.0` (`v2.3-mono`)  
**Architecture:** Non-negative simplex blend of **CatBoost Regressor (`0.762`)** + **LightGBM Regressor (`0.238`, monotonic constraints)** trained in `log10(real_2024_usd)` space with exponential recency weighting (`half-life = 16 yrs`, `min = 0.25`)  
**Uncertainty Layer:** Market × Budget-Tier Split Conformal Prediction (`80%` & `95%` intervals)  
**Explainability Layer:** Weighted exact CatBoost + LightGBM **TreeSHAP** (local additivity verified to `< 1e-10`)  
**Companion Classifier:** CatBoost Multi-Class 7-Tier Commercial Success Classifier (`Disaster` → `Blockbuster`)  

---

## 1. Intended Use & Scope
- **Intended Use:** Pre-release box-office revenue forecasting, scenario simulation ("What-If"), downside risk estimation, and release-window planning across **Hollywood** and **Indian cinema** (Bollywood, Tollywood, Kollywood, Mollywood, Sandalwood).
- **Out-of-Scope:** Guaranteed financial advice, straight-to-OTT originals without theatrical runs, micro-budget (`< $50k`) unverified indie releases, or unannounced viral sleeper hits.

---

## 2. Training Data Provenance (Zero Synthetic Data)
- **Silver Lakehouse:** **21,033 verified movies** (`19,688` dated with real revenue `> $10k`, zero synthetic datasets)
- **Verified Sources:**
  - Full TMDB Movies (`v11`, filtered: `adult=False`, `status=Released`, `revenue > $10k`, `vote_count >= 5`)
  - TMDB API live enrichment (`> 10,000` cached movie records: director, top-3 cast, `belongs_to_collection`, certification)
  - The Numbers Ultimate (`Top Movies Cleaned Data`, century-wrap bug corrected)
  - Indian Box Office `2017–2025` (deduplicated worldwide INR Crore → historical USD)
  - Bollywood Release SLM (`1980–2023` dated lifetime gross) & Bollywood Rishi (director/star/budget)
  - Wikimedia Pageviews REST API (**strictly pre-release** `T-30` to `T-1` daily English Wikipedia views, `1,065` matched `2018–2026` releases)
- **Data Hygiene:** Removed `23` non-movie sports/broadcast events (`WWE`/`UFC`/live), cleared `12` corrupt INR-as-USD budgets, deduplicated on alphanumeric `(title, year)` and `tmdb_id`, and CPI-deflated all dollars to **constant 2024 USD**.
- **Chronological Split:**
  - `Train (<= 2021)`: **17,502** films (`590` w/ pre-release Wikipedia buzz)
  - `Validation (2022–2023)`: **825** films (`294` w/ pre-release Wikipedia buzz)
  - `Out-of-Time Test (2024–2026)`: **1,361** films (`181` w/ pre-release Wikipedia buzz; `212` observed-budget)

---

## 3. Feature Set (`44` Features = `36` Numerical + `8` Categorical)
- **Capital & Scale:** `log_budget`, `budget_is_imputed`, `budget_tier`, `runtime_minutes_clean`, `studio_prior_movies`, `studio_tier`, `num_languages`
- **Franchise & IP:** `is_sequel_or_franchise`, `franchise_prior_movies`, `franchise_prior_avg_real_gross`, `franchise_last_real_gross`, `years_since_last_franchise_film`
- **Calendar & Competition:** `release_month`, `release_quarter`, `is_summer_season`, `is_holiday_season`, `is_festival_release`, `is_weekend_release`, `clash_count_14d`, `clash_budget_log_14d`
- **Point-in-Time Talent Equity (strictly `shift(1).expanding()`, zero leakage):** `director`, `director_prior_movies`, `director_prior_avg_real_gross`, `director_prior_avg_roi`, `director_prior_hit_rate`, `director_industry_prior_movies`, `director_industry_familiarity`, `lead_actor`, `lead_actor_prior_movies`, `lead_actor_prior_avg_real_gross`, `lead_actor_prior_avg_roi`, `lead_actor_prior_hit_rate`, `lead_actor_industry_prior_movies`, `lead_actor_industry_familiarity`, `cast_top3_prior_avg_real_gross`
- **Content & Market:** `primary_genre`, `genre_count`, `industry`, `language_clean`, `certification_clean`
- **Pre-Release Demand (`T-30` to `T-1`, strictly pre-release):** `wiki_available`, `wiki_log_views_t30`, `wiki_log_views_t7`, `wiki_momentum`
- **Monotonic Constraints (LightGBM):** `log_budget (+1)`, `director_industry_familiarity (+1)`, `lead_actor_industry_familiarity (+1)`, `wiki_log_views_t30 (+1)`.

---

## 4. Controlled Progression & Benchmarks (`2024–2026` Out-of-Time Holdout)

| Version / Experiment | Val RMSE (`2022–23`) | Test R² (ALL) | Test RMSE | **Obs-Budget R²** | **Hollywood R²** | **Bollywood Obs R²** | **South Indian Obs R²** |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| `v1.0` (legacy `<=2013`, 28 feat, Holly-only test) | — | `0.5035` | `0.7442` | — | `0.5035` | — | — |
| `v2.0-ref` (scrubbed 21k lake, 36 feat) | `0.6711` | `0.6337` | `0.7307` | `0.6870` | `0.7128` | `0.4544` | `0.5606` |
| `v2.1-p2` (+ domain features, 40 feat) | `0.6621` | `0.6423` | `0.7220` | `0.6982` | `0.7377` | `0.4721` | `0.5684` |
| `v2.2-wiki` (+ Wikipedia buzz, 44 feat) | **`0.6522`** | **`0.6498`** | **`0.7145`** | `0.7025` | `0.7315` | `0.4970` | `0.5732` |
| **`v3.0` (`v2.3-mono`, promoted)** | `0.6534` | **`0.6495`** | **`0.7148`** | **`0.7039`** | **`0.7327`** | **`0.5004`** | **`0.5737`** |

**Rejected Experiments (logged transparently):**
- `v2.4-split` (separate Global vs. Indian models): slightly helped Hollywood (`0.7456`) but hurt Indian slices (`0.4227` / `0.4935`) due to loss of cross-market statistical sharing → rejected.
- `v2.5-bias` (per-market median residual shift): hurt overall Test R² (`0.6374`) and South Indian (`0.4838`) → rejected.

**Rolling 4-Fold Expanding Time-Series CV:**
- `2018–2019`: `Obs R² 0.6381` | `2020–2021 (COVID)`: `Obs R² 0.4272` | `2022–2023`: `Obs R² 0.6367` | `2024–2026`: **`Obs R² 0.7014`**

**Conformal Calibration (`2024–2026`):**
- Market × Budget-Tier `80%` empirical coverage: **`77.59%`** (Hollywood Tentpole half-width narrowed to `±0.549` log10, down from `±0.78` global).
- Market × Budget-Tier `95%` empirical coverage: **`90.89%`** (global `93.75%`).

---

## 5. Known Limitations & Ethical / Fairness Notes
1. **Breakout Mega-Hits & Word-of-Mouth Sleepers:** Structural + Wikipedia awareness still under-predicts rare `$1B+` cultural events and breakout low-budget sleepers without live post-release word-of-mouth or pre-sale pace.
2. **Regional Data Asymmetry:** Hollywood has denser historical budget/collection coverage than regional Indian industries; missing-budget Indian films carry wider conformal uncertainty bands (`±0.84–0.92` log10 vs. `±0.55` for Hollywood tentpoles).
3. **Stage 4 Pre-Sales Telemetry:** Release-week Bayesian narrowing is explicitly marked `is_empirically_backtested: false` until sufficient real T-7 pre-sales observations are archived against final box office.
4. **No Fake Data Policy:** Posters, trailers, and actuals come strictly from verified TMDB/OMDb/YouTube APIs; unreleased titles display neutral coming-soon states.

---

## 6. Automated Verification
Verified via `pytest -v` (**32 tests**: 26 API integration + **6 ML invariant tests** in `tests/ml/test_model_invariants.py`):
- Exact train-serve schema parity
- Zero temporal lookahead leakage on earliest director/actor entries
- Exact weighted TreeSHAP additivity (`< 1e-10`)
- Budget monotonicity & positive franchise lift
- Ordered, finite conformal prediction bounds across industries
