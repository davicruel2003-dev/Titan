# TITAN VISION AI — FRENTE H: Auditoria de Microestrutura, Fluxo de Ordens e Novos Alvos Preditivos

**Repositório:** `davicruel2003-dev/Titan`  
**Branch:** `dev/front-h-market-microstructure-orderflow-predictive-edge-2026-12-26` (origem: PR #78, `4666f7f`)  
**Modo:** `OFFLINE_INDEPENDENT_MICROSTRUCTURE_RESEARCH_ONLY`  
**Independência da XGlobal:** `XGLOBAL_DEPENDENCY_ENABLED = False` (zero requisições, documentos, endpoints, credenciais ou autorizações)  
**Dependências pagas obrigatórias:** `PAID_MANDATORY_DEPENDENCY = False`  
**Decisão Operacional Final Obrigatória:** **`AGUARDAR`**

---

## 1. Inventário das Fontes Independentes (Públicas e Gratuitas)

Todas as sondagens foram estritamente read-only em arquivos/APIs públicos, sem login e sem corretora:

| Fonte | Mercado | Custo / Licença | Status da Sondagem | Resolução Temporal | Limitações Reais |
|---|---|---|---|---|---|
| **Binance Public Data Vision — Spot** (`data.binance.vision/data/spot/daily/`) | `CRYPTO_SPOT` | Gratuito (pesquisa) | **HTTP 200 — Baixado** | Microssegundos (16 dígitos desde 2025, normalizados para ms) | Sem arquivos diários históricos de `bookTicker` ou L2 (HTTP 404). |
| **Binance Public Data Vision — UM Futures** (`data.binance.vision/data/futures/um/daily/`) | `CRYPTO_FUTURES` | Gratuito (pesquisa) | **HTTP 200 — Baixado** | Milissegundos (`bookTicker` traz `transaction_time` e `event_time`) | `bookTicker` histórico disponível até 2024 (descontinuado em 2025+); apenas topo de livro (L1), sem L2 multi-nível. |
| **Coinbase Public Market Data** (`api.exchange.coinbase.com`) | `CRYPTO_SPOT` | Gratuito (REST rate-limited) | **HTTP 200 — Snapshot apenas** | Microssegundos ISO-8601 UTC | REST público entrega snapshot L2 ao vivo e trades recentes; sem arquivo histórico L2 multi-dia gratuito. |
| **Kraken Public Market Data** (`api.kraken.com/0/public/`) | `CRYPTO_SPOT` | Gratuito (REST rate-limited) | **HTTP 200 — Snapshot apenas** | Segundos/nanossegundos | `/OHLC` limitado a 720 barras; `/Depth` apenas snapshot ao vivo; `/Trades` exige paginação pesada. |
| **Dukascopy Historical Data** (`datafeed.dukascopy.com/datafeed/`) | `FX_SPOT` | Gratuito (termos restritos de pesquisa) | **Timeout no sandbox** | Milissegundos (`.bi5` horário) | Requisição expirou no ambiente; nenhum dado FX foi inventado ou sintetizado. |

---

## 2. Matriz de Disponibilidade (16 Campos) e Compatibilidade entre Mercados

### 2.1 Disponibilidade dos 16 Campos de Microestrutura
- **Disponíveis em arquivo histórico gratuito (`CRYPTO_SPOT` — Binance Spot `aggTrades`):** `individual_trades`, `aggressive_buy_sell_volume`, `buyer_seller_imbalance`, `trade_imbalance`, `volume_delta`, `order_flow_imbalance`, `trade_frequency`, `flow_acceleration`, `intrabar_volatility` (**9/16**). Indisponíveis historicamente no Spot: `bid_ask`, `spread`, `order_book`, `l2_depth`, `liquidity_change`, `liquidity_imbalance`, `spread_changes` (**7/16**).
- **Disponíveis em arquivo histórico gratuito (`CRYPTO_FUTURES` — Binance UM Futures `aggTrades` + `bookTicker` 2024):** **14/16** campos (todos exceto `order_book` completo e `l2_depth` multi-nível).

### 2.2 Separação Estrita de Mercados (`validate_market_isolation`)
- `CRYPTO_SPOT`, `CRYPTO_FUTURES`, `FX_SPOT`, `CONVENTIONAL_OTHER` e `XGLOBAL_OTC` são isolados por contrato (levantam `ValueError` em qualquer tentativa de equivalência cruzada).
- **Nenhum resultado de Cripto Spot ou Futuros é apresentado como comprovação de vantagem em `XGLOBAL_OTC`** (`otc_settlement_compatible = False`).

---

## 3. Relatório de Qualidade dos Dados Reais Baixados (Fora do Git)

Armazenados exclusivamente em `/workspace/gb107-front-h-data/` (evidência reproduzível em `/workspace/gb107-front-h-audit/results.json`):

| Dataset Isolado | Janela UTC | Barras M1 | Trades Reais (`aggTrades`) | Updates `bookTicker` | Gaps / Dups / OOO | Latência `bookTicker` (`ev - tx`) |
|---|---|---:|---:|---:|---|---|
| `CRYPTO_SPOT:BTCUSDT` | `2026-12-16..2026-12-20` | 7.200 | 6.755.308 | 0 | 0 / 0 / 0 | N/A (sem book histórico) |
| `CRYPTO_SPOT:ETHUSDT` | `2026-12-16..2026-12-20` | 7.200 | 3.895.016 | 0 | 0 / 0 / 0 | N/A (sem book histórico) |
| `CRYPTO_FUTURES:BTCUSDT` | `2026-12-16..2026-12-20` | 7.200 | 12.021.149 | 0 | 0 / 0 / 0 | N/A (`bookTicker` descontinuado 2025+) |
| `CRYPTO_FUTURES:ETHUSDT` | `2026-12-16..2026-12-20` | 7.200 | 7.986.184 | 0 | 0 / 0 / 0 | N/A (`bookTicker` descontinuado 2025+) |
| `CRYPTO_FUTURES:BTCUSDT_BOOK` | `2024-01-01..2024-01-03` | 4.320 | 4.734.021 | 45.996.821 | 0 / 0 / 0 | **p50 = 6 ms, p95 = 9 ms, p99 = 17 ms** (`5.699` eventos atrasados excluídos causalmente) |

**Total real auditado:** **35.391.678 trades individuais** + **45.996.821 atualizações reais de topo de livro** = **81.388.499 eventos reais**.

---

## 4. Hipóteses H1–H8 (Avaliação Independente OOS — Purged WF 4 folds, Embargo 5)

Em `CRYPTO_SPOT` e `CRYPTO_FUTURES` (2026), `H3_SPREAD_AND_LIQUIDITY` e `H5_LIQUIDITY_IMBALANCE` foram honestamente classificados como `DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK`. No dataset `CRYPTO_FUTURES:BTCUSDT_BOOK` (M1, `n = 3.442` OOS), **todas as 8 hipóteses (`H1–H8`)** foram avaliadas empiricamente:

| Hipótese | WR OOS (M1) | `EV_80` (ref.) | `EV_LCB_95` | Brier | AUC | BH/FDR | Bonferroni | Promovida? |
|---|---:|---:|---:|---:|---:|---|---|---|
| `H1_ORDER_FLOW_IMBALANCE` | 48,87% | -0,1204 | -0,1445 | 0,2515 | 0,4845 | NÃO | NÃO | NÃO |
| `H2_VOLUME_DELTA` | 49,68% | -0,1058 | -0,1293 | 0,2507 | 0,4953 | NÃO | NÃO | NÃO |
| `H3_SPREAD_AND_LIQUIDITY` | 49,04% | -0,1173 | -0,1445 | 0,2532 | 0,4841 | NÃO | NÃO | NÃO |
| `H4_AGGRESSIVE_TRADE_FLOW` | 51,07% | -0,0807 | -0,1042 | 0,2505 | 0,5078 | NÃO | NÃO | NÃO |
| **`H5_LIQUIDITY_IMBALANCE`** | **53,37%** | **-0,0393** | **-0,0697** | **0,2496** | **0,5394** | **NÃO** | **NÃO** | **NÃO** |
| `H6_MICROSTRUCTURE_MOMENTUM` | 50,26% | -0,0953 | -0,1204 | 0,2512 | 0,4966 | NÃO | NÃO | NÃO |
| `H7_VOLATILITY_FLOW_INTERACTION` | 48,72% | -0,1230 | -0,1471 | 0,2513 | 0,4823 | NÃO | NÃO | NÃO |
| `H8_MULTI_SCALE_PREDICTIVE` | 50,35% | -0,0937 | -0,1167 | 0,2531 | 0,5093 | NÃO | NÃO | NÃO |

---

## 5–6. Comparação Obrigatória em 5 Vias (OHLCV vs Microestrutura) e Valor Incremental

| Dataset / TF | `n` OOS | `M1` OHLCV | `M2` Microestrutura | `M3` Trade Flow | `M4` Combinado (`EV_LCB_95`) | `M4` Retorno Bruto / Líquido | Status Custos | `M5` Gate | BH / Bonf |
|---|---:|---:|---:|---:|---:|---:|---|---|---|
| `SPOT:BTCUSDT` M1 | 5.750 | 52,14% | 50,75% | 50,85% | 50,00% (-0,1200) | +0,02 / -19,98 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `SPOT:BTCUSDT` M5 | 1.151 | 50,74% | 52,39% | 51,00% | 51,52% (-0,1102) | +0,47 / -19,53 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `SPOT:BTCUSDT` M15 | 287 | 51,92% | 51,57% | 51,22% | 51,92% (-0,1408) | -1,02 / -21,02 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `SPOT:ETHUSDT` M1 | 5.731 | 52,10% | 51,32% | 50,38% | 51,65% (-0,0882) | +0,07 / -19,93 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `SPOT:ETHUSDT` M5 | 1.145 | 53,01% | 52,31% | 51,70% | 52,84% (-0,0930) | +0,92 / -19,08 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `SPOT:ETHUSDT` M15 | 287 | 48,43% | 47,74% | 52,26% | 51,22% (-0,1662) | +2,15 / -17,85 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `FUT:BTCUSDT` M1 | 5.743 | 52,97% | 52,03% | 53,44% | 51,51% (-0,0933) | +0,06 / -9,94 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `FUT:BTCUSDT` M5 | 1.149 | 51,35% | 49,17% | 52,74% | 50,57% (-0,1258) | +0,38 / -9,62 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `FUT:BTCUSDT` M15 | 287 | 52,96% | 48,08% | 50,17% | 52,61% (-0,1282) | -0,66 / -10,66 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `FUT:ETHUSDT` M1 | 5.725 | 52,24% | 50,85% | 51,09% | 51,67% (-0,0888) | +0,11 / -9,89 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `FUT:ETHUSDT` M5 | 1.147 | 51,53% | 50,57% | 52,22% | 51,61% (-0,1180) | -0,03 / -10,03 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| `FUT:ETHUSDT` M15 | 287 | 49,48% | 53,66% | 53,31% | 52,26% (-0,1470) | +0,63 / -9,37 bps | `INCONCLUSIVE_UNKNOWN_COSTS` | 100% AG | 0/9 / 0 |
| **`FUT:BTCUSDT_BOOK` M1** | **3.442** | **49,94%** | **52,96%** | **50,12%** | **52,61% (-0,0796)** | **+0,06 / -9,97 bps** | **`COMPLETE_DOCUMENTED_AND_OBSERVED`** | **100% AG** | **0/11 / 0** |
| `FUT:BTCUSDT_BOOK` M5 | 519 | 53,76% | 51,45% | 52,02% | 53,18% (-0,1019) | +0,01 / -10,02 bps | `COMPLETE_DOCUMENTED_AND_OBSERVED` | 100% AG | 0/11 / 0 |
| `FUT:BTCUSDT_BOOK` M15 | 173 | 46,24% | 49,71% | 53,76% | 50,87% (-0,1676) | +0,55 / -9,48 bps | `COMPLETE_DOCUMENTED_AND_OBSERVED` | 100% AG | 0/11 / 0 |

- **Achado científico central:** em `FUT:BTCUSDT_BOOK` M1, o desequilíbrio de liquidez de topo de livro (`H5`) elevou o sinal OOS de `49,94%` (OHLCV) para `53,37%` (`AUC = 0,5394`, `liq_imb_z20` e `liq_imb_mean` no Top-4 de permutação OOS). Porém, **o ganho permanece muito abaixo do breakeven de `55,56%` (`EV_LCB_95 = -0,0697`) e é totalmente absorvido pelos custos de execução (`+0,06 bps` bruto vs `-9,97 bps` líquido)**.
- **Total de hipóteses promovidas:** **`0`** (`0` sobreviventes BH/FDR, `0` sobreviventes Bonferroni).

---

## 7. Avaliação dos Novos Alvos Preditivos (Separados do WR Direcional de 1 Candle)

`separate_from_1candle_directional_wr = True`. Em `CRYPTO_FUTURES:BTCUSDT_BOOK` (M1):
- **Retorno futuro contínuo (1 barra, Ridge OOS):** `R² = -0,0330`, `IC = +0,0523`, bruto `-0,06 bps`, líquido `-10,08 bps` (`slip 2 bps: -14,08 bps`; `slip 5 bps: -20,08 bps`).
- **MFE / MAE (horizonte 5 barras):** `MFE = 12,03 bps`, `MAE = 12,76 bps` (razão `0,94x`).
- **First-Passage simétrico (`±1,0σ`, H=10):** `n = 3.305`, `AUC = 0,5055`, `Brier = 0,2694`, `BSS = -0,0788`.
- **Triple Barrier (`±1,5σ`, H=10):** `n = 3.441`, `AUC = 0,4872`, `Brier = 0,2759`, `BSS = -0,1039`, bruto `-0,59 bps`, líquido `-10,62 bps`.
- **Movimento ajustado ao custo (`|r_{t+1}| > taxa + spread`):** apenas **`14,3%`** das barras M1 em UM Futures (`10 bps` ida-e-volta) e **`3,4%–4,7%`** no Spot (`20 bps` ida-e-volta) superam o custo mínimo de transação.

---

## 8–10. Modelo de Custos, Análise de LOSS com Microestrutura e Estabilidade por Regime

- **Custos documentados:** Spot VIP0 taker `10,0 bps/lado` (`20,0 bps` ida-e-volta, `INCONCLUSIVE_UNKNOWN_COSTS` por falta de spread histórico observado); UM Futures VIP0 taker `5,0 bps/lado` (`10,0 bps` ida-e-volta) + spread observado de `0,025 bps` em `BTCUSDT_BOOK` (`COMPLETE_DOCUMENTED_AND_OBSERVED`).
- **Antecipação de LOSS (com `false_block_risk`):** em `BTCUSDT_BOOK` M1, todos os 5 sinais (`adverse_order_flow_pressure`, `momentum_loss_low_trade_rate`, `intrabar_volatility_shock`, `spread_widening_p80`, `adverse_liquidity_imbalance`) apresentaram separação líquida (`loss_recall - false_block_risk`) entre **`-1,34 pp` e `+0,88 pp`** (`incremental_loss_filter_justified = False`).
- **Estabilidade por regime (`M4`, `BTCUSDT_BOOK` M1):** `NEUTRAL` (`n = 3.117`, WR `52,68%`, `EV_80 = -0,0518`), `ADVERSE_LOSS_REGIME` (`n = 325`, WR `49,54%`, `EV_80 = -0,1083`).

---

## 11–14. Testes de Leakage, Regressão, CI e Verificação das Travas

- **Anti-leakage por perturbação futura:** **`max_abs_diff = 0,0`** em todos os 5 datasets e todas as hipóteses `H1–H8` (incluindo `H8` multi-escala e `H3/H5` com `bookTicker`).
- **15 blocos obrigatórios de regressão e integridade:** implementados em `backend/tests/test_front_h_microstructure_orderflow.py` sem remover ou enfraquecer nenhum teste existente/ignorado.
- **Travas e 5 SHA-256 protegidos:** 100% preservados e idênticos antes e depois; holdout congelado (`feaa47ec...5af`) intocado; zero merge, deploy ou alteração em produção.

---

## 15. Decisão Técnica Final

Nenhuma hipótese de microestrutura (`H1–H8`), modelo combinado (`M2–M5`) ou alvo alternativo demonstrou `EV_LCB_95 > 0`, sobrevivência a BH/FDR + Bonferroni ou retorno líquido positivo após custos documentados. A baseline congelada é mantida e o gate permanece 100% em abstenção.

**DECISÃO OPERACIONAL FINAL OBRIGATÓRIA: `AGUARDAR`.**
