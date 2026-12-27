# Ciclo 30 — Novas Features Causais de Mercado (TITAN VISION AI)

## Objetivo
Implementar e auditar um conjunto de **21 features estritamente causais** (`backend/app/causal_edge_features.py`), cada uma com fórmula matemática explícita, regra de disponibilidade `bar_close_ms = open_time_ms[t] + bar_ms`, tratamento de dados ausentes, zero lookahead (comprovado por teste de mutação futura) e avaliação de redundância e contribuição incremental fora da amostra.

## Catálogo das 21 Features Causais
- **Retornos multi-janela:** `ret_2`, `ret_3`, `ret_8`, `ret_20`.
- **Tendência e aceleração:** `slope_10`, `slope_accel_5_15`.
- **Volatilidade e compressão/expansão:** `rvol_10`, `rvol_30`, `vol_comp_exp_ratio`.
- **Estrutura de vela:** `rel_range_10`, `close_pos_in_bar`.
- **Suporte/resistência e extremos:** `dist_support_20`, `dist_resistance_20`, `dist_prev_high_10`, `dist_prev_low_10`.
- **Rompimento e persistência:** `breakout_up_10`, `breakout_down_10`, `dir_persistence_5`.
- **Velocidade, assimetria e transição:** `velocity_delta_3`, `return_asymmetry_12`, `vol_transition_zscore`.

## Auditoria de Redundância (M5, `dev < 43.586`)
- `0` valores não finitos; `0` features com variância zero.
- **20 pares redundantes** com `|r| >= 0,70`, liderados por:
  - `ret_8` vs `slope_10`: `r = +0,9543`
  - `ret_8` vs `dist_prev_high_10`: `r = +0,8651`
  - `ret_8` vs `dist_prev_low_10`: `r = +0,8649`
  - `rvol_10` vs `vol_comp_exp_ratio`: `r = +0,8291`
  - `ret_20` vs `dist_resistance_20`: `r = -0,8217`
  - `ret_20` vs `dist_support_20`: `r = +0,8204`

## Contribuição Incremental OOS (Purged Walk-Forward 4 folds, H=1)

| TF | Conjunto de Features | N OOS | WR (%) | EV80 | Brier | BSS | ECE | AUC |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| M1 | `core_only` | 285.483 | 49,97 | -0,1006 | 0,25008 | -0,00034 | 0,00696 | 0,50021 |
| M1 | `new_causal_only` | 285.483 | 50,01 | -0,0999 | 0,25008 | -0,00031 | 0,00620 | 0,50023 |
| M1 | `core_plus_new` | 285.483 | 49,87 | -0,1023 | 0,25011 | -0,00044 | 0,00788 | 0,49935 |
| M5 | `core_only` | 57.645 | 50,00 | -0,1000 | 0,25045 | -0,00182 | 0,01594 | 0,50111 |
| M5 | `new_causal_only` | 57.645 | 50,22 | -0,0960 | 0,25043 | -0,00176 | 0,01354 | 0,50207 |
| M5 | `core_plus_new` | 57.645 | 50,03 | -0,0995 | 0,25049 | -0,00198 | 0,01589 | 0,50125 |
| M15 | `core_only` | 19.247 | 49,86 | -0,1025 | 0,25096 | -0,00385 | 0,02549 | 0,49977 |
| M15 | `new_causal_only` | 19.247 | 49,60 | -0,1072 | 0,25159 | -0,00643 | 0,03157 | 0,49777 |
| M15 | `core_plus_new` | 19.247 | 49,56 | -0,1079 | 0,25153 | -0,00621 | 0,03167 | 0,49728 |

## Conclusão do Ciclo 30
As novas features causais apresentaram melhora marginal de calibração/AUC em M5 (`ECE 0,0159 -> 0,0135`, `AUC 0,5011 -> 0,5021`), mas **sem capacidade preditiva suficiente** (`BSS < 0` em todos os timeframes; empilhar `core_plus_new` aumentou colinearidade e degradou ligeiramente o Brier). Nenhuma feature foi adicionada ao runtime para gerar sinais; o módulo permanece disponível apenas para pesquisa causal e auditoria.
