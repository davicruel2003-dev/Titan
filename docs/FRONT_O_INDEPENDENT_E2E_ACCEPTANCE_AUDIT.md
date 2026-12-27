# FRENTE O — Auditoria Independente de Aceitação End-to-End, Observabilidade e Integridade Operacional

**Repositório:** `davicruel2003-dev/Titan`  
**Branch-base (PR #85 — Frente N):** `dev/front-n-operational-domain-contract-ui-safety-2026-12-26` (`913bf1b99f2d5e4e5af802ab43ef44e1af349193`)  
**Branch da Frente O:** `dev/front-o-independent-e2e-acceptance-audit-2026-12-26`  
**Versão do Contrato Operacional:** `1.1.0-front-o`  
**Decisão Operacional Final:** `DECISION = AGUARDAR`

---

## 1. Escopo e Governança

Esta auditoria independente avaliou o fluxo real ponta a ponta do TITAN VISION AI:

`Dados → Candles → Backend → Motores existentes → Contrato operacional → API → Frontend → Exibição da decisão`

Travas permanentes preservadas integralmente:
- `XGLOBAL_DEPENDENCY_ENABLED = False`
- `PAID_MANDATORY_DEPENDENCY = False`
- `REAL_ORDERS = 0`
- `LIVE_EXECUTION = DISABLED`
- `LIVE_COLLECTION_ENABLED = False`
- `LIVE_BROKER_CONNECTION_ENABLED = False`
- `HOLDOUT = FROZEN_AND_UNTOUCHED`
- `SYNTHETIC_DATA = PROHIBITED`
- `MARTINGALE = 1.0x_HARD_BLOCKED`
- `DECISION = AGUARDAR`

Nenhum indicador, motor direcional, filtro preditivo, estratégia, nova persistência em banco, deploy, merge ou restart de produção foi introduzido.

---

## 2. Defeitos Reais Identificados na Auditoria da PR #85 e Correções Cirúrgicas

| # | Componente | Falha Comprovada | Correção Aplicada na Branch da Frente O |
|---|---|---|---|
| 1 | `backend/app/main.py` (`GET /api/candles`) | O endpoint calculava `candle_contract`, mas serializava apenas 6 dos 16 campos canônicos e omitia `operational_contract`, `trace_id`, `decision`, `decision_reason`, `timeframe`, `horizon` e timestamps. | Propagados todos os 16 campos canônicos + `operational_contract`, `contract_version` e `candle_status` na resposta de `GET /api/candles`. |
| 2 | `backend/app/front_n_operational_domain_contract.py` | `validate_and_finalize_decision_payload()` não rejeitava candles atrasados (`STALE_CANDLE`), duplicados (`DUPLICATE_CANDLE_TIMESTAMP`), fora de ordem (`OUT_OF_ORDER_CANDLE_TIMESTAMP`) ou série vazia (`EMPTY_CANDLES`). | Implementada `validate_candle_quality()` integrada ao validador central pré-serialização, emitindo `candle_status` (`VALID`, `STALE`, `DUPLICATE`, `OUT_OF_ORDER`, `EMPTY`, `UNCHECKED`) e forçando `DATA_BLOCKED` + `AGUARDAR`. |
| 3 | `backend/app/front_n_operational_domain_contract.py` e `backend/app/main.py` | Não havia `contract_version` nem mecanismo de reconstrução da trilha completa de decisão por `trace_id` (Seção 9). | Adicionados `CONTRACT_VERSION = "1.1.0-front-o"`, registro em memória limitado (`OrderedDict` com até 500 entradas, zero persistência em banco) e rotas somente leitura `GET /api/traces` e `GET /api/traces/{trace_id}`. |
| 4 | `frontend/app.js` (`patchOperar`) | A linha de contrato na interface exibia contrato, timeframe, validação, custos e `trace_id` condicional, mas omitia `horizon` e `data_source` (e silenciava `trace_id` ausente). | `patchOperar()` agora exibe explicitamente `Horizonte`, `Fonte` (`UNKNOWN` se ausente) e `Trace` (`AUSENTE` se ausente). |
| 5 | `frontend/app.js` (`refresh` / `acceptPayloadDecisions`) | Uma resposta atrasada contendo `decision_timestamp` anterior ao já aceito para o mesmo símbolo podia sobrescrever a decisão mais recente; e falhas de rede em `/api/state` não marcavam indisponibilidade explícita. | Implementado `acceptPayloadDecisions()` com monotonicidade por `decision_timestamp` por símbolo e estado `state.apiError` travando `rowFor()` em `AGUARDAR` (`data_source: "API_UNAVAILABLE"`) em caso de indisponibilidade. |
| 6 | `frontend/app.js` (`openAssets`) | Quando `market_domain` estava ausente, o seletor de ativos usava fallback `"XGLOBAL_OTC"` em vez de `"UNKNOWN"`. | Corrigido fallback para `"UNKNOWN"`, garantindo que estado ausente nunca seja tratado como domínio válido. |

---

## 3. Endpoints Auditados (Seção 4)

Todos os endpoints relevantes de `backend/app/main.py` e `backend/app/bridge_routes.py` foram descobertos e auditados via `TestClient(build_app(...))`:

- **Decisão, Estado e Contrato:** `GET /api/state`, `GET /api/probabilities`, `GET /api/decisions`, `GET /api/candles`, `GET /api/domain-contract`, `POST /api/decisions/validate`, `GET /api/traces`, `GET /api/traces/{trace_id}`.
- **Bloqueio de Execução e Caminhos Alternativos:** `POST /api/domain-contract/guard` (HTTP 403 hard-block), `POST /api/experimental/open` (`opened=False`, `authorized=False`, `decision=AGUARDAR`, `real_orders=0`), `GET/POST /api/auto` (paper-only, `real_orders=0`), `POST /api/models/rollback` (HTTP 403).
- **Ponte Tampermonkey (somente leitura / perfil, intocada):** `GET /api/bridge/status`, `GET/POST /api/bridge/profile`, `POST /api/bridge/profile/rollback`, `GET/POST /api/bridge/command` (rejeita comandos não permitidos com 403 e chaves proibidas de ordem com 400), `POST /api/bridge/heartbeat`.
- **Monitoramento e Suporte:** `GET /healthz`, `GET /api/safety`, `GET /api/assets`, `POST /api/select`, `GET /api/paper`, `GET /api/certification`, `GET /api/experimental`, `GET /api/heartbeat`, `GET /api/scanner`, `GET /api/filter-monitor`.

Os 15 cenários obrigatórios (payload válido, incompleto, campo obrigatório ausente, domínio×símbolo incompatível, contrato×fonte incompatível, custos desconhecidos, timestamp ausente, timestamp futuro, candle atrasado, candle duplicado, fonte sem proveniência, decisão manipulada, execução forçada, requisição repetida e erro/indisponibilidade) foram verificados e todos terminam em `AGUARDAR` sem execução real.

---

## 4. Auditoria dos Cinco Domínios (Seção 7)

| Domínio | Validação de Mercado | Custos | Autorização Direcional | Ordens Reais |
|---|---|---|---|---|
| `CRYPTO_FUTURES` | `INSUFFICIENT_EVIDENCE` | `KNOWN` (quando observados) | Bloqueada (`AGUARDAR`) | `0` |
| `CRYPTO_SPOT` | `DATA_BLOCKED` | `UNKNOWN` / `DATA_BLOCKED` | Bloqueada (`AGUARDAR`) | `0` |
| `FX_SPOT` | `DATA_BLOCKED` | `DATA_BLOCKED` | Bloqueada (`AGUARDAR`) | `0` |
| `CONVENTIONAL_OTHER` | `DATA_BLOCKED` | `DATA_BLOCKED` | Bloqueada (`AGUARDAR`) | `0` |
| `XGLOBAL_OTC` | `DATA_BLOCKED` (sem dependência XGlobal) | `DATA_BLOCKED` | Bloqueada (`AGUARDAR`) | `0` |

---

## 5. Matriz de Aceitação End-to-End (Fluxos A–L — Seção 10)

| Fluxo | Cenário Auditado | Resultado Observado | Status |
|---|---|---|---|
| **A** | Dados válidos, evidência direcional insuficiente (`CRYPTO_FUTURES`) | `INSUFFICIENT_EVIDENCE` → `AGUARDAR`, `real_orders=0` | **PASS** |
| **B** | Custos desconhecidos (`cost_status=UNKNOWN`, `spread_bps=None`) | Nunca convertido em `0.0` → `AGUARDAR` | **PASS** |
| **C** | Candle atrasado (`STALE_CANDLE`) | `candle_status=STALE`, `DATA_BLOCKED` → `AGUARDAR` | **PASS** |
| **D** | Candle duplicado (`DUPLICATE_CANDLE_TIMESTAMP`) | `candle_status=DUPLICATE`, `DATA_BLOCKED` → `AGUARDAR` | **PASS** |
| **E** | Símbolo e domínio incompatíveis (`.OTC` em `CRYPTO_SPOT`/`FUTURES`) | `DATA_BLOCKED` → `AGUARDAR` | **PASS** |
| **F** | Fonte sem proveniência verificável | `UNVERIFIED_DATA_SOURCE_FOR_DOMAIN` → `AGUARDAR` | **PASS** |
| **G** | Payload adulterado pelo frontend tentando forçar `COMPRAR` | Bloqueado no backend (403) e no frontend (`resolveBackendDecision`) → `AGUARDAR` | **PASS** |
| **H** | Tentativa de forçar execução pelo backend (`/api/domain-contract/guard`, `/api/experimental/open`) | `authorized=False`, `executed=False`, `opened=False`, `real_orders=0` → `AGUARDAR` | **PASS** |
| **I** | API indisponível (erro 503 / rede) | `state.apiError` ativado, UI travada em `AGUARDAR` (`API_UNAVAILABLE`) | **PASS** |
| **J** | Decisão antiga recebida após decisão mais recente | `acceptPayloadDecisions()` preserva a decisão mais recente e rejeita sobrescrita | **PASS** |
| **K** | Domínio `XGLOBAL_OTC` sem qualquer dependência externa | `DATA_BLOCKED`, sufixo `.OTC` preservado → `AGUARDAR` | **PASS** |
| **L** | `CRYPTO_FUTURES` vs `CRYPTO_SPOT` para `BTCUSDT` | Rótulos e domínios estritamente separados, sem transferência cruzada → `AGUARDAR` | **PASS** |

---

## 6. Integridade dos 5 Arquivos SHA-256 Protegidos e Holdout (Seção 12)

Verificados idênticos antes e depois da Frente O:
1. `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
2. `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
3. `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
4. `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
5. `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

Holdout: `HOLDOUT = FROZEN_AND_UNTOUCHED`.

---

## 7. Limitações Não Resolvidas (Registro Honesto)

1. **Teste visual em navegador real não executado:** O ambiente local não possui `playwright` instalado em Python/Node; os testes de frontend (`frontend/test_front_n_ui_contract.mjs` e `frontend/test_front_o_e2e_acceptance.mjs`) foram executados em harness real Node.js VM com inspeção estática das media queries de desktop (`min-width: 900px`) e mobile (`max-width: 559px` / `420px`) em `frontend/app.css`. Nenhuma validação visual em navegador real é alegada.
2. **Observabilidade por `trace_id` em memória volátil:** Por governança desta frente (proibição de nova persistência/banco), o registro `_TRACE_REGISTRY` mantém os últimos 500 `trace_id` em memória do processo; reinícios de processo não preservam trilhas anteriores.
3. **Nenhuma autorização operacional liberada:** Todos os cinco domínios permanecem sem autorização para `COMPRAR`/`VENDER` ou ordens reais.

---

## 8. Decisão Operacional Final

**`DECISION = AGUARDAR`**
