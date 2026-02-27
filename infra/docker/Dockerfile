# ODA Dockerfile — multi-stage build
# Builder: installs Python deps
# Runtime: slim image with app installed

# ---- builder ----
FROM python:3.11-slim AS builder

WORKDIR /build

COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml .
COPY src/ src/

RUN pip install --no-cache-dir -e .

# ---- runtime ----
FROM python:3.11-slim AS runtime

# Non-root user for security
RUN useradd --create-home --shell /bin/bash oda
WORKDIR /app

# Copy installed packages and the source from builder
COPY --from=builder /usr/local/lib/python3.11 /usr/local/lib/python3.11
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /build/src /app/src

# Copy runtime config and prompts
COPY config/ config/
COPY prompts/ prompts/

# Volumes for persistent data (mounted at runtime)
# docker run -v "$(pwd)/outputs:/app/outputs" -v "$(pwd)/ledger:/app/ledger"
RUN mkdir -p /app/outputs /app/ledger && chown -R oda:oda /app

USER oda

ENV PYTHONUNBUFFERED=1
ENV ODA_CONFIG_PATH=config/oda_config.yaml

CMD ["python", "-m", "oda", "run", "--scheduled"]
