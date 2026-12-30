# CineMetrics — Formal Error Analysis Report (v2.0-baseline)

**Generated:** 2026-12-30 17:42 UTC  
**Validation Set (`2022–2023`):** `n=825` | R² `0.6072` | RMSE `0.6627` | Observed-budget R² `0.6401`  
**Out-of-Time Test Set (`2024–2026`):** `n=1,361` | R² `0.6386` | RMSE `0.7257` | Median Factor Error `3.02×` | Within 2× `30.6%`  

> **Bias sign convention:** `Mean Bias = mean(log10(actual) - log10(pred))`. **Positive** = model systematically **under-predicts**; **Negative** = model systematically **over-predicts**.

## 1. Error Breakdown by Industry (`2024–2026` Test)

| Slice | n | R² | RMSE (log10) | MAE (log10) | SMAPE (%) | Median Factor Err | Within 2× (%) | Mean Bias (y−ŷ) |
|---|---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **ALL Test (2024–2026)** | 1361 | `0.6386` | `0.7257` | `0.5755` | `99.6%` | `3.02×` | `30.6%` | `-0.201` |
| **Hollywood** | 111 | `0.7112` | `0.4364` | `0.3529` | `71.4%` | `2.16×` | `45.0%` | `+0.011` |
| **Bollywood** | 222 | `0.2665` | `1.0254` | `0.8563` | `127.2%` | `6.15×` | `23.0%` | `-0.546` |
| **Tollywood** | 293 | `0.5269` | `0.6567` | `0.5377` | `97.3%` | `2.89×` | `31.4%` | `-0.145` |
| **Kollywood** | 279 | `0.5288` | `0.6702` | `0.5537` | `99.9%` | `3.40×` | `29.4%` | `-0.173` |
| **Mollywood** | 226 | `0.4595` | `0.6878` | `0.5572` | `99.2%` | `2.90×` | `28.8%` | `-0.013` |
| **Sandalwood** | 213 | `0.2344` | `0.6326` | `0.4830` | `88.0%` | `2.80×` | `32.9%` | `-0.251` |
| **International** | 17 | `0.0410` | `1.0432` | `0.7775` | `109.5%` | `5.03×` | `35.3%` | `-0.347` |

## 2. Error Breakdown by Budget Availability (`2024–2026` Test)

| Slice | n | R² | RMSE (log10) | MAE (log10) | SMAPE (%) | Median Factor Err | Within 2× (%) | Mean Bias (y−ŷ) |
|---|---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Observed Budget (ALL)** | 212 | `0.6857` | `0.6023` | `0.4526` | `82.2%` | `2.25×` | `42.5%` | `-0.088` |
| **Imputed Budget (ALL)** | 1149 | `0.2784` | `0.7463` | `0.5982` | `102.8%` | `3.22×` | `28.4%` | `-0.222` |
| **Hollywood (Observed)** | 103 | `0.6652` | `0.4381` | `0.3573` | `72.4%` | `2.24×` | `42.7%` | `-0.004` |
| **Bollywood (Observed)** | 46 | `0.4457` | `0.7174` | `0.5309` | `89.7%` | `2.46×` | `41.3%` | `-0.125` |
| **Bollywood (Imputed)** | 176 | `-0.1275` | `1.0917` | `0.9413` | `137.0%` | `8.18×` | `18.2%` | `-0.656` |
| **South Indian (Observed)** | 63 | `0.5670` | `0.7289` | `0.5512` | `92.6%` | `2.21×` | `42.9%` | `-0.199` |
| **South Indian (Imputed)** | 948 | `0.3645` | `0.6579` | `0.5338` | `96.7%` | `2.96×` | `29.7%` | `-0.142` |

## 3. Error Breakdown by Revenue Tier (Diagnosing Mega-Hit Under-Prediction)

| Slice | n | R² | RMSE (log10) | MAE (log10) | SMAPE (%) | Median Factor Err | Within 2× (%) | Mean Bias (y−ŷ) |
|---|---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Micro (< $0.5M)** | 916 | `-1.8379` | `0.7297` | `0.5829` | `101.0%` | `3.12×` | `28.5%` | `-0.479` |
| **Small ($0.5M – $10M)** | 274 | `-3.2135` | `0.7473` | `0.6076` | `104.2%` | `3.42×` | `31.4%` | `+0.400` |
| **Mid ($10M – $100M)** | 125 | `-5.9232` | `0.7052` | `0.5291` | `91.0%` | `2.54×` | `36.0%` | `+0.339` |
| **Tentpole ($100M – $500M)** | 33 | `-2.1320` | `0.4022` | `0.2972` | `59.8%` | `1.77×` | `57.6%` | `+0.200` |
| **Mega-Hit (>= $500M)** | 13 | `-16.8110` | `0.8145` | `0.5342` | `85.7%` | `2.47×` | `38.5%` | `+0.534` |

## 4. Jensen's Inequality / Multiplicative Bias Diagnostic

- **Val (`2022–2023`) clipped smearing factor** `mean(10^(y-ŷ))`: **`2.873×`**
- **Test (`2024–2026`) clipped smearing factor** `mean(10^(y-ŷ))`: **`2.480×`**

## 5. Top 12 Largest Residuals (`2024–2026` Test)

| Title | Industry | Year | Budget Imputed? | Actual USD | Pred USD | |log10 Err| |
|---|---|:---:|:---:|---:|---:|:---:|
| Tarka | Sandalwood | 2025 | Yes | $0.01M | $10.96M | `2.99` |
| Demon Slayer: Kimetsu no Yaiba Infinity Castle | International | 2025 | Yes | $729.42M | $1.95M | `2.57` |
| Su From So | Sandalwood | 2025 | Yes | $13.86M | $0.07M | `2.33` |
| Aayante Randam Moshanam (ARM) | Mollywood | 2024 | Yes | $12.85M | $0.06M | `2.31` |
| Pushtaini | Bollywood | 2024 | Yes | $0.01M | $1.91M | `2.25` |
| Delhi Bus | Bollywood | 2024 | Yes | $0.01M | $1.57M | `2.12` |
| Love Karu Yaaa Shaadi | Bollywood | 2025 | No | $0.02M | $2.11M | `2.04` |
| 5th September | Bollywood | 2025 | Yes | $0.01M | $1.34M | `2.03` |
| Love Is Forever | Bollywood | 2025 | Yes | $0.01M | $1.05M | `2.01` |
| 6 9 5 | Bollywood | 2024 | Yes | $0.01M | $1.11M | `2.01` |
| Agra (2025) | Bollywood | 2025 | Yes | $0.02M | $1.61M | `1.98` |
| Maria | Kollywood | 2025 | Yes | $0.01M | $0.94M | `1.92` |

## 6. Actionable Hypotheses Driving Phases 2–5

1. **Mega-Hit Under-Prediction (`>= $500M`):** Strongly positive mean bias confirms `log10` RMSE + lack of pre-release buzz caps breakout hits (*Inside Out 2*, *Zootopia 2*, *Oppenheimer*). Addressed in **Phase 3 (Wikipedia Pre-Release Buzz)** + **Phase 4 (Duan Smearing / Asymmetric Correction)**.
2. **Missing-Budget Penalty (Bollywood/South Indian):** Imputed-budget films show substantially higher RMSE than observed-budget films. Addressed in **Phase 2 (verified Indian budgets + `num_languages` + `studio_tier` + `opening_theater_count` + franchise predecessor backfill)**.
3. **Heteroscedasticity Across Tiers:** Micro-indies (`< $0.5M`) and tentpoles (`$100M+`) have very different residual spreads. Addressed in **Phase 5 (Market × Budget-Tier Conformal Calibration)**.
