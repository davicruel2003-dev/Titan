# FRENTE P — Auditoria Visual em Navegador Real, Resiliência da Interface e Rastreabilidade por `trace_id`

- **Repositório:** `davicruel2003-dev/Titan`
- **Branch:** `dev/front-p-browser-visual-resilience-trace-audit-2026-12-26`
- **Base técnica:** PR #85 (Frente N) → PR #86 (Frente O, commit `69d32db12dc5a63a3f3290f954d7e3efa09fe83a`)
- **Commit:** *(registrado no commit HEAD da branch e no corpo da PR DRAFT)*
- **PR DRAFT:** *(direcionada à branch `dev/front-o-independent-e2e-acceptance-audit-2026-12-26` — sem merge, sem deploy, sem restart)*
- **Decisão operacional final obrigatória:** `DECISION = AGUARDAR`

---

## 1. Objetivo e Governança

Esta frente fecha as limitações identificadas na auditoria da Frente O, executando:
1. **Validação visual automatizada em navegador real** (Google Chrome headless via CDP nativo em Node.js, sem adicionar nenhuma dependência em `backend/requirements.txt` ou no ambiente de produção) em Desktop (`1440×900`) e dois viewports móveis (`390×844` e `360×740`).
2. **Testes de resiliência do frontend** nos 16 cenários obrigatórios (A–P) e auditoria temporal rigorosa de `acceptPayloadDecisions()`.
3. **Auditoria de rastreabilidade por `trace_id`**, incluindo `CONTRACT_VERSION`, limite exato de 500 entradas em memória volátil, eviction FIFO, detecção de colisões, identificadores ausentes/inválidos, consultas inexistentes e concorrência multi-thread.
4. **Verificação dos 5 domínios de mercado isolados**, segurança da interface e preservação dos 5 arquivos SHA-256 protegidos e do holdout congelado.

Nenhum indicador, motor direcional, filtro, estratégia, novo mecanismo preditivo ou persistência em banco/disco foi criado.

---

## 2. Arquivos Criados e Modificados

### Criados (4)
- `frontend/test_front_p_browser_acceptance.mjs` — Suíte automatizada em navegador real (Chrome/Chromium via CDP puro) nos viewports `1440×900`, `390×844` e `360×740`, com reload, Radar, resposta atrasada e API indisponível (HTTP 500).
- `frontend/test_front_p_resilience.mjs` — Suíte dos 16 cenários de resiliência (A–P), auditoria temporal de `acceptPayloadDecisions()`, invariantes de segurança da UI e isolamento dos 5 domínios de mercado.
- `backend/tests/test_front_p_trace_resilience.py` — Auditoria de `CONTRACT_VERSION`, registro volátil de 500 entradas, eviction FIFO, colisões, IDs ausentes/inválidos, consistência cross-endpoint e concorrência multi-thread.
- `docs/FRONT_P_BROWSER_TRACE_ACCEPTANCE_AUDIT.md` — Este relatório técnico.

### Modificados (5)
- `frontend/app.js` — Correções cirúrgicas comprovadas:
  1. `acceptPayloadDecisions()`: bloqueia timestamps ausentes, inválidos e futuros (`> now + 5000ms`) sem sobrescrever decisões válidas anteriores e sem envenenar `state.latestDecisionTs`; trata troca de contexto (`timeframe` / `market_domain`) via `state.latestDecisionMeta`.
  2. `resolveBackendDecision()`: valida domínios conhecidos, incompatibilidade símbolo ↔ domínio (`.OTC` vs não-`XGLOBAL_OTC`), `candle_status` (`STALE`, `DUPLICATE`, `OUT_OF_ORDER`, `EMPTY`) e ausência de `trace_id`.
  3. `deskHtml()` + `patchDesk()`: adiciona o cartão visível e responsivo `#desk-contract-card` na view principal `#desk` (Desktop e Mobile) exibindo todos os campos do contrato operacional e passando `verdict` obrigatoriamente por `resolveBackendDecision(rowFor(state.symbol))`.
  4. `renderRadar()`: força todos os blips e o resumo do Radar a passar por `resolveBackendDecision()`, impedindo exibição de `COMPRAR`/`VENDER` adulterados.
- `frontend/app.css` — Estilos responsivos para `.v2-contract-card` (grid 2 colunas em mobile, 4 colunas em `>= 720px`, `overflow-wrap: anywhere`, zero sobreposição e zero overflow horizontal).
- `backend/app/front_n_operational_domain_contract.py` — Validação sintática `is_valid_trace_id()`, detecção explícita de colisão em `record_decision_trace()`, contadores `_TRACE_EVICTED_COUNT` e `_TRACE_COLLISION_COUNT`, e metadados explícitos de volatilidade (`get_trace_registry_metadata()`: `storage_mode="IN_MEMORY_VOLATILE"`, `persistent=False`, `max_entries=500`).
- `backend/app/main.py` — Exposição de `registry: get_trace_registry_metadata()` em `GET /api/traces` e validação de `trace_id` inválido (HTTP `400`) + metadados de volatilidade em `GET /api/traces/{trace_id}`.
- `.github/workflows/validacao-integrada.yml` — Inclusão da branch da Frente P e execução automática de `test_front_p_resilience.mjs` e `test_front_p_browser_acceptance.mjs` no CI remoto.

---

## 3. Navegadores, Viewports e Capturas de Tela

- **Navegador real utilizado:** Google Chrome `157.0.8103.78` (`/usr/bin/google-chrome`), conduzido em modo `--headless=new` via Chrome DevTools Protocol (CDP) nativo em Node.js `v24.24.0` (ambiente local isolado `127.0.0.1`, porta efêmera, sem acesso a produção e sem credenciais privadas).
- **Viewports testados:**
  1. **Desktop:** `1440×900` (`overlaps = 0`, `overflowX = -15px`)
  2. **Mobile 1 (principal):** `390×844` (`overlaps = 0`, `overflowX = 0px`)
  3. **Mobile 2 (compacto):** `360×740` (`overlaps = 0`, `overflowX = 0px`)
- **Fluxos adicionais no navegador real:**
  - Recarregamento completo (`Page.reload` com `ignoreCache: true`): **PASS**
  - Vista Radar (`#view-radar`): **PASS**
  - API com resposta atrasada (`350 ms`): **PASS**
  - API indisponível (HTTP `500`): **PASS** (`AGUARDAR`, `API_UNAVAILABLE`, `trace_id = AUSENTE`)
- **Capturas de tela geradas fora do Git** (em `/workspace/gb115-front-p-audit/screenshots/`, sem credenciais ou dados privados):
  - `/workspace/gb115-front-p-audit/screenshots/desktop-1440x900.png`
  - `/workspace/gb115-front-p-audit/screenshots/mobile-390x844.png`
  - `/workspace/gb115-front-p-audit/screenshots/mobile-360x740.png`
  - `/workspace/gb115-front-p-audit/screenshots/radar-1440x900.png`
  - `/workspace/gb115-front-p-audit/screenshots/api-unavailable-1440x900.png`

---

## 4. Matriz Visual de Aceitação (14 Elementos × 8 Critérios × 3 Viewports)

| # | Componente | Seletor Real | Visível | Legível (`>=10px`) | Sem Sobreposição | Sem Corte/Overflow | Sem Valores Inválidos | Atualiza pós-API | Seguro em Falha | Preserva `AGUARDAR` |
|---|-----------|--------------|---------|--------------------|------------------|--------------------|-----------------------|------------------|-----------------|---------------------|
| 1 | Painel principal | `#desk-root` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 2 | Radar | `#view-radar` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 3 | Lista de ativos | `#desk-ticker` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 4 | Painel de probabilidades | `#desk-probs` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 5 | Decisões | `#desk-decision-badge` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 6 | Estado operacional | `#desk-op-state` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 7 | Informações de mercado | `#desk-market-info` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 8 | Motivos de abstenção | `#desk-abstention-reason` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 9 | Horizonte | `#desk-horizon` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 10 | Timeframe | `#desk-timeframe` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 11 | Fonte dos dados | `#desk-data-source` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 12 | Custos | `#desk-cost-status` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 13 | Validação do domínio | `#desk-domain-validation` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |
| 14 | `trace_id` | `#desk-trace-id` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS |

---

## 5. Matriz de Resiliência do Frontend (Cenários A–P) e Consistência Temporal

| Cenário | Descrição | Resultado Esperado | Status |
|---------|-----------|-------------------|--------|
| A | API responde normalmente | Contrato renderizado, `AGUARDAR`, `trace_id` visível | **PASS** |
| B | API retorna HTTP 500 | `AGUARDAR`, `API_UNAVAILABLE`, `trace_id = AUSENTE` | **PASS** |
| C | API não responde (erro de rede) | `AGUARDAR`, motivo `API indisponível` | **PASS** |
| D | API responde com atraso | Mantém `AGUARDAR` e atualiza com segurança | **PASS** |
| E | Resposta antiga chega depois da nova | Descartada por `refreshGen` e `acceptPayloadDecisions()` | **PASS** |
| F | Payload sem `trace_id` | Exibe `AUSENTE`, bloqueia decisão direcional em `AGUARDAR` | **PASS** |
| G | Payload sem `market_domain` | `DATA_BLOCKED`, `AGUARDAR` | **PASS** |
| H | Payload sem `cost_status` | `DATA_BLOCKED` (nunca `0`), `AGUARDAR` | **PASS** |
| I | Payload com símbolo `.OTC` | Sufixo `.OTC` preservado integralmente, `AGUARDAR` | **PASS** |
| J | Payload com domínio incompatível | `DATA_BLOCKED`, `AGUARDAR` | **PASS** |
| K | Payload com custos desconhecidos | `UNKNOWN` (nunca `0`), `AGUARDAR` | **PASS** |
| L | Payload com `decision` adulterada para `COMPRAR` | Bloqueado em `#desk` e `#view-radar`, `AGUARDAR` | **PASS** |
| M | Payload com `decision` adulterada para `VENDER` | Bloqueado em `#desk` e `#view-radar`, `AGUARDAR` | **PASS** |
| N | Candle atrasado (`STALE`) | `DATA_BLOCKED`, motivo `STALE`, `AGUARDAR` | **PASS** |
| O | Candle duplicado (`DUPLICATE`) | `DATA_BLOCKED`, motivo `DUPLICATE`, `AGUARDAR` | **PASS** |
| P | Atualização repetida do mesmo ativo | Monotonicidade estável, `AGUARDAR` | **PASS** |

**Consistência temporal (`acceptPayloadDecisions()`):**
- Comparação monotônica de `decision_timestamp` por símbolo: **PASS**
- Timestamps ausentes, inválidos e futuros (`> now + 5000ms`): rejeitados sem sobrescrever decisão válida anterior e sem envenenar `state.latestDecisionTs`; quando não há decisão anterior, emitida decisão travada em `AGUARDAR` com motivo explícito: **PASS**
- Requisições simultâneas e respostas fora de ordem (`refreshGen` + `acceptPayloadDecisions`): **PASS**
- Reinicialização, mudança de símbolo, mudança de timeframe e mudança de domínio: **PASS**

---

## 6. Auditoria de Rastreabilidade por `trace_id` e Limitações da Trilha Volátil

- **`CONTRACT_VERSION`:** `"1.1.0-front-o"` validado em todas as respostas e registros.
- **Armazenamento:** `OrderedDict` protegido por `threading.Lock` (`_TRACE_REGISTRY_LOCK`), limite rígido de **500 entradas** (`_TRACE_REGISTRY_MAX = 500`).
- **Eviction FIFO:** 535 inserções resultam exatamente em `current_entries == 500`, expulsando as 35 mais antigas (`evicted_count >= 35`) e mantendo reconstruíveis as 500 mais recentes.
- **Colisões:** se um mesmo `trace_id` for reutilizado para outro `(symbol, market_domain, timeframe, decision_timestamp)`, o registro marca `collision_detected = True` e incrementa `collision_count`.
- **IDs ausentes/inválidos e consultas inexistentes:** IDs ausentes bloqueados (`MISSING_TRACE_ID`), IDs com espaços/controle/`>128` chars bloqueados (`INVALID_TRACE_ID`, HTTP `400` em `/api/traces/{trace_id}`), IDs inexistentes retornam HTTP `404` com `found: false` e `decision: "AGUARDAR"`.
- **Concorrência:** 240 escritas + leituras simultâneas em 12 threads via `ThreadPoolExecutor` concluídas sem exceções, sem corrupção e respeitando o teto de 500 entradas.

### Limitações Explícitas da Trilha Volátil (Sem Persistência em Banco/Disco)
- **A trilha por `trace_id` NÃO é permanente.**
- Os registros vivem **exclusivamente em memória RAM** (`storage_mode: "IN_MEMORY_VOLATILE"`, `persistent: false`).
- Todos os registros desaparecem imediatamente em qualquer reinicialização do processo/container ou deploy.
- Quando o volume excede **500 decisões**, as entradas mais antigas são descartadas em ordem FIFO e passam a retornar HTTP `404` em `GET /api/traces/{trace_id}`.

---

## 7. Domínios de Mercado e Segurança da Interface

Todos os **5 domínios** foram testados individualmente no backend e no frontend:
- `CRYPTO_FUTURES` (`PERPETUAL_FUTURES`) — separado de `CRYPTO_SPOT`, `AGUARDAR`
- `CRYPTO_SPOT` (`SPOT`) — separado de `CRYPTO_FUTURES`, `AGUARDAR`
- `FX_SPOT` (`FX_SPOT`) — `DATA_BLOCKED`, `AGUARDAR`
- `CONVENTIONAL_OTHER` (`CONVENTIONAL_SPOT`) — `DATA_BLOCKED`, `AGUARDAR`
- `XGLOBAL_OTC` (`OTC_BINARY_OPTION`) — sufixo `.OTC` preservado, sem dependência externa, `DATA_BLOCKED`, `AGUARDAR`

Nenhum domínio herda autorização de outro; nenhum domínio está autorizado para execução operacional. Os caminhos da extensão Tampermonkey (`/api/bridge/*`) permanecem inalterados, somente leitura/perfil, com `real_broker_orders_from_backend = 0`.

---

## 8. Regressão Completa e CI Remoto

- **Suíte Python completa (`pytest`):** executada integralmente sem remoção ou enfraquecimento de testes das Frentes B–O, incluindo os 8 novos testes de `backend/tests/test_front_p_trace_resilience.py`.
- **Suíte JavaScript e Navegador Real:**
  - `node --check frontend/app.js`
  - `node --check frontend/sw.js`
  - `node frontend/test_front_n_ui_contract.mjs`
  - `node frontend/test_front_o_e2e_acceptance.mjs`
  - `node frontend/test_front_p_resilience.mjs`
  - `node frontend/test_front_p_browser_acceptance.mjs` (Google Chrome 157 real)
- **CI Remoto:** validado nos workflows `pull_request` e `push` de `Validacao integrada do TITAN VISION AI`.

---

## 9. Integridade dos 5 Arquivos SHA-256 Protegidos, Holdout e Travas

Todos verificados idênticos antes e depois da Frente P:
1. `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
2. `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
3. `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
4. `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
5. `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

**Travas permanentes preservadas:**
- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`

---

## 10. Pendências Não Resolvidas e Decisão Final

- **Persistência de longa duração para `trace_id`:** permanece propositalmente **volátil em memória (500 entradas)** por restrição explícita de governança desta frente (sem alterações de banco ou disco).
- **Autorização operacional de mercado:** nenhum dos 5 domínios possui evidência preditiva + custos conhecidos suficientes para autorização operacional.

**`DECISION = AGUARDAR`**
