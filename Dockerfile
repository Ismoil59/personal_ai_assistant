FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DATA_DIR=/app/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY assistant ./assistant
# Ma'lumotlar /app/data da. Railway: shu yo'lga Volume ulang; docker compose: volumes bo'limi.
CMD ["python", "-m", "assistant"]
