FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY bot/ ./bot/

RUN useradd --create-home --shell /bin/sh botuser \
    && mkdir -p /app/data \
    && chown -R botuser:botuser /app

CMD ["sh", "-c", "mkdir -p /app/data && chown -R botuser:botuser /app/data && exec su -s /bin/sh botuser -c 'exec python -m bot.main'"]
