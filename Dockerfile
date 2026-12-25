FROM python:3.12-slim

WORKDIR /app
COPY mcp_client.py tayara_scraper.py notifier.py main.py telegram_bot.py ./

ENV PYTHONUNBUFFERED=1
CMD ["python3", "main.py"]
