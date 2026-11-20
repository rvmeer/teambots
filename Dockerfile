# The TeamBots app and sandboxd (same image, different command; see docker-compose.yml).
# docker-cli is used by sandboxd only, the one container with the Docker socket.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends docker-cli ca-certificates sqlite3 \
    && rm -rf /var/lib/apt/lists/* && command -v docker
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV TB_DATA_DIR=/data TB_SANDBOX=docker PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "*"]
