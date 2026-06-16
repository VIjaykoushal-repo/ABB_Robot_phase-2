FROM python:3.11-slim

# lxml / paramiko build deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libxml2-dev libxslt1-dev libffi-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/collector
COPY collector/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY collector/ /app/collector/

ENV PYTHONUNBUFFERED=1
CMD ["python", "main.py"]
