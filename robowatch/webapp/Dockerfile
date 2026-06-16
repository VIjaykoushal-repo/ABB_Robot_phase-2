FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc libxml2-dev libxslt1-dev libffi-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY webapp/requirements.txt webapp/requirements.txt
RUN pip install --no-cache-dir -r webapp/requirements.txt

# the web app shares the collector package (config_store, credentials, backup, rws_client)
COPY collector/ /app/collector/
COPY webapp/ /app/webapp/

ENV PYTHONUNBUFFERED=1
WORKDIR /app/webapp
EXPOSE 8080
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8080"]
