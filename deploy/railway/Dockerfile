# TITAN VISION AI — Railway Free Plan ($0/mes, sem cartao, volume persistente 0.5 GB)
# Fallback gratuito sem alterar render.yaml, backend/app/http_auth.py ou backend/requirements.txt.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend \
    PORT=8080 \
    TITAN_DATA_DIR=/data \
    TITAN_KEEPALIVE_ENABLED=False \
    TITAN_CONNECT=0 \
    RENDER_GIT_COMMIT=4781ae2d02b5555b19c9c76af063b39138d045c8

WORKDIR /app

# Runtime minimo identico ao Render (sem torch/pytest, cabendo em 512 MB RAM)
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && pip install -r /app/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend

RUN mkdir -p /data /app/backend/data

EXPOSE 8080

CMD ["sh", "-c", "exec python3 -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers --forwarded-allow-ips='*'"]
