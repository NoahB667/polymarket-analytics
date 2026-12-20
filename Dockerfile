FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml ./
COPY src/ ./src/
RUN pip install --no-cache-dir .

CMD ["python", "-m", "trade_alerts.telegram.bot"]
