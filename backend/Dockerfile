FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install FFmpeg / FFprobe for audio & video extraction and ca-certificates for HTTPS/TLS providers
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && ffmpeg -version \
    && ffprobe -version \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# Install CPU-only PyTorch & torchaudio wheels first to avoid multi-GB CUDA downloads on CPU containers
RUN pip install --upgrade pip \
    && pip install --index-url https://download.pytorch.org/whl/cpu "torch>=2.6.0" "torchaudio>=2.6.0" \
    && pip install -r requirements.txt

COPY . .

RUN chmod +x ./scripts/start-web.sh ./scripts/start-worker.sh \
    && useradd --create-home --shell /bin/bash appuser \
    && mkdir -p /app/storage/tmp /app/storage/uploads \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["bash", "./scripts/start-web.sh"]
