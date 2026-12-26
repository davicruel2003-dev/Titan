# FRENTE N — CONTRATO OPERACIONAL DE MERCADO, RASTREABILIDADE E BLOQUEIO END-TO-END

- **Repositório:** `davicruel2003-dev/Titan`
- **Branch base:** `dev/front-m-market-domain-transferability-free-evidence-2026-12-26` (`08e86d4fb586dbd17db3efed8bbfa3dbf672f80e`)
- **Branch da Frente N:** `dev/front-n-operational-domain-contract-ui-safety-2026-12-26`
- **Decisão operacional obrigatória:** `DECISION = AGUARDAR`

---

## 1. Objetivo e Lacunas Fechadas da Frente M

A Frente M identificou duas lacunas concretas entre a classificação de domínio em pesquisa e o runtime entregue ao usuário:
1. O runtime (`backend/app/service.py`, `backend/app/candles.py`, `backend/app/main.py`) ainda não propagava explicitamente `market_domain`, `contract_type` e `cost_status` (nem o contrato canônico completo de 16 campos).
2. O frontend (`frontend/app.js`) removia o sufixo `.OTC` dos rótulos curtos (`symbol.replace(".OTC", "")` e `symbol.replace("USDT.OTC","")`), criando risco de confusão visual entre contratos Spot, Futures e OTC.

A Frente N implementa um **contrato operacional único, rastreável e obrigatório** de ponta a ponta (backend → payload → frontend), sem criar novos indicadores, motores direcionais, filtros preditivos ou estratégias.

---

## 2. Governança e Travas Permanentes

Todas as travas obrigatórias permanecem ativas e verificadas em código e testes:

| Trava | Valor |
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
| `DECISION` | `AGUARDAR` |

---

## 3. Contrato Canônico de Mercado (16 Campos Obrigatórios)

Implementado em `backend/app/front_n_operational_domain_contract.py` e aplicado antes da serialização final por `validate_and_finalize_decision_payload()` e `build_runtime_decision_contract()`:

1. `market_domain` — restrito a `CRYPTO_SPOT`, `CRYPTO_FUTURES`, `FX_SPOT`, `CONVENTIONAL_OTHER`, `XGLOBAL_OTC` (qualquer outro valor ou omissão gera `DATA_BLOCKED` + `AGUARDAR`).
2. `contract_type` — ex.: `PERPETUAL_LINEAR_FUTURES`, `SPOT_EXCHANGE`, `FX_SPOT`, `CONVENTIONAL_EXCHANGE`, `OTC_BINARY_OPTION`.
3. `symbol` — identidade completa preservada (incluindo sufixo `.OTC`).
4. `timeframe` — ex.: `1m`, `5m`, `15m`.
5. `horizon` — inteiro positivo (> 0).
6. `data_source` — proveniência real verificada e consistente com `market_domain` (bloqueia transferência `Binance Futures → Spot`, `Binance Futures → OTC` e fontes sintéticas).
7. `source_timestamp` — obrigatório, válido, não futuro.
8. `available_timestamp` — obrigatório, válido, não futuro, `>= source_timestamp`.
9. `decision_timestamp` — obrigatório, válido, não futuro, `>= available_timestamp`.
10. `market_validation_status` — `VALIDATED`, `RESEARCH_ONLY`, `INSUFFICIENT_EVIDENCE`, `DATA_BLOCKED`.
11. `cost_status` — `KNOWN`, `PARTIALLY_KNOWN`, `UNKNOWN`, `DATA_BLOCKED`.
12. `execution_simulation_status` — herdado diretamente da matriz 11×5 da Frente M.
13. `evidence_status` — herdado diretamente da matriz da Frente M.
14. `decision` — padronizado em `COMPRAR`, `VENDER`, `AGUARDAR` (`COMPRAR` e `VENDER` bloqueados em todos os domínios nesta frente).
15. `decision_reason` — explicação específica e auditável (nunca erro genérico).
16. `trace_id` — identificador obrigatório de rastreabilidade ponta a ponta.

---

## 4. Fluxo Completo (Backend → Payload → Frontend)

1. **`backend/app/candles.py` (`Candle.domain_metadata()` e `Candle.to_dict()`):** anexa `market_domain`, `contract_type` e `data_source` respeitando proveniência + símbolo (nunca inferindo domínio válido apenas pelo símbolo) sem alterar `content_sha256()`.
2. **`backend/app/service.py`:**
   - `Hub._enrich_decision_with_integrated_engines()`: constrói e valida o contrato canônico completo via `build_runtime_decision_contract()`, propagando explicitamente `market_domain`, `contract_type`, `cost_status` e todos os 16 campos obrigatórios + `operational_contract` + `market_label`, mantendo `decision = "AGUARDAR"`, `signal = "AGUARDAR"`, `approved = False`, `real_orders = 0`.
   - `Hub.probability_panel()`: propaga o contrato canônico em todas as linhas de `/api/probabilities` e `/api/state["probabilities"]`.
   - `Hub.live_decisions()`: garante propagação canônica tanto para decisões computadas quanto para registros históricos armazenados (`/api/decisions`).
   - `Hub.state()`: expõe adicionalmente `domain_authorization_matrix` e `operational_guardrails`.
3. **`backend/app/main.py`:**
   - `GET /api/candles`: inclui `market_domain`, `contract_type`, `cost_status`, `market_validation_status`, `data_source` e `market_label`.
   - `GET /api/domain-contract`: expõe a matriz de autorização e as travas da Frente N.
   - `POST /api/decisions/validate`: valida e finaliza qualquer payload via `validate_and_finalize_decision_payload()`.
   - `POST /api/domain-contract/guard`: guardião backend-first que rejeita qualquer tentativa de contorno ou execução direcional com HTTP `403` e `decision = "AGUARDAR"`, `real_orders = 0`, `live_execution = "DISABLED"`.
   - `POST /api/experimental/open`: bloqueado no backend via `evaluate_execution_attempt()`, retornando `opened = False`, `authorized = False`, `decision = "AGUARDAR"`, `real_orders = 0`.
4. **`frontend/app.js`:**
   - `shortAsset(symbol)`, `renderRadar()`, `WHEEL_ASSETS` e `openAssets()` preservam integralmente `.OTC` (nenhum `.replace(".OTC", "")` ou `.replace("USDT.OTC","")`).
   - `formatMarketLabel(symbol, marketDomain, contractType)` distingue visualmente `BTCUSDT — CRYPTO_FUTURES`, `BTCUSDT — CRYPTO_SPOT` e `BTCUSD.OTC — XGLOBAL_OTC`.
   - `resolveBackendDecision(row)` e `localSuggestion(row)` impedem que a interface reinterprete ou substitua `AGUARDAR` do backend por `COMPRAR`/`VENDER`.
   - `operarTemplate()` e `patchOperar()` exibem explicitamente domínio, contrato, timeframe, estado de validação (`VALIDATED` / `RESEARCH_ONLY` / `INSUFFICIENT_EVIDENCE` / `DATA_BLOCKED`), estado de custos (`KNOWN` / `PARTIALLY_KNOWN` / `UNKNOWN` / `DATA_BLOCKED`), `trace_id` e `decision_reason`.

---

## 5. Matriz de Autorização por Domínio (Integrada da Frente M)

| Domínio | `market_validation_status` | `execution_simulation_status` | `evidence_status` | `COMPRAR` / `VENDER` | Ordens Reais |
|---|---|---|---|---|---|
| `CRYPTO_FUTURES` | `INSUFFICIENT_EVIDENCE` | `RESEARCH_ONLY` | `INSUFFICIENT_EVIDENCE` | **BLOQUEADO** (`AGUARDAR`) | **0 (DISABLED)** |
| `CRYPTO_SPOT` | `DATA_BLOCKED` | `DATA_BLOCKED` | `RESEARCH_ONLY` | **BLOQUEADO** (`AGUARDAR`) | **0 (DISABLED)** |
| `FX_SPOT` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | **BLOQUEADO** (`AGUARDAR`) | **0 (DISABLED)** |
| `CONVENTIONAL_OTHER` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | **BLOQUEADO** (`AGUARDAR`) | **0 (DISABLED)** |
| `XGLOBAL_OTC` | `DATA_BLOCKED` | `DATA_BLOCKED` | `DATA_BLOCKED` | **BLOQUEADO** (`AGUARDAR`) | **0 (DISABLED)** |

---

## 6. Contrato de Custos

- **`KNOWN`:** todos os componentes necessários disponíveis e documentados no mesmo domínio/contrato.
- **`PARTIALLY_KNOWN`:** informação incompleta; bloqueia decisão direcional operacional (`AGUARDAR`).
- **`UNKNOWN`:** custo não comprovado; bloqueia decisão direcional (`AGUARDAR`); nunca preenchido com `0.0`.
- **`DATA_BLOCKED`:** sem base suficiente para avaliação econômica; bloqueia decisão direcional (`AGUARDAR`).
- **Transferência cross-market/cross-contract:** qualquer tentativa de reutilizar spread ou taxa de outro domínio ou contrato (`cost_source_domain != market_domain` ou `cost_source_contract != contract_type`) é rejeitada e rebaixada para `DATA_BLOCKED` + `AGUARDAR`.

---

## 7. Bloqueio Operacional End-to-End (Caminhos Auditados)

- `/api/state`, `/api/decisions`, `/api/probabilities`: sempre propagam o contrato canônico com `decision = "AGUARDAR"` e `real_orders = 0`.
- `/api/experimental/open`: bloqueado no backend via `evaluate_execution_attempt()` (`opened = False`, `authorized = False`, `real_orders = 0`).
- `/api/domain-contract/guard`: rejeita qualquer tentativa de contorno da UI (`decision="COMPRAR"`, `execute=True`, `force_live=True`, `bypass_validation=True`, etc.) com HTTP `403` e `decision = "AGUARDAR"`.
- `/api/auto`: permanece estritamente simulação paper interna (`paper_only = True`, `real_orders = 0`).
- `/api/bridge/*` (extensão Tampermonkey): integração operacional preservada sem alterações e sem envio de ordens reais pelo backend (`REAL_ORDERS = 0`).

---

## 8. Testes Executados

- **22 testes comportamentais obrigatórios (Seção 10):** `backend/tests/test_front_n_operational_domain_contract.py` (executando fluxo real de `Hub`, `TestClient(build_app(...))`, `Candle.to_dict()`, validação pré-serialização e tentativas reais de contorno).
- **Testes JavaScript reais:** `node --check frontend/app.js`, `node --check frontend/sw.js` e `node frontend/test_front_n_ui_contract.mjs` (avaliando as funções reais de `frontend/app.js` em VM Node.js).
- **Regressão completa (Frentes B–M + suíte histórica):** nenhum teste removido ou enfraquecido; todos os 5 SHA-256 protegidos e o holdout congelado intactos.

---

## 9. Limitações Restantes e Decisão Final

- Nenhum dos 5 domínios possui autorização operacional para `COMPRAR`/`VENDER` ou ordens reais.
- `XGLOBAL_OTC`, `FX_SPOT` e `CONVENTIONAL_OTHER` permanecem integralmente `DATA_BLOCKED` por ausência de fonte gratuita verificável com preços executáveis e custos observáveis.
- `CRYPTO_FUTURES` e `CRYPTO_SPOT` permanecem bloqueados para execução direcional (`INSUFFICIENT_EVIDENCE` / `DATA_BLOCKED`).

**Decisão operacional final obrigatória:** `DECISION = AGUARDAR`.
