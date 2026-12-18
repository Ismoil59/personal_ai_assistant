FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1 DATA_DIR=/app/data
WORKDIR /app
# Claude Code CLI (CLAUDE_BACKEND=cli uchun). INSTALL_CLAUDE_CLI=0 bilan o'tkazib yuborish mumkin
ARG INSTALL_CLAUDE_CLI=1
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && if [ "$INSTALL_CLAUDE_CLI" = "1" ]; then curl -fsSL https://claude.ai/install.sh | bash; fi
ENV PATH="/root/.local/bin:${PATH}" DISABLE_AUTOUPDATER=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY assistant ./assistant
# Railway'da /app/data ga Volume ulang (baza va bot seansi saqlanadi)
CMD ["python", "-m", "assistant"]
