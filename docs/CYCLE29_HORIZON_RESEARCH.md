# Ciclo 29 — Pesquisa Multi-Horizonte (TITAN VISION AI)

## Objetivo
Investigar se a ausência de vantagem preditiva em previsões de 1 barra nos 10 ativos XGlobal OTC (`dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`, holdout congelado e intocado) é consequência do horizonte escolhido, avaliando separadamente:
- **M1:** `H = 1, 2, 3, 5` barras
- **M5:** `H = 1, 2, 3, 6` barras
- **M15:** `H = 1, 2, 3, 4` barras

## Implementação Estritamente Causal
- Módulo: `backend/app/horizon_research.py`
- Funções: `build_multi_horizon_labels()`, `compute_causal_entry_volatility()`, `summarize_horizon_dataset()`.
- Garantias:
  - Alinhamento temporal exato: `expiry_time_ms[t] = open_time_ms[t] + (H + 1) * bar_ms` e exigência de contiguidade perfeita (`dt == bar_ms`) em todo o span `t..t+H`.
  - Volatilidade de entrada `entry_vol[t]` calculada estritamente com barras fechadas `<= t`.
  - Colisão dupla na mesma barra nas barreiras marcada explicitamente como `BARRIER_AMBIGUOUS = 2`.
  - Resultados de horizontes diferentes nunca são misturados; validação via Purged Walk-Forward (4 folds, `purge = max(5, H)`, `embargo = 5`).

## Resultados Empíricos Reproduzíveis (`dev < 43.586`, 10 ativos XGlobal OTC)

| TF | H | N válido | Alta (%) | Reversão pré-exp. (%) | Cont. tend. (%) | Dir All WR (%) | IC 95% Boot | Dir All EV80 | Dir All Brier | Dir All AUC | Strict >=55,56% N (Cov%) | Strict WR (%) | Barreira WR (%) | Barreira AUC |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|---:|---:|---:|
| M1 | 1 | 435.610 | 50,09 | 13,52 | 50,10 | 50,01 | [49,81, 50,19] | -0,0999 | 0,25008 | 0,50023 | 616 (0,22%) | 48,70 | 50,11 | 0,50007 |
| M1 | 2 | 435.560 | 50,08 | 21,69 | 50,02 | 49,93 | [49,71, 50,14] | -0,1012 | 0,25016 | 0,49896 | 93 (0,03%) | 40,86 | 49,90 | 0,49956 |
| M1 | 3 | 435.510 | 50,12 | 26,15 | 49,96 | 49,96 | [49,70, 50,22] | -0,1007 | 0,25018 | 0,49948 | 182 (0,06%) | 50,00 | 50,16 | 0,50028 |
| M1 | 5 | 435.410 | 50,11 | 31,10 | 49,92 | 49,88 | [49,58, 50,18] | -0,1022 | 0,25029 | 0,50004 | 3.351 (1,16%) | 50,55 | 50,06 | 0,50018 |
| M5 | 1 | 86.890 | 50,03 | 15,42 | 50,10 | 50,22 | [49,83, 50,60] | -0,0960 | 0,25043 | 0,50207 | 1.331 (2,31%) | 48,91 | 49,99 | 0,49917 |
| M5 | 2 | 86.850 | 50,12 | 23,73 | 49,82 | 50,00 | [49,57, 50,45] | -0,1000 | 0,25080 | 0,49984 | 3.557 (6,16%) | 49,23 | 49,42 | 0,49719 |
| M5 | 3 | 86.820 | 50,02 | 27,74 | 50,02 | 50,02 | [49,46, 50,64] | -0,0997 | 0,25121 | 0,49962 | 6.689 (11,58%) | 49,96 | 49,62 | 0,49633 |
| M5 | 6 | 86.730 | 50,08 | 34,04 | 49,85 | 49,69 | [49,04, 50,36] | -0,1055 | 0,25251 | 0,49629 | 13.073 (22,62%) | 49,28 | 50,33 | 0,50408 |
| M15 | 1 | 28.790 | 50,04 | 16,44 | 49,68 | 49,60 | [49,02, 50,28] | -0,1072 | 0,25159 | 0,49777 | 2.383 (12,38%) | 47,71 | 49,87 | 0,49762 |
| M15 | 2 | 28.760 | 50,09 | 24,62 | 49,46 | 49,60 | [48,71, 50,42] | -0,1072 | 0,25323 | 0,49511 | 5.663 (29,40%) | 49,71 | 49,60 | 0,49969 |
| M15 | 3 | 28.730 | 50,11 | 28,59 | 49,65 | 49,84 | [48,82, 50,77] | -0,1028 | 0,25360 | 0,49537 | 5.762 (29,94%) | 50,00 | 48,99 | 0,49370 |
| M15 | 4 | 28.700 | 50,29 | 31,38 | 49,58 | 49,66 | [48,63, 50,60] | -0,1062 | 0,25449 | 0,49665 | 6.087 (31,63%) | 49,70 | 50,01 | 0,49764 |

## Conclusão do Ciclo 29
A ausência de vantagem preditiva **não** é artefato exclusivo do horizonte de 1 barra. Em todos os 12 pares `(timeframe, horizon)` testados, tanto a previsão de direção de fechamento (`49,60%–50,22%`) quanto a previsão de alcance de barreiras (`48,99%–50,33%`) permaneceram centradas em `50%`, com `EV80 <= -0,0940` e `Brier > 0,250`, muito abaixo do breakeven de `55,56%`.
