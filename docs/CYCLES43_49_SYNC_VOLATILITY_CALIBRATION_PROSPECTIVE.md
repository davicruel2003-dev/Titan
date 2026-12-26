# Ciclos 43–49 — Liquidação, Sincronização, Volatilidade, Abstenção, Calibração, Comparação e Observação Prospectiva

## Ciclo 43 — Auditoria da Referência de Liquidação (`/workspace/gb70-audit/union_obs.json`)
Executada com `audit_settlement_reference()` sobre as **51 observações reais** arquivadas:
- **Totais**: 51 observações (`46` liquidadas: `20 WIN`, `25 LOSS`, `1 EMPATE`; `5` pendentes).
- **Coerência interna**: `0` divergências direcionais, `0` violações da regra de empate (`EMPATE -> pnl = 0.0`), `0` lags negativos de liquidação.
- **DEFEITO REAL COMPROVADO (Sincronização/Entrada)**:
  - **51 / 51 (100%)** tiveram **entrada no meio do candle** (`decided_at_ms > bucket_ms`): offset mínimo `108 ms`, médio `72.986,3 ms` (~73 s), máximo `284.319 ms` (~4,7 min em M5).
  - **51 / 51 (100%)** tiveram **timestamp de expiração desalinhado** da fronteira exata do candle (`due_at_ms % 60_000 != 0`), pois `due_at_ms` foi calculado a partir de `decided_at_ms` e não do fechamento do candle.
  - Lag de liquidação (`settled_at_ms - due_at_ms`): mín `0 ms`, médio `14.379,5 ms`, máx `56.609 ms`.
- **Limite explícito**: `broker_settlement_receipt_verified = False`. A auditoria comprova consistência interna local, mas não prova identidade entre o preço exibido no feed e o preço oficial de liquidação da XGlobal sem recibo da corretora.

## Ciclo 44 — Correção de Entradas e Sincronização (Dev Branch)
Implementada a guarda fail-closed `CandleSyncGuard` em `backend/app/settlement_sync_audit.py` com testes de regressão cobrindo:
- Rejeição de candle incompleto (`INCOMPLETE_CANDLE`).
- Rejeição de atraso de feed (`FEED_DELAY_EXCEEDED`) e timestamp futuro (`FUTURE_CANDLE_TIMESTAMP`).
- Rejeição de candle duplicado (`DUPLICATE_CANDLE`) e duplicado conflitante (`CONFLICTING_DUPLICATE_CANDLE`).
- Rejeição de atualização fora de ordem (`OUT_OF_ORDER_UPDATE`).
- Detecção de lacuna (`CANDLE_GAP_DETECTED`) e quarentena pós-reconexão (`POST_RECONNECT_WARMUP`) exigindo continuidade mínima antes de liberar sinais.
- Validação estrita de entrada e expiração em M1 (60s), M5 (300s) e M15 (900s), bloqueando `MID_CANDLE_ENTRY_BEFORE_CLOSE`, `LATE_MID_CANDLE_ENTRY` e `WRONG_EXPIRY_ALIGNMENT`.

## Ciclo 45 — Motor Causal de Previsão de Volatilidade (NÃO Direcional)
Implementado `backend/app/volatility_engine.py` (`PREDICTION_KIND = "VOLATILITY_NON_DIRECTIONAL"`), validado OOS em Purged Walk-Forward (`dev < 43586`, horizonte `H=5`):

| Alvo de Volatilidade | M1 AUC / BSS (N=89.950) | M5 AUC / BSS (N=52.240) | M15 AUC / BSS (N=17.370) |
|---|---:|---:|---:|
| `expansion` | **0,7387** / **+0,0919** | **0,7332** / **+0,0891** | **0,7306** / **+0,0828** |
| `instability` | **0,7327** / **+0,0739** | **0,7349** / **+0,0782** | **0,7179** / **+0,0675** |
| `contraction` | **0,6478** / **+0,0601** | **0,6426** / **+0,0552** | **0,6398** / **+0,0516** |
| `sideways_compression` | **0,6325** / **+0,0305** | **0,6407** / **+0,0342** | **0,6241** / **+0,0227** |
| `extreme_move` | 0,5565 / +0,0054 | 0,5570 / +0,0050 | 0,5450 / -0,0052 |
| `reversal_risk` | 0,5136 / -0,0019 | 0,5052 / -0,0036 | 0,4954 / -0,0152 |

**Achado-chave**: há sinal real e reproduzível de **previsão de volatilidade** (`AUC ~0,73`, `BSS +7% a +9%` em expansão/instabilidade). Isso **não** implica vantagem direcional — deve ser usado exclusivamente como **guarda de risco/abstenção (`AGUARDAR`)**.

## Ciclo 46 — Motor Inteligente de Abstenção (`AGUARDAR`)
Aprimorado `evaluate_smart_abstention()` em `backend/app/engine_pipeline.py` com:
- `model_uncertainty`, `engine_divergence_score`, `volatility_instability` e `coverage_ratio` (emitindo `COVERAGE_COLLAPSE_WARNING` quando cobertura < 2%).
- Novo helper `diagnose_abstention_coverage()`: comprovado empiricamente que `strict_abstention` (`tau=0,56`) derrubou cobertura para `0,54%` em M1 (`WR 52,41%`, `EV80 -0,0566`) e `1,59%` em M5 (`WR 53,52%`, `EV80 -0,0367`), mantendo EV negativo mesmo com colapso de cobertura.

## Ciclo 47 — Calibração Hierárquica com Shrinkage por Ativo, Timeframe, Regime e Horário
Implementado `HierarchicalShrinkageCalibrator` em `backend/app/stratified_calibration.py` (shrinkage Empirical-Bayes `w = n / (n + prior_strength)`). Comparação OOS em `dev < 43586`:
- **M1**: Uncalibrated `Brier 0,25045 / ECE 0,01856` -> Global Platt `0,25019 / 0,00943` -> Hierarchical Shrinkage `0,25044 / 0,01699`.
- **M5**: Uncalibrated `Brier 0,25142 / ECE 0,02972` -> Global Platt `0,25029 / 0,01358` -> Hierarchical Shrinkage `0,25059 / 0,02149`.
- **M15**: Uncalibrated `Brier 0,25289 / ECE 0,04351` -> Global Platt `0,25097 / 0,02209` -> Hierarchical Shrinkage `0,25140 / 0,02965`.
Ambos reduzem erro de calibração em todos os timeframes; na ausência de sinal direcional por estrato, maior regularização (Platt global) vence estratos finos OOS.

## Ciclo 48 — Comparação Justa Contra os 7 Baselines (Mesmas Janelas Cronológicas)
| Família | M1 WR / EV80 (N=88.433) | M5 WR / EV80 (N=51.871) | M15 WR / EV80 (N=17.325) |
|---|---:|---:|---:|
| `B1_random` | 49,94% / -0,1011 | 49,49% / -0,1091 | 50,34% / -0,0939 |
| `B2_persistence` | 50,13% / -0,0977 | 50,08% / -0,0986 | 49,74% / -0,1046 |
| `B3_simple_rules` | 49,91% / -0,1017 | 49,86% / -0,1026 | 49,88% / -0,1022 |
| Melhor Especializado | `true_breakout` 50,29% / -0,0949 | `regime_transition` 50,31% / -0,0945 | `false_breakout` 50,64% / -0,0884 |
| `combined` | 50,06% / -0,0990 | 50,18% / -0,0967 | 50,19% / -0,0966 |
| `calibrated` | 49,99% / -0,1002 | 49,74% / -0,1047 | 49,62% / -0,1068 |
| `strict_abstention` | 52,41% / -0,0566 (cov 0,54%) | 53,52% / -0,0367 (cov 1,59%) | 48,75% / -0,1225 (cov 6,94%) |

## Ciclo 49 — Testes Prospectivos Controlados
Implementada `ProspectiveEvaluationWindow` em `backend/app/prospective_observation.py`:
- Congela `model_version_hash` durante toda a janela (qualquer mutação lança `MODEL_MUTATION_FORBIDDEN_DURING_EVAL_WINDOW`).
- Mantém `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `LIVE_COLLECTION_ENABLED=False`.
- Bloqueia coleta externa sem referência de autorização explícita (`AUTHORIZATION_REFERENCE_REQUIRED`).
