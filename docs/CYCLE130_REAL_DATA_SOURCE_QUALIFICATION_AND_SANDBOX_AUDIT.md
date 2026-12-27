# CICLO 130 — QUALIFICAÇÃO DE FONTES REAIS, PIPELINE DE EVIDÊNCIAS E SANDBOX INDEPENDENTE (TITAN VISION AI)

**Data:** 2026-12-26 (America/Sao_Paulo, UTC-3)  
**Branch:** `dev/cycle121-130-real-data-source-qualification-2026-12-26`  
**Base:** PR #68 (DRAFT) — `dev/cycle111-120-evidence-unblock-and-shadow-audit-2026-12-26` (`8918254`)  
**Modo:** `OFFLINE_DIAGNOSTIC_ONLY` (read-only sobre `union_obs.json`; anti-leakage sobre `dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`)  
**Decisão Final:** **`AGUARDAR`**

---

## 1. Veredito Executivo

Os Ciclos 121–130 **não** fizeram nova busca direcional no OHLCV OTC. Entregaram infraestrutura verificável para:

1. qualificar fontes de mercado por 7 requisitos obrigatórios, sem aprovar fonte sem documentação verificável;
2. importar/conciliar recibos preservando SHA-256 e produzir relatório individual de divergências em 6 dimensões, rejeitando dados incompletos como evidência;
3. ingerir dados externos em sandbox isolado do baseline congelado, com 6 verificações de integridade e bloqueio de coleta não autorizada, dados sintéticos e execução financeira.

**Nenhuma fonte foi qualificada** (`QUALIFIED_FOR_OFFLINE_RESEARCH = 0`). A XGlobal permanece `UNQUALIFIED` e o gate permanece `BLOCKED_AGUARDAR`. Não há alegação de melhora de assertividade.

| Trava Inegociável | Status |
|---|---|
| `REAL_ORDERS` | `0` |
| `LIVE_EXECUTION` | `DISABLED` |
| `HOLDOUT` | `FROZEN_AND_UNTOUCHED` (`dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`) |
| `LIVE_COLLECTION_ENABLED` | `False` |
| `LIVE_BROKER_CONNECTION_ENABLED` | `False` |
| `SYNTHETIC_DATA` | `PROHIBITED` |
| `MARTINGALE` | `1.0x_HARD_BLOCKED` |
| Gate em `/workspace/gb70-audit/union_obs.json` | `BLOCKED_AGUARDAR` (`audit_sha256 = 6a2754a03e390af0bf8d0bbb03039f7d5d4930296cf692f00631fa982ac2ea2f`) |

---

## 2. Ciclos 121–123 — Qualificação de fontes (`backend/app/market_source_qualification.py`)

### 2.1 Requisitos obrigatórios

| ID | Requisito | Campo(s) |
|---|---|---|
| R1 | Bid e ask reais | `has_real_bid_ask` |
| R2 | Spread observável | `has_observable_spread` (exige R1) |
| R3 | Timestamps verificáveis | `has_verifiable_timestamps` |
| R4 | Histórico de ticks | `has_tick_history` |
| R5 | Profundidade rastreada explicitamente | `depth_level` ∈ {`L2`, `L1`, `NONE`}; não declarado bloqueia |
| R6 | Origem identificada | `origin_id`, `venue_type`, `provider_name` |
| R7 | Regras de liquidação documentadas e verificáveis | `has_documented_settlement_rules` + `documentation_verified=True` + (`documentation_sha256` válido ou referência HTTPS não-placeholder) |

Status possíveis: `QUALIFIED_FOR_OFFLINE_RESEARCH` (estrutura completa + documentação verificável + não sintético), `PENDING_VERIFICATION` (estrutura declarada, documentação não verificável), `UNQUALIFIED` (falta requisito estrutural ou dado sintético). Mesmo qualificada, a fonte só é elegível para pesquisa **offline**.

### 2.2 Matriz comparativa (auditoria offline)

| Fonte / categoria | Bid/Ask | Spread | Ticks | Profundidade | Liquidação verificável | Status | Motivos principais |
|---|---|---|---|---|---|---|---|
| `XGLOBAL_OTC_PUBLIC_OHLCV` | Não | Não | Não | `NONE` | Não | **`UNQUALIFIED`** | `REAL_BID_ASK_MISSING`, `OBSERVABLE_SPREAD_MISSING`, `TICK_HISTORY_MISSING`, `DOCUMENTED_SETTLEMENT_RULES_MISSING`, `DOCUMENTATION_NOT_VERIFIED`, `DOCUMENTATION_SHA256_OR_VERIFIABLE_REFERENCE_MISSING` |
| `CATEGORY_REGULATED_EXCHANGE_SPOT_L2` | Declarado | Declarado | Declarado | `L2` | Não verificado | **`PENDING_VERIFICATION`** | `DOCUMENTATION_NOT_VERIFIED`, `DOCUMENTATION_SHA256_OR_VERIFIABLE_REFERENCE_MISSING` |
| `CATEGORY_FOREX_ECN_TICK_L1_L2` | Declarado | Declarado | Declarado | `L1` (limitado ao topo) | Não verificado | **`PENDING_VERIFICATION`** | idem |
| `CATEGORY_FUTURES_EXCHANGE_FEED` | Declarado | Declarado | Declarado | `L2` | Não verificado | **`PENDING_VERIFICATION`** | idem |

As categorias externas são **perfis de capacidade declarada**, não provedores verificados: nenhum provedor foi selecionado, licenciado ou teve documentação capturada. Por isso nenhuma foi aprovada. `qualified_sources = []`, `any_unverified_source_approved = False`.

### 2.3 Limitações por categoria

- **XGlobal OTC público (OHLCV):** apenas candles agregados; sem bid/ask, spread, ticks ou profundidade; sem endpoint oficial documentado de recibos/histórico nem timestamp oficial de liquidação; preço OTC proprietário não auditável contra mercado externo; payout 80% é hipótese.
- **Exchange spot regulada (L2):** instrumento spot não é contrato binário OTC; regras de liquidação da exchange não equivalem à liquidação de opção binária; histórico L2/tick pode exigir licença paga; não comprova preço de execução nem payout da corretora OTC.
- **ECN FX (ticks L1/L2):** liquidez fragmentada, profundidade frequentemente só L1; pares OTC da XGlobal incluem cripto/ações de corretora sem equivalente FX direto; timestamps dependem do relógio do agregador.
- **Futuros de exchange (L2):** rollover e ajuste de séries; clearing de futuros não equivale à liquidação binária OTC; dados históricos geralmente licenciados.

### 2.4 Adaptadores independentes da XGlobal

`IndependentMarketSourceAdapter` (ABC) define contrato somente leitura offline de arquivos locais: `LIVE_COLLECTION_ENABLED=False`, `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`; `connect_live` e `connect_execution` sempre rejeitam; leitura exige `authorized=True` e documentação (referência ou SHA-256); rejeita fonte sintética e qualquer caminho do holdout/baseline congelado (`/workspace/titan-archive`, `/workspace/gb70-audit`).

| Adaptador | Tipo de registro | Observação |
|---|---|---|
| `GenericL1L2QuoteFeedAdapter` | Cotação L1 com L2 opcional | Rejeita livro cruzado/travado e payload OHLC |
| `ExchangeSpotOrderBookFileAdapter` | Livro L2 | Exige níveis `bids`/`asks`; ordena e calcula topo |
| `ForexEcnTickFileAdapter` | Tick bid/ask FX | L1 por padrão; volumes opcionais |
| `XGlobalOtcPublicOhlcvSource` | Descritor diagnóstico | Não carrega dados; expõe por que a XGlobal falha |

---

## 3. Ciclos 124–126 — Pipeline de evidências (`backend/app/broker_evidence_manifest.py`)

Extensão **aditiva**: nenhuma função dos Ciclos 111–120 foi alterada; os testes anteriores continuam passando.

- `EvidencePipelineRunner` / `run_evidence_reconciliation_pipeline`: importa recibos offline via `BrokerReceiptImporter`, concilia via `SettlementReconciler` sobre cópia dos registros, registra no ledger de proveniência o SHA-256 de cada documento (comparado ao declarado), de cada recibo submetido e do lote; avalia o `research_reopening_gate`.
- `generate_individual_divergence_report` → `DivergenceAuditReport` com um `IndividualDivergenceRecord` por registro, nas 6 dimensões: horário do sinal, horário da entrada, preço de referência vs execução da corretora, horário de expiração, horário de liquidação e resultado financeiro. Campos extras do recibo (`signal_ts_ms`, `expiration_ts_ms`, `financial_result`) são lidos do payload bruto preservado.
- Completude estrita: um registro só é `VALID_EVIDENCE` se houver recibo oficial casado com SHA-256 de conteúdo, todos os campos internos obrigatórios, proveniência do lote válida, nenhuma flag sintética/mock, identificador de operação da corretora, as 6 dimensões verificáveis e consistentes e status `RECONCILED` quando há relatório de conciliação. Caso contrário `REJECTED_INCOMPLETE_OR_UNVERIFIED` com motivos.

### 3.1 Divergências individuais em `union_obs.json` (read-only, 0 recibos)

| Métrica | Valor |
|---|---|
| Registros | 51 |
| Recibos oficiais casados | 0 |
| Evidências válidas | **0/51** |
| Registros com alguma dimensão inverificável | 51 |
| Registros com divergência mensurável (exige recibo) | 0 (não mensurável sem recibo) |
| Cada uma das 6 dimensões | `BROKER_RECEIPT_MISSING = 51` |
| `BROKER_RECEIPT_MISSING` | 51 |
| `BROKER_OPERATION_ID_MISSING` (`trade_id = null` em 51/51) | 51 |
| `SHA256_PROVENANCE_MISSING_OR_INVALID` | 51 |
| `REQUIRED_FIELD_MISSING` (`settled_at_ms` e `result` nulos, registros vetados não liquidados) | 5 |
| Conciliação | `reconciled_count = 0`, `unverified_count = 51`, `original_data_mutated = False` |
| Gate | `BLOCKED_AGUARDAR` |

Sem recibos não é possível medir divergência real entre Titan e corretora; o relatório registra isso como **inverificável**, não como concordância.

---

## 4. Ciclos 127–128 — Sandbox independente (`backend/app/independent_sandbox_ingestion.py`)

Contrato: `SandboxAuthorization`, `SandboxQuoteRecord`, `SandboxTickRecord`, `SandboxIngestionReport`, `IndependentSandboxIngestor`.

**Autorização obrigatória:** `authorized=True`, fonte documentada, SHA-256 de proveniência igual ao conteúdo, `synthetic_data=False`, `live_collection_enabled=False`, `financial_execution_connected=False`. Falhas → `SANDBOX_INGESTION_REJECTED`.

**Isolamento:** leitura/escrita do holdout → `HOLDOUT_ISOLATION_VIOLATION`; `union_obs.json` (qualquer diretório) e diretórios `/workspace/titan-archive` / `/workspace/gb70-audit` → `FROZEN_BASELINE_ISOLATION_VIOLATION`; escrita só dentro da raiz do sandbox, que não pode estar nesses diretórios. `connect_financial_execution` sempre bloqueia.

**Seis verificações:**

| Verificação | Métrica | Resultado na auditoria (fixture de contrato) |
|---|---|---|
| Duplicidade | `duplicate_count` — chave (`timestamp_ms`, `sequence_id`, `symbol`) ou registro idêntico | detectado |
| Sequência temporal | `out_of_order_count` | detectado |
| Latência | `max_latency_ms`, `p95_latency_ms`, `latency_violation_count` | detectado |
| Gaps | `gap_count`, `max_gap_ms` | detectado |
| Integridade | `integrity_failures`: NaN/Inf, preço ≤ 0, `bid >= ask`, SHA-256 inválido | detectado |
| Consistência bid/ask × ticks | `quote_tick_inconsistency_count`: tick fora de [`bid - tol`, `ask + tol`] na última cotação **causal** (`ts_quote <= ts_tick`) | detectado |

As fixtures usadas para exercitar os detectores são rotuladas `CONTRACT_FIXTURE_NOT_EVIDENCE`. `experimental_evidence_eligible` é sempre `False`: aceitação no sandbox não promove dados a evidência experimental; isso exigiria dataset externo real, autorizado e documentado, seguido de validação prospectiva independente.

---

## 5. Comparação com o baseline congelado

- `MINIMAL_FROZEN_BASELINE` inalterado e continua pulando os módulos `REMOVE_FROM_EXPERIMENTAL_PATH` por padrão.
- Nenhuma nova medição de win rate foi feita; os resultados dos Ciclos 101–120 permanecem a referência (0 sobreviventes BH/FDR; melhor WR de amostra grande 51,97% < breakeven 55,56%).
- Anti-leakage (+25% nas últimas 100 barras, `dev < 43.586`): `max_diff == 0.0` em M1 (43.586 barras), M5 (8.717) e M15 (2.905).
- Gate `union_obs.json`: `BLOCKED_AGUARDAR`.

---

## 6. Bloqueios resolvidos vs pendentes

**Resolvidos (infraestrutura de engenharia/verificação/isolamento):**
- Matriz e critérios objetivos de qualificação de fontes, com reprovação explícita de fonte sem documentação verificável.
- Interface de adaptadores independente da XGlobal, offline, com travas e isolamento de caminhos.
- Pipeline de recibos com proveniência SHA-256 e relatório individual de divergências em 6 dimensões, com rejeição de dados incompletos.
- Sandbox externo isolado com autorização, 6 verificações de integridade e bloqueio de execução financeira.

**Pendentes (dependem de dados externos reais):**
- Documentação oficial verificável da XGlobal (histórico e liquidação).
- Recibos oficiais conciliados (≥ 30, hoje 0/51) com identificador de operação da corretora.
- Janela de payout/custo efetivo documentada.
- Dataset externo de microestrutura real, autorizado, licenciado e documentado, com proveniência verificável.
- Validação prospectiva independente antes de qualquer alegação de vantagem.

---

## 7. Resumo de verificação

| Verificação | Resultado |
|---|---|
| Pytest local (`pytest -q backend/tests`) | `780 passed, 0 failed` (+42 novos testes) |
| CI remoto (`ffb8786`) | `776 passed, 4 skipped` (testes locais que leem `union_obs.json`/artefatos locais) |
| CI push | [run 51966797089](https://github.com/davicruel2003-dev/Titan/actions/runs/51966797089) — `completed / success` |
| CI pull_request | [run 51966802208](https://github.com/davicruel2003-dev/Titan/actions/runs/51966802208) — `completed / success` |
| `node --check frontend/app.js` / `frontend/sw.js` | OK |
| Anti-leakage | `max_diff == 0.0` (M1/M5/M15) |
| `backend/app/http_auth.py` | `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e` (inalterado) |
| `render.yaml` | `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46` (inalterado) |
| `backend/requirements.txt` | `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e` (inalterado) |
| `2026-12-19-holdout-freeze.json` | `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af` (inalterado) |
| `union_obs.json` | `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551` (inalterado) |
| Gate / decisão | `BLOCKED_AGUARDAR` / **`AGUARDAR`** |

Auditoria offline reproduzível: `/workspace/gb94-cycles121-130/audit_cycles121_130.py` → `/workspace/gb94-cycles121-130/audit_cycles121_130.json`.
