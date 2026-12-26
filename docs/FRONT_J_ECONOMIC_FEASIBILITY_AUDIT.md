# TITAN VISION AI — FRENTE J: Viabilidade Econômica, Horizontes Preditivos e Limites Estruturais

**Data:** 2026-12-26  
**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/front-j-economic-feasibility-predictive-horizons-2026-12-26`  
**Origem obrigatória:** PR #80 — Frente I (`7aa8f23a57f8bcc0c8e1aeb7a0c083c38e460f99`)  
**Artefato reproduzível (fora do Git):** `/workspace/gb109-front-j-audit/results.json` (2.522.040 bytes)  
**Decisão Operacional:** **`AGUARDAR`**

---

## 1. Travas de Segurança e Governança (Inalteradas)

| Trava / Constante | Valor Verificado |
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
Todos os cinco SHA-256 foram verificados antes e após a execução:
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` (**MATCH**)
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` (**MATCH**)
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` (**MATCH**)
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (**MATCH**)
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` (**MATCH**)

---

## 2. Auditoria Consolidada das Frentes B–I e Reprodutibilidade Independente

Todos os artefatos das Frentes B–I (`/workspace/gb101-front-b-audit` até `/workspace/gb108-front-i-audit`) foram auditados sem tratar relatórios anteriores como novos experimentos:
- **Reprodução independente da Frente H (`BTCUSDT` UM Futures, `2024-01`, M1, `n_oos = 3.442`):**
  - `H5_LIQUIDITY_IMBALANCE`: WR = **`53,3701%`** (`abs_diff = 0,0`), AUC = **`0,539369`** (`abs_diff = 0,0`), `exact_reproduction = True`.
- **Reprodução independente da Frente I (`BTCUSDT` UM Futures, `2024-03`, M1, `n_oos = 2.294`):**
  - `H5_LIQUIDITY_IMBALANCE`: WR = **`53,8361%`** (`abs_diff = 0,0`), AUC = **`0,552357`** (`abs_diff = 0,0`), `exact_reproduction = True`.
- **Divergências e dependências registradas:**
  - Frentes B/C avaliaram observações históricas de liquidação binária XGlobal OTC (contrato de payout 80%); Frentes G/H/I/J avaliam dados públicos convencionais de cripto (Binance Spot e UM Futures) com taxa/spread próprios e **nunca** alegam equivalência com OTC.
  - O arquivo público gratuito de `bookTicker` histórico da Binance foi descontinuado após março/2024 (`2024-04-01` = HTTP 404), tornando microestrutura L1 (`H5`, spread observado) `DATA_BLOCKED` no período `2026-12`.
  - Latência real de preenchimento de ordens (`fill latency`), posição em fila maker e slippage real não existem nos históricos públicos.

---

## 3. Dados Reais Efetivamente Utilizados (11 Datasets, 327.908.442 Eventos Reais)

Fonte pública, gratuita e read-only: **Binance Public Data Vision** (reutilizando os 11 datasets já cacheados e verificados em `/workspace/gb107-front-h-data/processed/` e `/workspace/gb108-front-i-data/processed/`; 57.600 barras M1, 51.984.842 `aggTrades` e 275.923.600 `bookTicker`; `0` lacunas, `0` duplicidades, períodos cronológicos estritamente separados):
- **`PERIOD_A_2024_01` (`2024-01-01..03`, `CRYPTO_FUTURES` UM, `bookTicker` real):** `BTCUSDT`, `ETHUSDT`, `SOLUSDT` (4.320 M1 cada).
- **`PERIOD_B_2024_03` (`2024-03-01..02`, `CRYPTO_FUTURES` UM, `bookTicker` real):** `BTCUSDT`, `ETHUSDT`, `SOLUSDT` (2.880 M1 cada).
- **`PERIOD_C_2026_12` (`2026-12-16..20`, `bookTicker = DATA_BLOCKED`):** `CRYPTO_SPOT` (`BTCUSDT`, `ETHUSDT`, `SOLUSDT`) e `CRYPTO_FUTURES` (`BTCUSDT`, `ETHUSDT`), 7.200 M1 cada.

Total de avaliações dataset × timeframe: **33** (`M1`, `M5`, `M15`).

---

## 4. Fronteira de Viabilidade Econômica (Separação Estrita de Modalidades)

A função `validate_modality_separation` bloqueia programaticamente (`ValueError`) qualquer tentativa de usar payout binário de 80% como substituto dos custos de uma operação em exchange convencional.

### 4.A. Previsão Direcional Binária (Contrato de Payout)
- Hipóteses explícitas: stake = `1,0`, ganho no WIN = `+payout`, perda no LOSS = `-1,0`, custo explícito adicional = `c >= 0`.
- Breakeven teórico exato: `WR_be = (1 + c) / (1 + payout)`.
- Para **payout = 80% (`c = 0`)**: **`WR_be = 55,56%`** (`5/9 = 0,555556`).
- **Fronteira amostral para `EV_LCB_95 > 0` (payout 80%, `c = 0`):**
  - `n = 100`: requer WR >= **`63,73%`** (i.i.d.) ou **`67,05%`** (autocorrelação 2x).
  - `n = 500`: requer WR >= **`59,21%`** (i.i.d.) ou **`60,72%`** (2x).
  - `n = 1.000`: requer WR >= **`58,14%`** (i.i.d.) ou **`59,21%`** (2x).
  - `n = 3.000`: requer WR >= **`57,05%`** (i.i.d.) ou **`57,67%`** (2x).
- **Trade-off cobertura vs abstenção (3.000 oportunidades base):** reduzir cobertura de `100%` para `10%` (`n_eff = 300`) eleva o WR mínimo para `EV_LCB_95 > 0` de `57,38%` para **`61,33%`**.

### 4.B. Previsão de Retorno em Exchange Convencional (`BTCUSDT` UM Futures, Period A, M1)
Fórmula exata de breakeven sob retornos simétricos: `WR_be = 0,5 + custo_rt_bps / (2 * E[|r_h|])`.

| Horizonte | `E[|r_h|]` (bps) | `std(r_h)` (bps) | Custo 2 bps (Simulado) → `WR_be` | Custo 5 bps (Simulado) → `WR_be` | Custo 10 bps (VIP0 Taker Documentado) → `WR_be` | Possível com `WR <= 100%` a 10 bps? | `IC_be` (10 bps) |
|---|---:|---:|---:|---:|---:|---|---:|
| **H1 (1 min)** | **5,77** | 11,83 | 67,33% | 93,31% | **Impossível (>100%)** | **NÃO (`False`)** | **Impossível** |
| **H2 (2 min)** | **8,20** | 16,60 | 62,20% | 80,50% | **Impossível (>100%)** | **NÃO (`False`)** | 0,7552 |
| **H3 (3 min)** | **10,04** | 19,41 | 59,96% | 74,91% | 99,82% | Sim (extremo) | 0,6458 |
| **H5 (5 min)** | **12,84** | 24,14 | 57,79% | 69,47% | 88,95% | Sim | 0,5191 |
| **H10 (10 min)** | **18,09** | 33,15 | 55,53% | 63,82% | 77,65% | Sim | 0,3781 |

**Conclusão estrutural central:** Em M1 `H1` e `H2` de `BTCUSDT` (`E[|r_1|] = 4,92–5,77 bps`), **nem mesmo um oráculo perfeito com 100% de acerto cobre a taxa taker documentada VIP0 de `10,0 bps` round-trip**. Para `PERIOD_C_2026_12` (sem spread observado), o status de custo é rigorosamente **`INCONCLUSIVE_UNKNOWN_COSTS`** e nenhuma viabilidade é declarada.

---

## 5. Horizontes Preditivos (`h = 1, 2, 3, 5, 10`) e Reavaliação do `H5_LIQUIDITY_IMBALANCE`

Todos os horizontes usaram **Purged Walk-Forward com embargo `max(5, h)`** (garantindo zero sobreposição de rótulos entre treino e teste), **Moving Block Bootstrap com bloco `max(20, 2h)`** e checagem complementar não-sobreposta (`step = h`).

### 5.1. `BTCUSDT` M1 (`CRYPTO_FUTURES` com `bookTicker` real)

| Período | Horizonte | OHLCV WR | H4 WR | **H5 WR** | SREF WR | COMB WR | H5 Gross (bps) | H5 Net Floor (bps) | H5 Net LCB95 (bps) | H5 `R²` | H5 `IC` | H5 FP WR | H5 TB WR (Net bps) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Period A** (`2024-01`) | **H1** | 49,94% | 51,08% | **53,37%** | 50,55% | 52,70% | +0,14 | **-9,89** | **-10,38** | -0,0004 | +0,0204 | 52,65% | 52,69% (-9,89) |
| **Period A** | **H2** | 49,75% | 50,42% | 50,22% | 50,71% | 50,33% | +0,13 | **-9,89** | **-10,45** | -0,0009 | +0,0079 | 52,56% | 50,33% (-9,80) |
| **Period A** | **H3** | 49,70% | 50,30% | 49,17% | 51,06% | 49,78% | -0,44 | **-10,47** | **-11,71** | -0,0033 | -0,0293 | 50,51% | 49,23% (-10,34) |
| **Period A** | **H5** | 51,64% | 50,13% | 50,10% | 50,57% | 50,45% | -0,54 | **-10,56** | **-12,63** | -0,0045 | -0,0444 | 45,94% | 50,19% (-10,36) |
| **Period A** | **H10** | 50,35% | 50,38% | 51,25% | 51,77% | 50,00% | -0,11 | **-10,14** | **-14,04** | -0,0108 | -0,0857 | 47,57% | 51,34% (-9,85) |
| **Period B** (`2024-03`) | **H1** | 50,35% | 49,96% | **53,84%** | 49,69% | 53,92% | +0,48 | **-9,53** | **-9,82** | +0,0047 | +0,0944 | 57,70% | 54,01% (-9,52) |
| **Period B** | **H2** | 52,65% | 50,57% | 51,52% | 50,83% | 53,83% | +0,37 | **-9,65** | **-10,10** | -0,0029 | +0,0459 | 51,86% | 51,74% (-9,57) |
| **Period B** | **H3** | 51,83% | 49,78% | 51,78% | 48,91% | 51,48% | +0,37 | **-9,64** | **-10,14** | -0,0059 | +0,0208 | 52,42% | 51,96% (-9,56) |
| **Period B** | **H5** | 49,39% | 49,22% | 50,52% | 50,00% | 50,87% | -0,01 | **-10,03** | **-10,65** | -0,0100 | +0,0076 | 50,87% | 50,30% (-10,04) |
| **Period B** | **H10** | 49,26% | 49,26% | 51,44% | 50,09% | 52,23% | +0,35 | **-9,67** | **-10,71** | -0,0164 | -0,0002 | 50,97% | 51,70% (-9,34) |

### 5.2. Cross-Asset (`ETHUSDT` & `SOLUSDT` M1) e Timeframes `M5` / `M15`
- **`ETHUSDT` M1 (`H1` → `H2`):** Period A `52,88%` (net `-9,85 bps`) → `50,84%` (net `-10,53 bps`); Period B `52,93%` (net `-9,91 bps`) → `50,24%` (net `-10,22 bps`).
- **`SOLUSDT` M1 (`H1`):** Period A `50,46%` (net `-10,28 bps`); Period B `50,02%` (net `-9,98 bps`) — confirma ausência de generalização.
- **`M5` e `M15` (`H1..H5`):** nenhum recorte atingiu retorno líquido positivo ou `EV_LCB_95 > 0` (`net_ev_bps` entre `-8,45` e `-21,63 bps`; `net_bps_lcb_95` entre `-10,79` e `-46,53 bps`).

**Dilema estrutural demonstrado:** Em `H1`, existe um sinal microestrutural real mas o movimento médio (`~5 bps`) é menor que a taxa taker (`10 bps`). Em horizontes maiores (`H3–H10`, `M5–M15`), o movimento médio cresce, mas o sinal `H5` se dissipa completamente.

---

## 6. Tempo de Decisão, Latência Observada e Degradação por Atraso Simulado

Separação rigorosa:
- **Latência de feed observada (`OBSERVED_FEED_LATENCY_FROM_EXCHANGE_TIMESTAMPS`, `bookTicker` `event_time - transaction_time`):**
  - `BTCUSDT` Period A: `p50 = 6,0 ms`, `p95 = 9,0 ms`, `p99 = 17,0 ms`, `max = 1.238,0 ms` (`5.699` eventos atrasados excluídos).
  - `BTCUSDT` Period B: `p50 = 6,0 ms`, `p95 = 11,0 ms`, `p99 = 16,0 ms`, `max = 2.063,0 ms` (`8.422` excluídos).
  - `ETHUSDT` Period A/B: `p50 = 6,0 ms`, `p95 = 9,0 ms`, `p99 = 13–15 ms` (`3.859 / 9.004` excluídos).
- **Degradação por atraso simulado de execução (`SIMULATED_EXECUTION_DELAY_NOT_OBSERVED_FILL`, M1 `H1`, `H5`):**
  - `BTCUSDT` Period A: `d=0` WR `53,37%` (`+0,14 bps`) → **`d=1 barra` WR `49,46%` (`-3,91 pp`, `-0,33 bps`)** → `d=2` `48,75%` → `d=3` `48,86%`.
  - `BTCUSDT` Period B: `d=0` WR `53,84%` (`+0,48 bps`) → **`d=1 barra` WR `48,16%` (`-5,68 pp`, `-0,36 bps`)** → `d=2` `49,36%` → `d=3` `49,69%`.
  - `ETHUSDT` Period A/B: `d=0` WR `52,88% / 52,93%` → **`d=1 barra` WR `49,87% / 48,72%` (`-3,01 pp / -4,20 pp`)**.
- **Conclusão:** **100% da vantagem bruta do `H5` evapora em apenas 1 barra de atraso** — o sinal é estritamente intra-minuto / microestrutural de curtíssima meia-vida.

---

## 7. Abstenção Seletiva, Cobertura e Falsos Bloqueios (`BTCUSDT` M1 `H1`)

- **Period A (`n = 3.442`):** em `thr = 0,50` (100% cobertura), WR `53,37%`, líquido `-9,89 bps` (`net_LCB95 = -10,44 bps`). Em `thr = 0,56` (cobertura `32,1%`, `n = 1.104`), WR sobe para `55,34%`, líquido `-9,50 bps` (`net_LCB95 = -10,13 bps`, `loss_avoid_rate = 69,3%` vs `false_block_rate = 66,7%`). Em `thr = 0,60` (cobertura `7,8%`, `n = 268`), WR cai para `53,36%` (`net_LCB95 = -11,46 bps`).
- **Period B (`n = 2.294`):** em `thr = 0,60` (cobertura `17,5%`, `n = 401`), WR sobe para `59,35%` (`+1,02 bps` bruto), mas líquido segue negativo em **`-8,99 bps`** (`net_LCB95 = -9,55 bps`, `bin_LCB95 = -0,0035`, `loss_avoid_rate = 84,6%` vs `false_block_rate = 80,7%`).
- **Conclusão:** Nenhum limiar de abstenção produziu `EV_LCB_95 > 0` líquido nem estabilidade entre Period A e Period B. `100% AGUARDAR` é explicitamente marcado como `ALL_AGUARDAR_NOT_A_WINNING_STRATEGY`.

---

## 8. Persistência e Transições de Regimes Causais (Classificador da Frente I Reutilizado)

Nenhum regime novo foi criado e nenhuma generalização para OTC foi alegada (`new_regimes_invented = False`, `otc_generalization_claimed = False`):
- **Persistência (`BTCUSDT` M1):** `RANGE_LATERAL` é o regime dominante e mais persistente (frequência `37,6% / 43,0%`, duração média `2,51 / 2,73` barras, autotransição `61,5% / 65,1%`), seguido por `VOLATILITY_EXPANSION` (`1,92 / 1,94` barras, autotransição `49,6% / 52,2%`). Regimes de liquidez (`LIQUIDITY_IMBALANCE`, `LOW_LIQUIDITY`) têm baixa persistência (`1,18–1,34` barras, autotransição `16%–26%`).
- **Estabilidade de limiares `±15%`:** concordância de `80,6%–84,2%`.
- **Desempenho OOS por regime:** embora `VOLATILITY_CONTRACTION` (`58,44% / 61,43%`) e `LIQUIDITY_IMBALANCE` (`57,18% / 55,33%`) mostrem WR bruto elevado, **todos os regimes permanecem economicamente negativos após custos** (`net_ev_bps` entre `-8,04` e `-11,23 bps`, `net_LCB95 <= -9,52 bps`). Regimes com `n_oos < 50` (`LOW_VOLATILITY`, `BUY_PRESSURE`, `SELL_PRESSURE`) foram classificados como `INSUFFICIENT_EVIDENCE`.

---

## 9. Diagnóstico do Motor de LOSS (10 Fatores Causais)

Todos os 10 fatores causais pré-entrada da Frente I foram reavaliados considerando horizontes e custos, com separação explícita `correlation_not_proven_cause = True`:
- Melhores médias de `loss_recall - false_block_risk` nos 6 datasets M1 com book: `L09_UNFAVORABLE_SPREAD` (`+0,80 pp`, faixa `[-1,68 pp, +2,59 pp]`) e `L01_LATE_ENTRY` (`+0,73 pp`, faixa `[-1,21 pp, +2,86 pp]`).
- **Nenhum dos 10 fatores** atingiu utilidade incremental consistente (`any_loss_factor_justified = False`); todos bloqueiam WINs em proporção praticamente equivalente aos LOSSes.

---

## 10. Protocolo Estatístico, Controle de Múltiplas Hipóteses e Classificação Final

- **Testes de perturbação futura e purga entre horizontes:** **`33 / 33` aprovados** (`all_anti_leakage_passed = True`, `max_abs_diff = 0,0`, `fold_overlap_violations = 0`).
- **Múltiplas hipóteses (global):**
  - **Total de hipóteses catalogadas:** **`560`**
  - **Total efetivamente testadas (não bloqueadas e `n >= 30`):** **`435`**
  - **Sobreviventes BH/FDR (`q = 0,05`):** **`0`**
  - **Sobreviventes Bonferroni (`α = 0,05`, limiar `0,00011494`):** **`0`**
- **Classificação exata nas 5 categorias obrigatórias (Seção 11):**
  - `PROMOTION_CANDIDATE`: **`0`**
  - `NEGATIVE_EDGE`: **`270`**
  - `NOT_PROMOTED`: **`120`**
  - `INSUFFICIENT_EVIDENCE`: **`90`**
  - `DATA_BLOCKED`: **`80`**

---

## 11. Decisão Técnica Final Fundamentada

Os dados reais disponíveis demonstram um **limite estrutural objetivo** do problema atual:
1. Em **exchange convencional sob taxa VIP0 taker (`10 bps` RT)**, o horizonte M1 (`H1–H2`) tem amplitude média `E[|r|] ≈ 5–8 bps`, tornando o breakeven **matematicamente impossível mesmo para um oráculo perfeito (`WR = 100%`)**.
2. Em **horizontes mais longos (`H3–H10`, `M5–M15`)**, onde a amplitude média supera `10 bps`, o sinal microestrutural `H5` se dissipa completamente (meia-vida < 1 minuto, comprovada tanto pela degradação `H1 → H2` quanto pelo atraso simulado de 1 barra).
3. Em **contrato binário de payout 80%**, o breakeven teórico de `55,56%` (e `>= 57,05%–61,33%` para `EV_LCB_95 > 0`) tampouco é atingido de forma estável e corrigida por múltiplas hipóteses (`0/435` sobreviventes).

Portanto, a baseline congelada é integralmente preservada e a decisão operacional permanece:

**`DECISION = AGUARDAR`**
