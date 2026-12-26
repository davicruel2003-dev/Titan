# TITAN VISION AI — Fechamento Técnico Pós-PR #72

- **Branch:** `dev/titan-post-pr72-technical-closure-2026-12-26`
- **Base obrigatória:** PR #72 (`dev/titan-pr37-71-consolidation-audit-2026-12-26`, HEAD `af06b32`)
- **Escopo:** Fechamento das 2 pendências técnicas remanescentes da consolidação #37–#72:
  1. Portabilidade seletiva e validação de `fetch_candles_windowed` e `candle_window_coverage` (PR #38) em `backend/app/service.py`.
  2. Integração arquitetural do `backend/app/neon_persistence_guard.py` no ciclo de inicialização/encerramento de `backend/app/main.py`, com testes offline/mockados completos.
- **Travas preservadas:** `REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `HOLDOUT=FROZEN_AND_UNTOUCHED`, `LIVE_COLLECTION_ENABLED=False`, `LIVE_BROKER_CONNECTION_ENABLED=False`, `SYNTHETIC_DATA=PROHIBITED`, `MARTINGALE=1.0x_HARD_BLOCKED`.
- **Decisão operacional final:** `AGUARDAR`.

---

## 1. Fase 1 — Portabilidade Seletiva da PR #38 (`backend/app/service.py`)

- **Funções portadas e endurecidas:**
  - `normalize_candle_interval(interval)`: normaliza `1m/M1`, `5m/M5`, `15m/M15`, `30m/M30` e `1h/H1`, rejeitando intervalos inválidos (`ValueError`).
  - `fetch_candles_windowed(...)`: paginação em janelas semiabertas abaixo do limite de 500 candles da API (`CANDLE_BACKFILL_MAX_BARS_PER_WINDOW=360`), teto de segurança `CANDLE_BACKFILL_MAX_WINDOWS=64`, timeout por janela (`asyncio.wait_for`), ordenação cronológica estrita, deduplicação determinística e idempotente, e rejeição de OHLC inválido sem síntese de candles.
  - `candle_window_coverage(...)`: quantificação real da cobertura (lacunas iniciais, internas e finais, `gap_ranges`, `invalid_ohlc_count`, `incomplete_count`, `duplicate_count`, `out_of_order_count`, `tail_contiguous`, `coverage_complete`, `decision`). Qualquer insuficiência ou lacuna retorna `coverage_complete=False` e `decision="AGUARDAR"`.
  - `evaluate_windowed_candle_coverage(...)`: acoplamento direto com `evaluate_candle_quality_gate` (`backend/app/candle_quality_gate.py`), garantindo retorno fail-closed `AGUARDAR` diante de dados insuficientes, lacunas ou falhas OHLC.
- **Integração no `Hub`:** `Hub.backfill()` e `Hub._backfill_symbol()` passam a utilizar `fetch_candles_windowed` e auditar `coverage_percent`, `missing_count`, `coverage_complete` e `decision`.

## 2. Fase 2 — Integração Arquitetural do `neon_persistence_guard.py` (`backend/app/main.py`)

- **Ponto de integração escolhido:** `build_app(..., neon_connector=None, neon_config=None)` e `lifespan` em `backend/app/main.py`:
  - **Pré-abertura do `Store(DATA)` (somente quando `owns_store=True`):** executa `NeonPersistenceLifecycle.bootstrap_restore(DATA)` de forma não-bloqueante e fail-safe.
  - **Durante o `lifespan`:** expõe `app.state.neon_persistence` e inicia `snapshot_loop(db)` periódico apenas quando `owns_store=True` e `DATABASE_URL` está configurada em runtime.
  - **No encerramento (`finally`):** cancela/aguarda a tarefa periódica, encerra o `Hub`, executa `shutdown_snapshot(db)` com timeout estrito e fecha `db.close()` sempre em `finally`.
  - **Diagnóstico somente leitura:** `GET /api/diagnostics/persistence` (protegido por `PasswordGate`), retornando telemetria sem credenciais e com `staging_validated=False` explícito.
- **Garantias offline comprovadas:**
  - SQLite WAL local funciona independentemente do Neon (`DATABASE_URL` ausente, `psycopg` não instalado ou Neon fora do ar).
  - Indisponibilidade do Neon nunca destrói nem corrompe o banco local; arquivos locais corrompidos são preservados (`*.corrupt-*.sqlite3`) antes de qualquer substituição ou fallback.
  - Retry/backoff estritamente limitados (`MAX_RETRIES_CAP=5`, `max_backoff_s`, `max_total_backoff_s`) e timeout explícito no shutdown.
  - Snapshot só é considerado válido após `commit()` bem-sucedido; restauração exige gzip + `uncompressed_bytes` + `sha256` + `PRAGMA integrity_check == 'ok'` + `CORE_OPERATIONAL_TABLES` antes de `os.replace`.
  - Lock distribuído entre réplicas via `pg_advisory_xact_lock`, DDL idempotente (`CREATE TABLE IF NOT EXISTS titan_sqlite_snapshots`) e esquema forward-compatible.
  - `DATABASE_URL` lida dinamicamente em runtime com `sslmode=require` obrigatório e redação completa de credenciais em DSN e mensagens de erro (`sanitize_dsn` e `redact_credentials`).

## 3. Pendências que Ainda Exigem Staging Neon e Autorização Humana

- **`EXIGE AUTORIZAÇÃO HUMANA`:**
  1. Inclusão de `psycopg[binary]` em `backend/requirements.txt` (arquivo protegido, intocado nesta PR).
  2. Provisionamento/autorização de credenciais e banco **staging** no Neon Free para teste real de conexão TLS (`sslmode=require`), cold start, concorrência e restauração ponta a ponta.
  3. Decisão humana de revisão/merge das PRs acumuladas e qualquer futuro deploy em produção.
- **`PENDENTE EXTERNO`:**
  - 8 documentos oficiais da XGlobal (`0/8`), mínimo de 30 recibos oficiais conciliados (`0/51`), janela real de payout/custo efetivo, feed externo licenciado/qualificado e validação prospectiva independente.

## 4. Hashes SHA-256 Protegidos (Intactos)

- `backend/app/http_auth.py`: `12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e`
- `render.yaml`: `f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46`
- `backend/requirements.txt`: `be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e`
- `/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json`: `feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af`
- `/workspace/gb70-audit/union_obs.json`: `0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551`
