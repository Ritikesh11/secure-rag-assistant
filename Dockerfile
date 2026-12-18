FROM python:3.13-slim-bookworm@sha256:f0fa218d5b06f9b9235024fa061cde2cb141f726de52134471053d2d9b5324a3

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    HF_HOME=/opt/models \
    CHROMA_DIR=/data/chroma \
    USER_STORE_PATH=/data/users.json \
    UPLOAD_DIR=/data/uploads \
    USAGE_LOG_PATH=/data/logs/usage.csv \
    AUDIT_LOG_PATH=/data/logs/audit.csv \
    FEEDBACK_LOG_PATH=/data/logs/feedback.csv \
    DEMO_MODE=false

RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir torch==2.11.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt -c requirements.lock
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY app ./app
COPY streamlit_app.py ./
COPY data/sample_docs ./data/sample_docs
RUN useradd --create-home --uid 10001 appuser && mkdir -p /data && chown -R appuser:appuser /data /app /opt/models
USER appuser
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 DATABASE_PATH=/data/assistant.sqlite3

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"
CMD ["python", "-m", "app.container_start"]

