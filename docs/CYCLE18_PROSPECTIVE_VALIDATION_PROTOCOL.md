# TITAN VISION AI — Ciclo 18: Protocolo de Validação Prospectiva e Integração Runtime (Ciclos 14–18)

## 1. Governança e Travas Obrigatórias (INALTERADAS)

- **REAL_ORDERS:** `0`
- **LIVE_EXECUTION:** `DISABLED`
- **HOLDOUT:** `FROZEN_AND_UNTOUCHED` (`/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`)
- **LIVE_COLLECTION_ENABLED:** `False` (coleta em produção permanece **DESLIGADA** até autorização explícita)
- **Veredito estatístico atual:** `AGUARDAR` (nenhuma estratégia superou o ponto de equilíbrio de `55,56%` no payout hipotético de `80%`, e `BSS <= 0` em M1, M5 e M15)

## 2. Arquitetura Conectada no Runtime (Ciclo 14)

Os módulos anteriormente isolados foram integrados ao fluxo real em `backend/app/service.py` e `backend/app/filter_monitor.py`:

1. **Validação prévia de velas (`Hub._validate_closed_ordered_frames`):** exige velas fechadas (`complete=True`), íntegras (`integrity_ok=True`), preços OHLC finitos e estritamente positivos, geometria OHLC válida e timestamps estritamente crescentes.
2. **Pipeline dos 14 motores (`evaluate_integrated_engines` / `run_14_engine_pipeline`):** executado no fluxo de decisão (`Hub._on_closed_m1` e `Hub.live_decisions`), garantindo `3_volatility_context` independente de `2_momentum` (volatilidade estritamente como contexto/filtro, sem voto duplicado), confluência MTF causal, filtros de falso rompimento e guarda de timeframe.
3. **Abstenção Inteligente (`evaluate_smart_abstention` — Ciclo 17):** avalia todos os 7 bloqueios fail-closed para `AGUARDAR`:
   - `LOW_CONFIDENCE`
   - `POOR_CALIBRATION`
   - `INSUFFICIENT_DATA`
   - `DELAYED_FEED`
   - `ENGINE_DIVERGENCE`
   - `UNFAVORABLE_REGIME`
   - `NO_STATISTICAL_EDGE`
4. **Registro Prospectivo de 12 Campos (`build_prospective_observation_record`):** anexado em memória/sombra a cada decisão (`is_real_execution=False`, `real_orders=0`, `validated_outcome="PENDING"`).
5. **Auditoria Individual de LOSS e Separação em 4 Níveis (`Hub.get_filter_monitor_report` / `build_filter_monitor_report`):**
   - Cada `LOSS` liquidado passa por `build_individual_loss_audit` (17 campos obrigatórios, 10 hipóteses oficiais, `causality_proven=False`, `is_real_execution=False`).
   - `separate_signal_and_execution_buckets` separa rigorosamente `observed_signals`, `blocked_decisions`, `paper_operations` e `real_operations` (sempre vazio).

## 3. Critérios de Liberação para Futura Etapa Prospectiva Autorizada

Antes de habilitar `LIVE_COLLECTION_ENABLED=True` em uma etapa futura (sempre mediante autorização expressa do proprietário):
1. Aprovar revisão e reconciliação da cadeia de PRs em `DRAFT` (`#45`–`#54`) com `#41`.
2. Manter `REAL_ORDERS=0` e `LIVE_EXECUTION=DISABLED` durante toda a janela prospectiva.
3. Coletar observações `LIVE_WS` completas e íntegras com liquidação exata no vencimento (sem backfill, sem velas futuras).
4. Somente considerar liberação se houver vantagem fora da amostra com `WR > 55,56%`, `EV80 > 0`, `BSS > 0`, calibração adequada, estabilidade por ativo/timeframe e evidência prospectiva independente.
