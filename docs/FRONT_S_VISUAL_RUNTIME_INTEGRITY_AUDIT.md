# Frente S — Auditoria de Integração Real, Atualização Contínua e Confiabilidade da Camada Visual Preditiva

- **Repositório:** `davicruel2003-dev/Titan`
- **Branch:** `dev/front-s-visual-runtime-integrity-2026-12-26`
- **Base:** PR #89 (Frente R — `dev/front-r-visual-predictive-layer-2026-12-26`, commit `04c264febad73ed33f8dd5ba5896744fd57dcbb6`, confirmada OPEN/DRAFT)
- **Data:** 2026-12-26 (America/Sao_Paulo, UTC-3)
- **Decisão Operacional Obrigatória:** `DECISION = AGUARDAR`

---

## 1. Fluxo Real de Dados Auditado
Caminho integralmente inspecionado e testado ponta a ponta:

`Fonte de dados → backend/app/candles.py (Candle / MinuteBuilder / check_integrity) → backend/app/service.py (Hub._frames / Store) → backend/app/front_n_operational_domain_contract.py (contrato operacional + trace_id) → backend/app/main.py (GET /api/visual-layer) → backend/app/front_r_visual_predictive_layer.py → frontend/app.js (syncVisualLayerForDesk / fetchVisualLayer / renderVisualLayerPanel / renderVisualLayerSvg) → gráfico visual interno do TITAN`

## 2. Problemas Reais Encontrados e Corrigidos

### Backend (`backend/app/front_r_visual_predictive_layer.py` e `backend/app/main.py`)
1. **Campos nativos de `Candle.to_dict()` não verificados no sanitizador:** `sanitize_closed_candles()` validava apenas `is_closed`/`closed`, sem checar `complete=False` nem `integrity_ok=False`. **Corrigido:** candles com `complete=False` são excluídos como incompletos (`INCOMPLETE_CANDLE_EXCLUDED`) e candles com `integrity_ok=False` são rejeitados (`INTEGRITY_FAILED_EXCLUDED`).
2. **Ausência de filtro por ativo e timeframe no sanitizador:** candles com `symbol` ou `interval` divergentes não eram bloqueados. **Corrigido:** validação estrita com `expected_symbol` e `expected_interval` (`SYMBOL_MISMATCH_EXCLUDED`, `TIMEFRAME_MISMATCH_EXCLUDED`).
3. **Validação incompleta de timestamps inválidos/futuros:** timestamps `<= 0`, `close_time_ms <= open_time_ms` ou `open_time_ms > reference_ts_ms` não eram explicitamente bloqueados. **Corrigido:** rejeição explícita (`INVALID_TIMESTAMP_EXCLUDED`, `FUTURE_TIMESTAMP_EXCLUDED`).
4. **Exclusão de candle em formação em M5/M15:** `main.py` só passava `forming_candle` para `interval == "1m"`. **Corrigido:** captura `hub.builders[symbol].snapshot_forming()` para todos os timeframes (`M1`, `M5`, `M15`).
5. **Observabilidade incompleta (Seção 7):** adicionados explicitamente no topo do payload e em `observability`: `analysis_id`, `trace_id`, `symbol`, `timeframe`, `market_domain`, `contract_type`, `data_timestamp`, `candles_used`, `data_quality_status`, `calculation_version`, `update_status` (`FRESH`/`STALE`/`DEGRADED`/`UNAVAILABLE`), `unavailable_reason` e limitação volátil do registro de `trace_id` (`IN_MEMORY_VOLATILE`, `persistent=False`).

### Frontend (`frontend/app.js`)
6. **Análise antiga permanecia visível na troca de ativo/domínio:** `syncVisualLayerForDesk()` limpava apenas o `<svg>` sem limpar `visualLayerState.data` nem R4/R5. **Corrigido:** limpa imediatamente `data`, `error`, `lastAcceptedTs`, `<svg>` e painéis R4/R5, marcando `UPDATING`.
7. **Listas R5 obsoletas permaneciam em erro/sem dados:** `renderVisualLayerPanel()` no ramo `!payload` não limpava `vr-exp-identified`, `vr-exp-agree`, `vr-exp-diverge`, `vr-exp-missing`, `vr-exp-trace` nem `vr-exp-foot`. **Corrigido:** limpeza obrigatória de todos os campos de R4 e R5 em `UPDATING`, `ERROR` (HTTP 500 / resposta vazia) e `INSUFFICIENT_DATA`.
8. **Ausência de atualização contínua no mesmo contexto:** `syncVisualLayerForDesk()` só buscava quando `symbol|tf|domain` mudava. **Corrigido:** assinatura `_visualCandleSignature()` detecta novos candles/fechamento de candle no mesmo ativo e dispara atualização contínua automaticamente.
9. **Proteção contra concorrência, respostas fora de ordem e regressão temporal:** adicionado `AbortController`, validação de geração (`gen`), validação de contexto (`symbol`, `timeframe`, `market_domain`), rejeição de respostas vazias/malformadas e monotonicidade de `data_timestamp` (`incomingTs < lastAcceptedTs` → rejeitada com `staleResponsesRejected++`).

## 3. Revalidação Individual R1–R5 e Consistência Interna
- **R1 (Médias Móveis):** EMA 9, EMA 21, SMA 50, inclinação, distância preço/média, cruzamentos em candle fechado e alinhamento/conflito — validado.
- **R2 (Canal de Tendência):** `UP_CHANNEL`, `DOWN_CHANNEL`, `SIDEWAYS_CHANNEL`, inclinação, largura, posição no canal e rompimentos confirmados por candle fechado — validado.
- **R3 (Topos e Fundos):** confirmação causal `confirmed_at_index = pivot_index + k <= n - 1`, estrutura ascendente/descendente/lateral e `BOS_UP`/`BOS_DOWN` — validado.
- **R4 (Scanner Interno):** tendência, regime, volatilidade, estrutura, S/R, qualidade dos dados e condições de `AGUARDAR` coerentes com R1/R2/R3 — validado.
- **R5 (Explicação Rastreável):** elementos identificados, concordâncias, divergências, ausentes, contexto (`symbol`, `timeframe`, `market_domain`, `trace_id`) e motivo de `AGUARDAR` coerentes com R4 — validado.

## 4. Os 10 Testes Adversariais de Causalidade (`MAX_ABS_DIFF = 0.0`)
1. Perturbação de candles futuros: **PASS (`MAX_ABS_DIFF = 0.0`)**.
2. Candles incompletos (`is_closed=False`, `complete=False`, `forming_candle`, `close_time_ms > ref`): **PASS (bloqueados, `MAX_ABS_DIFF = 0.0`)**.
3. Timestamps adulterados (zero, invertidos, futuros, fora de ordem, `integrity_ok=False`): **PASS**.
4. Candles duplicados: **PASS (removidos, `DUPLICATE_TIMESTAMP`)**.
5. Remoção de candles intermediários (lacunas): **PASS (`MISSING_GAP`, `DEGRADED`)**.
6. Atraso de atualização: **PASS (`STALE_DATA`, `update_status=STALE`)**.
7. Confirmação causal de pivôs R3: **PASS (`confirmed_at_index = pivot_index + k`)**.
8. Cruzamento R1 em candle ainda aberto: **PASS (não confirmado antes do fechamento, `MAX_ABS_DIFF = 0.0`)**.
9. Limites exatos de janela OLS em R2: **PASS (alterações anteriores à janela têm `MAX_ABS_DIFF = 0.0`)**.
10. Isolamento entre timeframes (`M1`/`M5`/`M15`) e ativos: **PASS (`TIMEFRAME_MISMATCH_EXCLUDED`, `SYMBOL_MISMATCH_EXCLUDED`, `MAX_ABS_DIFF = 0.0`)**.

## 5. Validação em Navegador Real (Google Chrome CDP)
Validado em `1440×900`, `390×844` e `360×740` com `overlaps = 0` e `overflowX <= 0`:
- Overlays R1/R2/R3, legendas, alternância de toggles, troca de timeframe (`M1 → M5 → M15`) e troca de ativo (`BTCUSDT.OTC → ETHUSDT.OTC`).
- Atualização contínua, resposta antiga atrasada rejeitada após chegada de resposta mais nova, regressão de `data_timestamp` rejeitada, HTTP 500 com limpeza total de overlays/R5, resposta vazia `{}`, recuperação após retorno da fonte, estado `UPDATING` e estado `INSUFFICIENT_DATA`.
- Exclusivo do TITAN (`data-render-target="TITAN_INTERNAL_UI_ONLY"`); **zero alteração na XGlobal** (`bridge_routes.py` intocado).

## 6. Limitações Remanescentes
- Registro de `trace_id` permanece volátil em memória (`IN_MEMORY_VOLATILE`, sem persistência durável, descartado em restart) — preservado conforme governança.
- Camada visual segue estritamente descritiva/explicativa (`predictive_influence_authorized = False`), sem vantagem preditiva líquida comprovada.
- Custos de execução seguem `DATA_BLOCKED` / `UNKNOWN` nos domínios sem book L1 histórico completo.

## 7. Travas Inegociáveis e 5 SHA-256 Protegidos
Preservados integralmente:
- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `predictive_influence_authorized = False`
- `can_override_operational_contract = False`
- `can_change_decision_from_aguardar = False`
- `DECISION = AGUARDAR`

5 hashes SHA-256 protegidos idênticos antes e depois:
- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`
