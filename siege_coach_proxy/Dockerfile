FROM python:3.14-slim

WORKDIR /app
COPY siege_coach_proxy/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY siege_coach_proxy ./siege_coach_proxy

# The SQLite store lives on the mounted volume (see fly.toml), never in the image.
ENV PROXY_DB_PATH=/data/proxy.sqlite
EXPOSE 8080
CMD ["uvicorn", "siege_coach_proxy.app:app", "--host", "0.0.0.0", "--port", "8080"]
