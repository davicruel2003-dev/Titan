# CICLO 120 — DESBLOQUEIO DE EVIDÊNCIA E CONTRATO DE SANDBOX COM MICROESTRUTURA (TITAN VISION AI)

**Data:** 2026-12-26 (America/Sao_Paulo, UTC-3)  
**Branch:** `dev/cycle111-120-evidence-unblock-and-shadow-audit-2026-12-26`  
**Base:** PR #67 (DRAFT) — `dev/cycle101-110-frontier-signal-investigation-2026-12-26` (`a59b684`)  
**Modo:** `OFFLINE_DIAGNOSTIC_ONLY` (read-only sobre `union_obs.json`; anti-leakage sobre `dev < 43.586`, `DEV_CUTOFF_MS = 1797021420000`)  
**Decisão Final:** **`AGUARDAR`**

---

## 1. Veredito Executivo

Os Ciclos 111–120 **não** tentaram otimizar win rate nem reexecutar busca direcional sobre o OHLCV OTC público. O trabalho foi padronizar o pacote de evidência exigido para sair de `BLOCKED_AGUARDAR`, auditar a divergência de liquidação e formalizar um sandbox externo isolado para fontes com microestrutura.

**Por que os Ciclos 1–110 comprovaram ausência de vantagem direcional explorável no OHLCV OTC atual:**

| Evidência (Ciclos 101–110, Purged WF 4 folds, 10 ativos OTC) | Resultado |
|---|---|
| Frente 1 — decis ex-ante de volatilidade | **0/300** sobreviventes BH/FDR (pooled **0/30**) |
| Frente 2 — acoplamento causal inter-ativos (`k=1`) | **0/30** sobreviventes BH/FDR |
| Frente 3 — 3 classes `UP/DOWN/NO_EDGE` + drift | **0/456** pontos válidos sobreviventes BH/FDR |
| `q_BH` em todas as hipóteses | `1,0000` |
| Melhor WR em amostra grande (`n > 10.000`) | `51,97%` (baseline M1 ADAUSDT.OTC, `n=34.744`); acoplado `51,88%`; pooled M1 Q4 `51,08%` (`n=35.444`) |
| Conciliação oficial com recibos da corretora (`union_obs.json`) | **0/51 = 0,0%** (`BROKER_RECEIPT_MISSING = 51/51`) |

Nenhuma hipótese sobreviveu à correção de múltiplas comparações, e o melhor WR de amostra grande fica **3,6 p.p. abaixo** do breakeven de `55,56%` mesmo no cenário mais favorável (payout 80% assumido, custo zero, divergência zero).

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

## 2. Especificação de `backend/app/broker_evidence_manifest.py` (Ciclos 111–113)

### 2.1 Schema declarativo

| Tipo | Campos | Papel |
|---|---|---|
| `OfficialDocumentationEvidence` | `reference_url`, `verified`, `covers_historical_feed_rules`, `covers_settlement_rules`, `content_sha256`, `capture_metadata` (`verified`, `capture_sha256`, `captured_at_utc`), `synthetic_or_mock` | (a) Documentação oficial |
| `ReconciledReceiptBatchEvidence` | `imported_via_broker_receipt_importer`, `reconciled_via_settlement_reconciler`, `importer_accepted_count`, `reconciled_count`, `total_evaluated_records`, `critical_conflict_count`, `min_reconciled_count` (≥ 30, não afrouxável), `min_reconciled_rate`, `synthetic_or_mock` | (b) Lote de recibos |
| `EffectivePayoutWindow` | `payout_min`, `payout_max`, `effective_fee_or_slippage`, `observed_window_start_ms`, `observed_window_end_ms`, `n_observations` (≥ 30), `source_reference`, `payout_verified`, `assumed_default_payout` | (c) Payout/custo efetivo |
| `BrokerEvidenceManifest` | `source_name`, os três blocos acima, `provenance_sha256_valid`, `holdout_frozen_intact`, `synthetic_data_present`, `notes` | Pacote completo (d) |

### 2.2 Funções

- `validate_broker_evidence_manifest(manifest)` — validação offline, determinística e fail-closed. Retorna `BLOCKED_AGUARDAR` com **todos** os motivos estruturados, ou `ELIGIBLE_FOR_OFFLINE_RESEARCH_ONLY`. Sempre `real_orders=0`, `live_execution_authorized=False`, `offline_review_only=True`. Não acessa rede.
- `build_receipt_batch_evidence(importer, reconciliation_report)` — deriva (b) de um `BrokerReceiptImporter` e do relatório do `SettlementReconciler` (conflitos críticos = máximo entre `conflicting_count`, `DUPLICATE_RECORD` e `DIRECTION_DIVERGENCE`).
- `import_and_reconcile_receipt_batch(raw_receipts, internal_records, source_origin)` — importa offline via `BrokerReceiptImporter` e concilia via `SettlementReconciler` sobre cópia dos registros internos (não destrutivo).
- `evaluate_manifest_with_reopening_gate(manifest, reconciliation_report)` — combina o validador com `evaluate_reopening_gate` / `evaluate_from_reconciliation_report`; o resultado combinado só é elegível (offline) se **ambos** aprovarem. O gate nunca libera execução.
- `build_current_xglobal_manifest(union_obs_records, ...)` — monta o manifesto do baseline atual **sem inventar** URL, recibos ou payout.
- `audit_union_obs_settlement_sync(records)` — auditoria read-only de entrada no meio do candle e `due_at_ms` desalinhado.
- `required_breakeven_win_rate`, `build_breakeven_sensitivity_matrix` — analisador de sensibilidade (Ciclos 114–116).
- `verify_minimal_frozen_baseline_profile` — verifica o perfil `MINIMAL_FROZEN_BASELINE`.

### 2.3 Modos de falha testados (`backend/tests/test_cycle111_120_evidence_unblock.py`)

| Pré-requisito | Falha | Motivo estruturado |
|---|---|---|
| (a) | Documento ausente | `OFFICIAL_DOCUMENTATION_MISSING` |
| (a) | URL não HTTPS (`http`, `ftp`, sem esquema) | `OFFICIAL_DOCUMENTATION_URL_NOT_HTTPS` |
| (a) | Placeholder / domínio reservado (`example.com`, `localhost`, `.invalid`, `PLACEHOLDER`, `<...>`, `todo`) | `OFFICIAL_DOCUMENTATION_PLACEHOLDER_OR_UNVERIFIABLE_REFERENCE` |
| (a) | Não verificado | `OFFICIAL_DOCUMENTATION_NOT_VERIFIED` |
| (a) | Não cobre histórico **e** liquidação | `OFFICIAL_DOCUMENTATION_SCOPE_INCOMPLETE_HISTORY_OR_SETTLEMENT` |
| (a) | Sem SHA-256 válido nem captura verificada | `OFFICIAL_DOCUMENTATION_SHA256_OR_CAPTURE_METADATA_MISSING` |
| (a) | Flag sintético/mock | `OFFICIAL_DOCUMENTATION_SYNTHETIC_OR_MOCK_FLAG` |
| (b) | Lote ausente | `RECEIPT_BATCH_MISSING` |
| (b) | `1/1 = 100%` ou 29 conciliados | `RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM` |
| (b) | `min_reconciled_count` rebaixado abaixo de 30 | `RECEIPT_BATCH_INVALID_COUNTS` |
| (b) | Conflito crítico presente (31 recibos, 1 conflito de resultado) | `CRITICAL_SETTLEMENT_CONFLICT_PRESENT` |
| (b) | Não importado via `BrokerReceiptImporter` / não conciliado via `SettlementReconciler` | `RECEIPT_BATCH_NOT_IMPORTED_VIA_BROKER_RECEIPT_IMPORTER` / `RECEIPT_BATCH_NOT_RECONCILED_VIA_SETTLEMENT_RECONCILER` |
| (b) | Taxa conciliada abaixo do limite | `RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD` |
| (b) | Flag sintético/mock | `RECEIPT_BATCH_SYNTHETIC_OR_MOCK_FLAG` |
| (c) | Janela ausente / campo obrigatório ausente | `EFFECTIVE_PAYOUT_WINDOW_MISSING` / `EFFECTIVE_PAYOUT_WINDOW_INCOMPLETE` |
| (c) | Payout 80% assumido com custo zero | `ASSUMED_PAYOUT_80_ZERO_COST_FORBIDDEN` + `EFFECTIVE_PAYOUT_WINDOW_UNVERIFIED` |
| (c) | `n_observations < 30` | `PAYOUT_OBSERVATIONS_BELOW_MINIMUM` |
| (c) | `source_reference` ausente/placeholder/não HTTPS | `PAYOUT_SOURCE_REFERENCE_MISSING_OR_UNVERIFIABLE` |
| (c) | Faixa de payout ou janela temporal inválida | `PAYOUT_RANGE_INVALID` / `PAYOUT_OBSERVATION_WINDOW_INVALID` |
| (d) | SHA-256 de proveniência inválido | `PROVENANCE_SHA256_INVALID` |
| (d) | Holdout comprometido | `HOLDOUT_INTEGRITY_COMPROMISED` |
| (d) | Dados sintéticos presentes | `SYNTHETIC_DATA_PROHIBITED` |
| — | Manifesto/fonte inválidos | `INVALID_MANIFEST_INPUT` |

O manifesto completo de teste é uma **fixture de schema** (não é documentação nem recibo real de corretora) e, quando válido, resulta apenas em `ELIGIBLE_FOR_OFFLINE_RESEARCH_ONLY`, nunca em execução.

### 2.4 Baseline atual da XGlobal

Manifesto montado a partir de `union_obs.json` (51 registros), documentação oficial ausente (`XGLOBAL_DOCUMENTATION_STATUS.private_trade_api_documented = False`), lote de recibos vazio e payout 0,80 registrado como hipótese não verificada.

**Resultado do validador: `BLOCKED_AGUARDAR`** — pré-requisitos ausentes: `a_official_documentation`, `b_reconciled_receipt_batch`, `c_effective_payout_window`.

Motivos exatos:
1. `OFFICIAL_DOCUMENTATION_MISSING`
2. `OFFICIAL_DOCUMENTATION_NOT_VERIFIED`
3. `OFFICIAL_DOCUMENTATION_SCOPE_INCOMPLETE_HISTORY_OR_SETTLEMENT`
4. `OFFICIAL_DOCUMENTATION_SHA256_OR_CAPTURE_METADATA_MISSING`
5. `RECONCILED_RECEIPT_COUNT_BELOW_MINIMUM` (0 conciliados de 51; mínimo 30)
6. `RECONCILED_RECEIPT_RATE_BELOW_THRESHOLD` (0,0%)
7. `EFFECTIVE_PAYOUT_WINDOW_INCOMPLETE` (custo/slippage e janela observada ausentes)
8. `PAYOUT_OBSERVATIONS_BELOW_MINIMUM` (`n_observations = 0`)
9. `PAYOUT_SOURCE_REFERENCE_MISSING_OR_UNVERIFIABLE`
10. `EFFECTIVE_PAYOUT_WINDOW_UNVERIFIED`
11. `ASSUMED_PAYOUT_80_ZERO_COST_FORBIDDEN`

O item (d) está íntegro (proveniência e holdout com SHA-256 corretos, sem dados sintéticos). O `research_reopening_gate` sobre `union_obs.json` permanece `BLOCKED_AGUARDAR` (`audit_sha256 = 6a2754a0…ea2f`).

---

## 3. Divergência de Liquidação e "No-Edge Proof" (Ciclos 114–116)

### 3.1 Sincronização observada em `union_obs.json` (read-only)

| Métrica | Valor |
|---|---:|
| Registros | 51 |
| Entradas no meio do candle (`decided_at_ms != bucket_ms`) | **51/51 (100%)** |
| `due_at_ms` desalinhado da fronteira do timeframe | **51/51 (100%)** |
| Offset `decided_at_ms − bucket_ms`: média / mediana / mín / máx | `72.986 ms` / `22.409 ms` / `108 ms` / `284.319 ms` |
| `trade_id`/`operation_id` da corretora ausente | 51/51 |
| Recibos conciliados | 0/51 (0,0%) |

Esses registros são observações prospectivas posteriores ao corte de desenvolvimento; foram usados apenas para auditoria de liquidação, nunca como dados de treino, e o arquivo não foi modificado. Como a divergência histórica de sincronização é 100%, sob a penalidade conservadora abaixo não existe win rate finito que a compense; por isso a matriz também mostra taxas residuais hipotéticas de 0%, 1%, 2%, 5% e 10%.

### 3.2 Modelo

`WR_exigido = ((1 + c) / (1 + p)) / (1 − d)`, onde `p` é o payout efetivo, `c` o custo/spread/taxa por operação (fração do stake) e `d` a fração de operações com liquidação divergente, tratada conservadoramente como perda do resultado registrado. Para `d ≥ 1` o valor é indefinido.

### 3.3 Win rate exigido (%) — divergência `d = 0%`

| Payout `p` \ custo `c` | 0,00 | 0,01 | 0,02 | 0,03 |
|---|---:|---:|---:|---:|
| 0,70 | 58,82 | 59,41 | 60,00 | 60,59 |
| 0,75 | 57,14 | 57,71 | 58,29 | 58,86 |
| **0,80** | **55,56** | 56,11 | 56,67 | 57,22 |
| 0,82 | 54,95 | 55,49 | 56,04 | 56,59 |
| 0,85 | 54,05 | 54,59 | 55,14 | 55,68 |

### 3.4 Win rate exigido (%) — divergência `d = 5%`

| Payout `p` \ custo `c` | 0,00 | 0,01 | 0,02 | 0,03 |
|---|---:|---:|---:|---:|
| 0,70 | 61,92 | 62,54 | 63,16 | 63,78 |
| 0,75 | 60,15 | 60,75 | 61,35 | 61,95 |
| 0,80 | 58,48 | 59,06 | 59,65 | 60,23 |
| 0,82 | 57,84 | 58,42 | 58,99 | 59,57 |
| 0,85 | 56,90 | 57,47 | 58,04 | 58,61 |

### 3.5 Efeito da divergência (payout 0,80, custo 0,00)

| `d` | 0% | 1% | 2% | 5% | 10% | 100% (sincronização histórica observada) |
|---|---:|---:|---:|---:|---:|---:|
| WR exigido | 55,56% | 56,12% | 56,69% | 58,48% | 61,73% | indefinido |

### 3.6 Comparação honesta com o OHLCV OTC observado

- Melhor WR de amostra grande nos Ciclos 101–110: **51,97%** (baseline M1 ADAUSDT.OTC, `n=34.744`).
- Menor WR exigido em toda a matriz de 120 células (5 payouts × 4 custos × 6 divergências, incluindo `d=100%`): **54,05%** (payout 0,85, custo 0, custo de divergência 0) — cenário que **não** está documentado pela corretora.
- **Células alcançadas pelo melhor WR observado: 0/120.** O déficit mínimo é `2,08 p.p.`; no cenário de referência (80%, custo zero) é `3,58 p.p.`.
- Monotonicidade verificada em teste: payout maior reduz o WR exigido; custo ou divergência maiores o elevam.

**Conclusão "No-Edge Proof":** mesmo sob hipóteses otimistas e não verificadas de payout, o OHLCV OTC público não atinge o breakeven em amostra grande, e a ausência de recibos oficiais impede sequer medir o payout e a divergência reais. O baseline permanece em `AGUARDAR`.

### 3.7 Perfil minimalista

`verify_minimal_frozen_baseline_profile()` confirma: o perfil padrão é `MINIMAL_FROZEN_BASELINE` e pula todos os `REMOVE_FROM_EXPERIMENTAL_PATH` (`7_market_regime_hmm`, `8_mtf_confluence`, `9_market_pattern_engine`, `13_cross_asset_coupling`); somente `include_removed=True` explícito ativa o perfil `LEGACY_FULL_NOT_FOR_CERTIFICATION`. O pipeline padrão continua sem rodar motores removidos.

---

## 4. Contrato do Sandbox Externo com Microestrutura (Ciclos 117–120)

Objetivo: permitir, no futuro, testar microestrutura **real** fora do baseline OTC congelado, sem dados sintéticos e sem alterar produção. Este contrato é documental; nenhum coletor, conexão ou armazenamento novo foi criado nestes ciclos.

### 4.1 Isolamento obrigatório

1. Repositório/diretório e armazenamento de dados **separados** do Titan; nenhuma importação do sandbox por `backend/app/main.py`, rotas, `frontend/` ou serviços de produção.
2. Zero acoplamento ao serviço `titan-vision-ai` em produção: sem deploy, sem variáveis de ambiente compartilhadas, sem escrita em bancos do Titan.
3. `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `MARTINGALE=1.0x_HARD_BLOCKED`. Qualquer coleta prospectiva exige autorização explícita e permanece somente leitura.
4. `SYNTHETIC_DATA=PROHIBITED`: proibido derivar bid/ask, spread, ticks ou livro a partir de OHLCV (o contrato `quote_tick_contract.py` já rejeita payload OHLC como tick).
5. O holdout congelado do Titan (`2026-12-19-holdout-freeze.json`) e `union_obs.json` não são lidos para ajuste nem modificados; o sandbox define seu próprio corte temporal e holdout, congelado antes de qualquer modelagem.
6. O `research_reopening_gate` do Titan não é alterado pelo sandbox; resultados do sandbox não reabrem o Titan automaticamente.

### 4.2 Schema mínimo de dados exigido

| Camada | Campos obrigatórios |
|---|---|
| L1 quote | `source_id`, `symbol`, `event_time_ms` (timestamp da exchange/corretora), `received_at_ms`, `sequence`, `bid`, `ask`, `bid_size`, `ask_size` |
| Spread real | `spread = ask − bid` (absoluto e em bps), calculado apenas de L1 real; nunca estimado |
| L2 / profundidade | `event_time_ms`, `sequence`, `bids[[price, size]…]`, `asks[[price, size]…]`, níveis; `imbalance = (Σbid_size − Σask_size) / (Σbid_size + Σask_size)` em profundidade fixa declarada ex-ante |
| Prints / trades | `trade_id`, `event_time_ms`, `received_at_ms`, `price`, `size`, `aggressor_side` (quando fornecido pela fonte), `sequence` |
| Payout/custo efetivo | `symbol`, `quoted_at_ms`, `payout`, `fee`, `expiry_seconds` — série temporal, não constante |
| Recibo de execução e liquidação | `receipt_id`, `operation_id`, `symbol`, `direction`, `stake`, `order_sent_ms`, `order_ack_ms`, `execution_time_ms`, `execution_price`, `settlement_time_ms`, `settlement_price`, `effective_payout`, `official_outcome`, `content_sha256`, `source_origin` (compatível com `BrokerReceiptImporter`) |

Regras de qualidade: sequência estritamente crescente por fonte, sem reordenação silenciosa (`validate_quote_sequence`), `ask ≥ bid > 0`, timestamps com fuso explícito, lacunas registradas e nunca preenchidas com dados inventados, SHA-256 de cada arquivo bruto registrado no manifesto.

### 4.3 Protocolo de avaliação e gates de aceite

1. Features estritamente causais (`t − k`, `k ≥ 1`), com teste anti-leakage por perturbação futura (`+25%` na cauda → `max_diff == 0.0`).
2. **Purged Walk-Forward** com embargo ≥ horizonte de liquidação.
3. Hipóteses pré-registradas antes de olhar o holdout do sandbox; correção **BH/FDR** (`q < 0,05`) e Bonferroni sobre todas as combinações.
4. **LCB 95% por bootstrap em blocos** do EV líquido usando payout e custo **efetivos observados** (não 80% assumido): exige `EV_LCB > 0`.
5. Guarda de amostra: `n ≥ 30` e cobertura operacional ≥ 1%.
6. Liquidação conciliada com recibos oficiais: ≥ 30 conciliações válidas, zero conflito crítico, conforme `broker_evidence_manifest.py`.
7. Holdout do sandbox avaliado uma única vez, após congelar o candidato.

Somente se todos os gates forem satisfeitos um resultado pode ser levado a **revisão offline**; nada disso autoriza execução real.

### 4.4 Dados necessários para desbloquear o Titan atual

- [ ] Documentação oficial verificável da XGlobal cobrindo histórico e liquidação (URL HTTPS + SHA-256/captura verificada).
- [ ] ≥ 30 recibos oficiais conciliados, sem conflito crítico.
- [ ] Janela de payout/custo efetivo documentada (`n ≥ 30`, fonte verificável).
- [ ] Timestamp contratual de entrada e liquidação.
- [ ] Bid/ask, spread real e, se existir, profundidade de livro.

---

## 5. Resumo de Verificação

| Verificação | Resultado |
|---|---|
| `pytest -q backend/tests` (local) | `738 passed, 0 failed` (680 anteriores + 58 novos) |
| CI remoto (push + pull_request, commit `43bcfb2`) | `735 passed, 3 skipped` (os 3 skips dependem de `union_obs.json`, ausente no runner) |
| `node --check frontend/app.js` / `frontend/sw.js` | OK |
| Anti-leakage `dev < 43.586` (+25%, últimas 100 barras) | M1 `max_diff == 0.0` (43.586 barras alinhadas); M5 `0.0` (8.717); M15 `0.0` (2.905) |
| `MINIMAL_FROZEN_BASELINE` | pula todos os removidos por padrão |
| Gate `union_obs.json` | `BLOCKED_AGUARDAR` |
| Validador de evidência no baseline atual | `BLOCKED_AGUARDAR` |

### SHA-256 dos arquivos protegidos (inalterados antes e depois)

- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

---

## 6. Decisão Final

**`AGUARDAR`.** O pacote de evidência da XGlobal está incompleto nos pré-requisitos (a), (b) e (c). O caminho objetivo continua sendo obter documentação e recibos oficiais da corretora ou avaliar, em sandbox externo isolado, uma fonte com microestrutura verificável — sem tocar nas travas, no holdout ou na produção.
