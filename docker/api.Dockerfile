FROM python:3.13-slim AS api
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /srv/backend
COPY backend/requirements.txt .
RUN pip install -r requirements.txt
COPY backend .
RUN useradd --create-home app
USER app
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-access-log"]

# loads the synthetic demo company once: docker compose run --rm demo
FROM api AS demo
USER root
COPY requirements.txt /srv/
RUN grep -E '^(pandas|duckdb|psutil|pyyaml|requests)>' /srv/requirements.txt > /tmp/demo.txt && pip install -r /tmp/demo.txt && mkdir /data && chown app /data
COPY supplysense /srv/supplysense
COPY scripts /srv/scripts
COPY config /srv/config
ENV SUPPLYSENSE_DATA_DIR=/data
USER app
WORKDIR /srv
CMD ["sh", "-c", "python scripts/generate_synthetic_data.py --name app_demo --set period.start=$(date -d '1 year ago' +%F) && python backend/scripts/seed_demo.py"]
