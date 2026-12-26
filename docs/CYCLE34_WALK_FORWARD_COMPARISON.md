# Ciclo 34 — Comparação Estatística Unificada e Walk-Forward (TITAN VISION AI)

## Protocolo Rigoroso
- **Dataset:** 10 ativos XGlobal OTC, exclusivamente `dev < 43.586` (`DEV_CUTOFF_MS = 1797021420000`).
- **Holdout:** `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json` congelado e intocado (`SHA-256 = feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`).
- **Validação:** Purged Walk-Forward (4 folds, `purge = max(5, H)`, `embargo = 5`), normalização e calibração Platt estritamente in-fold.
- **Inferência:** Moving Block Bootstrap (`B = 500`, `L = 20`), `N_eff` ajustado por autocorrelação serial, e correção de múltiplas comparações (**Benjamini-Hochberg FDR** e **Bonferroni**) sobre os **30 modelos comparados** contra `H0: WR <= 50,0%` e `H0: WR <= 55,56%` (breakeven a payout 80% / custo 0%).

## Tabela Comparativa Unificada (M5 — Principais Famílias)

| Modelo | N | Cov (%) | WR (%) | IC 95% Boot | EV80 | Brier | AUC | N_eff | q_BH vs 50% | q_BH vs 55,56% |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| `B1_random_baseline_M5` | 57.645 | 100,00 | 49,76 | [49,36, 50,16] | -0,1043 | 0,25007 | 0,49599 | 57.042 | 0,9085 | 1,0000 |
| `B2_persistence_baseline_M5` | 57.645 | 100,00 | 50,12 | [49,71, 50,52] | -0,0978 | 0,25035 | 0,50124 | 56.060 | 0,9085 | 1,0000 |
| `B3_simple_rules_M5` | 57.645 | 100,00 | 49,87 | [49,48, 50,28] | -0,1024 | 0,25045 | 0,49869 | 56.260 | 0,9085 | 1,0000 |
| `B4_core_features_M5` | 57.645 | 100,00 | 50,00 | [49,59, 50,42] | -0,1000 | 0,25045 | 0,50111 | 56.631 | 0,9085 | 1,0000 |
| `C29_best_horizon_M5_H3` | 57.751 | 100,00 | 50,02 | [49,46, 50,64] | -0,0997 | 0,25121 | 0,49962 | 28.719 | 0,9085 | 1,0000 |
| `C29_barrier_M5_H3` | 37.468 | 100,00 | 49,62 | [48,94, 50,25] | -0,1069 | 0,25165 | 0,49633 | 19.540 | 0,9085 | 1,0000 |
| `C30_new_causal_features_M5` | 57.645 | 100,00 | 50,22 | [49,83, 50,60] | -0,0960 | 0,25043 | 0,50207 | 56.599 | 0,9085 | 1,0000 |
| `C31_regime_certain_filter_M5` | 29.497 | 51,17 | 50,36 | [49,76, 50,93] | -0,0936 | 0,25036 | 0,50331 | 29.097 | 0,9085 | 1,0000 |
| `C32_2_reversal_M5_strict` | 623 | 1,08 | 52,81 | [49,12, 56,91] | -0,0494 | 0,25063 | 0,53126 | 572 | 0,9085 | 1,0000 |
| `C32_5_compression_expansion_M5_strict` | 894 | 1,55 | 51,34 | [48,55, 54,59] | -0,0758 | 0,25565 | 0,51902 | 746 | 0,9085 | 1,0000 |
| `C32_4_false_breakout_M5_strict` | 1.522 | 2,64 | 51,05 | [48,35, 53,06] | -0,0811 | 0,25731 | 0,51089 | 1.301 | 0,9085 | 1,0000 |
| `C33_global_M5` | 57.645 | 100,00 | 49,82 | [49,43, 50,24] | -0,1032 | 0,25020 | 0,49601 | 55.922 | 0,9085 | 1,0000 |
| `C33_hierarchical_shrinkage_M5` | 57.645 | 100,00 | 49,84 | [49,45, 50,25] | -0,1029 | 0,25213 | 0,49572 | 56.464 | 0,9085 | 1,0000 |

## Sensibilidade a Payout e Custos (Melhor Modelo com N >= 100: `C32_2_reversal_M5_strict`, WR = 52,81%)
Em **0 de 9 cenários** (`payout in {0,75, 0,80, 0,85}` × `cost in {0%, 1%, 2%}`) o EV foi positivo: mesmo no cenário mais favorável (`payout = 85%`, `custo = 0%`, breakeven `54,05%`), o EV permaneceu negativo em `-0,02303` (e `-0,04944` a payout `80%` / custo `0%`).

## Conclusão do Ciclo 34
Após controle de múltiplas comparações (Benjamini-Hochberg FDR e Bonferroni), **0 de 30 modelos** apresentou significância estatística sequer acima de `50,0%` (`q_BH >= 0,9085`), e **0 de 30** se aproximou do breakeven de `55,56%` (`q_BH = 1,0000`).
