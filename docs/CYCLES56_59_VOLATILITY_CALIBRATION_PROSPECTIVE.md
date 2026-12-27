# TITAN VISION AI — Ciclos 56–59: Reavaliação de Volatilidade, Calibração Causal, Robustez Estratificada e Protocolo Prospectivo

**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/cycle51-60-runtime-integration-prospective-2026-12-26`  
**Travas:** `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `LIVE_COLLECTION_ENABLED=False`.

---

## Ciclo 56 — Reavaliação Independente da Previsão de Volatilidade

- **Teste de leakage (+25% nas últimas 100 barras):** `max_diff = 0` (zero vazamento).
- **Separação estrita de direção:** `PREDICTION_KIND = "VOLATILITY_NON_DIRECTIONAL"`.
- **Resultados OOS (Purged Walk-Forward 4 folds, 10 ativos, `dev < 43586`):**

| TF | Alvo | `N` OOS | Base Rate | AUC | Desvio AUC Folds | Brier | BSS | ECE |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| M1 | `expansion` | 95720 | 0.13255 | **0.73414** | 0.0206 | 0.10493 | **0.08744** | 0.004338 |
| M1 | `contraction` | 95720 | 0.31889 | **0.64517** | 0.0138 | 0.2048 | **0.0571** | 0.009535 |
| M1 | `instability` | 95720 | 0.11739 | **0.72926** | 0.0241 | 0.0962 | **0.07151** | 0.003839 |
| M1 | `sideways_compression` | 95720 | 0.1898 | **0.62997** | 0.0192 | 0.14948 | **0.02796** | 0.012174 |
| M5 | `expansion` | 69440 | 0.13643 | **0.73085** | 0.0273 | 0.10764 | **0.0864** | 0.008603 |
| M5 | `contraction` | 69440 | 0.32013 | **0.64202** | 0.0149 | 0.20588 | **0.05405** | 0.008274 |
| M5 | `instability` | 69440 | 0.12098 | **0.73065** | 0.0253 | 0.09852 | **0.07359** | 0.009169 |
| M5 | `sideways_compression` | 69440 | 0.19133 | **0.63661** | 0.0265 | 0.14976 | **0.03209** | 0.012426 |
| M15 | `expansion` | 22940 | 0.14006 | **0.72648** | 0.0494 | 0.11108 | **0.07778** | 0.016814 |
| M15 | `contraction` | 22940 | 0.32886 | **0.62856** | 0.0385 | 0.21148 | **0.04182** | 0.025618 |
| M15 | `instability` | 22940 | 0.11792 | **0.71131** | 0.0506 | 0.09739 | **0.06369** | 0.009178 |
| M15 | `sideways_compression` | 22940 | 0.19215 | **0.62069** | 0.0401 | 0.15203 | **0.02062** | 0.011115 |

### Teste empírico de utilidade como guarda de risco (abster no top-20% de instabilidade prevista)

| TF | Limiar q80 | WR Baseline | WR Calmo | Delta WR | EV80 Calmo | Cobertura | Cria Vantagem Direcional? |
|---|---:|---:|---:|---:|---:|---:|---|
| M1 | 0.1838 | 50.17% | 50.35% | 0.18 pp | -0.0936 | 80.0% | Não |
| M5 | 0.1831 | 50.07% | 50.05% | -0.03 pp | -0.0992 | 80.0% | Não |
| M15 | 0.1727 | 49.82% | 49.89% | 0.07 pp | -0.102 | 80.0% | Não |

**Conclusão do Ciclo 56:** a previsibilidade de volatilidade (especialmente `expansion` AUC `0,726–0,734`, `BSS +0,078 a +0,087`, e `instability` AUC `0,711–0,731`, `BSS +0,064 a +0,074`) é **real, bem calibrada e estável entre folds**, mas **não cria vantagem direcional** quando usada como filtro de corte (`delta WR` entre `-0,03 pp` e `+0,18 pp`, EV80 permanece `~ -0,10`). Deve permanecer estritamente separada de COMPRA/VENDA e restrita a diagnóstico/guarda de instabilidade.

---

## Ciclo 57 — Auditoria da Calibração Estritamente Causal

- Em **100% dos splits (`40/40` por timeframe)**, `max(train_ts) < min(test_ts)` com purge + embargo. O calibrador foi ajustado exclusivamente no subconjunto de calibração interno do treino (`25%` finais de `train`), nunca utilizando rótulos futuros do fold avaliado.

| TF | `N` OOS | Splits Causais OK | Sem Calibração (Brier / ECE) | Global Platt (Brier / ECE) | Shrinkage Hierárquico (Brier / ECE) |
|---|---:|---|---:|---:|---:|
| M1 | 94085 | 40/40 | 0.250577 / 0.019638 | **0.250307 / 0.014913** | 0.25049 / 0.01799 |
| M5 | 68963 | 40/40 | 0.251158 / 0.0252 | **0.250346 / 0.014458** | 0.250735 / 0.020746 |
| M15 | 22856 | 40/40 | 0.253585 / 0.041039 | **0.251131 / 0.026371** | 0.251044 / 0.03028 |

**Conclusão do Ciclo 57:** **Global Platt** supera tanto o modelo sem calibração quanto o Shrinkage Hierárquico em ECE nos 3 timeframes (e em Brier em M1 e M5; em M15 Brier é praticamente empatado `0,251131` vs `0,251044`, com ECE melhor no Global Platt `0,026371` vs `0,030280`). Pela parcimônia e menor variância OOS, Global Platt segue como referência.

---

## Ciclo 58 — Testes de Regressão e Robustez Estratificada

- **Controle de múltiplas comparações (30 hipóteses `ativo × TF` contra breakeven `55,56%`):**
  - Sobreviventes Benjamini-Hochberg (`q < 0,05`): **0/30** (`min_q_bh = 1`)
  - Sobreviventes Bonferroni (`alpha = 0.001667`): **0/30** (`min_p = 0.999999`)
- **Resumo por Timeframe:**
  - **M1:** `N = 94085`, `N_eff = 94085`, WR **49.78%**, EV80 **-0.104**
  - **M5:** `N = 68963`, `N_eff = 68222.4`, WR **50.13%**, EV80 **-0.0976**
  - **M15:** `N = 22856`, `N_eff = 22429.7`, WR **49.88%**, EV80 **-0.1022**
- **Robustez por regime (`TREND/RANGE`), horário UTC (`00-05`, `06-11`, `12-17`, `18-23`), volatilidade (`LOW/MID/HIGH_VOL`) e latência simulada:** em **nenhum estrato** de nenhum timeframe o EV80 foi positivo (todos oscilaram em torno de `48,7%–50,7%`, EV80 `-0,12` a `-0,08`).

### Tabela completa por Ativo e Timeframe

| TF:Ativo | `N` OOS | `N_eff` | WR Pleno | IC 95% | EV80 | p-val vs 55,56% | Cov. `tau=0,5556` |
|---|---:|---:|---:|---|---:|---:|---:|
| `M1:ADAUSDT.OTC` | 9180 | 9180 | 50.48% | [49.46%, 51.50%] | -0.0914 | 1 | 1.15% |
| `M1:BTCUSDT.OTC` | 9576 | 9576 | 49.33% | [48.33%, 50.33%] | -0.1120 | 1 | 0.01% |
| `M1:ETHUSDT.OTC` | 9561 | 9042.1 | 49.83% | [48.83%, 50.83%] | -0.1031 | 1 | 0.00% |
| `M1:EURGBP.OTC` | 9287 | 8724 | 49.36% | [48.34%, 50.38%] | -0.1115 | 1 | 0.00% |
| `M1:EURUSD.OTC` | 9324 | 9096.8 | 50.10% | [49.08%, 51.11%] | -0.0983 | 1 | 0.09% |
| `M1:GBPUSD.OTC` | 9334 | 9334 | 50.12% | [49.10%, 51.13%] | -0.0979 | 1 | 0.00% |
| `M1:GOOGLUSDT.OTC` | 9397 | 8880.4 | 50.30% | [49.29%, 51.31%] | -0.0945 | 1 | 0.05% |
| `M1:SOLUSDT.OTC` | 9398 | 9398 | 49.78% | [48.77%, 50.79%] | -0.1040 | 1 | 0.11% |
| `M1:USDJPY.OTC` | 9572 | 9572 | 49.63% | [48.63%, 50.64%] | -0.1066 | 1 | 0.11% |
| `M1:XRPUSDT.OTC` | 9456 | 9456 | 48.86% | [47.85%, 49.87%] | -0.1206 | 1 | 0.04% |
| `M5:ADAUSDT.OTC` | 6828 | 6828 | 49.49% | [48.30%, 50.67%] | -0.1092 | 1 | 13.81% |
| `M5:BTCUSDT.OTC` | 6947 | 6708.6 | 50.71% | [49.54%, 51.89%] | -0.0872 | 1 | 0.03% |
| `M5:ETHUSDT.OTC` | 6940 | 6940 | 50.06% | [48.88%, 51.23%] | -0.0990 | 1 | 0.42% |
| `M5:EURGBP.OTC` | 6867 | 6832.3 | 50.21% | [49.03%, 51.39%] | -0.0962 | 1 | 4.79% |
| `M5:EURUSD.OTC` | 6870 | 6684.9 | 49.64% | [48.45%, 50.82%] | -0.1066 | 1 | 0.25% |
| `M5:GBPUSD.OTC` | 6869 | 6702 | 49.02% | [47.84%, 50.20%] | -0.1177 | 1 | 0.09% |
| `M5:GOOGLUSDT.OTC` | 6900 | 6900 | 50.07% | [48.89%, 51.25%] | -0.0987 | 1 | 0.30% |
| `M5:SOLUSDT.OTC` | 6880 | 6372.6 | 50.15% | [48.96%, 51.33%] | -0.0974 | 1 | 2.95% |
| `M5:USDJPY.OTC` | 6947 | 6606.8 | 50.91% | [49.74%, 52.09%] | -0.0835 | 1 | 2.38% |
| `M5:XRPUSDT.OTC` | 6915 | 6530.3 | 51.06% | [49.88%, 52.24%] | -0.0809 | 1 | 2.20% |
| `M15:ADAUSDT.OTC` | 2265 | 2010.8 | 48.48% | [46.42%, 50.54%] | -0.1274 | 1 | 1.99% |
| `M15:BTCUSDT.OTC` | 2297 | 2074.7 | 50.50% | [48.46%, 52.54%] | -0.0910 | 0.999999 | 10.10% |
| `M15:ETHUSDT.OTC` | 2296 | 2296 | 50.57% | [48.52%, 52.61%] | -0.0898 | 0.999999 | 5.75% |
| `M15:EURGBP.OTC` | 2280 | 2144.7 | 50.04% | [47.99%, 52.09%] | -0.0992 | 1 | 3.73% |
| `M15:EURUSD.OTC` | 2281 | 2281 | 50.28% | [48.23%, 52.33%] | -0.0949 | 1 | 9.21% |
| `M15:GBPUSD.OTC` | 2278 | 2089.4 | 47.98% | [45.93%, 50.03%] | -0.1363 | 1 | 1.62% |
| `M15:GOOGLUSDT.OTC` | 2291 | 2291 | 50.20% | [48.15%, 52.24%] | -0.0965 | 1 | 24.53% |
| `M15:SOLUSDT.OTC` | 2281 | 2139.7 | 49.98% | [47.93%, 52.03%] | -0.1004 | 1 | 11.27% |
| `M15:USDJPY.OTC` | 2297 | 2297 | 50.33% | [48.28%, 52.37%] | -0.0941 | 1 | 13.89% |
| `M15:XRPUSDT.OTC` | 2290 | 2290 | 50.39% | [48.35%, 52.44%] | -0.0929 | 1 | 9.21% |

---

## Ciclo 59 — Infraestrutura Hardened de Observação Prospectiva Controlada

O módulo `backend/app/prospective_observation.py` (`ProspectiveEvaluationWindow`) foi endurecido mantendo `LIVE_COLLECTION_ENABLED=False`, `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED` e `HOLDOUT=FROZEN_AND_UNTOUCHED`:
1. **Congelamento de modelo:** `model_version_hash` imutável durante toda a janela (qualquer divergência levanta `MODEL_MUTATION_FORBIDDEN_DURING_EVAL_WINDOW`).
2. **Ordem cronológica estrita:** `decided_at_ms` monotônico não-decrescente (`NON_CHRONOLOGICAL_PROSPECTIVE_RECORD`).
3. **Campos obrigatórios do protocolo:** `theoretical_entry_ms`, `expected_expiry_ms` (`> theoretical_entry_ms`), `probability_up`, `decision`, `abstention_reasons`, `source_id`, `outcome` pós-liquidação.
4. **Integridade criptográfica (Hash Chain SHA-256):** cada registro armazena `prev_record_sha256` e `record_sha256`; o método `verify_integrity()` detecta qualquer adulteração pós-registro (`HASH_TAMPERED_AT_*`), quebra de encadeamento ou violação de travas.
5. **Autorização explícita:** coleta externa permanece desligada (`external_collection_authorized=False` por padrão; habilitar exige `authorization_reference` não vazio e continua proibido em produção enquanto `LIVE_COLLECTION_ENABLED=False`).
