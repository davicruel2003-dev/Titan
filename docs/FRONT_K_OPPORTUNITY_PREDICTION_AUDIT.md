# TITAN VISION AI — FRENTE K: Arquitetura Preditiva de Oportunidades, Previsão de Movimento e Viabilidade Temporal

**Repositório exclusivo:** `davicruel2003-dev/Titan`  
**Origem obrigatória:** PR #81 — Frente J (`18ef90b130ccf94e925bd57699cddc668c06fdf3`)  
**Branch isolada:** `dev/front-k-opportunity-prediction-movement-feasibility-2026-12-26`  
**Artefato reproduzível:** `/workspace/gb110-front-k-audit/results.json` (2.086.629 bytes)  
**Decisão Operacional:** **`DECISION = AGUARDAR`**

---

## 1. Governança, Travas de Segurança e Integridade dos 5 SHA-256

Todas as travas de governança foram preservadas integralmente (zero ordens reais, zero execução ao vivo, zero conexão com corretora, zero dependência da XGlobal, zero dependências pagas obrigatórias, holdout congelado e intocado, zero dados sintéticos como evidência empírica):

| Trava | Estado Verificado |
|---|---|
| `XGLOBAL_DEPENDENCY_ENABLED` | `False` |
| `PAID_MANDATORY_DEPENDENCY` | `False` |
| `REAL_ORDERS` | `0` |
| `LIVE_EXECUTION` | `DISABLED` |
| `LIVE_COLLECTION_ENABLED` | `False` |
| `LIVE_BROKER_CONNECTION_ENABLED` | `False` |
| `HOLDOUT` | `FROZEN_AND_UNTOUCHED` |
| `SYNTHETIC_DATA` | `PROHIBITED` |
| `MARTINGALE` | `1.0x_HARD_BLOCKED` |
| `OPERATIONAL_DECISION` | `AGUARDAR` |

### Integridade dos 5 Arquivos Protegidos (SHA-256)
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` (**OK**)
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` (**OK**)
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` (**OK**)
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (**OK**)
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` (**OK**)

---

## 2. Auditoria Consolidada das Frentes B–J e Dados Reais Utilizados

Foram reutilizados integralmente os **11 datasets reais** da **Binance Public Data Vision** já cacheados (**57.600 barras M1**, **51.984.842 `aggTrades`** e **275.923.600 `bookTicker`** = **327.908.442 eventos reais**, `0` lacunas, `0` duplicidades, **33 avaliações** dataset × timeframe em `M1/M5/M15`, com separação rigorosa de mercados e períodos):

- **`PERIOD_A_2024_01` (`2024-01-01..03`, `CRYPTO_FUTURES` UM, `bookTicker` real):** `BTCUSDT`, `ETHUSDT`, `SOLUSDT` (4.320 barras M1 cada).
- **`PERIOD_B_2024_03` (`2024-03-01..02`, `CRYPTO_FUTURES` UM, `bookTicker` real):** `BTCUSDT`, `ETHUSDT`, `SOLUSDT` (2.880 barras M1 cada).
- **`PERIOD_C_2026_12` (`2026-12-16..20`, `bookTicker = DATA_BLOCKED`):** `CRYPTO_SPOT` (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`) e `CRYPTO_FUTURES` (`BTCUSDT`, `ETHUSDT`), 7.200 barras M1 cada.

**Reprodução independente das Frentes H, I e J (sem tratar relatórios antigos como novos experimentos):**
- **Frente H (`BTCUSDT` Period A M1, H5):** `WR = 53,3701%`, `AUC = 0,539369`, `abs_diff = 0,0` (**`exact_reproduction = True`**).
- **Frente I (`BTCUSDT` Period B M1, H5):** `WR = 53,8361%`, `AUC = 0,552357`, `abs_diff = 0,0` (**`exact_reproduction = True`**).
- **Frente J (`BTCUSDT` Period A M1, H1):** amplitude média reproduzida `E[|r|] = 5,7718 bps` vs `5,7718 bps` reportado (**exato**).

---

## 3. Distribuição de Magnitude por Horizonte e Motor de Detecção de Oportunidades

O `MovementDistributionEstimator` (estritamente separado da direção, `separate_magnitude_from_direction = True`, Purged Walk-Forward com `embargo = max(5, h)` e teto causal no percentil 99,5% do treino) demonstrou **previsibilidade OOS real de magnitude**, porém sem gerar vantagem direcional líquida:

### `BTCUSDT` & `ETHUSDT` — `CRYPTO_FUTURES` M1 (com `bookTicker` real)

| Dataset | Horiz. | Pred `|r|` (bps) | Obs `|r|` (bps) | R² OOS | Corr | AUC `P(|r|>c)` | Obs `P(|r|>c)` | OPP Cov | OPP Prec | OPP Rec | TP / FP / FN |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BTC Period A | h1 | 4,52 | 6,97 | +0,0767 | +0,4167 | 0,7036 | 19,3% | 2,2% | 66,7% | 7,6% | 42 / 21 / 514 |
| BTC Period A | h2 | 6,26 | 9,85 | +0,0621 | +0,4080 | 0,6657 | 31,6% | 5,4% | 64,1% | 11,0% | 100 / 56 / 809 |
| BTC Period A | h3 | 7,54 | 12,05 | +0,0641 | +0,4097 | 0,6533 | 40,5% | 9,6% | 70,3% | 16,6% | 194 / 82 / 973 |
| BTC Period A | h5 | 9,88 | 15,38 | +0,0887 | +0,4219 | 0,6442 | 50,1% | 18,8% | 69,1% | 25,9% | 373 / 167 / 1067 |
| BTC Period A | h10 | 13,87 | 21,41 | +0,0474 | +0,3427 | 0,6201 | 62,4% | 42,1% | 70,9% | 47,9% | 858 / 353 / 934 |
| BTC Period B | h1 | 3,65 | 4,54 | +0,0902 | +0,4032 | 0,7649 | 8,6% | 0,0% | 0,0% | 0,0% | 0 / 0 / 166 |
| BTC Period B | h2 | 5,10 | 6,31 | +0,0685 | +0,3656 | 0,6961 | 20,6% | 0,8% | 75,0% | 3,0% | 12 / 4 / 383 |
| BTC Period B | h3 | 6,16 | 7,55 | +0,0443 | +0,3225 | 0,6353 | 25,2% | 0,6% | 72,7% | 1,7% | 8 / 3 / 475 |
| BTC Period B | h5 | 7,63 | 9,33 | +0,0182 | +0,2462 | 0,6292 | 35,0% | 2,0% | 63,2% | 3,6% | 24 / 14 / 646 |
| BTC Period B | h10 | 11,12 | 12,42 | +0,0205 | +0,1869 | 0,5765 | 50,2% | 33,6% | 55,1% | 36,9% | 354 / 289 / 606 |
| ETH Period A | h1 | 4,39 | 6,82 | +0,0774 | +0,4194 | 0,7468 | 18,7% | 2,2% | 71,9% | 8,5% | 46 / 18 / 493 |
| ETH Period A | h3 | 7,87 | 11,52 | +0,1124 | +0,4205 | 0,6858 | 37,2% | 11,0% | 67,3% | 20,0% | 214 / 104 / 856 |
| ETH Period A | h10 | 13,04 | 20,13 | +0,0050 | +0,2029 | 0,6285 | 59,5% | 36,6% | 69,0% | 42,4% | 725 / 326 / 986 |
| ETH Period B | h1 | 3,83 | 4,84 | +0,0445 | +0,3245 | 0,7391 | 11,0% | 0,0% | 0,0% | 0,0% | 0 / 0 / 212 |
| ETH Period B | h10 | 10,64 | 13,26 | -0,0270 | +0,1571 | 0,5571 | 50,9% | 21,3% | 59,6% | 24,9% | 243 / 165 / 732 |

- **`SOLUSDT` M1 (Period A & B):** amplitude observada maior (`15,37 / 11,14 bps` em `h1`; `44,86 / 32,69 bps` em `h10`), precisão do detector entre `59,6%` e `81,6%`, porém sem vantagem direcional líquida (`M1`: `-9,91 / -9,99 bps`; `M4`: `-6,55 / -10,54 bps`; `M7`: `-11,31 / -8,97 bps`).
- **`M5` e `M15`:** apesar da amplitude observada superar 10 bps (`17,07–28,65 bps` em BTC M5 `h1–h3`), o retorno direcional líquido permanece negativo (`-10,30` a `-17,03 bps`).

---

## 4. Comparação Experimental M1–M7 (Protocolo Idêntico Purged Walk-Forward)

### `BTCUSDT` M1 — Period A (`cost = 10,0251 bps`) e Period B (`cost = 10,0166 bps`)

| Modelo | Period A h1 (n / WR / Net / LCB95) | Period A h10 (n / WR / Net / LCB95) | Period B h1 (n / WR / Net / LCB95) | Period B h10 (n / WR / Net / LCB95) |
|---|---|---|---|---|
| **M1: OHLCV Baseline** | 3581 / 50,27% / -10,21 / -10,67 | 3588 / 50,67% / -9,11 / -11,88 | 2390 / 50,59% / -9,93 / -10,17 | 2388 / 50,21% / -9,53 / -11,12 |
| **M2: H5 Isolado** | 3581 / 53,06% / -9,71 / -10,04 | 3588 / 51,00% / -10,25 / -13,92 | 2390 / 53,77% / -9,57 / -9,87 | 2388 / 50,04% / -10,25 / -11,35 |
| **M3: Magnitude Pred.** | 279 / 52,33% / -11,48 / -17,98 | 2135 / 49,04% / -8,92 / -13,01 | 18 / 44,44% / -5,75 / -5,75 | 1672 / 49,40% / -10,46 / -11,86 |
| **M4: Opportunity Det.** | 63 / 50,79% / -20,70 / -39,79 | 1211 / 49,88% / -8,39 / -13,44 | 0 (cov 0%) | 643 / 54,90% / -8,77 / -10,89 |
| **M5: Magnitude + Ctx** | 3581 / 50,38% / -10,20 / -10,71 | 3588 / 47,16% / -11,95 / -13,87 | 2390 / 50,25% / -9,92 / -10,16 | 2388 / 48,95% / -10,84 / -12,34 |
| **M6: Mag + Ctx + Micro** | 3581 / 52,50% / -9,84 / -10,37 | 3588 / 46,07% / -12,10 / -14,09 | 2390 / 52,22% / -9,82 / -10,07 | 2388 / 50,34% / -9,97 / -11,41 |
| **M7: Econ. Gate (3-st)** | 48 / 41,67% / -26,42 / -46,56 | 722 / 46,95% / -10,17 / -15,05 | 0 (cov 0%) | 421 / 52,02% / -9,85 / -13,44 |

**Conclusão central de M1–M7:** A arquitetura de detecção de oportunidade identifica com boa precisão (`63%–75%`) **quando** ocorrerá volatilidade suficiente para superar custos (`P(|r|>c) AUC = 0,70–0,76` em `h1`), porém **magnitude previsível não implica direção previsível**. Nenhum modelo (M1–M7) atingiu `EV_LCB_95 > 0` em nenhum ativo, período, horizonte ou timeframe.

---

## 5. Fronteira Dinâmica de Custos, Validade Temporal e Regimes

- **Separação de custos e modalidades:** `DynamicEconomicFeasibility` proíbe (`ValueError`) substituir custos de exchange por payout binário de 80% e retorna `INCONCLUSIVE_UNKNOWN_COSTS` sempre que taxa, spread ou slippage forem desconhecidos (nunca substitui por zero). Nos 5 datasets de `PERIOD_C_2026_12` sem `bookTicker`, o spread observado é desconhecido e a viabilidade líquida permanece `INCONCLUSIVE_UNKNOWN_COSTS`.
- **Latência observada vs atraso simulado (`h1`, M1 com book):**
  - Latência observada do feed `bookTicker`: `p50 = 6,0 ms`, `p95 = 9–11 ms`, `p99 = 13–17 ms` (`3.859–9.004` eventos atrasados excluídos).
  - Sob atraso simulado (`SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL`), **meia-vida preditiva = `1,0 barra`**: atrasar 1 barra derruba o WR em **`-3,98 pp`** (BTC Period A: `53,06% -> 49,08%`), **`-5,67 pp`** (BTC Period B: `53,77% -> 48,10%`), **`-3,08 pp`** (ETH Period A) e **`-4,43 pp`** (ETH Period B), eliminando 100% da vantagem bruta.
  - Alargamento de spread reduz o WR em BTC Period B (`55,02% -> 50,90%`); deterioração de fluxo reduz o WR em BTC Period A (`54,03% -> 52,05%`).
- **Desempenho por regime causal (BTC M1 Period A & B, `h1` e `h10`):** nenhum dos 8 regimes (`TREND`, `RANGE_LATERAL`, `HIGH_VOLATILITY`, `LOW_VOLATILITY`, `VOLATILITY_EXPANSION`, `VOLATILITY_CONTRACTION`, `LIQUIDITY_IMBALANCE`, `LOW_LIQUIDITY`) atingiu `net_ev_bps > 0` ou `EV_LCB_95 > 0` (`-4,76` a `-13,20 bps` líquidos; `EV_LCB_95` de `-9,66` a `-26,14 bps`).

---

## 6. Motor de LOSS (Seção 11)

Todos os 9 fatores causais + o filtro baseado no `OpportunityDetector` foram avaliados em M1 com book (`6` datasets, `correlation_not_proven_cause = True`):

| Fator | Média `loss_recall - false_block_risk` | Mín / Máx | Aprovado |
|---|---:|---:|---|
| `L09_UNFAVORABLE_SPREAD` | `+0,82 pp` | `-0,98 / +3,31 pp` | `False` |
| `L01_LATE_ENTRY` | `+0,61 pp` | `-1,41 / +2,42 pp` | `False` |
| `L03_INSUFFICIENT_MOMENTUM` | `+0,24 pp` | `-0,37 / +0,77 pp` | `False` |
| `L06_VOLATILITY_SHOCK` | `+0,17 pp` | `-0,52 / +0,89 pp` | `False` |
| `L04_FALSE_BREAKOUT` | `+0,12 pp` | `-0,93 / +0,62 pp` | `False` |
| `L07_LIQUIDITY_IMBALANCE` | `-0,23 pp` | `-0,94 / +0,86 pp` | `False` |
| `L05_LATERALIZATION` | `-0,47 pp` | `-3,52 / +2,35 pp` | `False` |
| `L08_AGGRESSIVE_FLOW_DETERIORATION` | `-1,37 pp` | `-2,87 / +0,76 pp` | `False` |
| `L02_CONTEXT_DIRECTION_DIVERGENCE` | `-2,04 pp` | `-5,80 / +0,46 pp` | `False` |
| **Filtro OpportunityDetector** | **`-0,60 pp`** | — | **`False`** |

**`any_loss_factor_approved = False`**: nenhum fator nem o filtro de oportunidade evita LOSSes sem bloquear WINs em proporção equivalente.

---

## 7. Anti-Leakage, Correção de Múltiplas Hipóteses e Classificação Final

- **Anti-leakage (perturbação futura):** **`33 / 33` avaliações aprovadas** (`max_abs_diff_movement_features = 0,0`, `regime_label_mismatches_before_split = 0`).
- **Múltiplas hipóteses (global):**
  - **Total catalogadas:** `721`
  - **Efetivamente testadas:** `332`
  - **Sobreviventes BH/FDR (`q = 0,05`):** **`0`**
  - **Sobreviventes Bonferroni (`α = 0,05`, limiar `0,0001506`):** **`0`**
- **Classificações exatas (Seção 15):**
  - `PROMOTION_CANDIDATE`: **`0`**
  - `NOT_PROMOTED`: **`0`**
  - `NEGATIVE_EDGE`: **`281`**
  - `INSUFFICIENT_EVIDENCE`: **`330`**
  - `DATA_BLOCKED`: **`110`**

---

## 8. Inventário de Limitações e Decisão Técnica Final

1. **Previsibilidade de magnitude ≠ previsibilidade direcional:** A arquitetura da Frente K comprovou que volatilidade/magnitude de curto prazo é genuinamente previsível OOS (`corr = +0,40..+0,42`, `AUC P(|r|>cost) = 0,70–0,76`), mas a direção dos movimentos dentro dessas janelas de alta amplitude permanece estatisticamente indistinguível de ruído após custos documentados (`10,0+ bps` RT taker).
2. **Meia-vida curta do sinal microestrutural:** O único sinal direcional bruto reproduzível (`H5`, `53,1%–53,8%` em BTC/ETH M1 `h1`) possui meia-vida `<= 1` barra e amplitude média menor que a taxa taker documentada.
3. **Limitação de dados públicos:** `bookTicker` histórico da Binance foi descontinuado após março/2024 (`PERIOD_C_2026_12` sem L1 book), e latência real de fill / fila maker / slippage real não estão presentes em dados públicos históricos.
4. **Isolamento de mercados:** Resultados em cripto (`CRYPTO_FUTURES` / `CRYPTO_SPOT`) **não** comprovam nem extrapolam desempenho em `XGLOBAL_OTC`, `FX_SPOT` ou outros mercados.

**DECISÃO TÉCNICA FINAL:** Preservar a baseline congelada, não promover nenhuma hipótese (`PROMOTION_CANDIDATE = 0`), não habilitar ordens reais e manter **`DECISION = AGUARDAR`**.
