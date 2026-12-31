# Parsa Cloud — free Render web service image (Linux).
# Build: downloads the official llama.cpp Linux x64 server + a 0.5B GGUF model.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    NAVA_CLOUD=1 \
    NAVA_NO_BROWSER=1 \
    NAVA_THREADS=2 \
    PORT=10000

WORKDIR /app

# llama.cpp's CPU libraries need libgomp; OpenSSL is used by libllama-common for HTTPS.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libgomp1 libssl3 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# Bakes runtime/llama/llama-server (Linux) and models/Qwen2.5-0.5B-Instruct-Q3_K_S.gguf into the image,
# so wake-ups after Render's free-tier spin-down do not re-download anything.
RUN python cloud_build.py

EXPOSE 10000
CMD ["python", "app.py"]
