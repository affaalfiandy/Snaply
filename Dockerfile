FROM python:3.11-slim

# ===== Base env =====
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ===== System deps =====
# - mysqlclient build deps (gcc, default-libmysqlclient-dev, pkg-config)
# - Chromium + runtime libs + fonts for Kaleido
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    default-libmysqlclient-dev \
    pkg-config \
    chromium \
    libnss3 \
    libatk-bridge2.0-0 \
    libgtk-3-0 \
    libx11-xcb1 \
    libxcb1 \
    libxcomposite1 \
    libxcursor1 \
    libxdamage1 \
    libxfixes3 \
    libxi6 \
    libxrandr2 \
    libgbm1 \
    libasound2 \
    libglib2.0-0 \
    fonts-dejavu-core \
    fonts-liberation \
 && rm -rf /var/lib/apt/lists/*

# ===== Python deps =====
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# (PENTING) Beri tahu Plotly lokasi Chromium & izinkan jalan sebagai root
# (Chromium sering butuh --no-sandbox saat jalan sebagai root di container)
ENV PLOTLY_CHROME_PATH=/usr/bin/chromium \
    KAL_CHROME_ARGS=--no-sandbox

# ===== App =====
COPY . .

EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]
