# TITAN VISION AI — Fallback Gratuito no Railway (Free Plan)

Configuração isolada para publicar o **TITAN VISION AI** (base `4781ae2d02b5555b19c9c76af063b39138d045c8`) no **Railway Free Plan** ($0/mês, sem cartão de crédito, US$ 5/mês de crédito recorrente, até 1 vCPU / 512 MB RAM, volume persistente gratuito de 0,5 GB, HTTPS nativo `*.up.railway.app` e WebSocket `/ws`), enquanto o Render (`https://titan-vision-ai.onrender.com`) aguarda o reset de quota em `31/12/2026 21:00 BRT`.

## Passos mínimos (sem alterar billing nem `main`)

1. Acessar https://railway.com e entrar com GitHub (plano **Free**, sem cartão).
2. Criar um novo projeto → **Deploy from GitHub repo** → selecionar `davicruel2003-dev/Titan` (branch `dev/front-ao-railway-fallback-2026-12-27`).
3. Nas configurações do serviço:
   - **Config-as-code / Config file path:** `deploy/railway/railway.toml`
   - **Variables:** definir `APP_PASSWORD` (mesma senha do cofre, nunca em Git), `TITAN_KEEPALIVE_ENABLED=False`, `TITAN_CONNECT=0`, `TITAN_DATA_DIR=/data`.
   - **Volume (opcional, gratuito até 0,5 GB):** montar em `/data` para persistência real do SQLite WAL (`/data/titan.db`).
   - **Networking → Generate Domain:** gera o endereço temporário `https://<servico>.up.railway.app`.
4. Validar `/`, `/healthz`, `/api/evidence-center` e `/ws` no domínio temporário.

## Segurança e travas

- `PasswordGate` preservado integralmente (`backend/app/http_auth.py` intocado).
- `TITAN_KEEPALIVE_ENABLED=False`, `TITAN_CONNECT=0`.
- Todas as 12 travas permanentes preservadas (`REAL_ORDERS=0`, `LIVE_EXECUTION=DISABLED`, `DECISION=AGUARDAR`).
