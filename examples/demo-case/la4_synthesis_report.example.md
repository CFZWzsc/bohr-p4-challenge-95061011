# Cross-Paper Comparability & Conflict Synthesis (Synthetic CO2RR Demo)

## 1. Executive Verdict
Across the three synthetic electrochemical CO2 reduction studies, only `CO2-CU-CUBE` and `CO2-CU-OD` satisfy all six comparability axes (`directly_comparable`). Under matched 0.1 M KHCO3, -1.0 V vs RHE, and 60 min testing (`n = 3`), oxide-derived Cu raises C2H4 Faradaic efficiency from `48.2%` to `56.4%` (+8.2 percentage points). `CO2-AG-KOH` is `non_comparable_apples_to_oranges` and is retained separately without quantitative pooling.

## 2. Six-Axis Comparability Audit Matrix

| Pair | Verdict | Driving Divergent Axes | Pooling Permitted | Normalization / Refusal Rule |
|---|---|---|---|---|
| `CO2-CU-CUBE` vs `CO2-CU-OD` | `directly_comparable` | none | Yes | Identical reaction, KPI (`FE %`), catalyst family (Cu), product (C2H4), and budget |
| `CO2-CU-CUBE` vs `CO2-AG-KOH` | `non_comparable_apples_to_oranges` | `metric`, `unit`, `material`, `pollutant`, `budget` | No (refused) | Cannot convert `%` FE (C2H4) to `mA/cm2` partial current density (CO) across distinct catalysts/electrolytes |
| `CO2-CU-OD` vs `CO2-AG-KOH` | `non_comparable_apples_to_oranges` | `metric`, `unit`, `material`, `pollutant`, `budget` | No (refused) | Same 5-axis incommensurability; retained separately |

## 3. Seven-Field Side-by-Side Matrix
- **`CO2-CU-CUBE`**: Cu-nanocube (`p002`), target `CO2-to-C2H4` (`p002`), `n = 3` (`p002`), `48.2%` FE (`p003`), limitation: 24 h reconstruction (`p003`).
- **`CO2-CU-OD`**: Oxide-derived Cu (`p002`), target `CO2-to-C2H4` (`p002`), `n = 3` (`p002`), `56.4%` FE (`p003`), limitation: carbonate salt precipitation (`p003`).
- **`CO2-AG-KOH`**: Ag nanoparticle (`p002`), target `CO2-to-CO` (`p002`), replicate count `not_reported (null)` (`p002`), `91.5 mA/cm2` (`p003`), stability duration `not_reported (null)` (`p003`).

## 4. Non-Comparability Guardrail & Evidence Gaps
Quantitative pooling between Cu ethylene studies and the alkaline Ag CO flow-cell study is explicitly blocked. Omitted parameters in `CO2-AG-KOH` (`replicate_count`, `stability_duration`) remain `not_reported` (`null`) without imputation.
