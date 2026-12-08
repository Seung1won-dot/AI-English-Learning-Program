"""운영 관점 테스트 — 상태 확인, 오류 응답, 보안 헤더, AI 호출 제한, AI 실패 처리."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import ai_feedback
import db
import app as app_module


TEST_HASH = app_module.hash_password("password123")


@pytest.fixture(autouse=True)
def mock_env(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(app_module, "_AI_CALLS", {})
    db.init_db()


@pytest.fixture
def client():
    app_module.app.config["TESTING"] = True
    c = app_module.app.test_client()
    uid = db.create_user("tester", TEST_HASH)
    with c.session_transaction() as s:
        s["uid"] = uid
    return c


def _boom(*args, **kwargs):
    raise RuntimeError("secret detail: /srv/app/learning.db")


# ----- 상태 확인 -----
def test_healthz_ok_without_login():
    res = app_module.app.test_client().get("/healthz")
    assert res.status_code == 200
    assert res.get_json() == {"ok": True}


def test_healthz_reports_db_failure(monkeypatch):
    monkeypatch.setattr(db, "ping", _boom)
    res = app_module.app.test_client().get("/healthz")
    assert res.status_code == 503
    assert res.get_json() == {"ok": False}


# ----- 오류 응답 -----
def test_server_error_hides_exception_detail(client, monkeypatch):
    monkeypatch.setattr(db, "pull_wordbook", _boom)
    res = client.post("/api/wordbook/pull", json={"count": 3})
    assert res.status_code == 500
    body = res.get_data(as_text=True)
    assert "secret detail" not in body
    assert "learning.db" not in body
    assert "다시 시도" in res.get_json()["error"]


# ----- 보안 헤더 -----
def test_security_headers_on_pages_and_api(client):
    for path in ("/", "/healthz"):
        res = client.get(path)
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        assert res.headers["X-Frame-Options"] == "DENY"
        assert res.headers["Referrer-Policy"] == "same-origin"


# ----- 비밀번호 길이 안내 -----
def test_signup_too_long_password_message():
    c = app_module.app.test_client()
    c.get("/signup")
    with c.session_transaction() as s:
        token = s["csrf"]
    long_pw = "a" * (app_module.MAX_PASSWORD + 1)
    res = c.post("/signup", data={"csrf": token, "username": "longpw", "password": long_pw, "confirm": long_pw})
    assert f"{app_module.MAX_PASSWORD}자 이하" in res.get_data(as_text=True)
    assert db.get_user_by_name("longpw") is None


# ----- AI 호출 제한 -----
def test_ai_calls_not_limited_in_mock_mode(client, monkeypatch):
    monkeypatch.setattr(app_module, "AI_MAX_CALLS", 2)
    for _ in range(5):
        assert client.post("/api/sentence", json={"sentence": "I goes to school."}).status_code == 200


def test_ai_calls_limited_per_user_when_real_ai(client, monkeypatch):
    monkeypatch.setattr(app_module, "AI_MAX_CALLS", 2)
    monkeypatch.setattr(ai_feedback, "is_using_real_ai", lambda: True)
    payload = {"sentence": "I goes to school."}
    assert client.post("/api/sentence", json=payload).status_code == 200
    assert client.post("/api/sentence", json=payload).status_code == 200
    res = client.post("/api/sentence", json=payload)
    assert res.status_code == 429
    assert res.headers["Retry-After"] == str(app_module.AI_WINDOW)

    # 다른 사람의 한도는 따로 센다
    other = app_module.app.test_client()
    other_uid = db.create_user("other", TEST_HASH)
    with other.session_transaction() as s:
        s["uid"] = other_uid
    assert other.post("/api/sentence", json=payload).status_code == 200


# ----- AI 실패 처리 -----
class _BrokenClient:
    """어떤 호출이든 실패하는 가짜 AI 클라이언트."""

    class chat:
        class completions:
            create = staticmethod(_boom)


def test_ai_failure_falls_back_and_is_logged(monkeypatch, caplog):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(ai_feedback, "_OPENAI_AVAILABLE", True)
    monkeypatch.setattr(ai_feedback, "_client", lambda api_key, base_url: _BrokenClient())
    with caplog.at_level("WARNING", logger="ai_feedback"):
        result = ai_feedback.get_feedback("I goes to school.")
    assert result["corrected"]
    assert "자동 점검" in result["feedback"]
    assert any("AI 호출 실패" in r.message for r in caplog.records)


def test_fallback_flag_is_read_once(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(ai_feedback, "_OPENAI_AVAILABLE", True)
    monkeypatch.setattr(ai_feedback, "_client", lambda api_key, base_url: _BrokenClient())
    words = ai_feedback.recommend_words(topic="여행", count=3)
    assert words
    assert ai_feedback.consume_fallback_flag() is True
    assert ai_feedback.consume_fallback_flag() is False
