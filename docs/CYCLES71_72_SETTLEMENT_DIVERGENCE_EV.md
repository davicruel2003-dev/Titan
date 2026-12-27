# Ciclos 71–72 — Auditoria Econômica, Divergência de Liquidação e EV por Decis de Volatilidade

**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/cycle71-80-economic-edge-regime-certification-2026-12-26`  
**Escopo de dados:** `union_obs.json` (51 observações reais pré-Ciclo 53) e histórico OHLCV `dev < 43.586` (`DEV_CUTOFF_MS = 1797021420000`, holdout congelado e intocado).  
**Decisão vigente:** `AGUARDAR`.

---

## 1. Auditoria de Divergência entre Feed, Candle e Liquidação (Ciclo 71)

Implementado `SettlementDivergenceAuditor` e `SettlementDivergenceRecord` em `backend/app/settlement_sync_audit.py`, preservando todos os timestamps originais (`event_time_ms`, `candle_open_ms`, `candle_close_ms`, `decided_at_ms`, `due_at_ms`, `settled_at_ms`), distinguindo erro de sincronização, erro de classificação, divergência de preço e ausência de comprovante, e **nunca assumindo que fechamento OHLCV equivale à liquidação contratual**.

### Resultados na Auditoria de `union_obs.json`
- **Total de registros auditados:** `51` (`46` liquidados: `20 WIN / 25 LOSS / 1 EMPATE`; `5` pendentes).
- **Categoria dominante:** `SYNC_ERROR = 51/51 (100%)` — entradas ocorridas antes do fechamento do candle (`decision_vs_candle_close`: média `-203.484 ms`, mediana `-236.891 ms`, p95 `-25.968 ms`).
- **Atraso de liquidação (`settled_at_ms - due_at_ms`):** média `+14.380 ms`, mediana `+3.776 ms`, p95 `+56.591 ms`.
- **Comprovante da corretora:** `BROKER_RECEIPT_MISSING = 51/51 (100%)`. `ohlcv_assumed_equal_contractual_settlement = False`.
- **Verificação dos 25/25 LOSSes `erro_de_sincronizacao`:** **25/25 (100%) ocorreram antes da correção do Ciclo 53** (coletados em `2026-12-20 UTC`, corte da correção em `2026-12-26`). Essa classificação reflete um bug operacional já corrigido e **não constitui capacidade preditiva nova**.
- **Divergência por Timeframe:**
  - `1m`: `10` registros, `100%` `SYNC_ERROR`, offset médio absoluto `51.515 ms`.
  - `5m`: `39` registros, `100%` `SYNC_ERROR`, offset médio absoluto `215.416 ms`.
  - `15m`: `2` registros, `100%` `SYNC_ERROR`, offset médio absoluto `730.667 ms`.
- **Correlação entre atraso de entrada e resultado (45 observações WIN/LOSS):** `r = +0,1040`, p-valor por permutação (500 rodadas) = `0,5300` (sem significância estatística).

---

## 2. EV Condicionado a Decis de Volatilidade (Ciclo 72)

Avaliado em `dev < 43.586` (10 ativos XGlobal OTC, Purged Walk-Forward 4 folds, purge=30, embargo=30) com `full_pipeline`.

### M1 (`N = 321.269`)
| Decil | N | N_eff | WR | IC 95% | EV80 | Brier | ECE | Std Folds |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| D1 | 32127 | 32120.6 | 50.56% | [50.01%, 51.10%] | -0.0900 | 0.25023 | 0.00912 | 0.19% |
| D2 | 32127 | 31190.1 | 49.95% | [49.41%, 50.50%] | -0.1008 | 0.25032 | 0.01367 | 0.41% |
| D3 | 32127 | 31557.9 | 50.02% | [49.47%, 50.57%] | -0.0996 | 0.25038 | 0.01301 | 0.32% |
| D4 | 32127 | 32127 | 49.88% | [49.33%, 50.42%] | -0.1022 | 0.25035 | 0.01460 | 0.67% |
| D5 | 32127 | 32127 | 50.35% | [49.81%, 50.90%] | -0.0936 | 0.25031 | 0.00991 | 0.35% |
| D6 | 32126 | 31447.3 | 49.90% | [49.36%, 50.45%] | -0.1017 | 0.25027 | 0.01449 | 0.44% |
| D7 | 32127 | 31411.1 | 50.29% | [49.74%, 50.84%] | -0.0948 | 0.25024 | 0.01082 | 0.62% |
| D8 | 32127 | 32049.7 | 50.18% | [49.63%, 50.73%] | -0.0968 | 0.25030 | 0.01220 | 0.19% |
| D9 | 32127 | 32127 | 50.21% | [49.67%, 50.76%] | -0.0962 | 0.25025 | 0.01203 | 0.66% |
| D10 | 32127 | 31849.9 | 49.84% | [49.29%, 50.38%] | -0.1029 | 0.25045 | 0.01699 | 0.44% |

### M5 (`N = 64.855`)
| Decil | N | N_eff | WR | IC 95% | EV80 | Brier | ECE | Std Folds |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| D1 | 6486 | 6478.7 | 50.26% | [49.05%, 51.48%] | -0.0953 | 0.25122 | 0.02981 | 0.92% |
| D2 | 6485 | 6391.2 | 49.47% | [48.25%, 50.68%] | -0.1096 | 0.25167 | 0.03639 | 0.71% |
| D3 | 6486 | 6236.3 | 50.65% | [49.43%, 51.86%] | -0.0883 | 0.25120 | 0.02407 | 0.36% |
| D4 | 6485 | 5965.4 | 50.21% | [48.99%, 51.42%] | -0.0963 | 0.25142 | 0.02823 | 1.34% |
| D5 | 6486 | 6314.3 | 49.29% | [48.07%, 50.51%] | -0.1128 | 0.25147 | 0.03709 | 0.33% |
| D6 | 6485 | 6485 | 49.85% | [48.64%, 51.07%] | -0.1026 | 0.25124 | 0.03230 | 0.31% |
| D7 | 6485 | 6435.5 | 50.18% | [48.96%, 51.39%] | -0.0968 | 0.25110 | 0.02853 | 1.27% |
| D8 | 6486 | 6486 | 49.85% | [48.63%, 51.06%] | -0.1028 | 0.25178 | 0.03224 | 1.10% |
| D9 | 6485 | 6339.5 | 49.13% | [47.91%, 50.35%] | -0.1157 | 0.25189 | 0.03912 | 1.79% |
| D10 | 6486 | 6486 | 49.40% | [48.18%, 50.62%] | -0.1108 | 0.25296 | 0.03874 | 1.95% |

### M15 (`N = 21.648`)
| Decil | N | N_eff | WR | IC 95% | EV80 | Brier | ECE | Std Folds |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| D1 | 2165 | 2165 | 48.78% | [46.67%, 50.88%] | -0.1220 | 0.25495 | 0.06411 | 1.29% |
| D2 | 2165 | 2068.4 | 49.70% | [47.60%, 51.80%] | -0.1054 | 0.25358 | 0.04917 | 2.53% |
| D3 | 2165 | 2165 | 49.88% | [47.78%, 51.99%] | -0.1021 | 0.25209 | 0.04630 | 1.92% |
| D4 | 2164 | 2127.2 | 50.00% | [47.90%, 52.10%] | -0.1000 | 0.25405 | 0.04612 | 1.85% |
| D5 | 2165 | 1855.6 | 48.18% | [46.08%, 50.28%] | -0.1328 | 0.25429 | 0.06464 | 1.96% |
| D6 | 2165 | 2165 | 49.52% | [47.41%, 51.62%] | -0.1087 | 0.25674 | 0.05315 | 1.61% |
| D7 | 2164 | 2164 | 52.68% | [50.57%, 54.78%] | -0.0518 | 0.25137 | 0.01949 | 1.16% |
| D8 | 2165 | 1944 | 49.24% | [47.14%, 51.34%] | -0.1137 | 0.25291 | 0.05286 | 2.09% |
| D9 | 2165 | 2165 | 50.35% | [48.24%, 52.45%] | -0.0938 | 0.25236 | 0.04361 | 1.94% |
| D10 | 2165 | 2165 | 50.12% | [48.01%, 52.22%] | -0.0979 | 0.25522 | 0.04864 | 3.21% |

### Validação Externa por Seleção Nested (Sem Seleção Retrospectiva)
Selecionando o melhor decil estritamente dentro da validação interna de cada fold de treino e aplicando no fold de teste externo não visto:
- **M1:** `N = 32034`, WR = **50.22%**, EV80 = **-0.0961**
- **M5:** `N = 6607`, WR = **50.72%**, EV80 = **-0.0871**
- **M15:** `N = 2060`, WR = **51.12%**, EV80 = **-0.0799**

**Conclusão Ciclos 71–72:** nenhum decil de volatilidade sustenta EV80 positivo em M1, M5 ou M15, e a seleção nested confirma que picos pontuais (como D7 em M15 com `52,68%`) não geram vantagem econômica positiva fora da amostra (breakeven = `55,56%`). Status da hipótese de volatilidade direcional: **`FAILED`**.
