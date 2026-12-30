# CineMetrics — Controlled ML Experiment & Ablation Log

Every change is evaluated on the **exact same out-of-time `2024–2026` holdout** (`n=1,361`, `212` observed-budget films). Promotion decision is made strictly on **Validation (`2022–2023`) RMSE + domain invariants** (no test-set peeking!).

| Exp ID | Phase | Change / Hypothesis | Feat | Val RMSE | Test R² | Test RMSE | Obs R² | Holly R² | Bolly Obs R² | South Obs R² | w/in 2× (Obs) | Kept? |
|---|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **v2.0-ref** | Phase 1 | Clean v2 baseline (36 features, CB+LGB blend) | 36 | `0.6711` | `0.6337` | `0.7307` | `0.6870` | `0.7128` | `0.4544` | `0.5606` | `42.9%` | Logged |
| **v2.1-p2** | Phase 2 | + num_languages, studio_tier, franchise_last_gross, gap | 40 | `0.6621` | `0.6423` | `0.7220` | `0.6982` | `0.7377` | `0.4721` | `0.5684` | `51.4%` | Logged |
| **v2.2-wiki** | Phase 3 | + Pre-release Wikipedia T-30/T-7 views & momentum | 44 | `0.6522` | `0.6498` | `0.7145` | `0.7025` | `0.7315` | `0.4970` | `0.5732` | `48.6%` | Logged |
| **v2.3-mono** | Phase 4 | + Monotonic constraints (budget, familiarity, wiki) | 44 | `0.6534` | `0.6495` | `0.7148` | `0.7039` | `0.7327` | `0.5004` | `0.5737` | `48.6%` | **PROMOTED (v3.0)** |
| **v2.4-split** | Phase 4 | Specialized Global vs Indian Cinema sub-models | 44 | `0.6643` | `0.5905` | `0.7726` | `0.6671` | `0.7456` | `0.4227` | `0.4935` | `48.1%` | Logged |
| **v2.5-bias** | Phase 4 | + Per-market median residual bias shift (v2.3-mono) | 44 | `0.6343` | `0.6374` | `0.7270` | `0.6852` | `0.7258` | `0.5579` | `0.4838` | `44.3%` | Logged |
