# TITAN VISION AI — Plano de Provisionamento e Auditoria de Staging Isolado Neon (Frente E)

> **TRAVA DE AUTORIZAÇÃO HUMANA:** `staging_validated = False`, `live_neon_connected = False`, `psycopg_installed_by_harness = False`. **É proibido provisionar banco Neon, conectar à produção, modificar credenciais ou adicionar `psycopg[binary]` em `backend/requirements.txt` sem autorização humana explícita.**

## 1. Arquitetura Atual Auditada (`backend/app/neon_persistence_guard.py` + `backend/app/store.py`)

| Dimensão Auditada | Implementação Atual | Verificação Offline (Frente D/E) | Estado Real em Staging |
|---|---|---|---|
| **Schema** | Tabela `titan_sqlite_snapshots` + `CORE_OPERATIONAL_TABLES = {"candles"}` | Aprovado (simulador transacional em memória) | Aguardando autorização |
| **Migrações / Idempotência** | `ensure_snapshot_schema(conn)` com `CREATE TABLE IF NOT EXISTS` + `bootstrap_restore()` preservando DB local íntegro | Aprovado (7/7 propriedades offline) | Aguardando autorização |
| **Integridade Transacional** | Rollback explícito em falhas de `commit()`; nenhum snapshot parcial gravado | Aprovado | Aguardando autorização |
| **Backup Consistente** | SQLite `.backup()` atômico em WAL + retenção configurável (`keep=3`) | Aprovado | Aguardando autorização |
| **Recuperação após Falhas** | Fallback degradado quando host inacessível; preservação de DB corrompido como `*.corrupt-*` + restauração íntegra | Aprovado | Aguardando autorização |
| **Concorrência** | Serialização via `pg_advisory_xact_lock(71740037)` testada com 4 workers paralelos | Aprovado | Aguardando autorização |
| **Auditoria & Integridade Histórica** | Registros de auditoria preservados + comparação linha-a-linha por SHA-256 pré-snapshot vs pós-restore | Aprovado | Aguardando autorização |
| **Segurança de Credenciais** | `enforce_sslmode_require()`, `sanitize_dsn()` e `redact_credentials()` | Aprovado (zero vazamento de senha em logs) | Aguardando autorização |

## 2. Plano de Provisionamento Isolado (Somente Após Autorização Humana)

1. **Isolamento Total:** Criar projeto ou branch Neon dedicado exclusivamente a **staging** (nomenclatura obrigatória contendo `staging`, credenciais segregadas, zero compartilhamento de role ou DSN com produção).
2. **Dependência Driver:** Somente após aprovação explícita para modificar `backend/requirements.txt` (arquivo protegido por SHA-256), avaliar inclusão controlada de `psycopg[binary]` em ambiente de staging.
3. **Variáveis de Ambiente (apenas em sessão autorizada de staging):**
   - `TITAN_RUN_NEON_STAGING_TESTS=1`
   - `TITAN_NEON_STAGING_URL="postgresql://<staging_user>:<staging_pass>@<ep-staging>.neon.tech/titan_staging?sslmode=require"`
4. **Execução da Suíte de Integração Opt-In:**
   ```bash
   cd backend
   TITAN_RUN_NEON_STAGING_TESTS=1 \
   TITAN_NEON_STAGING_URL="postgresql://..." \
   pytest tests/test_neon_staging_integration.py -v
   ```
5. **Critério de Aprovação de Staging:** Todos os testes de `test_neon_staging_integration.py` (incluindo `test_real_neon_isolated_staging_roundtrip_opt_in`) verdes, com `sha_before == sha_after`, `sqlite_integrity_ok == True`, zero vazamento de credenciais e evidência registrada fora do repositório.

## 3. O Que Permanece Bloqueado Hoje

- Nenhuma conexão foi feita ao Neon.
- `backend/requirements.txt` permanece 100% intacto (SHA-256 verificado).
- `staging_validated` permanece estritamente `False` até execução autorizada em banco de staging real.
