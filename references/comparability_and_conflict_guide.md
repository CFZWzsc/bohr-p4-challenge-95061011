# Six-Axis Comparability & Root-Cause Conflict Attribution Guide

## 1. Three-Tier Pairwise Comparability Verdicts

Before any cross-paper quantitative range, delta, or pooled synthesis is stated, every study pair `(doc_a, doc_b)` is evaluated across six axes (`task`, `metric`, `unit`, `material`, `pollutant`, `budget`) and assigned one of three explicit verdicts:

1. **`directly_comparable`**: All six axes match directly; controlled quantitative comparison or subgroup pooling is permitted.
2. **`conditionally_comparable_after_normalization`**: Core task, material family, pollutant/target, and metric align, and differing units belong to the same physical dimension (e.g., `s^-1` vs `min^-1`, `mS/cm` vs `S/cm`) or an auxiliary parameter requires explicit normalization; the exact conversion formula or caveat MUST be stated in `normalization_applied_or_refused`.
3. **`non_comparable_apples_to_oranges`**: Hard divergence on any core axis (different dyes/analytes, different base catalysts or crystal phases, incommensurable unit dimensions such as `%` removal vs `min^-1` or `mA/cm2`, divergent operating budgets, or asymmetric unreported core parameters). Quantitative pooling is strictly refused and both studies remain reported side by side.

## 2. Six-Axis Audit Checklist

- **`task`**: Reaction pathway, assay objective, or benchmark problem definition.
- **`metric`**: Exact KPI formula and aggregation (e.g., endpoint `%` removal, Faradaic efficiency, pseudo-first-order `k_app`, partial current density, ionic conductivity).
- **`unit`**: Physical unit dimension family and denominator basis (`percent`, `rate_first_order`, `current_density`, `ionic_conductivity`, `area_impedance`, `specific_capacity`, `adsorption_capacity`, `classification_score`, `error_metric`).
- **`material`**: Catalyst scaffold, crystal phase (`anatase` vs `mesoporous` vs `rutile`), electrode composition, or base system.
- **`pollutant`**: Exact target contaminant, dye, chemical product, or benchmark dataset after alias normalization.
- **`budget`**: Catalyst loading, initial concentration, electrolyte, applied potential, illumination spectrum/power, temperature, duration, or replicate count.

## 3. Five-Class Root-Cause Conflict Attribution

Every pairwise discrepancy records its `driving_axes`, `condition_deltas`, dual-sided verbatim quotes, and one category:
- `metric_unit_incommensurability`
- `sample_material_heterogeneity`
- `methodological_condition_gap`
- `unreported_parameter_confounding`
- `unresolved_empirical_contradiction`
- `aligned_within_comparable_axes`
