# Claude Code CLI (obuna orqali ishlash uchun, CLAUDE_BACKEND=cli). npm paketi ichida
# tayyor Linux dasturi bor; uni olib, Python obraziga ko'chiramiz (Node kerak bo'lmaydi).
FROM node:22-slim AS claude
ARG CLAUDE_CODE_VERSION=2.1.353
RUN npm install -g --no-audit --no-fund @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION} \
 && cp "$(npm root -g)/@anthropic-ai/claude-code/bin/claude.exe" /claude \
 && /claude --version

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/app/data DISABLE_AUTOUPDATER=1
COPY --from=claude /claude /usr/local/bin/claude
# Instagram videolarini montaj qilish uchun
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY assistant ./assistant
# Ma'lumotlar /app/data da. Railway: shu yo'lga Volume ulang; docker compose: volumes bo'limi.
CMD ["python", "-m", "assistant"]
