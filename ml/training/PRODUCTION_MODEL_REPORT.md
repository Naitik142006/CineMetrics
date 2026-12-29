# CineMetrics — Production Machine Learning Model Evaluation Report (v2)

**Generated:** 2026-12-29 18:56 UTC  
**Silver Lakehouse v2:** **21,056** verified movies (**19,711** dated w/ revenue `> $10k`, zero synthetic datasets)  
**Features:** **36** (29 numerical + 7 categorical) — per-entity temporally isolated talent history, industry familiarity, top-3 cast equity, true franchise momentum, ±7d competition clash density, festival calendar, MPAA/CBFC certification, and `budget_is_imputed`  
**Splits:** Train (`<= 2021`): **17,502** | Val (`2022–2023`): **825** | Out-of-Time Test (`2024–2026`): **1,361** *(all major industries represented in every split)*

---

## 1. Out-of-Time Model Leaderboard (`2024–2026` Holdout & `2022–2023` Validation)

| Model | Val RMSE (`2022-23`) | Val R² | Test RMSE (`2024-26`) | Test R² | Test SMAPE (%) | Serve Weight |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **Stacked Ensemble (Serving)** | `0.6627` | `0.6072` | **`0.7257`** | **`0.6386`** | `99.62%` | **Serving** |
| **CatBoost Regressor** | `0.6757` | `0.5917` | `0.7308` | `0.6336` | `99.91%` | `0.294` |
| **LightGBM Regressor** | `0.6650` | `0.6045` | `0.7319` | `0.6325` | `100.06%` | `0.706` |
| **XGBoost Regressor** | `0.6728` | `0.5952` | `0.7478` | `0.6163` | `101.80%` | `0.000` |

---

## 2. Per-Industry Out-of-Time Accuracy (`2024–2026` Test Holdout)

| Slice | n | RMSE (Log10) | R² | SMAPE (%) |
|---|---:|:---:|:---:|:---:|
| **ALL Test (2024-2026)** | 1361 | `0.7257` | `0.6386` | `99.62%` |
| **Observed Budget (2024-2026)** | 212 | `0.6023` | `0.6857` | `82.18%` |
| **Hollywood (2024-2026)** | 111 | `0.4364` | `0.7112` | `71.43%` |
| **Hollywood Observed Budget** | 103 | `0.4381` | `0.6652` | `72.42%` |
| **Bollywood (2024-2026)** | 222 | `1.0254` | `0.2665` | `127.20%` |
| **Bollywood Observed Budget** | 46 | `0.7174` | `0.4457` | `89.71%` |
| **South Indian (2024-2026)** | 1011 | `0.6625` | `0.4941` | `96.49%` |
| **South Indian Observed Budget** | 63 | `0.7289` | `0.5670` | `92.65%` |

### Out-of-Time Mainstream Theatrical Slice (`revenue >= $0.5M`, `2024–2026`)

| Slice | n | RMSE (Log10) | R² | SMAPE (%) |
|---|---:|:---:|:---:|:---:|
| **Bollywood (`>= $0.5M`)** | 96 | `0.5915` | `0.0641` | `83.46%` |
| **South Indian (`>= $0.5M`)** | 229 | `0.8546` | `-1.4986` | `115.88%` |
| **ALL Mainstream (`>= $0.5M`)** | 445 | `0.7176` | `0.1805` | `96.68%` |

### Validation Recovery-Era Accuracy (`2022–2023`)

| Slice | n | RMSE (Log10) | R² | SMAPE (%) |
|---|---:|:---:|:---:|:---:|
| **ALL Val (2022-2023)** | 825 | `0.6627` | `0.6072` | `89.87%` |
| **Observed Budget (2022-2023)** | 378 | `0.5929` | `0.6401` | `77.61%` |
| **Hollywood (2022-2023)** | 301 | `0.6812` | `0.6689` | `86.75%` |
| **Bollywood (2022-2023)** | 114 | `0.6306` | `0.4825` | `91.52%` |
| **South Indian (2022-2023)** | 225 | `0.6246` | `0.3224` | `89.24%` |

---

## 3. Conformal Uncertainty Calibration (Stacked Ensemble)

- **80% Interval Empirical Test Coverage:** `75.75%`
- **95% Interval Empirical Test Coverage:** `93.24%`

---

## 4. Top 15 CatBoost Feature Importances

| Rank | Feature | Importance (%) |
|:---:|---|:---:|
| 1 | `log_budget` | `25.27%` |
| 2 | `budget_is_imputed` | `13.59%` |
| 3 | `director_prior_avg_real_gross` | `8.37%` |
| 4 | `director` | `7.52%` |
| 5 | `is_sequel_or_franchise` | `5.97%` |
| 6 | `runtime_minutes_clean` | `4.91%` |
| 7 | `certification_clean` | `3.41%` |
| 8 | `studio_prior_movies` | `3.40%` |
| 9 | `cast_top3_prior_avg_real_gross` | `3.00%` |
| 10 | `clash_count_14d` | `2.72%` |
| 11 | `industry` | `2.29%` |
| 12 | `language_clean` | `2.14%` |
| 13 | `primary_genre` | `2.09%` |
| 14 | `lead_actor` | `2.01%` |
| 15 | `clash_budget_log_14d` | `1.84%` |
