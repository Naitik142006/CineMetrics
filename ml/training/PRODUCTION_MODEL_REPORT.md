# CineMetrics — Production Machine Learning Model Evaluation Report

**Generated:** 2026-12-28 UTC  
**Features:** 28 (22 numerical + 6 categorical) — per-entity temporally isolated talent history + industry familiarity  
**Splits:** Train (`<= 2013`): **7,782** | Val (`2014–2016`): **651** | Out-of-Time Test (`>= 2017`): **605**

---

## 1. Out-of-Time Test Set Leaderboard (`>= 2017` Holdout, 605 films)

| Model Architecture | Previous Test RMSE / R² | Retrained Test RMSE (Log10) | Retrained Test R² | Test SMAPE (%) | Status |
|---|:---:|:---:|:---:|:---:|:---:|
| **LightGBM Regressor** | `0.7642` / `0.4764` | **`0.7428`** | **`0.5053`** | **`97.43%`** | Blend weight `0.731` |
| **Stacked Ensemble (Serving)** | `0.7668` / `0.4728` | **`0.7442`** | **`0.5035`** | **`98.91%`** | Production Serving |
| **XGBoost Regressor** | `0.7862` / `0.4458` | `0.7654` | `0.4748` | `100.72%` | Blend weight `0.000` |
| **CatBoost Regressor** | `0.7850` / `0.4475` | `0.7693` | `0.4694` | `104.75%` | Blend weight `0.269` |

*(Baseline reference from Phase 6: Naive Mean `RMSE 1.0652 / R² -0.0172`, Simple OLS `RMSE 0.9706 / R² 0.1554`, Ridge `RMSE 0.8928 / R² 0.2854`, Random Forest `RMSE 0.7743 / R² 0.4625`.)*

---

## 2. Conformal Prediction Uncertainty Calibration (Stacked Ensemble)

| Target Confidence Level | Empirical Test Coverage (PICP) | Previous Coverage |
|:---:|:---:|:---:|
| **80% Prediction Interval** | **`74.55%`** | `74.38%` |
| **95% Prediction Interval** | **`94.21%`** | `93.39%` |

---

## 3. CatBoost Top 10 Feature Importance (After Fixing Per-Entity Temporal Isolation)

| Rank | Feature Identifier | Relative Importance (%) |
|:---:|---|:---:|
| 1 | `log_budget` | `30.09%` |
| 2 | `director_prior_avg_real_gross` | **`11.95%`** *(up from `3.28%`!)* |
| 3 | `budget_tier` | `7.21%` |
| 4 | `lead_actor_prior_avg_real_gross` | **`6.84%`** *(up from `<2.8%`!)* |
| 5 | `director` | `6.77%` |
| 6 | `genre_count` | `4.78%` |
| 7 | `primary_genre` | `4.30%` |
| 8 | `studio_prior_movies` | `4.27%` |
| 9 | `runtime_minutes_clean` | `4.17%` |
| 10 | `lead_actor` | `3.67%` |

---

## 4. Counterfactual & Cross-Market Sanity Verification

- **Bollywood (`$18M`, Hindi):** Local stars (**Ajay Devgn `$60.7M`**, **Shah Rukh Khan `$55.1M`**) out-predict Hollywood outsiders (**Tom Cruise `$48.2M`**, **Robert Downey Jr. `$47.0M`**) when `lead_actor_industry_familiarity = 0.0`.
- **Hollywood (`$180M`, English):** Local stars (**Tom Cruise `$627.5M`**, **Robert Downey Jr. `$518.3M`**) out-predict Indian outsiders (**Prabhas `$456.4M`**, **Shah Rukh Khan `$454.3M`**).
- **Budget Monotonicity (Hollywood Action):** `$10M → $96.8M`, `$50M → $268.6M`, `$150M → $484.5M`, `$250M → $735.9M`.
- **Seasonality (Hollywood Action, `$100M`):** Feb `$234.2M` < Dec `$364.7M` < Jul `$409.0M`.
- **Weighted CatBoost + LightGBM TreeSHAP Additivity:** Verified to machine precision (`8.88e-16` to `1.07e-14`).

---

## 5. Known Historical Data Note
The historical `test_v1` (`>= 2017`) holdout contains Hollywood releases (`605/605`) because raw Bollywood entries in the upstream Kaggle dataset lacked `release_year` and were mapped into `train_v1`. Acquiring dated historical Indian box-office rows remains the highest-leverage data improvement for future retraining.
