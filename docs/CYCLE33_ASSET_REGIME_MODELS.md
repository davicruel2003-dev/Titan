# Ciclo 33 — Modelos Especializados por Ativo, Regime e Hierárquico (TITAN VISION AI)

## Objetivo
Investigar se existem diferenças consistentes entre os 10 ativos XGlobal OTC e comparar 6 estruturas de granularidade em M5 (Purged Walk-Forward 4 folds, `dev < 43.586`, exigência mínima `min_n = 100` por célula e regularização L2):
1. **Global** (1 modelo pooled nos 10 ativos)
2. **Por Ativo** (10 modelos independentes)
3. **Por Timeframe** (M1, M5, M15 separados)
4. **Por Regime** (modelos pooled por regime primário)
5. **Por Ativo x Regime** (células individuais com guarda `min_n = 100`)
6. **Hierárquico com Shrinkage** (combinação empírico-Bayesiana em log-odds: `w = n_cell / (n_cell + 500)` entre célula e global)

## Comparação Empírica em M5 (`dev < 43.586`, 57.645 barras OOS)

| Estrutura | Elegível N | Elegível WR (%) | IC 95% Boot | Elegível EV80 | Brier | AUC | Estrito >=55,56% N (Cov%) | Estrito WR (%) | Estrito EV80 |
|---|---:|---:|---|---:|---:|---:|---|---:|---:|
| `1_global` | 57.645 | 49,82 | [49,43, 50,24] | -0,1032 | 0,25020 | 0,49601 | 8 (0,01%) | 62,50* | +0,1250* |
| `2_per_asset` | 57.645 | 49,92 | [49,53, 50,32] | -0,1014 | 0,25116 | 0,49916 | 5.305 (9,20%) | 49,97 | -0,1005 |
| `4_per_regime` | 57.645 | 50,06 | [49,70, 50,46] | -0,0989 | 0,25077 | 0,49904 | 2.332 (4,05%) | 50,17 | -0,0969 |
| `5_per_asset_regime` | 56.797 | 49,94 | [49,55, 50,31] | -0,1011 | 0,25544 | 0,49557 | 21.495 (37,29%) | 49,01 | -0,1178 |
| `6_hierarchical_shrinkage` | 57.645 | 49,84 | [49,45, 50,25] | -0,1029 | 0,25213 | 0,49572 | 10.272 (17,82%) | 49,37 | -0,1114 |

*Nota sobre `1_global strict`: apenas `N = 8` operações em `57.645` barras (`0,0139%` de cobertura; 5/8 acertos), puro ruído amostral estatisticamente inútil e rejeitado pelos critérios de amostra mínima e cobertura.*

## Conclusão do Ciclo 33
Fragmentar em `5_per_asset_regime` aumentou visivelmente a variância/sobreajuste (pior Brier: `0,25544` e pior WR estrito: `49,01%`). O `6_hierarchical_shrinkage` conteve parte dessa variância (`Brier 0,25213`), mas **nenhuma das 6 estruturas revelou vantagem preditiva reproduzível** acima de `55,56%`.
