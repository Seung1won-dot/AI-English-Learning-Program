"""
app.py — Flask 서버 진입점

여기서는 앱을 만들고 설정한 뒤 블루프린트를 등록한다. 주소별 코드는 routes/ 에 있다.

계정 (routes/auth.py)
  GET/POST /login, /signup     : 로그인 / 가입 (INVITE_CODE 를 정하면 가입에 초대 코드 필요)
  POST     /logout             : 로그아웃
  GET/POST /account            : 하루 목표 · 목표 점수 · 비밀번호 변경

화면 (routes/pages.py, 로그인 필요)
  /            : 홈 — 오늘 할 일(목표·진행률) + 연속 학습 + 주간 활동
  /vocab       : 단어 암기 (직접 추가·AI 추천·단어장)
  /toeic       : TOEIC — 오늘의 단어 · Part 5 (유형·난이도별) · 오답 복습
  /toeic/test  : 미니 모의고사 (시간 제한)
  /opic        : OPIC — 주제별 질문 은행 + 답변 틀·표현 + 첨삭
  /talk        : 회화 (문장 첨삭 + AI 프리토킹)
  /quiz        : 단어 복습 퀴즈 (간격 반복)
  /review      : 플래시카드
  /history     : 약점 분석 + 모의고사 결과 + 날짜별 기록

API (JSON, 로그인 필요) — 주요 항목
  단어 (routes/api_words.py)
    POST /api/word, DELETE /api/word/<id>, POST /api/wordbook/pull, POST /api/recommend-words
    GET  /api/review, GET /api/quiz, POST /api/quiz/answer
  TOEIC (routes/api_toeic.py)
    POST /api/vocab/daily        : 목표 수준의 새 토익 어휘를 오늘 단어로 담기
    POST /api/toeic/words        : 토익 어휘 추천 (아직 안 외운 것)
    POST /api/toeic/question     : Part 5 문제 (유형·난이도 필터, 안 푼 문제 우선)
    POST /api/toeic/answer       : 풀이 저장 (틀리면 오답 복습 큐로)
    GET  /api/toeic/review       : 오늘 복습할 오답
    GET  /api/toeic/wrong        : (예전) 다시 풀 오답 목록
    GET  /api/toeic/test         : 모의고사 문제 (정답 없이)
    POST /api/toeic/test         : 모의고사 채점 + 저장
  OPIC (routes/api_opic.py)
    POST /api/opic/question, POST /api/opic/answer
    GET  /api/opic/due, POST /api/opic/review   (오픽 질문 간격 반복 — 다시 말해 볼 질문)
  회화 (routes/api_talk.py)
    POST /api/sentence, POST /api/chat

이 파일에 남은 주소
  /healthz     : 상태 확인 (로그인 없이, DB 까지 읽어 본다)
  /favicon.ico : 앱 아이콘으로 이동

실행:  python app.py  (기본 http://127.0.0.1:5000)
배포:  gunicorn app:app  (Procfile / Dockerfile 참고)
"""

import logging
import os
import secrets
import socket
import time
from datetime import timedelta

from dotenv import load_dotenv
from flask import Flask, g, jsonify, redirect, render_template, request, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

# .env 는 아래 모듈들이 import 될 때 읽는 값(DB_PATH, AI_TIMEOUT_SECONDS, AI_CALLS_PER_MINUTE)에도
# 쓰이므로 먼저 읽는다
load_dotenv()

import db  # noqa: E402
from routes import BLUEPRINTS  # noqa: E402
from routes.common import csrf_token  # noqa: E402

# 서버 로그: 오류 원인과 AI 호출 실패를 남긴다. 자세히 보려면 LOG_LEVEL=DEBUG.
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

app = Flask(__name__)
# X-Forwarded-* 헤더는 앞에 프록시가 있을 때만 믿는다. 프록시 없이 직접 열어 둔 서버에서 믿으면
# 클라이언트가 헤더를 바꿔 로그인 실패 제한(IP 기준)을 피할 수 있다. Render·Railway 등은 TRUSTED_PROXIES=1.
_TRUSTED_PROXIES = int(os.environ.get("TRUSTED_PROXIES", "0") or 0)
if _TRUSTED_PROXIES > 0:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_TRUSTED_PROXIES, x_proto=_TRUSTED_PROXIES, x_host=_TRUSTED_PROXIES)
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024
if os.path.dirname(db.DB_PATH):
    os.makedirs(os.path.dirname(db.DB_PATH), exist_ok=True)


def _secret_key():
    """세션 서명 키. SECRET_KEY 가 없으면 DB 옆 파일에 한 번 만들어 두고 같이 쓴다.

    (실행마다 새로 만들면 재시작할 때마다 로그아웃되고, gunicorn worker 끼리 키가 달라 로그인이 풀린다.)
    """
    env = os.getenv("SECRET_KEY", "").strip()
    if env:
        return env
    path = os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), ".secret_key")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    except OSError:
        return secrets.token_hex(32)
    for _ in range(20):  # 다른 worker 가 막 만든 파일이면 내용이 써질 때까지 잠깐 기다린다
        with open(path) as f:
            key = f.read().strip()
        if key:
            return key
        time.sleep(0.05)
    return secrets.token_hex(32)


app.config.update(
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)
db.init_db()
# 요청 하나가 DB 커넥션 하나를 같이 쓰고, 요청이 끝나면 닫는다 (db.get_conn 참고)
app.teardown_appcontext(db.close_request_conn)

# 주소별 코드 등록. 접근 보호(로그인 확인)는 routes/auth.py 의 guard 가 모든 요청 앞에서 한다.
for blueprint in BLUEPRINTS:
    app.register_blueprint(blueprint)


@app.after_request
def security_headers(resp):
    """브라우저 쪽 기본 방어 헤더.

    - nosniff: 응답을 선언한 종류(Content-Type)로만 해석하게 한다
    - X-Frame-Options: 다른 사이트가 이 앱을 iframe 에 넣어 클릭을 가로채지 못하게 한다
    - Referrer-Policy: 밖으로 나가는 링크에 이 앱의 주소(경로)를 넘기지 않는다
    """
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


@app.context_processor
def inject_globals():
    return {"current_user": getattr(g, "user", None), "csrf_token": csrf_token}


@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="icons/icon-192.png"), code=301)


@app.route("/healthz")
def healthz():
    """배포 환경의 상태 확인용. DB 까지 실제로 한 번 읽어 본다."""
    try:
        db.ping()
    except Exception:
        app.logger.exception("healthz: DB 확인 실패")
        return jsonify({"ok": False}), 503
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# 오류 화면
# ---------------------------------------------------------------------------
@app.errorhandler(400)
def bad_request_page(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "요청 형식이 올바르지 않습니다."}), 400
    return render_template("error.html", code=400,
                           message="요청이 만료됐거나 올바르지 않아요. 페이지를 새로고침한 뒤 다시 시도해 주세요."), 400


@app.errorhandler(404)
def not_found(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "요청한 API 를 찾을 수 없습니다."}), 404
    return render_template("error.html", code=404,
                           message="찾으시는 페이지가 없어요. 주소를 다시 확인해 주세요."), 404


@app.errorhandler(405)
def method_not_allowed(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "허용되지 않는 요청 방식입니다."}), 405
    return render_template("error.html", code=405, message="이 주소는 그렇게 열 수 없어요."), 405


@app.errorhandler(413)
def too_large(e):
    return jsonify({"error": "요청이 너무 큽니다."}), 413


@app.errorhandler(500)
def server_error(e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "서버 오류가 발생했습니다."}), 500
    return render_template("error.html", code=500,
                           message="잠시 문제가 생겼어요. 잠시 후 다시 시도해 주세요."), 500


def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))  # 실제 전송은 없음 — 라우팅 경로만 확인
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "5000"))
    # 디버거는 코드를 실행할 수 있으므로 내 컴퓨터에서만 접속할 때에만 켠다
    debug = os.getenv("FLASK_DEBUG", "0") == "1" and host in ("127.0.0.1", "localhost", "::1")

    print()
    print("  [English World] 시작!")
    print(f"  PC에서 : http://127.0.0.1:{port}")
    if host == "0.0.0.0":
        ip = _lan_ip()
        if ip:
            print(f"  폰에서 : http://{ip}:{port}  (같은 와이파이에서 접속)")
    print()

    app.run(host=host, port=port, debug=debug)
