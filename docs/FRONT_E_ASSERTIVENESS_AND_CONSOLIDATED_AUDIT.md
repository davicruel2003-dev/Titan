# TITAN VISION AI — Auditoria Consolidada (Frentes B–D), Assertividade e Prontidão Prospectiva (Frente E)

**Branch:** `dev/front-e-consolidated-audit-staging-prospective-readiness-2026-12-26` (a partir de `05c7150`, PR #76)  
**Decisão Operacional Final:** **`AGUARDAR`**  
**Travas Preservadas:** `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `LIVE_COLLECTION_ENABLED=False`, `LIVE_BROKER_CONNECTION_ENABLED=False`, `SYNTHETIC_DATA=PROHIBITED`, `MARTINGALE=1.0x_HARD_BLOCKED`.

---

## 1. Auditoria Consolidada das Frentes B, C, D e E

| Frente / Escopo | PR / Commit | Componentes Principais | Status |
|---|---|---|---|
| **Frente B** | PR #74 (`a7e7d8a`) | `UncertaintyCalibrator`, `CausalLossRegimeDetector`, `SelectiveAbstentionGate` | `CONCLUÍDO` |
| **Frente C** | PR #75 (`5d4aa72`) | Auditoria de lacunas OHLCV/microestrutura, triagem OOS de 10 motores, diagnóstico de LOSS | `CONCLUÍDO` |
| **Frente D** | PR #76 (`05c7150`) | Matriz XGlobal (8 reqs), reconciliação 1:1, infra L2/proveniência, harness Neon offline (7/7), ledger SHA-256 | `CONCLUÍDO` |
| **Frente E** | DRAFT atual | Auditoria cruzada, reconciliação 1:1 com proveniência SHA-256, JSONL/anti-lookahead no ledger, fixtures companheiras CI, planos XGlobal/Neon/Microestrutura | `CONCLUÍDO` |
| **XGlobal (Docs + Recibos)** | Externo | 8 documentos oficiais (`0/8`) + >= 30 recibos oficiais com `broker_operation_id` (`0/30`) | `PENDENTE EXTERNO` |
| **Microestrutura Real** | Externo | Feed licenciado com bid/ask, spread, ticks, profundidade e latência | `PENDENTE EXTERNO` |
| **Neon Staging Real** | Humano | Provisionamento isolado + `psycopg[binary]` + execução opt-in (`staging_validated=False`) | `EXIGE AUTORIZAÇÃO HUMANA` |
| **Validação Prospectiva** | Humano + Externo | Coleta pós-`DEV_CUTOFF_MS` após cumprimento dos 6 critérios objetivos (`2/6` hoje) | `EXIGE AUTORIZAÇÃO HUMANA` |

### Inconsistência Entre Contratos Detectada e Resolvida (Sem Duplicação)
- `evidence_acquisition_protocol.py` define 8 IDs documentais focados em liquidação/auditoria (`REQUIRED_DOCUMENT_IDS`), enquanto `front_d_evidence_infrastructure.py` define 8 requisitos técnicos/API (`XGLOBAL_TECHNICAL_REQUIREMENTS`) onde `operation_identifiers` aparecia referenciado duas vezes e `costs_and_fees` ficava implícito no requisito #7.
- A Frente E resolve essa assimetria via `XGLOBAL_CROSS_CONTRACT_MAP` em `backend/app/front_e_readiness_consolidation.py`, garantindo mapeamento bidirecional 100% completo sem alterar ou duplicar contratos das Frentes B–D.

### Riscos de Integração Entre PRs (#73 → #74 → #75 → #76 → Frente E)
1. **Pilha Sequencial de Branches DRAFT:** Merge fora de ordem pode gerar conflito na lista de branches de `.github/workflows/validacao-integrada.yml`. Mitigação: manter todas em DRAFT e realizar merge estritamente na ordem da cadeia.
2. **8 Testes Dependentes de Artefatos Locais no CI Remoto:** Documentados na Seção 2 abaixo com cobertura companheira reproduzível no CI remoto.

---

## 2. Investigação Exata dos 8 Testes Ignorados no CI Remoto

No CI remoto do GitHub Actions (run #51994787189 da PR #76: `887 passed, 8 skipped, 0 failed`), exatamente **8 testes** são ignorados porque dependem de artefatos locais não versionados no repositório (`/workspace/gb70-audit/union_obs.json` e `/workspace/titan-archive/m1`):

| # | Arquivo de Teste | Nome do Teste | Artefato Local Ausente no CI |
|---|---|---|---|
| 1 | `backend/tests/test_front_c_edge_discovery.py` | `test_real_union_losses_audit_read_only` | `/workspace/gb70-audit/union_obs.json` |
| 2 | `backend/tests/test_front_c_edge_discovery.py` | `test_real_archive_front_c_smoke_integration` | `/workspace/titan-archive/m1` |
| 3 | `backend/tests/test_final_master_conclusion_audit.py` | `test_phase7_local_union_obs_remains_blocked_aguardar` | `/workspace/gb70-audit/union_obs.json` |
| 4 | `backend/tests/test_cycle131_140_evidence_acquisition_readiness.py` | `test_union_obs_gate_and_document_protocol_blocked` | `/workspace/gb70-audit/union_obs.json` |
| 5 | `backend/tests/test_cycle121_130_source_qualification_and_sandbox.py` | `test_union_obs_individual_divergence_report_blocked` | `/workspace/gb70-audit/union_obs.json` |
| 6 | `backend/tests/test_cycle111_120_evidence_unblock.py` | `test_current_xglobal_baseline_manifest_blocked_aguardar` | `/workspace/gb70-audit/union_obs.json` |
| 7 | `backend/tests/test_cycle101_110_frontier_signal_investigation.py` | `test_reopening_gate_on_union_obs_remains_blocked_aguardar` | `/workspace/gb70-audit/union_obs.json` |
| 8 | `backend/tests/test_cycle91_100_baseline_freeze_reopening_gate.py` | `test_hardening_union_obs_baseline_remains_blocked` | `/workspace/gb70-audit/union_obs.json` |

**Solução Aplicada na Frente E (Sem Substituir Evidências Reais):**
- Os **8 testes reais permanecem 100% intactos** (continuam validando localmente os artefatos reais).
- Foram adicionados **testes companheiros reproduzíveis** em `backend/tests/test_front_e_readiness_consolidation.py` (`test_ci_companion_fixture_union_obs_reopening_and_loss_audit` e `test_ci_companion_fixture_front_c_ohlcv_archive_pipeline`), explicitamente rotulados `SYNTHETIC_UNIT_TEST_FIXTURE_NOT_REAL_EVIDENCE`, garantindo que o CI remoto exercite 100% desses caminhos de código em cada push/PR.

---

## 3. Reavaliação Honesta de Assertividade (Frentes B e C — M1, M5 e M15)

Referência econômica: **breakeven de 55,56%** com payout de 80% (`EV80 = 0,80 * WR - (1 - WR)`).

| Timeframe | Amostras OOS | WR Baseline Frente B | EV80 | EV_LCB_95 | Brier / ECE | `strict_breakeven_n` | Melhor Motor Frente C (WR / EV_LCB_95) |
|---|---|---|---|---|---|---|---|
| **M1** | 342.723 | 50,06% | -0,0989 | -0,1013 | 0,2501 / 0,0052 | 0 | 50,09% / -0,1011 |
| **M5** | 69.201 | 49,72% | -0,1050 | -0,1100 | 0,2505 / 0,0144 | 0 | 50,13% / -0,1037 |
| **M15** | 23.101 | 50,15% | -0,0973 | -0,1064 | 0,2511 / 0,0189 | 0 | 50,57% / -0,0993 |

### Diagnóstico Estrutural por Timeframe
1. **Por que M1 permanece próximo de 50%:**
   - **64,35%** das perdas ocorrem em regime `CHOP_NOISE_EQUILIBRIUM` (ruído puro de curto prazo), seguidos de `INDICATOR_DIVERGENCE` (18,61%) e `FALSE_BREAKOUT` (11,72%).
   - Em barras OHLCV de 1 minuto sem `bid/ask`, spread, ticks sub-segundo ou fluxo de ordens, a relação sinal/ruído é estatisticamente indistinguível de 50/50 (`Brier = 0,2501`, `BSS = -0,0004`).
2. **Por que M5 não alcança o breakeven de 55,56%:**
   - **64,08%** das perdas continuam em `CHOP_NOISE_EQUILIBRIUM`, agravadas por `POST_GAP_ANOMALY` (53,33% de taxa de perda) e `VOLATILITY_SHOCK` (51,26%).
   - Subconjuntos aparentemente melhores em pequenas janelas falham sob correção de múltiplas hipóteses e apresentam `EV_LCB_95 <= -0,1037` ou colapso de cobertura (`< 1%`).
3. **Quais condições favorecem M15 (ainda sem cruzar breakeven):**
   - Menor sensibilidade ao ruído intrabar e resposta mais clara ao filtro causal anti-loss (`-0,4812 pp` na taxa de perda, elevando WR para `50,45%` com cobertura de `62,70%`).
   - Pares cripto (`BTCUSDT.OTC` 51,70%, `SOLUSDT.OTC` 51,58%, `ETHUSDT.OTC` 51,21%) mostram ligeira superioridade relativa frente a FX, mas **ainda ~4 pp abaixo do breakeven de 55,56%** e com `EV_LCB_95` negativo.
4. **Quais sinais DEVEM gerar `AGUARDAR`:**
   - Qualquer sinal com `prob_lcb_95 <= 0,5556` ou `EV_LCB_95 <= 0`.
   - Qualquer janela em `CHOP_NOISE_EQUILIBRIUM`, `POST_GAP_ANOMALY`, `VOLATILITY_SHOCK` ou `FALSE_BREAKOUT` sem confirmação de microestrutura real.
   - Qualquer ativo/timeframe sem calibração validada fora da amostra ou sob incerteza elevada (`SelectiveAbstentionGate`).
   - **No estado atual dos dados OHLCV, 100% dos sinais devem gerar `AGUARDAR`.**
5. **Existe algum subconjunto com vantagem estatística reproduzível hoje?**
   - **NÃO.** **0/231** hipóteses sobreviveram a BH/FDR ou Bonferroni na Frente B; **0/21** sobreviveram na Frente C; **0/10** motores foram promovidos. Nenhum filtro arbitrário foi criado para inflar artificialmente a taxa de acerto.

---

## 4. Critérios Objetivos para Iniciar a Validação Prospectiva Independente

Implementados em `evaluate_prospective_entry_criteria()` (`backend/app/front_e_readiness_consolidation.py`):

| Critério | Meta Objetiva | Estado Atual | Status | Responsável |
|---|---|---|---|---|
| **C1** | 8/8 documentos oficiais da XGlobal verificados com SHA-256 | `0/8` | `BLOCKED` | XGlobal + Usuário |
| **C2** | >= 30 recibos oficiais conciliados 1:1 com `ReceiptProvenance` válida | `0/30` | `BLOCKED` | XGlobal + Usuário |
| **C3** | Banco Neon Staging isolado validado sob autorização humana | `False` | `BLOCKED` | Autorização Humana |
| **C4** | Fonte de microestrutura qualificada ou escopo não-OTC explicitamente documentado | `False` | `BLOCKED` | Provedor + Humano |
| **C5** | `MINIMAL_FROZEN_BASELINE` íntegro | `True` | `PASSED` | Interno Verificado |
| **C6** | Holdout congelado e travas de segurança travadas | `True` | `PASSED` | Interno Verificado |

**Progresso atual:** **`2/6` → `BLOCKED_AGUARDAR`**.  
**Decisão Operacional Final:** **`AGUARDAR`** (aplicativo **NÃO** está pronto para operações reais).
