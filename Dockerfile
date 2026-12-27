FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 BOT_DATA_DIR=/app/data PORT=8080
WORKDIR /app
COPY requirements.txt requirements-postgres.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt -r requirements-postgres.txt && python -m pip check
RUN useradd --create-home --uid 10001 builder && mkdir data logs && chown builder:builder data logs
COPY . .
USER builder
VOLUME ["/app/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 CMD ["python", "-c", "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/ready',timeout=3).close()"]
CMD ["python", "main.py"]
