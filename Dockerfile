# === Stage 1: builder — cài dependencies với uv ===
FROM python:3.12-slim AS builder

RUN pip install --no-cache-dir uv

# Nhóm tuỳ chọn cài vào ảnh. Mặc định: hàng đợi Redis, lồng tiếng VieNeu-TTS và dịch
# bằng AI — đều nhẹ, không kéo torch. Muốn có nhận diện người nói / nhân bản giọng thì
# build lại với: --build-arg EXTRAS="--extra queue --extra tts --extra ai --extra diarize --extra clone --extra separate"
# (thêm ~2,5 GB torch). Không có `cuda`: nhóm đó là thư viện CUDA cho Windows.
ARG EXTRAS="--extra queue --extra tts --extra ai"

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --frozen --no-install-project ${EXTRAS}

# === Stage 2: runtime ===
FROM python:3.12-slim

# ffmpeg + ffprobe cho xử lý media
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV PYTHONIOENCODING=utf-8

COPY backend/ backend/
COPY frontend/ frontend/
COPY training/ training/
COPY run.py .
COPY pyproject.toml .

# Dữ liệu lưu ở volume, không ghi vào image. Model tải về (Whisper, VieNeu-TTS,
# pyannote) cũng để trong volume, để dựng lại container không phải tải lại.
# Dữ liệu 9 tập phim mẫu (phụ đề, kịch bản, video gốc và bản lồng tiếng nén 480p) — dựng bằng
# deploy/make_seed.py. Tài khoản/phim/tập nằm trong CSDL; tệp của từng tập nằm ở đây.
COPY deploy/seed/jobs/ /data/jobs/
# Tạo sẵn /data quyền ghi cho non-root user (Hugging Face Spaces chạy bằng UID 1000).
RUN mkdir -p /data/hf-cache && chmod -R 777 /data
ENV VSUB_DATA_DIR=/data
ENV HF_HOME=/data/hf-cache
# Không khai báo VOLUME: Render/Hugging Face không hỗ trợ; docker-compose tự gắn ./data vào /data.

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/' % os.environ.get('PORT', '8000'))" || exit 1

CMD ["python", "run.py", "--host", "0.0.0.0", "--no-browser"]
