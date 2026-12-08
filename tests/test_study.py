"""계정 · 사용자별 데이터 분리 · 콘텐츠 · 학습 흐름(SRS, 오늘 할 일, 모의고사) 테스트."""

import os
import re
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import ai_feedback
import app as app_module
import content
import db
from routes import auth, common
from scripts import validate_content

HASH = auth.hash_password("password123")


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("APP_PASSWORD", raising=False)
    monkeypatch.delenv("INVITE_CODE", raising=False)
    monkeypatch.delenv("OWNER_USERNAME", raising=False)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    auth._LOGIN_FAILS.clear()
    db.init_db()
    app_module.app.config["TESTING"] = True


def anon():
    return app_module.app.test_client()


def as_user(name="amy"):
    c = anon()
    uid = db.create_user(name, HASH)
    with c.session_transaction() as s:
        s["uid"] = uid
    return c, uid


def csrf(client, path):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


# ----- 계정 -----
def test_pages_require_login():
    c = anon()
    res = c.get("/toeic")
    assert res.status_code == 302 and "/login" in res.headers["Location"]
    assert c.get("/api/quiz").status_code == 401
    assert c.get("/healthz").status_code == 200
    assert c.get("/login").status_code == 200


def test_signup_login_logout_flow():
    c = anon()
    token = csrf(c, "/signup")
    res = c.post("/signup", data={"csrf": token, "username": "minji", "password": "goodpass1",
                                  "password2": "goodpass1"})
    assert res.status_code == 302
    assert c.get("/").status_code == 200
    assert "minji" in c.get("/").get_data(as_text=True)

    c.post("/logout", data={"csrf": csrf(c, "/account")})
    assert c.get("/").status_code == 302

    token = csrf(c, "/login")
    bad = c.post("/login", data={"csrf": token, "username": "minji", "password": "nope-nope"})
    assert bad.status_code == 400
    ok = c.post("/login", data={"csrf": token, "username": "MINJI", "password": "goodpass1", "next": "/toeic"})
    assert ok.status_code == 302 and ok.headers["Location"].endswith("/toeic")


def test_login_next_cannot_leave_site():
    db.create_user("amy", HASH)
    c = anon()
    token = csrf(c, "/login")
    res = c.post("/login", data={"csrf": token, "username": "amy", "password": "password123",
                                 "next": "https://evil.example/"})
    assert res.headers["Location"].endswith("/")
    assert "evil" not in res.headers["Location"]


def test_signup_validation():
    c = anon()
    token = csrf(c, "/signup")
    short = c.post("/signup", data={"csrf": token, "username": "a", "password": "goodpass1", "password2": "goodpass1"})
    assert short.status_code == 400
    weak = c.post("/signup", data={"csrf": token, "username": "amy", "password": "short", "password2": "short"})
    assert weak.status_code == 400
    mismatch = c.post("/signup", data={"csrf": token, "username": "amy", "password": "goodpass1", "password2": "goodpass2"})
    assert mismatch.status_code == 400
    db.create_user("taken", HASH)
    dup = c.post("/signup", data={"csrf": token, "username": "TAKEN", "password": "goodpass1", "password2": "goodpass1"})
    assert dup.status_code == 400
    assert db.count_users() == 1


def test_signup_requires_invite_code(monkeypatch):
    monkeypatch.setenv("INVITE_CODE", "study-2026")
    c = anon()
    token = csrf(c, "/signup")
    form = {"csrf": token, "username": "amy", "password": "goodpass1", "password2": "goodpass1"}
    assert c.post("/signup", data={**form, "invite": "wrong"}).status_code == 400
    assert c.post("/signup", data={**form, "invite": "study-2026"}).status_code == 302


def test_form_post_without_csrf_is_rejected():
    c = anon()
    assert c.post("/login", data={"username": "x", "password": "y"}).status_code == 400


def test_api_post_must_be_json():
    c, _ = as_user()
    assert c.post("/api/vocab/daily", data="x", content_type="text/plain").status_code == 415


def test_login_rate_limit():
    db.create_user("amy", HASH)
    c = anon()
    token = csrf(c, "/login")
    for _ in range(auth.LOGIN_MAX_FAILS):
        c.post("/login", data={"csrf": token, "username": "amy", "password": "wrong-pass"})
    res = c.post("/login", data={"csrf": token, "username": "amy", "password": "password123"})
    assert res.status_code == 400
    assert "너무 많아요" in res.get_data(as_text=True)


def test_login_rate_limit_ignores_spoofed_forwarded_header():
    """프록시를 믿도록 설정하지 않았으면 X-Forwarded-For 를 바꿔도 실패 제한을 피할 수 없다."""
    db.create_user("amy", HASH)
    c = anon()
    token = csrf(c, "/login")
    for _ in range(auth.LOGIN_MAX_FAILS):
        c.post("/login", data={"csrf": token, "username": "amy", "password": "wrong-pass"})
    res = c.post("/login", data={"csrf": token, "username": "amy", "password": "password123"},
                 headers={"X-Forwarded-For": "203.0.113.9"})
    assert res.status_code == 400
    assert "너무 많아요" in res.get_data(as_text=True)


def test_expired_login_failures_are_forgotten(monkeypatch):
    db.create_user("amy", HASH)
    c = anon()
    token = csrf(c, "/login")
    c.post("/login", data={"csrf": token, "username": "amy", "password": "wrong-pass"})
    assert auth._LOGIN_FAILS
    real = auth.time.time
    monkeypatch.setattr(auth.time, "time", lambda: real() + auth.LOGIN_WINDOW + 1)
    c.get("/login")
    c.post("/login", data={"csrf": token, "username": "amy", "password": "password123"})
    assert not auth._LOGIN_FAILS


def test_account_goals_and_password():
    c, uid = as_user()
    token = csrf(c, "/account")
    res = c.post("/account", data={"csrf": token, "action": "goals", "goal_words": "5", "goal_p5": "20",
                                   "goal_opic": "2", "target_level": "900"})
    assert res.status_code == 302
    u = db.get_user(uid)
    assert (u["goal_words"], u["goal_p5"], u["goal_opic"], u["target_level"]) == (5, 20, 2, "900")
    bad = c.post("/account", data={"csrf": token, "action": "goals", "goal_words": "999", "goal_p5": "1",
                                   "goal_opic": "1", "target_level": "800"})
    assert bad.status_code == 400
    wrong = c.post("/account", data={"csrf": token, "action": "password", "current": "nope",
                                     "new": "newpass99", "new2": "newpass99"})
    assert wrong.status_code == 400
    ok = c.post("/account", data={"csrf": token, "action": "password", "current": "password123",
                                  "new": "newpass99", "new2": "newpass99"})
    assert ok.status_code == 302
    assert auth.check_password_hash(db.get_user(uid)["password_hash"], "newpass99")


# ----- 사용자별 데이터 분리 -----
def test_users_do_not_see_each_others_data():
    a, _ = as_user("amy")
    b, _ = as_user("ben")
    wid = a.post("/api/word", json={"word": "invoice", "meaning": "송장"}).get_json()["id"]
    a.post("/api/sentence", json={"sentence": "i like coffee"})

    assert len(a.get("/api/quiz").get_json()["words"]) == 1
    assert b.get("/api/quiz").get_json()["words"] == []
    assert b.get("/api/review?kind=sentences").get_json()["cards"] == []
    assert b.delete(f"/api/word/{wid}").status_code == 404
    assert b.post("/api/quiz/answer", json={"id": wid, "correct": True}).status_code == 404
    # 같은 단어를 다른 사람은 따로 저장할 수 있다
    assert b.post("/api/word", json={"word": "invoice", "meaning": "송장"}).status_code == 200
    assert db.get_stats(uid=2)["total_sentences"] == 0


def test_legacy_rows_go_to_first_account(tmp_path, monkeypatch):
    """계정 도입 전 DB 의 기록은 첫 계정이 이어받는다."""
    old = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(old))
    conn.execute("CREATE TABLE words (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,"
                 " date TEXT NOT NULL, word TEXT NOT NULL, meaning TEXT NOT NULL,"
                 " pronunciation TEXT NOT NULL DEFAULT '', example TEXT NOT NULL DEFAULT '',"
                 " example_kr TEXT NOT NULL DEFAULT '', box INTEGER NOT NULL DEFAULT 1,"
                 " next_review TEXT NOT NULL DEFAULT '')")
    conn.execute("INSERT INTO words (created_at, date, word, meaning, box, next_review)"
                 " VALUES ('2026-01-01T09:00:00', '2026-01-01', 'legacy', '옛날', 3, '2026-01-08')")
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "DB_PATH", str(old))
    db.init_db()
    db.init_db()  # 두 번 돌려도 안전

    assert db.has_legacy_data()
    first = db.create_user("owner", HASH)
    second = db.create_user("friend", HASH)
    assert first == 1
    assert db.get_stats(uid=first)["total_words"] == 1
    assert db.get_stats(uid=second)["total_words"] == 0
    # Leitner 박스 3 → SM-2 간격 7일로 옮겨졌다
    w = db.get_due_words(uid=first)[0]
    assert w["interval"] == 7 and w["reps"] == 2


def test_owner_username_reserves_legacy_data():
    db.add_word("legacy", "옛날", uid=1)
    friend = db.create_user("friend", HASH, owner_username="seungwon")
    owner = db.create_user("seungwon", HASH, owner_username="seungwon")
    assert friend == 2 and owner == 1
    assert db.get_stats(uid=owner)["total_words"] == 1


# ----- 콘텐츠 -----
def test_content_files_are_valid():
    report = validate_content.validate_all()
    for name, (errors, _warnings, size) in report.items():
        assert errors == [], f"{name}: {errors[:3]}"
        assert size > 0
    assert len(content.vocab()) >= 300
    assert len(content.part5()) >= 150
    assert {q["category"] for q in content.part5()} == set(content.P5_CATEGORIES)
    assert sum(len(t["questions"]) for t in content.opic_topics()) >= 60


def test_validator_catches_bad_questions():
    bad = {"questions": [{"id": "x", "question": "No blank here.", "choices": ["a", "a", "b"], "answer": 5,
                          "category": "품사", "level": "easy", "explanation": "짧음"}]}
    errors, _ = validate_content.validate_part5(bad)
    joined = " ".join(errors)
    assert "빈칸" in joined and "보기는 4개" in joined and "answer" in joined


# ----- 학습 흐름 -----
def test_sm2_intervals_grow_and_reset():
    ease, interval, reps = 2.5, 0, 0
    seen = []
    for _ in range(4):
        ease, interval, reps = db.sm2(ease, interval, reps, 4)
        seen.append(interval)
    assert seen[:2] == [1, 3] and seen[2] > 3 and seen[3] > seen[2]
    ease2, interval2, reps2 = db.sm2(ease, interval, reps, 0)
    assert interval2 == 0 and reps2 == 0 and ease2 < ease


def test_daily_vocab_adds_unseen_bank_words():
    c, uid = as_user()
    data = c.post("/api/vocab/daily", json={"level": "600", "count": 5}).get_json()
    assert len(data["added"]) == 5
    assert data["progress"]["learned"] == 5
    again = c.post("/api/vocab/daily", json={"level": "600", "count": 5}).get_json()
    assert not {w["word"] for w in data["added"]} & {w["word"] for w in again["added"]}
    rec = c.post("/api/toeic/words", json={"level": "600"}).get_json()
    mine = {w["word"] for w in data["added"] + again["added"]}
    assert rec["words"] and not mine & {w["word"] for w in rec["words"]}
    assert c.post("/api/vocab/daily", json={"count": 0}).status_code == 400
    # 은행 단어는 품사도 저장되고, 퀴즈 보기도 4개
    quiz = c.get("/api/quiz").get_json()["words"]
    assert quiz[0]["pos"] and len(set(x.lower() for x in quiz[0]["choices"])) == 4


def test_part5_filter_and_wrong_answer_goes_to_review():
    c, uid = as_user()
    q = c.post("/api/toeic/question", json={"category": "전치사", "level": "easy"}).get_json()
    assert q["category"] == "전치사" and q["level"] == "easy" and q["id"]
    assert c.post("/api/toeic/question", json={"category": "없는유형"}).status_code == 400

    wrong = (q["answer"] + 1) % 4
    # 클라이언트가 정답을 속여 보내도 은행 문제는 서버 정답으로 채점한다
    res = c.post("/api/toeic/answer", json={"id": q["id"], "my_answer": wrong, "correct_answer": wrong}).get_json()
    assert res["is_correct"] is False and res["due_p5"] == 1

    due = c.get("/api/toeic/review").get_json()["questions"]
    assert [d["id"] for d in due] == [q["id"]]
    res = c.post("/api/toeic/answer", json={"id": q["id"], "my_answer": q["answer"], "source": "review"}).get_json()
    assert res["is_correct"] is True and res["due_p5"] == 0

    weak = db.get_weakness(uid=uid)
    prep = next(x for x in weak["categories"] if x["category"] == "전치사")
    assert prep["total"] == 2 and prep["correct"] == 1 and prep["rate"] == 50


def test_part5_prefers_unsolved_questions():
    c, _ = as_user()
    seen = set()
    for _ in range(5):
        q = c.post("/api/toeic/question", json={"category": "비교"}).get_json()
        assert q["id"] not in seen
        seen.add(q["id"])
        c.post("/api/toeic/answer", json={"id": q["id"], "my_answer": q["answer"]})


def test_mock_test_hides_answers_and_grades():
    c, uid = as_user()
    data = c.get("/api/toeic/test?count=10").get_json()
    qs = data["questions"]
    assert len(qs) == 10 and data["limit_sec"] == 10 * common.TEST_SECONDS_PER_Q
    assert all("answer" not in q and "explanation" not in q for q in qs)
    assert len({q["category"] for q in qs}) == 10  # 유형이 고르게 섞인다

    bank = content.part5_by_id()
    answers = [{"id": q["id"], "choice": bank[q["id"]]["answer"]} for q in qs[:7]]
    answers += [{"id": q["id"], "choice": None} for q in qs[7:]]
    res = c.post("/api/toeic/test", json={"answers": answers, "seconds": 123}).get_json()
    assert res["total"] == 10 and res["correct"] == 7
    assert all("explanation" in r for r in res["results"])
    assert db.count_due_p5(uid=uid) == 3          # 안 푼 문제는 오답 복습으로
    assert db.get_mock_tests(uid=uid)[0]["correct"] == 7
    assert c.get("/api/toeic/test?count=7").status_code == 400
    assert c.post("/api/toeic/test", json={"answers": [{"id": "nope", "choice": 0}]}).status_code == 400
    assert c.get("/toeic/test").status_code == 200


def _row_counts(uid):
    conn = sqlite3.connect(db.DB_PATH)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE user_id=?", (uid,)).fetchone()[0]
                for t in ("toeic_quiz_log", "p5_srs", "mock_tests")}
    finally:
        conn.close()


def _mock_quizzes(n=3):
    """모의고사 저장용 풀이 n개 — 모두 틀린 답이라 풀이 기록과 오답 복습 일정이 같이 생긴다."""
    return [{"question": q["question"], "choices": q["choices"], "my_answer": (q["answer"] + 1) % 4,
             "correct_answer": q["answer"], "explanation": q["explanation"], "is_correct": False,
             "qid": q["id"], "category": q["category"]} for q in content.part5()[:n]]


def test_save_mock_test_writes_everything_together():
    _, uid = as_user()
    test_id = db.save_mock_test(_mock_quizzes(3), 60, 72, {"전치사": [3, 0]}, uid=uid)
    assert test_id > 0
    assert _row_counts(uid) == {"toeic_quiz_log": 3, "p5_srs": 3, "mock_tests": 1}
    saved = db.get_mock_tests(uid=uid)[0]
    assert saved["total"] == 3 and saved["correct"] == 0 and saved["detail"] == {"전치사": [3, 0]}


def test_save_mock_test_failure_midway_leaves_nothing(monkeypatch):
    """세 번째 문제를 쓰다가 실패하면 앞의 두 문제 기록도 남지 않는다."""
    _, uid = as_user()
    real = db._update_p5_srs
    calls = []

    def fail_on_third(conn, *args):
        calls.append(1)
        if len(calls) == 3:
            raise RuntimeError("disk full")
        return real(conn, *args)

    monkeypatch.setattr(db, "_update_p5_srs", fail_on_third)
    with pytest.raises(RuntimeError):
        db.save_mock_test(_mock_quizzes(4), 60, 96, {}, uid=uid)
    assert len(calls) == 3
    assert _row_counts(uid) == {"toeic_quiz_log": 0, "p5_srs": 0, "mock_tests": 0}


def test_mock_test_api_failure_midway_leaves_nothing(monkeypatch):
    """요청 안(요청 하나가 커넥션 하나를 같이 쓸 때)에서도 결과 저장이 실패하면 풀이 기록이 남지 않는다."""
    c, uid = as_user()
    qs = c.get("/api/toeic/test?count=10").get_json()["questions"]

    def boom(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(db, "_insert_mock_test", boom)
    with pytest.raises(RuntimeError):  # 테스트 모드에서는 처리 안 된 예외가 그대로 올라온다 (운영에서는 500)
        c.post("/api/toeic/test", json={"answers": [{"id": q["id"], "choice": None} for q in qs]})
    assert _row_counts(uid) == {"toeic_quiz_log": 0, "p5_srs": 0, "mock_tests": 0}


def test_one_request_uses_one_db_connection(monkeypatch):
    c, _ = as_user()
    real = db._connect
    opened = []

    def counting_connect():
        opened.append(1)
        return real()

    monkeypatch.setattr(db, "_connect", counting_connect)
    assert c.get("/").status_code == 200       # 홈 화면은 조회 함수를 열 개 넘게 부른다
    assert len(opened) == 1
    # 요청 밖에서는 예전처럼 호출마다 열고 닫는다
    db.count_due_words(uid=1)
    db.count_due_words(uid=1)
    assert len(opened) == 3


def test_opic_bank_question_has_guide_and_sample_answer():
    c, uid = as_user()
    q = c.post("/api/opic/question", json={"topic": "집"}).get_json()
    assert q["id"].startswith("home-") and q["template"] and q["expressions"] and q["tip"]
    q2 = c.post("/api/opic/question", json={"topic": "집", "recent": [q["id"]]}).get_json()
    assert q2["id"] != q["id"]
    t = content.opic_topic("집")
    res = c.post("/api/opic/answer", json={"topic": "집", "question": t["questions"][0]["q"],
                                           "answer": "I live in an apartment with my family."}).get_json()
    assert res["model_answer"] == t["sample"]
    assert res["word_count"] == 8


def test_today_plan_tracks_progress_and_streak():
    c, uid = as_user()
    plan = db.get_today_plan(uid=uid)
    assert plan["percent"] == 0 and not plan["complete"]
    c.post("/api/vocab/daily", json={"count": 10})
    words = c.get("/api/quiz").get_json()["words"]
    for w in words:
        c.post("/api/quiz/answer", json={"id": w["id"], "correct": True})
    plan = {it["key"]: it for it in db.get_today_plan(uid=uid)["items"]}
    assert plan["words"]["complete"] and plan["review"]["complete"] and plan["review"]["done"] == 10
    assert not plan["p5"]["complete"]
    assert db.get_stats(uid=uid)["streak"] == 1
    html = c.get("/").get_data(as_text=True)
    assert "오늘 할 일" in html and "plan-row complete" in html


def test_quiz_grade_validation():
    c, _ = as_user()
    wid = c.post("/api/word", json={"word": "apple", "meaning": "사과"}).get_json()["id"]
    assert c.post("/api/quiz/answer", json={"id": wid, "grade": 2}).status_code == 400
    res = c.post("/api/quiz/answer", json={"id": wid, "correct": True, "grade": 5}).get_json()
    assert res["interval"] == 1 and res["due_count"] == 0


@pytest.mark.parametrize("path", ["/", "/toeic", "/toeic?review=1", "/toeic?cat=%EC%96%B4%ED%9C%98",
                                  "/toeic/test", "/opic", "/history", "/account", "/quiz", "/vocab"])
def test_pages_render_with_data(path):
    c, _ = as_user()
    c.post("/api/vocab/daily", json={"count": 3})
    q = c.post("/api/toeic/question", json={}).get_json()
    c.post("/api/toeic/answer", json={"id": q["id"], "my_answer": (q["answer"] + 1) % 4})
    assert c.get(path).status_code == 200


def test_secret_key_is_persisted_when_env_missing(monkeypatch, tmp_path):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "k.db"))
    first = app_module._secret_key()
    assert len(first) >= 32 and first == app_module._secret_key()
    assert (tmp_path / ".secret_key").exists()


# ----- 오픽 질문 간격 반복 (다시 말해 볼 질문) -----
def _fixed_score(monkeypatch, score):
    monkeypatch.setattr(ai_feedback, "opic_feedback",
                        lambda q, a: {"corrected": a, "feedback": "ok", "model_answer": "", "score": score})


def _make_opic_due(uid, days_ago=1):
    """복습 예정일과 답한 날을 과거로 옮겨 '오늘 다시 말해 볼 질문'으로 만든다."""
    past = (db.datetime.now().date() - db.timedelta(days=days_ago)).strftime("%Y-%m-%d")
    with db.get_conn() as conn:
        conn.execute("UPDATE opic_srs SET next_review=?, answered_on=? WHERE user_id=?", (past, past, uid))


def _opic_row(uid):
    with db.get_conn() as conn:
        return dict(conn.execute("SELECT * FROM opic_srs WHERE user_id=?", (uid,)).fetchone())


def test_opic_score_maps_to_grade():
    assert [db.opic_grade_for(s) for s in (0, 59, 60, 79, 80, 89, 90, 100)] == [0, 0, 3, 3, 4, 4, 5, 5]


def test_opic_answer_is_scheduled_and_comes_back_when_due(monkeypatch):
    c, uid = as_user()
    _fixed_score(monkeypatch, 85)
    q = content.opic_topic("집")["questions"][1]
    res = c.post("/api/opic/answer", json={"topic": "집", "question": q["q"], "answer": "I live in a flat."}).get_json()
    assert res["review"]["interval"] == 1 and res["review"]["days"] == 1 and res["due_count"] == 0
    row = _opic_row(uid)
    assert row["qkey"] == q["id"] and row["reps"] == 1 and row["last_score"] == 85

    # 아직 예정일 전: 오늘 할 일에서는 '할 것 없음'
    plan = {it["key"]: it for it in db.get_today_plan(uid=uid)["items"]}
    assert plan["opic_review"]["goal"] == 0 and plan["opic_review"]["complete"]
    assert c.get("/api/opic/due").get_json() == {"items": [], "count": 0}
    assert "plan-row idle" in c.get("/").get_data(as_text=True)

    # 예정일이 되면 홈과 오픽 화면에 나온다
    _make_opic_due(uid)
    due = c.get("/api/opic/due").get_json()
    assert due["count"] == 1
    item = due["items"][0]
    assert item["question"] == q["q"] and item["question_kr"] == q["q_kr"] and item["topic"] == "집"
    assert item["days_ago"] == 1 and item["guide"]["template"]
    plan = {it["key"]: it for it in db.get_today_plan(uid=uid)["items"]}
    assert plan["opic_review"]["remaining"] == 1 and not plan["opic_review"]["complete"]
    home = c.get("/").get_data(as_text=True)
    assert "오픽 다시 말하기" in home and "/opic#review" in home
    assert "다시 말해 볼 질문" in c.get("/opic").get_data(as_text=True)

    # 다시 답하면 간격이 1일 → 3일로 늘고, 오늘 할 일에서 끝난 것으로 센다
    res = c.post("/api/opic/answer", json={"topic": "집", "question": q["q"], "answer": "I live in a flat."}).get_json()
    assert res["review"]["interval"] == 3 and res["review"]["was_due"] and res["due_count"] == 0
    plan = {it["key"]: it for it in db.get_today_plan(uid=uid)["items"]}
    assert plan["opic_review"]["done"] == 1 and plan["opic_review"]["complete"]
    expected = (db.datetime.now().date() + db.timedelta(days=3)).strftime("%Y-%m-%d")
    assert _opic_row(uid)["next_review"] == expected


def test_opic_same_day_repeats_do_not_stack_and_rating_overrides(monkeypatch):
    c, uid = as_user()
    _fixed_score(monkeypatch, 85)
    q = content.opic_topic("집")["questions"][0]["q"]
    body = {"topic": "집", "question": q, "answer": "I live in a flat."}
    for _ in range(3):
        res = c.post("/api/opic/answer", json=body).get_json()
    assert res["review"]["interval"] == 1 and _opic_row(uid)["reps"] == 1      # 하루에 한 번만 자란다

    _make_opic_due(uid)
    assert c.post("/api/opic/answer", json=body).get_json()["review"]["interval"] == 3
    # 직접 '어려웠어요'를 고르면 처음부터: 내일 다시
    res = c.post("/api/opic/review", json={"topic": "집", "question": q, "grade": 0}).get_json()
    assert res["review"]["interval"] == 0 and res["review"]["days"] == 1
    row = _opic_row(uid)
    assert row["reps"] == 0 and row["lapses"] == 1
    assert row["next_review"] == (db.datetime.now().date() + db.timedelta(days=1)).strftime("%Y-%m-%d")
    # 다시 '쉬웠어요'로 바꾸면 틀린 횟수도 되돌아간다
    res = c.post("/api/opic/review", json={"topic": "집", "question": q, "grade": 5}).get_json()
    assert res["review"]["interval"] == 3 and _opic_row(uid)["lapses"] == 0
    assert db.count_reviewed_opic_today(uid=uid) == 1


def test_opic_low_score_comes_back_tomorrow_and_resets(monkeypatch):
    c, uid = as_user()
    q = content.opic_topic("집")["questions"][0]["q"]
    body = {"topic": "집", "question": q, "answer": "I live in a flat."}
    _fixed_score(monkeypatch, 95)
    c.post("/api/opic/answer", json=body)
    _make_opic_due(uid)
    c.post("/api/opic/answer", json=body)
    _make_opic_due(uid)
    assert c.post("/api/opic/answer", json=body).get_json()["review"]["interval"] > 3
    _make_opic_due(uid)
    _fixed_score(monkeypatch, 40)
    res = c.post("/api/opic/answer", json=body).get_json()
    assert res["review"]["grade"] == 0 and res["review"]["days"] == 1 and res["due_count"] == 0
    assert _opic_row(uid)["reps"] == 0


def test_opic_review_validation_and_user_separation(monkeypatch):
    amy, amy_id = as_user("amy")
    bob, bob_id = as_user("bob")
    _fixed_score(monkeypatch, 85)
    q = content.opic_topic("집")["questions"][0]["q"]
    amy.post("/api/opic/answer", json={"topic": "집", "question": q, "answer": "I live in a flat."})
    _make_opic_due(amy_id)
    assert amy.get("/api/opic/due").get_json()["count"] == 1
    assert bob.get("/api/opic/due").get_json()["count"] == 0
    assert db.count_due_opic(uid=bob_id) == 0
    # 답한 적 없는 질문은 평가할 수 없다
    assert bob.post("/api/opic/review", json={"question": q, "grade": 4}).status_code == 404
    assert amy.post("/api/opic/review", json={"question": q, "grade": 2}).status_code == 400
    assert amy.post("/api/opic/review", json={"grade": 4}).status_code == 400
    assert anon().get("/api/opic/due").status_code == 401
    # AI 가 만든(은행에 없는) 질문도 일정에 들어간다
    amy.post("/api/opic/answer", json={"topic": "여행", "question": "Tell me about a trip.", "answer": "I went."})
    with db.get_conn() as conn:
        keys = [r[0] for r in conn.execute("SELECT qkey FROM opic_srs WHERE user_id=? ORDER BY qkey", (amy_id,))]
    assert len(keys) == 2 and any(k.startswith("h:") for k in keys)


def test_existing_opic_answers_are_backfilled_once(tmp_path, monkeypatch):
    """opic_srs 가 없던 DB: 답변 기록은 그대로 두고 복습 일정만 새로 만든다 (하루 3개씩 나눠서)."""
    path = str(tmp_path / "old.db")
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    uid = db.create_user("amy", HASH)
    for i in range(7):
        db.add_opic_answer("집", f"Question {i}?", "answer", score=50 + i * 5, uid=uid)
    db.add_opic_answer("집", "Question 0?", "second answer", score=95, uid=uid)   # 같은 질문은 마지막 답변 기준
    with db.get_conn() as conn:
        conn.execute("DROP TABLE opic_srs")

    db.init_db()
    today = db.datetime.now().date()
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM opic_answers").fetchone()[0] == 8
        rows = conn.execute("SELECT question, next_review, last_score FROM opic_srs WHERE user_id=? "
                            "ORDER BY next_review, last_score", (uid,)).fetchall()
    assert len(rows) == 7
    days = [(db.datetime.strptime(r["next_review"], "%Y-%m-%d").date() - today).days for r in rows]
    assert days == [0, 0, 0, 1, 1, 1, 2]
    assert rows[0]["last_score"] == 55 and rows[-1]["question"] == "Question 0?" and rows[-1]["last_score"] == 95
    assert db.count_due_opic(uid=uid) == 3

    db.init_db()                                   # 다시 켜도 일정이 바뀌거나 겹치지 않는다
    assert db.count_due_opic(uid=uid) == 3
    with db.get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM opic_srs").fetchone()[0] == 7


def test_password_change_logs_out_other_devices():
    """비밀번호를 바꾸면 그 기기는 그대로, 다른 기기에 남아 있던 로그인은 끊긴다."""
    db.create_user("amy", HASH)
    here, there = anon(), anon()
    for c in (here, there):
        c.post("/login", data={"csrf": csrf(c, "/login"), "username": "amy", "password": "password123"})
        assert c.get("/account").status_code == 200

    res = here.post("/account", data={"csrf": csrf(here, "/account"), "action": "password",
                                      "current": "password123", "new": "newpass456", "new2": "newpass456"})
    assert res.status_code == 302
    assert here.get("/account").status_code == 200
    gone = there.get("/account")
    assert gone.status_code == 302 and "/login" in gone.headers["Location"]
    assert there.get("/api/quiz").status_code == 401
