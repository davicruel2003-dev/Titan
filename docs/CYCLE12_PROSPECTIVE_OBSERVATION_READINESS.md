# Ciclo 12 — Prontidão para Observação Prospectiva (Sem Operações Financeiras)

> **Status operacional:** `LIVE_COLLECTION_ENABLED = False` | `REAL_ORDERS = 0` | `LIVE_EXECUTION = DISABLED` | `HOLDOUT = FROZEN_AND_UNTOUCHED`
>
> **Nenhuma coleta em produção foi ativada.** Qualquer ativação futura depende de autorização específica do proprietário após reconciliação controlada da cadeia de PRs (#41 e #45–#52).

## 1. Contrato de 12 Campos Obrigatórios (Seção 10)

Implementado em `backend/app/prospective_observation.py` (`PROSPECTIVE_OBSERVATION_FIELDS`):

1. `decision_id` — identificador único não-booleano da decisão.
2. `symbol` — ativo exato (ex.: `BTCUSDT.OTC`, `EURUSD.OTC`).
3. `timeframe` — período (`1m`, `5m`, `15m`).
4. `direction` — `COMPRA`, `VENDA` ou `AGUARDAR`.
5. `probability` — probabilidade calibrada finita em `[0.0, 1.0]`.
6. `indicators` — snapshot dos indicadores utilizados na decisão.
7. `model_version` — versão explícita do modelo.
8. `timestamp_ms` — timestamp positivo da decisão (UTC ms).
9. `candle_source` — origem do candle (`LIVE_WS` obrigatório para liquidação validada).
10. `integrity` — flags de integridade (`candle_complete`, `integrity_ok`, continuidade).
11. `expected_expiry_ms` — vencimento previsto (`> timestamp_ms`).
12. `validated_outcome` — `PENDING` até liquidação exata com candle M1 `LIVE_WS` completo e íntegro (`WIN`, `LOSS`, `EMPATE`).

## 2. Separação Rigorosa em 4 Níveis

`separate_signal_and_execution_buckets` separa estritamente:
- **`observed_signals`**: sinais direcionais apenas observados (sem entrada financeira).
- **`blocked_decisions`**: decisões bloqueadas (`AGUARDAR` ou vetadas por filtros/regimes).
- **`paper_operations`**: operações simuladas PAPER.
- **`real_operations`**: operações reais — obrigatoriamente vazio (`REAL_ORDERS = 0`); qualquer tentativa de injeção sinaliza violação de governança (`governance_ok = False`).

## 3. Critérios de Saída de `AGUARDAR` (Seção 11)

Nenhuma estratégia será promovida sem comprovação cumulativa de:
- Resultado fora da amostra em walk-forward sem vazamento.
- Taxa de acerto acima do breakeven de `55,56%` (payout hipotético de 80%) com limite inferior do IC 95% positivo e `EV80 > 0`.
- `Brier Skill Score > 0` e calibração estável por ativo e timeframe.
- Evidência prospectiva independente com liquidação estrita M1 `LIVE_WS`.
- Todos os testes de regressão e CI concluídos em verde.
