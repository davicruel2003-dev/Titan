# Ciclo 50 — Certificação Final e Relatório Consolidado (Ciclos 36–50)

## 1. O que foi realmente implementado (em branch de desenvolvimento)
- `backend/app/market_data_infra.py`: envelope imutável com SHA-256, coletor experimental isolado (`ExperimentalDataCollector`), simulador estritamente de teste unitário (`SYNTHETIC_TEST_ONLY`) e extratores causais de microestrutura (QuoteTick + OHLCV sem inferência de volume).
- `backend/app/settlement_sync_audit.py`: auditoria de referência de liquidação (`audit_settlement_reference`) e guarda fail-closed de sincronização/entradas (`CandleSyncGuard`) para M1, M5 e M15.
- `backend/app/volatility_engine.py`: motor causal não-direcional de previsão de volatilidade (`VolatilityForecastModel`, 6 alvos).
- `backend/app/engine_pipeline.py`: aprimoramento de `evaluate_smart_abstention()` (incerteza, divergência numérica, instabilidade de volatilidade, alerta de colapso de cobertura) + `diagnose_abstention_coverage()`.
- `backend/app/stratified_calibration.py`: `HierarchicalShrinkageCalibrator` (shrinkage Empirical-Bayes por ativo, timeframe, regime e horário).
- `backend/app/prospective_observation.py`: `ProspectiveEvaluationWindow` com hash de modelo congelado e gate explícito de autorização.
- `backend/tests/test_cycle36_50_assertiveness_certification.py`: suíte completa de testes unitários e de regressão.

## 2. O que permanece isolado em pesquisa
- Todos os modelos direcionais experimentais dos Ciclos 39–41, o script `/workspace/gb85-cycles36-50/run_cycles36_50_study.py` e o artefato `/workspace/gb85-cycles36-50/cycles36_50_results.json` permanecem fora do runtime operacional.
- O `VolatilityForecastModel` permanece isolado em desenvolvimento/pesquisa (não libera sinais direcionais).
- Nenhuma coleta prospectiva externa foi ativada (`LIVE_COLLECTION_ENABLED=False`).

## 3. Resultados por ativo (Modelo `combined`, Purged Walk-Forward, `dev < 43586`)
| Ativo | M1 WR / EV80 | M5 WR / EV80 | M15 WR / EV80 |
|---|---:|---:|---:|
| `ADAUSDT.OTC` | 50,92% / -0,0834 | 50,71% / -0,0872 | 50,84% / -0,0848 |
| `BTCUSDT.OTC` | 49,64% / -0,1065 | 50,19% / -0,0966 | 51,58% / -0,0716 |
| `ETHUSDT.OTC` | 49,96% / -0,1008 | 51,14% / -0,0795 | 49,11% / -0,1160 |
| `EURGBP.OTC` | 50,15% / -0,0973 | 49,89% / -0,1019 | 52,31% / -0,0583 |
| `EURUSD.OTC` | 49,57% / -0,1078 | 49,86% / -0,1024 | 48,03% / -0,1354 |
| `GBPUSD.OTC` | 50,63% / -0,0886 | 50,18% / -0,0967 | 50,78% / -0,0860 |
| `GOOGLUSDT.OTC` | 50,63% / -0,0886 | 50,69% / -0,0877 | 50,63% / -0,0886 |
| `SOLUSDT.OTC` | 49,60% / -0,1071 | 49,30% / -0,1127 | 48,44% / -0,1281 |
| `USDJPY.OTC` | 49,85% / -0,1027 | 49,87% / -0,1024 | 50,09% / -0,0985 |
| `XRPUSDT.OTC` | 49,63% / -0,1066 | 50,01% / -0,0998 | 50,06% / -0,0990 |

Nenhum dos 10 ativos superou o breakeven de `55,56%` em M1, M5 ou M15 (`0/10` ativos acima do breakeven).

## 4. Resultados consolidados M1, M5 e M15
- **M1** (`N=88.433` OOS): WR entre `49,86%` e `50,29%` nos modelos plenos; `strict_abstention` `52,41%` (`N=477`, cobertura `0,54%`).
- **M5** (`N=51.871` OOS): WR entre `49,74%` e `50,31%` nos modelos plenos; `strict_abstention` `53,52%` (`N=824`, cobertura `1,59%`).
- **M15** (`N=17.325` OOS): WR entre `49,62%` e `50,64%` nos modelos plenos; `strict_abstention` `48,75%` (`N=1.202`, cobertura `6,94%`).
- **Volatilidade (Ciclo 45, não direcional)**: sinal real comprovado em `expansion` (`AUC 0,731–0,739`, `BSS +0,083 a +0,092`) e `instability` (`AUC 0,718–0,735`, `BSS +0,068 a +0,078`).

## 5. Assertividade e intervalos de confiança (95%)
- Melhor modelo pleno por timeframe:
  - M1 `true_breakout`: `50,29%`, IC Wilson 95% `[49,96%, 50,62%]`, `q_BH = 1,0`.
  - M5 `regime_transition`: `50,31%`, IC Wilson 95% `[49,88%, 50,74%]`, `q_BH = 1,0`.
  - M15 `false_breakout`: `50,64%`, IC Wilson 95% `[49,90%, 51,39%]`, `q_BH = 1,0`.
- Todos os intervalos de confiança dos modelos plenos ficam **muito abaixo** do breakeven de `55,56%`.

## 6. EV líquido (payout 80%, custo 0; breakeven = 55,5556%)
- **Negativo em 39 / 39 modelos avaliados**: entre `-0,1225` e `-0,0367` por unidade apostada.
- Na grade de sensibilidade (`payout 75%/80%/85%` × `custo 0%/1%/2%`), o EV permanece negativo em todos os cenários para modelos direcionais plenos.

## 7. Cobertura
- Modelos plenos: `100%`.
- `strict_abstention` (`tau=0,56`): `0,54%` (M1) e `1,59%` (M5) — ambos acionam `COVERAGE_COLLAPSE_ARTIFICIAL_WR_RISK` e ainda assim permanecem com EV negativo; M15 `6,94%` com WR `48,75%`.

## 8. Comparação com os modelos anteriores (Ciclos 29–35 e 7 Baselines)
- Os resultados são 100% consistentes com os Ciclos 29–35: nenhum modelo direcional superou os baselines por margem estatisticamente significativa (`q_BH = 1,0`) nem atingiu o breakeven de `55,56%`.
- Ganho real verificado apenas em **calibração** (Global Platt e Hierarchical Shrinkage reduzem ECE em 30–55%), **previsão de volatilidade não-direcional** (Ciclo 45) e **endurecimento de sincronização/abstenção** (Ciclos 44 e 46).

## 9. Falhas encontradas
1. **100% (51/51)** das observações históricas em `/workspace/gb70-audit/union_obs.json` registraram entrada no meio do candle (offset médio `72,99 s`) e `due_at_ms` desalinhado da fronteira de minuto/timeframe. Corrigido em desenvolvimento via `CandleSyncGuard` (Ciclo 44).
2. Ausência de recibo oficial de liquidação da XGlobal para provar equivalência entre preço exibido e preço de liquidação (Ciclo 43).

## 10. Limitações dos dados
- Feed XGlobal atual fornece apenas microbarras OHLCV (`symbol.price.update` e REST `/candles`), sem ticks bid/ask, sem spread, sem livro de ofertas L2 e com campo `volume` de semântica desconhecida.
- Sem documentação oficial do API Token da XGlobal, microestrutura de ticks reais permanece bloqueada.
- Holdout (`10.897` barras/ativo, `t >= 1797021420000`) permanece rigorosamente congelado e intocado.

## 11. Evidências dos testes
- Suíte `pytest -q backend/tests` executada e aprovada integralmente após todas as alterações.
- `node --check frontend/app.js` e `node --check frontend/sw.js` aprovados sem erros.
- Verificação anti-leakage comprovada (`max_diff = 0.0`) e checksums SHA-256 dos 4 arquivos protegidos 100% preservados.

## 12. Decisão Técnica Final
# **AGUARDAR**

**Justificativa objetiva**: 0 de 39 modelos direcionais cumpriram os critérios de certificação (EV80 negativo em todos os timeframes e ativos, `q_BH = 1,0`, nenhuma vantagem direcional reproduzível em OHLCV OTC). O TITAN VISION AI deve manter **`AGUARDAR`**, `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED` e `LIVE_COLLECTION_ENABLED=False`.
