# TITAN VISION AI — Auditoria Técnica de Consolidação Final das PRs #37–#71

- **Data:** 2026-12-26 (America/Sao_Paulo, UTC-3)
- **Repositório:** `davicruel2003-dev/Titan`
- **Aplicação oficial:** `https://titan-vision-ai.onrender.com`
- **Base da auditoria:** PR #71 (`dev/titan-final-master-conclusion-2026-12-26`, HEAD `9ec0ee3`)
- **Branch de consolidação:** `dev/titan-pr37-71-consolidation-audit-2026-12-26`
- **Decisão operacional final:** **`AGUARDAR`**
- **Travas preservadas:** `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `LIVE_COLLECTION_ENABLED=False`, `LIVE_BROKER_CONNECTION_ENABLED=False`, `SYNTHETIC_DATA=PROHIBITED`, `MARTINGALE=1.0x_HARD_BLOCKED`. Sem merge, sem deploy e sem alteração de produção.

---

## 1. Estado Real de Cada PR (#37–#71) — [CONCLUÍDO E COMPROVADO]

Todas as 35 PRs (#37 a #71) permanecem **abertas** (nenhuma foi mergeada em `main` `a2540cc`).

| PR | Estado | Branch Origem | Branch Destino | Base → HEAD | CI Checks |
|---|---|---|---|---|---|
| #37 | OPEN/READY | `audit/neon-sqlite-persistence-2026-12-22` | `main` | `a2540cc` → `213653f` | backend-tests:SUCCESS |
| #38 | OPEN/READY | `audit/fix-xglobal-backfill-pagination-2026-12-22` | `main` | `a2540cc` → `2a95d4c` | backend-tests:SUCCESS |
| #39 | OPEN/READY | `audit/fix-paper-unlocked-entry-gate-2026-12-22` | `main` | `a2540cc` → `6334a37` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #40 | OPEN/READY | `audit/accuracy-calibration-engine-2026-12-22` | `main` | `a2540cc` → `4d1d3bf` | backend-tests:FAILURE |
| #41 | OPEN/READY | `audit/accuracy-calibration-mainline-2026-12-22` | `main` | `a2540cc` → `04a4bfa` | chronological-research:SUCCESS, backend-tests:SUCCESS, backend-tests:SUCCESS |
| #42 | OPEN/DRAFT | `audit/directional-settlement-traceability-2026-12-22` | `audit/accuracy-calibration-mainline-2026-12-22` | `d219a53` → `98cde50` | backend-tests:SUCCESS |
| #43 | OPEN/DRAFT | `audit/learning-sample-integrity-2026-12-22` | `audit/directional-settlement-traceability-2026-12-22` | `98cde50` → `2ef4576` | backend-tests:SUCCESS |
| #44 | OPEN/DRAFT | `audit/no-lookahead-evolution-features-2026-12-22` | `audit/learning-sample-integrity-2026-12-22` | `2ef4576` → `7dcec8d` | chronological-research:SUCCESS, backend-tests:SUCCESS |
| #45 | OPEN/DRAFT | `fix/critical-data-integrity-2026-12` | `main` | `a2540cc` → `074321a` | backend-tests:CANCELLED, backend-tests:CANCELLED |
| #46 | OPEN/DRAFT | `fix/atomic-paper-experimental-ledgers` | `fix/critical-data-integrity-2026-12` | `074321a` → `3e0b51d` | backend-tests:CANCELLED, backend-tests:CANCELLED |
| #47 | OPEN/DRAFT | `fix/filter-monitor-metrics-2026-12-25` | `fix/atomic-paper-experimental-ledgers` | `3e0b51d` → `9877225` | backend-tests:CANCELLED, backend-tests:CANCELLED |
| #48 | OPEN/DRAFT | `fix/filter-observation-numeric-integrity-2026-12-25` | `fix/atomic-paper-experimental-ledgers` | `3e0b51d` → `9fd2bb9` | backend-tests:CANCELLED, backend-tests:CANCELLED |
| #49 | OPEN/DRAFT | `dev/prompt-mestre-integration-validation-2026-12-25` | `fix/filter-observation-numeric-integrity-2026-12-25` | `9fd2bb9` → `44e18e3` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #50 | OPEN/DRAFT | `dev/cycle3-cross-asset-meta-labeling-2026-12-25` | `dev/prompt-mestre-integration-validation-2026-12-25` | `44e18e3` → `5c0dc21` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #51 | OPEN/DRAFT | `dev/cycle4-multi-candle-triple-barrier-2026-12-25` | `dev/cycle3-cross-asset-meta-labeling-2026-12-25` | `5c0dc21` → `d62c14e` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #52 | OPEN/DRAFT | `dev/cycle5-10-loss-audit-observation-persistence-2026-12-25` | `dev/cycle4-multi-candle-triple-barrier-2026-12-25` | `d62c14e` → `e74384a` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #53 | OPEN/DRAFT | `dev/cycle11-13-audit-integration-prospective-2026-12-25` | `dev/cycle5-10-loss-audit-observation-persistence-2026-12-25` | `e74384a` → `0fbf350` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #54 | OPEN/DRAFT | `dev/cycle14-18-runtime-integration-engines-2026-12-25` | `dev/cycle11-13-audit-integration-prospective-2026-12-25` | `0fbf350` → `e337407` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #55 | OPEN/DRAFT | `dev/cycle19-23-abstention-hardening-robustness-2026-12-26` | `dev/cycle14-18-runtime-integration-engines-2026-12-25` | `e337407` → `a4bacf8` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #56 | OPEN/DRAFT | `dev/cycle24-28-forensic-audit-reconstruction-2026-12-26` | `dev/cycle19-23-abstention-hardening-robustness-2026-12-26` | `a4bacf8` → `1b21cd3` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #57 | OPEN/DRAFT | `dev/cycle29-35-new-predictive-edge-2026-12-26` | `dev/cycle24-28-forensic-audit-reconstruction-2026-12-26` | `1b21cd3` → `7b70b75` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #58 | OPEN/DRAFT | `dev/cycle36-42-market-data-feasibility-2026-12-26` | `dev/cycle29-35-new-predictive-edge-2026-12-26` | `7b70b75` → `d37351e` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #59 | OPEN/DRAFT | `dev/cycle36-50-assertiveness-certification-2026-12-26` | `dev/cycle36-42-market-data-feasibility-2026-12-26` | `d37351e` → `4617ef7` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #60 | OPEN/DRAFT | `dev/cycle51-60-runtime-integration-prospective-2026-12-26` | `dev/cycle36-50-assertiveness-certification-2026-12-26` | `4617ef7` → `e811f6d` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #61 | OPEN/DRAFT | `dev/cycle61-70-engine-evolution-edge-discovery-2026-12-26` | `dev/cycle51-60-runtime-integration-prospective-2026-12-26` | `e811f6d` → `612064b` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #62 | OPEN/DRAFT | `dev/cycle71-80-economic-edge-regime-certification-2026-12-26` | `dev/cycle61-70-engine-evolution-edge-discovery-2026-12-26` | `612064b` → `a4816fb` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #63 | OPEN/DRAFT | `dev/cycle81-90-data-integrity-architecture-2026-12-26` | `dev/cycle71-80-economic-edge-regime-certification-2026-12-26` | `a4816fb` → `6ea29ab` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #64 | OPEN/DRAFT | `dev/cycle91-100-independent-evidence-certification-2026-12-26` | `dev/cycle81-90-data-integrity-architecture-2026-12-26` | `6ea29ab` → `9cd7628` | backend-tests:FAILURE, backend-tests:FAILURE |
| #65 | OPEN/DRAFT | `dev/cycle91-100-baseline-freeze-reopening-gate-2026-12-26` | `dev/cycle81-90-data-integrity-architecture-2026-12-26` | `6ea29ab` → `40b32dc` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #66 | OPEN/DRAFT | `dev/post-cycle100-reopening-gate-hardening-2026-12-26` | `dev/cycle91-100-baseline-freeze-reopening-gate-2026-12-26` | `40b32dc` → `73605e2` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #67 | OPEN/DRAFT | `dev/cycle101-110-frontier-signal-investigation-2026-12-26` | `dev/post-cycle100-reopening-gate-hardening-2026-12-26` | `73605e2` → `a59b684` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #68 | OPEN/DRAFT | `dev/cycle111-120-evidence-unblock-and-shadow-audit-2026-12-26` | `dev/cycle101-110-frontier-signal-investigation-2026-12-26` | `a59b684` → `8918254` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #69 | OPEN/DRAFT | `dev/cycle121-130-real-data-source-qualification-2026-12-26` | `dev/cycle111-120-evidence-unblock-and-shadow-audit-2026-12-26` | `8918254` → `c21b48c` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #70 | OPEN/DRAFT | `dev/cycle131-140-evidence-acquisition-readiness-2026-12-26` | `dev/cycle121-130-real-data-source-qualification-2026-12-26` | `c21b48c` → `2bb17cb` | backend-tests:SUCCESS, backend-tests:SUCCESS |
| #71 | OPEN/DRAFT | `dev/titan-final-master-conclusion-2026-12-26` | `dev/cycle131-140-evidence-acquisition-readiness-2026-12-26` | `2bb17cb` → `9ec0ee3` | backend-tests:SUCCESS, backend-tests:SUCCESS |

### Resumo das 3 Trilhas Paralelas Identificadas
1. **Trilha A (Infra/Backfill/Paper — #37, #38, #39, #40 → `main`):**
   - **#37 (Neon Free snapshot):** `SUCCESS`, conflita com #71 em `backend/app/main.py` e `.github/workflows/validacao-integrada.yml`.
   - **#38 (Backfill paginado XGlobal):** `SUCCESS`, conflita com #71 em `backend/app/service.py` e `backend/tests/test_titan.py`; `fetch_candles_windowed` / `candle_window_coverage` ainda **não** estão presentes em #71.
   - **#39 (Paper unlocked gate):** `SUCCESS`, acumula #37 + #38 + gate Paper; conflita com #71 em `main.py`, `service.py`, `test_titan.py`, `validacao-integrada.yml`.
   - **#40 (Accuracy calibration):** **`FAILURE`** — substituída pela #41; **não integrar**.
2. **Trilha B (Pesquisa/Calibração paralela — #41 → #42 → #43 → #44 → `main`):**
   - Todas `SUCCESS`, mas evoluíram separadamente da cadeia #45–#71; `git merge-tree` entre #44 e #71 mostra conflitos em 13+ arquivos (`auto_paper.py`, `features.py`, `probability.py`, `scanner.py`, `service.py`, `store.py` e testes). Grande parte do hardening causal e de liquidação foi reimplementada e superada na Trilha C (#45–#71).
3. **Trilha C (Cadeia Principal Ativa — #45 → #46 → (#47 + #48 → #49) → … → #63 → #65 → … → #71):**
   - **#45–#48:** CI `CANCELLED` por concorrência quando commits subsequentes foram empilhados; #47 foi integrada em #49 (`merge-tree` #47 vs #71 = `CLEAN`).
   - **#64:** **`FAILURE`** (ramificada de #63) — substituída por **#65** (`SUCCESS`); **não integrar #64**.
   - **#49–#63 e #65–#71:** 100% `backend-tests: SUCCESS`.

---

## 2. Mapa de Dependências e Sequência Recomendada de Integração Futura — [CONCLUÍDO E COMPROVADO] (Execução de merge: [EXIGE AUTORIZAÇÃO HUMANA])

```text
main (a2540cc)
 ├── [Trilha A - Paralela] #37 (Neon) | #38 (Backfill paginado) | #39 (#37+#38+Paper) | #40 (FAILED - descartar)
 ├── [Trilha B - Paralela] #41 -> #42 -> #43 -> #44 (conflita com Trilha C; auditar delta residual)
 └── [Trilha C - Principal] #45 -> #46 -> (#47 + #48) -> #49 -> #50 -> ... -> #63
                                                                                 ├── #64 (FAILED - descartar)
                                                                                 └── #65 -> #66 -> #67 -> #68 -> #69 -> #70 -> #71 -> [PR Final Consolidação]
```

### Sequência Recomendada para Integração Futura (quando houver autorização humana)
1. **Descartar/Fechar** as PRs com CI falho ou obsoletas: **#40** e **#64** (e arquivar/fechar #41–#44 após confirmar ausência de delta exclusivo não coberto pela Trilha C).
2. **Integrar a Trilha C consolidada (#45–#71 + PR final de consolidação)** em `main` (via squash/rebase ordenado preservando a base #45–#71 sem incluir #64).
3. **Portar seletivamente o backfill paginado da PR #38** (`fetch_candles_windowed` e `candle_window_coverage`) para `backend/app/service.py` sobre a base consolidada, resolvendo conflitos com testes dedicados.
4. **Integrar a persistência remota Neon (PR #37 + endurecimento de `neon_persistence_guard.py`)** em PR dedicada de infraestrutura após autorização explícita para atualizar dependências de runtime (`psycopg[binary]`) e validar contra instância Neon de homologação.

---

## 3. Diagnóstico Completo da PR #37 (Neon Free) nas 11 Dimensões — [PENDENTE TÉCNICO] (Hardening offline implementado em `neon_persistence_guard.py`)

A PR #37 implementa **snapshot binário gzip do SQLite no Neon** (`sqlite_backup.py`, `sqlite_export.py`, `main.py`, `requirements.txt` raiz com `psycopg[binary]==3.3.2`), mantendo SQLite WAL como banco operacional local.

| # | Dimensão | Situação na PR #37 | Risco / Lacuna Identificada |
|---|---|---|---|
| 1 | Compatibilidade SQLite WAL | Usa `store._conn.backup()` sob `store._lock` | Incompatível com evolução do `Store` na Trilha C por exigir igualdade exata de DDL (`_schema_signature == _expected_schema_signature`) |
| 2 | Durabilidade | Snapshots a cada 15 min (`SNAPSHOT_INTERVAL_S=900`) + shutdown hook | RPO de até **15 minutos** em crash/OOM/SIGKILL no Render Free (512 MB) |
| 3 | Recuperação pós-reinício | Restaura até 3 snapshots mais recentes com SHA-256 + `os.replace` | Bloqueia o boot se esquema do `Store` tiver novas tabelas/índices |
| 4 | Idempotência | Cada snapshot gera novo `INSERT` e poda para `SNAPSHOT_KEEP=3` | Sobrescrita integral do arquivo SQLite (last-writer-wins; sem merge por linha) |
| 5 | Concorrência | Serializa backup local com `store._lock` | Sem `pg_advisory_lock` no Neon: duas instâncias durante deploy podem disputar `INSERT`/`DELETE` |
| 6 | Integridade e migrações | Valida `PRAGMA integrity_check` | **Sem `CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots`**; sem suporte a migração forward-compatible |
| 7 | Timeouts, retries e falhas | `connect_timeout=10` único | **Zero retries/backoff** para cold start do Neon Free (~3–10s); `save_snapshot` retorna `False` silenciosamente |
| 8 | Backup e restauração | Export binário consistente + preservação de local corrompido (`.corrupt-*.sqlite3`) | Bem estruturado na PR #37 |
| 9 | Risco de perda/duplicação | Preserva local corrompido; falha fechada sem snapshot | Perda de até 15 min em SIGKILL; risco de overwrite entre réplicas sem lock |
| 10 | Segurança e credenciais | Lê `DATABASE_URL` de env; não loga DSN em texto | `DATABASE_URL` congelada no import; **não exige `sslmode=require`** |
| 11 | Plano gratuito Neon Free | Mantém apenas 3 snapshots comprimidos (gzip nível 6) | 96 wake-ups/dia (a cada 15 min) consomem CU-hours do plano gratuito e crescem com o histórico |

**O que foi corrigido nesta branch (`backend/app/neon_persistence_guard.py`):** bootstrap DDL idempotente, validação de esquema forward-compatible, retry com backoff exponencial para cold starts, leitura dinâmica de `DATABASE_URL` + exigência de `sslmode=require` + `sanitize_dsn`, `pg_advisory_xact_lock`, telemetria `SnapshotMetrics` e preservação de arquivo local corrompido — com testes unitários determinísticos e sem alterar `backend/requirements.txt` nem produção.

**O que ainda falta para liberação em produção:** aprovação humana para incluir `psycopg[binary]` em ambiente controlado, teste de integração real contra banco Neon de staging (cold start + restore) e integração com `main.py` após consolidação da Trilha C.

---

## 4. Auditoria dos 6 Testes Ignorados no CI Remoto — [CONCLUÍDO E COMPROVADO]

- **Local:** `840 passed, 0 failed, 0 skipped` (agora **`846 passed`** com os 6 novos testes desta consolidação).
- **CI remoto (PR #71, run #51970936684):** `834 passed, 6 skipped, 0 failed` (`840 - 6 = 834`).

Todos os **6 testes ignorados no CI remoto** verificam o artefato local `/workspace/gb70-audit/union_obs.json` (intencionalmente mantido fora do Git para proteção de dados operacionais/auditoria) e **passam 100% localmente**:

1. `backend/tests/test_cycle91_100_baseline_freeze_reopening_gate.py:433` — `test_hardening_union_obs_baseline_remains_blocked` (`@pytest.mark.skipif(not UNION_OBS_PATH.exists())`)
2. `backend/tests/test_cycle101_110_frontier_signal_investigation.py:183` — `test_reopening_gate_on_union_obs_remains_blocked_aguardar` (`if not union_path.exists(): pytest.skip(...)`)
3. `backend/tests/test_cycle111_120_evidence_unblock.py:435` — `test_current_xglobal_baseline_manifest_blocked_aguardar` (`@pytest.mark.skipif(not UNION_OBS_PATH.exists())`)
4. `backend/tests/test_cycle121_130_source_qualification_and_sandbox.py:408` — `test_union_obs_individual_divergence_report_blocked` (`@pytest.mark.skipif(not UNION_OBS_PATH.exists())`)
5. `backend/tests/test_cycle131_140_evidence_acquisition_readiness.py:241` — `test_union_obs_gate_and_document_protocol_blocked` (`@pytest.mark.skipif(not UNION_OBS_PATH.exists())`)
6. `backend/tests/test_final_master_conclusion_audit.py:333` — `test_phase7_local_union_obs_remains_blocked_aguardar` (`@pytest.mark.skipif(not UNION_OBS_PATH.exists())`)

---

## 5. Auditoria Forense dos 40 Gaps nos CSVs M1 (`dev < 43.586`) — [CONCLUÍDO E COMPROVADO]

Inspeção somente leitura em todos os 10 ativos (`43.586` barras M1 por ativo, `435.860` barras totais, `DEV_CUTOFF_MS = 1797021420000`):
- **Integridade:** `0` timestamps não-monotônicos, `0` duplicidades, `0` OHLC inválidos, `0` NaNs.
- **Resultado forense dos 40 gaps:** **100% dos 40 gaps (40/40) são exatamente 4 janelas globais sincronizadas que afetaram 10/10 ativos no mesmo minuto** (`0` quedas isoladas por ativo):

| Janela | Início (UTC-3) | Retorno (UTC-3) | Duração | Barras M1 Ausentes | Ativos Afetados | Salto Mediano / Máximo | Classificação |
|---|---|---|---|---|---|---|---|
| 1 | 2026-11-16 01:12:00 | 2026-11-16 01:14:00 | +2 min | 1 | 10/10 | 0,0000% / 0,0000% | `GLOBAL_SYNCHRONIZED_OUTAGE` |
| 2 | 2026-11-16 01:19:00 | 2026-11-16 01:24:00 | +5 min | 4 | 10/10 | 0,0164% / 0,0365% | `GLOBAL_SYNCHRONIZED_OUTAGE` |
| 3 | 2026-11-16 01:38:00 | 2026-11-16 01:44:00 | +6 min | 5 | 10/10 | 0,0142% / 0,0423% | `GLOBAL_SYNCHRONIZED_OUTAGE` |
| 4 | 2026-12-03 06:48:00 | 2026-12-03 06:50:00 | +2 min | 1 | 10/10 | 0,0279% / 0,0400% | `GLOBAL_SYNCHRONIZED_OUTAGE` |

- **Conclusão:** Trata-se de **indisponibilidade global sincronizada de feed/coleta** (11 barras ausentes por ativo = 0,0252% da amostra), não de erro de parser por ativo. **Nenhum dado sintético foi criado** (`SYNTHETIC_DATA=PROHIBITED`), o holdout permanece intocado, e `candle_quality_gate.py` (validado em M1, M5, M15, M30 e H1) bloqueia qualquer janela com lacuna, candle incompleto, atrasado, duplicado ou fora de sequência retornando **`AGUARDAR`**.

---

## 6. Estado dos 13 Motores e Experiência Web — [CONCLUÍDO E COMPROVADO]

- **13 Motores:** Todos causais (`max_diff == 0.0`) e fail-closed em candle inválido (`AGUARDAR`):
  - **`RETAIN` (3):** Volatility Engine, Calibration Engine (redução de ECE 61%–74%), Risk Filter (10 gatilhos).
  - **`SIMPLIFY` (4):** Trend Engine, Momentum Engine, Support/Resistance Engine, Consensus Engine.
  - **`ISOLATE` (4):** Market Regime Engine (BOCPD/HMM), AI Prediction Engine, Meta-Label Engine, Loss Analysis Engine (forense).
  - **`REMOVE_FROM_EXPERIMENTAL_PATH` (2):** Price Action Engine e Pattern Engine (49,65%–50,24% OOS, EV80 negativo; pulados por padrão no `MINIMAL_FROZEN_BASELINE`).
- **Experiência Web/Mobile:** `viewport-fit=cover`, 20+ regras `@media` responsivas em `frontend/app.css`, PWA web com `manifest.webmanifest` e `sw.js` (estratégia network-first com fallback de cache offline para shell estático e bypass para `/api/` e `/ws`), `CHART_TF` alinhado para `1m/5m/15m/30m/1h`, `node --check` OK, **zero APK**, **zero paywall/cobrança/assinatura**.

---

## 7. Cinco SHA-256 Protegidos (Antes e Depois — 100% Inalterados) — [CONCLUÍDO E COMPROVADO]

- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`

---

## 8. Classificação Geral de Pendências

- **CONCLUÍDO E COMPROVADO:** Auditoria das 35 PRs (#37–#71), mapa de dependências, explicação individual dos 6 testes ignorados no CI, auditoria forense dos 40 gaps M1, auditoria dos 13 motores (`max_diff == 0.0`), validação M1–H1 e `AGUARDAR`, auditoria web/mobile/SW sem paywall/APK, hardening offline do Neon (`neon_persistence_guard.py`), 77 módulos de `backend/app/` importáveis, testes locais + CI remoto verde e 5 SHA-256 intactos.
- **PENDENTE TÉCNICO:** Portar `fetch_candles_windowed` / `candle_window_coverage` da PR #38 para `service.py` após consolidação da Trilha C; integrar `neon_persistence_guard.py` ao `main.py` com teste real em staging Neon após autorização para atualizar dependências.
- **PENDENTE EXTERNO:** 8 documentos oficiais da XGlobal (0/8), mínimo de 30 recibos oficiais conciliados (0/51), payout e custos efetivos documentados, feed externo licenciado e qualificado (bid/ask, ticks, order book), regras oficiais de liquidação e validação prospectiva independente com vantagem líquida comprovada.
- **EXIGE AUTORIZAÇÃO HUMANA:** Solicitação formal de documentação/recibos à XGlobal, contratação/licenciamento de provedor externo, autorização de coleta prospectiva futura, decisão de merge/fechamento das PRs (#37–#71 e PR final), atualização de dependências de runtime (`psycopg`) e qualquer deploy em produção.

**Decisão operacional final:** **`AGUARDAR`**.
