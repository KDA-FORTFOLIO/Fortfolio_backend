FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
# Render hands the service's HTTPS_PROXY to the build. That proxy only lets Kiwoom through
# (docs/kiwoom-proxy-setup.sh) and refuses PyPI, so pip must not use it.
RUN env -u HTTPS_PROXY -u https_proxy -u HTTP_PROXY -u http_proxy -u ALL_PROXY -u all_proxy \
    pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app

RUN useradd --create-home --uid 10001 appuser
USER appuser

EXPOSE 8000

# Render sets PORT. Migrations and the stock master load run before the server, so a deploy brings the
# schema and the stocks in app/data with it (upsert only, nothing is deleted). Either failing stops the deploy.
CMD ["sh", "-c", "alembic upgrade head && python -m app.krics load && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
