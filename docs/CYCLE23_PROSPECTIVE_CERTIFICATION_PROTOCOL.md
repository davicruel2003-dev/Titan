# Ciclo 23 — Protocolo de Consistência e Certificação Prospectiva (TITAN VISION AI)

## 1. Travas Obrigatórias Preservadas
- `XGLOBAL_ONLY = ACTIVE`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `LIVE_COLLECTION_ENABLED = False`

A coleta prospectiva em produção **permanece desligada** até autorização explícita do usuário.

## 2. Auditoria de Consistência nos 8 Elos (`verify_prospective_chain_consistency`)
Toda observação prospectiva deve passar de forma íntegra pelos 8 elos em `backend/app/prospective_observation.py`:
1. **`1_original_decision`**: símbolo e direção original preservados antes do filtro de abstenção.
2. **`2_final_signal`**: bloqueio efetivo obrigatório (`signal="AGUARDAR"`, `approved=False`) sempre que `should_abstain=True`, com `real_orders=0` e `live_execution=False`.
3. **`3_abstention_blocks`**: gatilhos explícitos em `abstention_audit.triggers` e `block_reason` preenchido.
4. **`4_prospective_observation`**: contrato imutável de 12 campos (`PROSPECTIVE_OBSERVATION_FIELDS`), `is_real_execution=False`, `real_orders=0` e bucket coerente (`BLOCKED_DECISION` para `AGUARDAR`; `OBSERVED_SIGNAL` ou `PAPER_OPERATION` para direcional).
5. **`5_entry_candle`**: candle fechado, `complete=True`, `integrity_ok=True`, OHLC finito positivo e geometria válida.
6. **`6_expiry_candle`**: liquidação exclusivamente via candle `LIVE_WS` completo, íntegro e estritamente posterior à entrada.
7. **`7_validated_outcome`**: coerência matemática entre `final_signal`, `entry_candle.close` e `expiry_candle.close` (`PENDING` caso não haja candle `LIVE_WS` válido).
8. **`8_individual_loss_audit`**: para todo `LOSS`, auditoria individual com 17 campos obrigatórios, `causality_proven=False` e `is_real_execution=False`.

## 3. Critério de Certificação (Payout Hipotético 80% -> Breakeven 55,56%)
Nenhuma estratégia pode sair de `AGUARDAR` sem:
- Vantagem estatística independente fora da amostra (`WR > 55,56%`, `EV80 > 0`, limite inferior do IC 95% por bootstrap em blocos acima de `55,56%`, amostra adequada `N >= 100`).
- Calibração adequada (`BSS > 0`, `Brier < 0,25`, `ECE <= 0,05`).
- Validação prospectiva em tempo real (`LIVE_WS`) sem falhas nos 8 elos e com zero ordens reais.
