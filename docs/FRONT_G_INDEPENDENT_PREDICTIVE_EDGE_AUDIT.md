# TITAN VISION AI — FRENTE G: Descoberta Independente de Vantagem Estatística, Otimização do Motor de LOSS e Evolução Preditiva

- **Repositório:** `davicruel2003-dev/Titan`
- **Branch base:** `dev/front-e-consolidated-audit-staging-prospective-readiness-2026-12-26` (`029a1fe`, PR #77)
- **Branch isolada:** `dev/front-g-independent-predictive-edge-loss-engine-2026-12-26`
- **Independência total da XGlobal:** `XGLOBAL_DEPENDENCY_ENABLED = False` (zero solicitações, documentos, endpoints, credenciais ou aguardo da XGlobal)
- **Evidência JSON reproduzível (fora do repo):** `/workspace/gb106-front-g-audit/results.json`
- **Decisão Operacional Final Obrigatória:** **`AGUARDAR`** (aplicativo NÃO está pronto para operações reais)

---

## Travas de Governança Preservadas

- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = "DISABLED"`
- `HOLDOUT = "FROZEN_AND_UNTOUCHED"` (`feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`)
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `SYNTHETIC_DATA = "PROHIBITED"`
- `MARTINGALE = "1.0x_HARD_BLOCKED"`
- `XGLOBAL_DEPENDENCY_ENABLED = False`

---

## 1. Inventário Atualizado dos Dados Disponíveis

Separação estrita por classe de dado:

1. **`REAL_OBSERVED` (`/workspace/gb70-audit/union_obs.json`, somente leitura):** `51` observações reais (`20 WIN`, `25 LOSS`, `1 EMPATE`, `5 PENDING`; `0` recibos independentes de execução).
2. **`HISTORICAL_DEV` (`/workspace/titan-archive/m1/*.csv`, estritamente `rows < 43.586` e `t < 1797021420000`):** `10` ativos OTC × `43.586` barras M1 = `435.860` barras M1 (`2026-11-11` a `2026-12-11` UTC). Holdout congelado **100% intocado**.
3. **`DERIVED_TIMEFRAMES` (agregação estrita de buckets completos, zero preenchimento sintético):**
   - **M5:** `8.714` barras completas/ativo (`6` buckets parciais descartados por ativo).
   - **M15:** `2.902` barras completas/ativo (`5` buckets parciais descartados por ativo).
4. **`TEST_FIXTURES`:** fixtures sintéticas isoladas exclusivamente para testes unitários, **nunca** utilizadas como evidência de desempenho (`SYNTHETIC_DATA = "PROHIBITED"`).

---

## 2. Cobertura e Integridade por Ativo e Timeframe

| Ativo | M1 (barras) | Gaps M1 | Dups / Erros OHLC | Ties M1 | Chop / Trend | M5 (incomp.) | M15 (incomp.) | Período UTC |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `ADAUSDT.OTC` | 43.586 | 4 | 0 / 0 | 4,08% | 61,9% / 7,4% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `BTCUSDT.OTC` | 43.586 | 4 | 0 / 0 | 0,00% | 63,4% / 6,7% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `ETHUSDT.OTC` | 43.586 | 4 | 0 / 0 | 0,19% | 62,0% / 7,2% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `EURGBP.OTC` | 43.586 | 4 | 0 / 0 | 2,88% | 62,2% / 7,0% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `EURUSD.OTC` | 43.586 | 4 | 0 / 0 | 2,50% | 62,9% / 7,1% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `GBPUSD.OTC` | 43.586 | 4 | 0 / 0 | 2,58% | 62,5% / 6,8% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `GOOGLUSDT.OTC` | 43.586 | 4 | 0 / 0 | 1,72% | 62,9% / 6,6% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `SOLUSDT.OTC` | 43.586 | 4 | 0 / 0 | 2,01% | 62,1% / 7,3% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `USDJPY.OTC` | 43.586 | 4 | 0 / 0 | 0,03% | 62,6% / 6,5% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |
| `XRPUSDT.OTC` | 43.586 | 4 | 0 / 0 | 1,14% | 61,8% / 6,8% | 8.714 (6) | 2.902 (5) | 2026-11-11..12-11 |

- **Achado estrutural:** ~62–63% das barras em todos os 10 ativos estão em regime lateral/CHOP (`efficiency_ratio < 0,25`) e apenas ~6,5–7,4% em tendência forte (`> 0,50`). Zero violações OHLC e zero duplicidades nos CSVs dev.

---

## 3. Análise LOSS por LOSS (25 Perdas Reais em `union_obs.json`)

Regra causal estrita cumprida (`uses_future_info_in_pre_decision = False`): **25/25 perdas já haviam sido vetadas antes da decisão** (`19 VETOED_META`, `6 VETOED_CERT`). O risco de falso bloqueio (`false_block_risk`) mede a fração exata dos `20 WIN` reais que acionam o mesmo gatilho pré-decisão.

| ID | Ativo | TF | Dir | Causa Primária | Causas Secundárias | Conf. | Risco Falso Bloqueio (WINs) |
|---:|---|---|---|---|---|---|---:|
| 1964 | EURUSD.OTC | 5m | VENDA | `ENTRADA_ATRASADA` | `DIVERGENCIA_INDICADORES, MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2139 | ADAUSDT.OTC | 5m | VENDA | `DIVERGENCIA_INDICADORES` | `MOMENTUM_INSUFICIENTE, MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |
| 2251 | BTCUSDT.OTC | 15m | VENDA | `MOMENTUM_INSUFICIENTE` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 20,0% (4/20) |
| 2346 | XRPUSDT.OTC | 5m | VENDA | `MOMENTUM_INSUFICIENTE` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 20,0% (4/20) |
| 2382 | EURUSD.OTC | 5m | VENDA | `DIVERGENCIA_INDICADORES` | `MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |
| 2479 | EURUSD.OTC | 5m | VENDA | `ENTRADA_ATRASADA` | `DIVERGENCIA_INDICADORES, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2513 | GOOGLUSDT.OTC | 1m | COMPRA | `PROBLEMA_DE_CLASSIFICACAO` | — | MEDIUM | 100,0% (20/20) |
| 2514 | XRPUSDT.OTC | 1m | VENDA | `MERCADO_LATERAL` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 25,0% (5/20) |
| 2515 | BTCUSDT.OTC | 1m | VENDA | `PROBLEMA_DE_CLASSIFICACAO` | — | MEDIUM | 100,0% (20/20) |
| 2551 | GOOGLUSDT.OTC | 1m | COMPRA | `ENTRADA_ATRASADA` | `MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2563 | SOLUSDT.OTC | 1m | VENDA | `MERCADO_LATERAL` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 25,0% (5/20) |
| 2593 | SOLUSDT.OTC | 5m | VENDA | `ENTRADA_ATRASADA` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2594 | GOOGLUSDT.OTC | 5m | COMPRA | `ENTRADA_ATRASADA` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2599 | SOLUSDT.OTC | 5m | VENDA | `MOMENTUM_INSUFICIENTE` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 20,0% (4/20) |
| 2600 | GOOGLUSDT.OTC | 5m | COMPRA | `MERCADO_LATERAL` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 25,0% (5/20) |
| 2619 | BTCUSDT.OTC | 15m | VENDA | `DIVERGENCIA_INDICADORES` | `MOMENTUM_INSUFICIENTE, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |
| 2625 | XRPUSDT.OTC | 5m | VENDA | `ENTRADA_ATRASADA` | `MOMENTUM_INSUFICIENTE, MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2653 | XRPUSDT.OTC | 5m | VENDA | `MOMENTUM_INSUFICIENTE` | `MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 20,0% (4/20) |
| 2728 | SOLUSDT.OTC | 5m | VENDA | `ENTRADA_ATRASADA` | `DIVERGENCIA_INDICADORES, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2763 | EURUSD.OTC | 5m | VENDA | `ENTRADA_ATRASADA` | `MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 30,0% (6/20) |
| 2802 | ETHUSDT.OTC | 5m | VENDA | `DIVERGENCIA_INDICADORES` | `PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |
| 2804 | ADAUSDT.OTC | 5m | VENDA | `DIVERGENCIA_INDICADORES` | `MOMENTUM_INSUFICIENTE, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |
| 2836 | XRPUSDT.OTC | 5m | VENDA | `DIVERGENCIA_INDICADORES` | `MOMENTUM_INSUFICIENTE, MERCADO_LATERAL, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |
| 2837 | EURUSD.OTC | 5m | VENDA | `PROBLEMA_DE_CLASSIFICACAO` | — | MEDIUM | 100,0% (20/20) |
| 2972 | XRPUSDT.OTC | 5m | VENDA | `DIVERGENCIA_INDICADORES` | `MOMENTUM_INSUFICIENTE, PROBLEMA_DE_CLASSIFICACAO` | HIGH | 50,0% (10/20) |

---

## 4. Diagnóstico do Motor de LOSS Causal (12 Categorias + `CausalPreEntryLossRiskModel`)

- **Anti-vazamento verificado:** `max_abs_diff = 0,0` em M1, M5 e M15 sob perturbação futura.
- **Resultado crítico nos `435.025` OOS (M1: `171.403 LOSS / 171.320 WIN`, M5: `34.566 / 34.635`, M15: `11.629 / 11.472`):**
  - Em **todas** as categorias pré-decisão (`MERCADO_LATERAL ~63%`, `MUDANCA_DE_REGIME ~59–64%`, `DIVERGENCIA_INDICADORES ~58%`, `FALSO_ROMPIMENTO ~12–13%`, `MOMENTUM_INSUFICIENTE ~9%`, `ENTRADA_ATRASADA ~8%`, `VOLATILIDADE_EXCESSIVA ~0,5%`), a incidência em **LOSS** e o **risco de falso bloqueio em WIN** diferem por menos de `±1,3 pp`.
  - O `CausalPreEntryLossRiskModel` obteve `Brier = 0,2503` (`BSS = -0,0010`) em M1, `0,2510` (`BSS = -0,0038`) em M5 e `0,2532` (`BSS = -0,0131`) em M15.
  - **Conclusão do diagnóstico:** filtros puramente OHLCV não conseguem separar perdas de ganhos nestas séries OTC sem bloquear a mesma proporção de ganhos; o papel correto do motor de LOSS hoje é alimentar a abstenção honesta (`AGUARDAR`) e evitar sinais espúrios.

---

## 5. Matriz de Hipóteses Preditivas (H1–H6) e Auditoria dos 13 Motores Existentes

- **Anti-vazamento de H1–H6:** `max_abs_diff = 0,0` em M1, M5 e M15.
- **Correção de múltiplas hipóteses (18 testes = 6 hipóteses × 3 timeframes):** **`0/18` promovidos**, **`0/18` sobreviventes BH/FDR**, **`0/18` sobreviventes Bonferroni**.
- **Auditoria dos 13 motores existentes:** nenhum motor adicional demonstrou `EV_LCB_95 > 0`; `Trend`, `Momentum`, `Price Action`, `Support/Resistance`, `Pattern` e `Consensus` permanecem rejeitados para promoção; `Volatility`, `Market Regime`, `Meta-Label` e `Loss Diagnosis` permanecem diagnósticos/causais; `AI Prediction` (`MINIMAL_FROZEN_BASELINE`), `Calibration` (Frente B) e `Risk Filter` (`SmartExperimentalAbstentionGate`) preservados sem redundância.

---

## 6 & 7. Resultados Individuais de M1, M5 e M15 vs Baseline Congelada

Referência econômica: `EV = 0,80 × WR − (1 − WR)`, breakeven = **`55,56%`**.

| Modelo / Hipótese | M1 WR (`342.723`) | M1 `EV_LCB_95` | M5 WR (`69.201`) | M5 `EV_LCB_95` | M15 WR (`23.101`) | M15 `EV_LCB_95` | Promovido? |
|---|---:|---:|---:|---:|---:|---:|---|
| **`MINIMAL_FROZEN_BASELINE`** | **49,99%** | **-0,1027** | **50,05%** | **-0,1046** | **49,66%** | **-0,1166** | Baseline |
| `H1_MA_DISTANCE_SLOPE_ALIGNMENT` | 50,02% (+0,03 pp) | -0,1022 | 50,41% (+0,36 pp) | -0,0986 | 49,60% (-0,06 pp) | -0,1172 | NÃO |
| `H2_COMPRESSION_EXPANSION_SQUEEZE` | 49,99% (+0,00 pp) | -0,1025 | 50,23% (+0,18 pp) | -0,1016 | 49,79% (+0,13 pp) | -0,1122 | NÃO |
| `H3_CANDLE_SEQUENCE_PRICE_STRUCTURE` | 49,98% (-0,01 pp) | -0,1027 | 49,95% (-0,10 pp) | -0,1071 | 49,54% (-0,12 pp) | -0,1168 | NÃO |
| `H4_SIGNAL_SERIAL_DEPENDENCE_COOLDOWN` | 50,12% (+0,13 pp) | -0,1003 | 49,99% (-0,06 pp) | -0,1059 | 49,79% (+0,13 pp) | -0,1124 | NÃO |
| `H5_DELAY_SENSITIVITY_LAG1` (+1 barra) | 50,00% (+0,01 pp) | -0,1026 | 49,87% (-0,18 pp) | -0,1079 | 49,79% (+0,13 pp) | -0,1122 | NÃO |
| `H6_ASSET_UTC_HOUR_STABILITY` | 49,98% (-0,01 pp) | -0,1028 | 50,09% (+0,04 pp) | -0,1045 | 50,29% (+0,63 pp) | -0,1046 | NÃO |

- **Ranking ex-ante por hora UTC (H6, top-25% horas no treino avaliadas OOS):** M1 `50,12%` (`max EV_LCB_95 = -0,0962`), M5 `50,39%` (`-0,1000`), M15 `49,77%` (`-0,1016`) — `0/10` ativos positivos.

---

## 8. Relatório de Expectativa Matemática e Sensibilidade a Payout / Atraso

- **Sensibilidade a payout na baseline (M1 / M5 / M15):**
  - `70%` (BE `58,82%`): `EV = -0,1502 / -0,1492 / -0,1558`
  - `75%` (BE `57,14%`): `EV = -0,1252 / -0,1241 / -0,1309`
  - `80%` (BE `55,56%`): `EV = -0,1002 / -0,0991 / -0,1061`
  - `85%` (BE `54,05%`): `EV = -0,0752 / -0,0741 / -0,0813`
- **Sensibilidade a atraso (+1 barra, H5):** variação de `+0,01 pp` (M1), `-0,18 pp` (M5) e `+0,13 pp` (M15) — consistente com série OHLCV sem memória direcional explorável (~50/50).

---

## 9. Relatório de Calibração e Gate Experimental de 3 Vias (`COMPRAR / VENDER / AGUARDAR`)

- **Calibração OOS (Baseline):**
  - M1: `Brier = 0,2502`, `ECE = 0,0069`, `BSS = -0,0010`, cobertura IC 95% por bin = `100%`.
  - M5: `Brier = 0,2503`, `ECE = 0,0102`, `BSS = -0,0012`, cobertura IC 95% por bin = `100%`.
  - M15: `Brier = 0,2508`, `ECE = 0,0203`, `BSS = -0,0033`, cobertura IC 95% por bin = `100%`.
- **`SmartExperimentalAbstentionGate` nos recortes OOS de avaliação (offline, `REAL_ORDERS = 0`):**
  - **M1:** `0 COMPRAR`, `0 VENDER`, `171.364 AGUARDAR` (`100%`)
  - **M5:** `0 COMPRAR`, `0 VENDER`, `34.604 AGUARDAR` (`100%`)
  - **M15:** `0 COMPRAR`, `0 VENDER`, `11.554 AGUARDAR` (`100%`)

---

## 10. Relatório de Estabilidade por Regime (Causal)

| Timeframe | `FAVORABLE` (share / WR / EV80) | `NEUTRAL` (share / WR / EV80) | `ADVERSE_LOSS_REGIME` (share / WR / EV80) |
|---|---|---|---|
| **M1** | 24,9% / 49,90% / -0,1017 | 32,8% / 49,96% / -0,1007 | 42,3% / 50,06% / -0,0990 |
| **M5** | 21,3% / 50,06% / -0,0988 | 30,9% / 50,13% / -0,0976 | 47,8% / 49,99% / -0,1002 |
| **M15** | 19,0% / 49,48% / -0,1094 | 30,7% / 49,57% / -0,1077 | 50,3% / 49,78% / -0,1039 |

Nenhum regime causal apresenta WR acima de `50,13%` ou `EV80 > 0`.

---

## 11. Matriz de Fontes Independentes de Dados (100% Independente da XGlobal)

Política rígida: `xglobal_dependency_count = 0`, `otc_settlement_compatible = False` e `mandatory_dependency = False` para todas as fontes.

| Fonte | Mercado | Campos Disponíveis | Timestamps | Licença / Custo | Compatível c/ Liquidação OTC? | Dependência Obrigatória? |
|---|---|---|---|---|---|---|
| Binance Public Data Vision | Cripto Spot/Futuros | OHLCV, trades, aggTrades, bookTicker bid/ask | Matching engine ms UTC | Arquivo público aberto (checar termos comerciais) | **NÃO** | **NÃO** |
| Coinbase / Kraken Public API | Cripto Spot | OHLCV, trades, L2 snapshots, best bid/ask | Exchange oficial ISO-8601 UTC | API pública (checar redistribuição) | **NÃO** | **NÃO** |
| Dukascopy Historical FX | FX Spot | Tick bid/ask, spread, volume proxy, OHLCV | SWFX ECN ms UTC | Pesquisa pública (checar licença comercial) | **NÃO** | **NÃO** |
| CME DataMine | Futuros Regulados | OHLCV, trades, top-of-book, L2/MBO | Exchange ns UTC auditado | Comercial sob cotação oficial | **NÃO** | **NÃO** |
| Databento / Polygon.io | Ações, FX, Cripto | OHLCV, trades, NBBO bid/ask, L2/L3 licenciado | SIP/Exchange ns UTC | Comercial sob cotação oficial | **NÃO** | **NÃO** |
| ECB / FRED | Referência Macro | Taxas de referência e calendário macro | Banco central oficial UTC | Licença pública aberta | **NÃO** | **NÃO** |

---

## 12, 13 & 14. Testes de Regressão, CI e Verificação dos 5 Arquivos Protegidos

- **Suíte Frente G (`backend/tests/test_front_g_independent_edge_and_loss.py`):** 14 testes cobrindo vazamento temporal, candle incompleto, duplicidades, gaps, atraso +1 barra, mudança de regime, taxonomia 12 categorias + `false_block_risk`, calibração, gate 3 vias, independência entre ativos, independência entre timeframes, holdout congelado, 5 SHA-256 protegidos e regressão Frentes B–E.
- **5 SHA-256 protegidos:** 100% idênticos antes e depois (`http_auth.py`, `render.yaml`, `backend/requirements.txt`, `2026-12-19-holdout-freeze.json`, `union_obs.json`).
- **Testes ignorados no CI:** preservados intactos, sem remoção nem enfraquecimento.

---

## 15. Limitação Estrutural Identificada e Decisão Técnica Final

- **Limitação exata comprovada:** nos `435.025` pontos OOS de OHLCV M1/M5/M15 dos 10 ativos OTC avaliados, os retornos direcionais de próximo candle comportam-se como ruído ~50/50 (`WR ~49,5%–50,4%`, `EV80 ~-0,10`, `BSS <= 0`), sem qualquer vantagem estatística ou redução causal de perdas que supere o breakeven de `55,56%` sem bloquear proporção equivalente de ganhos.
- **Próximos passos objetivos (100% independentes da XGlobal):**
  1. Migrar a pesquisa experimental de microestrutura para dados públicos/oficiais de mercados **convencionais** (ex.: Binance Public Data Vision `bookTicker`/`aggTrades` para Cripto Spot ou Dukascopy tick bid/ask para FX Spot) com ordem-book/spread real, mantendo escopo **estritamente não-OTC**.
  2. Avaliar horizontes e funções-objetivo não binárias (ex.: retorno contínuo ajustado a custo/spread em mercados convencionais) onde o breakeven não exija `> 55,56%` em 1 candle.
  3. Preservar `SmartExperimentalAbstentionGate` em `AGUARDAR` até que exista `EV_LCB_95 > 0` reproduzível, sobrevivente a BH/FDR + Bonferroni e confirmado independentemente.
- **DECISÃO OPERACIONAL FINAL OBRIGATÓRIA: `AGUARDAR`**.
