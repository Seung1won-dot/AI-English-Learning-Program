FROM python:3.11-slim

WORKDIR /app
# TZ: "오늘 할 일"·연속 학습일·복습 기한을 한국 시간 기준으로 넘긴다 (기본은 UTC 라 오전 9시에 넘어간다)
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DB_PATH=/data/learning.db PORT=8000 TZ=Asia/Seoul

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# root 가 아닌 전용 계정으로 실행한다 — 앱이 뚫려도 컨테이너 안에서 할 수 있는 일이 줄어든다.
# 학습 기록(SQLite)은 볼륨(/data)에 둔다 — 컨테이너를 다시 만들어도 유지된다.
RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown app:app /data
USER app
VOLUME ["/data"]
EXPOSE 8000

# 30초마다 /healthz 를 불러 DB 까지 살아 있는지 확인한다 (slim 이미지에는 curl 이 없어 파이썬으로 부른다)
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ['PORT'], timeout=4)"

# exec 로 gunicorn 이 1번 프로세스가 되어야 컨테이너 종료 신호(SIGTERM)를 받아 깔끔하게 끝난다.
# 접속·오류 로그는 표준 출력으로 보내 `docker logs` 로 본다.
CMD ["sh", "-c", "exec gunicorn app:app --bind 0.0.0.0:${PORT} --workers 2 --timeout 60 --access-logfile - --error-logfile -"]
