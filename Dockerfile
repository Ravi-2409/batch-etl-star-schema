# Small image that runs the pipeline. Build: docker build -t retail-dw .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src RETAIL_DW_HOME=/app
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY sql ./sql
COPY config ./config
COPY scripts ./scripts

# Run as a non-root user
RUN useradd --create-home etl && mkdir -p /app/data && chown -R etl /app
USER etl

ENTRYPOINT ["python", "-m", "retail_dw"]
CMD ["status"]
