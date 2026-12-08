"""
routes/common.py — 여러 블루프린트가 같이 쓰는 작은 도구

  입력 제한 상수 · uid() · 오류 응답(bad_request, server_error) · AI 호출 제한(ai_limited) · CSRF 토큰
"""

import functools
import hmac
import os
import secrets
import time

from flask import abort, current_app, g, jsonify, request, session

import ai_feedback

# ---------------------------------------------------------------------------
# 입력 제한 — 사용자가 보낸 글은 저장하거나 AI 에 넘기기 전에 이 길이로 막거나 자른다
# ---------------------------------------------------------------------------
MAX_WORD_LEN = 60            # 단어(구) 한 개
MAX_MEANING_LEN = 200        # 단어 뜻
MAX_PRONUNCIATION_LEN = 80   # 발음 표기
MAX_SENTENCE_LEN = 500       # 회화 문장 · 예문 · 대화 메시지 한 개
MAX_ANSWER_LEN = 3000        # 오픽 답변
MAX_TOPIC_LEN = 40           # 주제 이름 (단어 추천 · 오픽 · 프리토킹)
MAX_QUESTION_LEN = 1000      # 문제 · 질문 본문
MAX_CHOICE_LEN = 200         # Part 5 보기 한 개
MAX_EXPLANATION_LEN = 2000   # Part 5 해설

WORDS_GOAL = 5               # 추천 단어 개수
SENTENCES_GOAL = 3           # 회화 모드 하루 문장 목표
TEST_SECONDS_PER_Q = 24      # 모의고사 문제당 제한 시간 — 실제 Part 5 권장 풀이 속도에 맞춤


def uid():
    """지금 로그인한 사용자의 id. (auth.guard 가 요청마다 g.user 를 채운다.)"""
    return g.user["id"]


def bad_request(message):
    return jsonify({"error": message}), 400


def to_int(value):
    """정수로 바꾼다. 바꿀 수 없으면 None."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def server_error(message):
    """예상 못 한 오류의 응답. 자세한 내용은 서버 로그에만 남기고 화면에는 짧은 안내만 보낸다.

    (예외 문구를 그대로 내려보내면 파일 경로·SQL·외부 API 응답이 사용자에게 보인다.)
    except 블록 안에서만 부른다.
    """
    current_app.logger.exception("%s (%s %s)", message, request.method, request.path)
    return jsonify({"error": f"{message}. 잠시 뒤 다시 시도해 주세요."}), 500


def ai_context():
    """화면에 'AI 연결 상태'를 보여 줄 때 쓰는 템플릿 값."""
    return {
        "using_real_ai": ai_feedback.is_using_real_ai(),
        "provider_label": ai_feedback.current_provider_label(),
    }


# ---------------------------------------------------------------------------
# AI 호출 제한 (worker 별 메모리) — 한 사람이 1분에 AI_CALLS_PER_MINUTE 번까지.
# AI 키는 운영자 것 하나를 모두가 같이 쓰므로, 한 계정이 반복 호출로 한도·요금을 다 쓰지 못하게 막는다.
# ---------------------------------------------------------------------------
_AI_CALLS = {}
AI_WINDOW = 60
AI_MAX_CALLS = int(os.getenv("AI_CALLS_PER_MINUTE", "20") or 20)


def ai_limit_response():
    """AI 를 부르기 직전에 확인한다. 한도를 넘었으면 429 응답을, 아니면 None 을 돌려준다.

    AI 키가 없을 때(규칙기반 모드)는 비용이 들지 않으므로 세지 않는다.
    """
    if not ai_feedback.is_using_real_ai():
        return None
    now = time.time()
    calls = [t for t in _AI_CALLS.get(uid(), []) if now - t < AI_WINDOW]
    if len(calls) >= AI_MAX_CALLS:
        _AI_CALLS[uid()] = calls
        resp = jsonify({"error": "AI 요청이 너무 잦아요. 1분쯤 뒤에 다시 시도해 주세요."})
        resp.headers["Retry-After"] = str(AI_WINDOW)
        return resp, 429
    calls.append(now)
    _AI_CALLS[uid()] = calls
    return None


def ai_limited(view):
    """AI 를 부르는 API 에 붙이는 데코레이터 — 한도를 넘으면 본문을 실행하지 않고 429 를 돌려준다."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        limited = ai_limit_response()
        if limited:
            return limited
        return view(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# CSRF — 화면의 폼(POST)은 세션에 넣어 둔 토큰을 같이 보내야 받는다
# ---------------------------------------------------------------------------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def check_csrf():
    sent = request.form.get("csrf", "")
    if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
        abort(400)
