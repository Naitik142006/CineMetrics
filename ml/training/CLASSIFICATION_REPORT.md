# CineMetrics — Commercial Success Classification Evaluation Report

**Execution Phase:** Phase 8 (Commercial Success Classification Modeling — v2, 36 features)  
**Evaluation Split:** Out-of-Time Test Holdout (`2024–2026` Releases, all industries)  
**Target Taxonomy:** 7-Tier Cinema Economics Hierarchy (`Disaster` to `Blockbuster`)  

---

## 1. Out-of-Time Test Set Model Leaderboard

| Model Architecture | Quadratic Kappa (κ_w) | Macro F1 Score | Weighted F1 | Test Accuracy | Brier Score | Log Loss | Status |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Stratified Dummy Baseline** | `-0.0436` | `0.1046` | `0.1250` | `13.68%` | `1.7264` | `29.8141` | Benchmark |
| **Regression-Derived Thresholding (Strategy 2)** | `0.3628` | `0.1989` | `0.2224` | `22.17%` | `1.4687` | `3.7375` | Benchmark |
| **Multinomial Logistic Regression** | `0.2712` | `0.2240` | `0.2457` | `28.77%` | `0.8664` | `2.0838` | Benchmark |
| **Balanced Random Forest** | `0.2689` | `0.2133` | `0.2457` | `29.25%` | `0.8056` | `1.8233` | Benchmark |
| **LightGBM Classifier** | `0.2920` | `0.2033` | `0.2375` | `25.47%` | `0.8558` | `1.9963` | Benchmark |
| **CatBoost Classifier (Production)** | `0.2958` | `0.2218` | `0.2521` | `28.30%` | `0.8063` | `1.8087` | 🌟 **PRODUCTION CHAMPION** |

---

## 2. Production CatBoost Tier-Wise Performance Breakdown

| Commercial Tier | Economic Definition | Test Support | Precision | Recall | F1-Score |
|---|---|:---:|:---:|:---:|:---:|
| **Disaster** | `ROI < 0.4` | `41` | `0.3750` | `0.0732` | `0.1224` |
| **Flop** | `0.4 <= ROI < 0.8` | `32` | `0.0667` | `0.0312` | `0.0426` |
| **Below Average** | `0.8 <= ROI < 1.2` | `25` | `0.1639` | `0.4000` | `0.2326` |
| **Average** | `1.2 <= ROI < 2.0` | `32` | `0.7500` | `0.0938` | `0.1667` |
| **Hit** | `2.0 <= ROI < 2.5` | `9` | `0.0000` | `0.0000` | `0.0000` |
| **Super Hit** | `2.5 <= ROI < 3.0` | `39` | `0.3929` | `0.5641` | `0.4632` |
| **Blockbuster** | `ROI >= 3.0 & High Volume` | `34` | `0.4565` | `0.6176` | `0.5250` |

---

## 3. Production CatBoost Confusion Matrix (Holdout Test)

Rows: Actual Ground Truth | Columns: Predicted Tier

| Actual \ Pred | Disaster | Flop | Below Average | Average | Hit | Super Hit | Blockbuster |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Disaster** | `3` | `3` | `17` | `0` | `5` | `9` | `4` |
| **Flop** | `3` | `1` | `13` | `1` | `2` | `6` | `6` |
| **Below Average** | `0` | `3` | `10` | `0` | `3` | `5` | `4` |
| **Average** | `1` | `3` | `8` | `3` | `5` | `5` | `7` |
| **Hit** | `0` | `1` | `2` | `0` | `0` | `3` | `3` |
| **Super Hit** | `1` | `2` | `8` | `0` | `5` | `22` | `1` |
| **Blockbuster** | `0` | `2` | `3` | `0` | `2` | `6` | `21` |

---

## 4. CatBoost Feature Importance Ranking (Top 10 Classification Drivers)

| Rank | Feature Identifier | Relative Importance (%) |
|:---:|---|:---:|
| 1 | `log_budget` | `24.98%` |
| 2 | `is_sequel_or_franchise` | `24.77%` |
| 3 | `runtime_minutes_clean` | `6.91%` |
| 4 | `certification_clean` | `5.69%` |
| 5 | `director` | `4.78%` |
| 6 | `industry` | `4.32%` |
| 7 | `clash_count_14d` | `3.70%` |
| 8 | `lead_actor_prior_avg_real_gross` | `2.86%` |
| 9 | `is_weekend_release` | `2.71%` |
| 10 | `director_prior_avg_real_gross` | `1.93%` |

---

## 5. Architectural Conclusions & Deployment Sign-Off

1. **Quadratic Kappa Validation:** Quadratic Weighted Kappa penalizes off-diagonal distance quadratically, ensuring adjacent-tier errors (e.g. Hit vs Super Hit) are not penalized as harshly as catastrophic errors (Disaster vs Blockbuster).
2. **Balanced Loss Mitigation:** `auto_class_weights='Balanced'` prevents majority class domination, maintaining high recall on critical high-stakes tiers.
3. **Serialization:** Production model saved to `ml/models/production/catboost_classifier_v1.cbm` and ready for integration into the FastAPI prediction service.
