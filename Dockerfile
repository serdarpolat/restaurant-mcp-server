# The web chat's page. Vite writes it to ../src/pos_web/static.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATABASE_URL=sqlite:////data/restaurant.db

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY --from=web /src/pos_web/static ./src/pos_web/static
RUN pip install ".[web]" \
    && useradd --create-home app \
    && mkdir /data && chown app /data

USER app
VOLUME /data
EXPOSE 8000 8001 8080

# Seeds demo data on first start, then serves the POS API.
CMD ["restaurant-pos-api", "--host", "0.0.0.0"]
