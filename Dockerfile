# Imagen base (linux/amd64) alineada con mazda-posventa-agent para ejecución reproducible del agente.
# Nota: incluye Node.js para poder ejecutar servidores MCP vía npx cuando corra dentro del contenedor.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl nodejs npm \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY main.py pytest.ini .env.example ./
COPY src/ ./src/
COPY tests/ ./tests/
COPY infra/seed/ ./infra/seed/

# La suite verifica estas rutas sin incorporar material local al contexto de la imagen.
RUN mkdir -p /app/data/sandbox /app/docs/academic /app/evidence \
    && adduser --disabled-password --gecos "" appuser \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8765

# Modo por defecto en pausa segura; en ejecución interactiva usar:
#   docker compose -f infra/docker-compose.dev.yml run --rm agent-dev python main.py --mode tick
CMD ["python", "main.py", "--help"]
