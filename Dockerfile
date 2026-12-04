FROM python:3.11-slim

WORKDIR /app
# TZ: "오늘 할 일"·연속 학습일·복습 기한을 한국 시간 기준으로 넘긴다 (기본은 UTC 라 오전 9시에 넘어간다)
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DB_PATH=/data/learning.db PORT=8000 TZ=Asia/Seoul

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# 학습 기록(SQLite)은 볼륨에 둔다 — 컨테이너를 다시 만들어도 유지된다
VOLUME ["/data"]
EXPOSE 8000
CMD gunicorn app:app --bind 0.0.0.0:${PORT} --workers 2 --timeout 60
