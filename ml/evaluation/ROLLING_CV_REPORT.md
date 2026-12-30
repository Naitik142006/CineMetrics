# CineMetrics — Rolling 4-Fold Expanding Time-Series Cross-Validation Report

**Evaluated Feature Set:** `v2.3-mono` (`44` features)

| Fold (Test Window) | Train Size | Test Size | Test R² (ALL) | Test RMSE (log10) | Obs-Budget R² |
|---|---:|---:|:---:|:---:|:---:|
| **2018–2019** | 15,332 | 1,216 | `0.6153` | `0.6894` | `0.6381` |
| **2020–2021** | 16,548 | 954 | `0.3579` | `0.9591` | `0.4272` |
| **2022–2023** | 17,502 | 825 | `0.5995` | `0.6692` | `0.6367` |
| **2024–2026** | 18,327 | 1,361 | `0.6169` | `0.7473` | `0.7014` |

## Phase 5 — Market × Budget-Tier Conformal Calibration

- **Global Split Conformal (`2024–2026` test):** 80% → `76.05%` | 95% → `93.75%`
- **Market × Budget-Tier Conformal (`2024–2026` test):** 80% → **`77.59%`** | 95% → **`90.89%`**

| Market × Tier Bucket | n (Val) | q80 (log10 ±) | q95 (log10 ±) |
|---|---:|:---:|:---:|
| `Bollywood__Low_Micro` | 103 | `±0.916` | `±1.333` |
| `Hollywood__High_Tentpole` | 65 | `±0.549` | `±2.361` |
| `Hollywood__Low_Micro` | 73 | `±0.921` | `±1.539` |
| `Hollywood__Mid` | 163 | `±0.822` | `±1.417` |
| `International__Low_Micro` | 171 | `±0.920` | `±1.588` |
| `SouthIndian__Low_Micro` | 218 | `±0.838` | `±1.144` |
