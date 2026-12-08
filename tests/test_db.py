"""db.py 테스트 — 임시 DB 파일로 저장/조회/마이그레이션을 검증한다."""

import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import db

UID = 1  # db 함수는 누구의 기록인지 uid= 로 꼭 받는다. 이 파일의 기본 사용자.


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """테스트마다 새 임시 DB 를 쓴다 (실제 learning.db 를 건드리지 않음)."""
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()


def test_add_word_with_mode():
    wid = db.add_word("improve", "향상시키다", mode="toeic", uid=UID)
    assert wid > 0
    items = db.get_today_items(mode="toeic", uid=UID)
    assert len(items["words"]) == 1
    assert items["words"][0]["mode"] == "toeic"
    # 다른 모드로는 조회되지 않아야 한다
    assert db.get_today_items(mode="talk", uid=UID)["words"] == []


def test_add_word_default_mode_is_talk():
    db.add_word("hello", "안녕", uid=UID)
    assert db.get_today_items(uid=UID)["words"][0]["mode"] == "talk"


def test_invalid_mode_falls_back_to_talk():
    db.add_word("test", "시험", mode="hacked", uid=UID)
    assert db.get_today_items(uid=UID)["words"][0]["mode"] == "talk"


def test_vocab_mode_is_valid():
    db.add_word("memorize", "암기하다", mode="vocab", uid=UID)
    items = db.get_today_items(mode="vocab", uid=UID)
    assert len(items["words"]) == 1
    assert items["words"][0]["mode"] == "vocab"
    summary = db.get_today_mode_summary(uid=UID)
    assert summary["vocab"]["words"] == 1


def test_add_opic_answer():
    oid = db.add_opic_answer(
        topic="자기소개", question="Tell me about yourself.",
        answer="I am a student.", corrected="I am a student.",
        feedback="좋아요", model_answer="Hi, I'm ...", score=85, uid=UID,
    )
    assert oid > 0
    day = db.get_history(limit_days=5, uid=UID)[0]
    assert len(day["opic"]) == 1
    assert day["opic"][0]["score"] == 85


def test_add_toeic_quiz_choices_roundtrip():
    choices = ["quickly", "quick", "quicken", "quickness"]
    db.add_toeic_quiz(
        question="He finished the report ___.", choices=choices,
        my_answer=0, correct_answer=0, explanation="부사 자리", is_correct=True, uid=UID,
    )
    day = db.get_history(limit_days=5, uid=UID)[0]
    assert day["toeic"][0]["choices"] == choices
    assert day["toeic"][0]["is_correct"] == 1


def test_today_mode_summary():
    db.add_word("budget", "예산", mode="toeic", uid=UID)
    db.add_word("hello", "안녕", mode="talk", uid=UID)
    db.add_sentence("I like coffee", "I like coffee.", "좋아요", mode="talk", uid=UID)
    db.add_opic_answer("집", "Describe your home.", "My home is small.", uid=UID)
    summary = db.get_today_mode_summary(uid=UID)
    assert summary["toeic"]["words"] == 1
    assert summary["opic"]["answers"] == 1
    assert summary["talk"]["words"] == 1
    assert summary["talk"]["sentences"] == 1


def test_stats_include_new_tables():
    db.add_opic_answer("취미", "What do you do for fun?", "I play games.", uid=UID)
    stats = db.get_stats(uid=UID)
    assert stats["total_opic"] == 1
    assert stats["total_toeic"] == 0
    assert stats["total_days"] == 1
    assert stats["streak"] == 1


def test_find_word_case_insensitive():
    db.add_word("Improve", "향상시키다", uid=UID)
    found = db.find_word("improve", uid=UID)
    assert found is not None
    assert found["word"] == "Improve"
    assert db.find_word("nonexistent", uid=UID) is None


def test_delete_word():
    wid = db.add_word("typo", "오타", uid=UID)
    assert db.delete_word(wid, uid=UID) is True
    assert db.get_today_items(uid=UID)["words"] == []
    # 없는 id 는 False
    assert db.delete_word(9999, uid=UID) is False


def test_new_word_is_due_today():
    db.add_word("fresh", "신선한", uid=UID)
    due = db.get_due_words(uid=UID)
    assert len(due) == 1
    assert due[0]["word"] == "fresh"


def test_get_distractors_excludes_answer():
    for w, m in [("apple", "사과"), ("banana", "바나나"), ("cherry", "체리"),
                 ("grape", "포도"), ("melon", "멜론")]:
        db.add_word(w, m, uid=UID)
    target = db.get_due_words(uid=UID)[0]
    distractors = db.get_distractors(target["id"], count=3, uid=UID)
    assert len(distractors) == 3
    assert target["word"] not in distractors
    assert len(set(distractors)) == 3


def test_get_distractors_pads_when_few_words():
    db.add_word("alone", "혼자", uid=UID)
    target = db.get_due_words(uid=UID)[0]
    distractors = db.get_distractors(target["id"], count=3, uid=UID)
    # 저장 단어가 부족해도 내장 풀에서 보충해 3개를 채운다
    assert len(distractors) == 3
    assert "alone" not in distractors


def test_get_wrong_toeic_excludes_later_correct():
    db.add_toeic_quiz("Q1 ___.", ["a", "b", "c", "d"], my_answer=1,
                      correct_answer=0, explanation="", is_correct=False, uid=UID)
    db.add_toeic_quiz("Q2 ___.", ["a", "b", "c", "d"], my_answer=0,
                      correct_answer=0, explanation="", is_correct=True, uid=UID)
    wrong = db.get_wrong_toeic(uid=UID)
    assert len(wrong) == 1
    assert wrong[0]["question"] == "Q1 ___."
    assert wrong[0]["choices"] == ["a", "b", "c", "d"]

    # 같은 문제를 나중에 맞히면 오답 목록에서 빠진다
    db.add_toeic_quiz("Q1 ___.", ["a", "b", "c", "d"], my_answer=0,
                      correct_answer=0, explanation="", is_correct=True, uid=UID)
    assert db.get_wrong_toeic(uid=UID) == []


def test_wordbook_import_and_pull():
    n = db.import_wordbook([
        {"word": "abandon", "meaning": "포기하다", "example": "E1", "example_kr": "K1"},
        {"word": "ability", "meaning": "능력", "example": "E2", "example_kr": "K2"},
        {"word": "absence", "meaning": "결석", "example": "E3", "example_kr": "K3"},
    ])
    assert n == 3
    stats = db.wordbook_stats(uid=UID)
    assert stats == {"total": 3, "added": 0, "remaining": 3}

    pulled = db.pull_wordbook(2, uid=UID)
    assert len(pulled) == 2
    assert pulled[0]["word"] == "abandon"          # 단어장 순서대로
    assert db.wordbook_stats(uid=UID)["remaining"] == 1
    # words 테이블에 vocab 모드로 들어가고 바로 복습 대상이 된다
    assert len(db.get_today_items(mode="vocab", uid=UID)["words"]) == 2
    assert db.count_due_words(uid=UID) == 2

    pulled2 = db.pull_wordbook(10, uid=UID)                  # 남은 게 1개면 1개만
    assert len(pulled2) == 1
    assert db.wordbook_stats(uid=UID)["remaining"] == 0
    assert db.pull_wordbook(5, uid=UID) == []                # 다 소진되면 빈 목록


def test_wordbook_import_skips_duplicates():
    db.import_wordbook([{"word": "abandon", "meaning": "포기하다"}])
    n = db.import_wordbook([
        {"word": "Abandon", "meaning": "포기하다"},   # 대소문자만 다른 중복
        {"word": "ability", "meaning": "능력"},
    ])
    assert n == 1
    assert db.wordbook_stats(uid=UID)["total"] == 2


def test_wordbook_pull_skips_already_saved_word():
    """이미 words 에 저장된 단어는 건너뛰고 다음 단어를 채워서 가져온다."""
    db.add_word("abandon", "포기하다", uid=UID)
    db.import_wordbook([
        {"word": "abandon", "meaning": "포기하다"},
        {"word": "ability", "meaning": "능력"},
    ])
    pulled = db.pull_wordbook(2, uid=UID)
    assert [p["word"] for p in pulled] == ["ability"]
    assert db.wordbook_stats(uid=UID)["remaining"] == 0    # abandon 도 소진 처리


def test_migration_fills_empty_next_review(tmp_path, monkeypatch):
    """SRS 도입 전 데이터(next_review='')는 저장일로 정규화된다."""
    import sqlite3
    old = tmp_path / "srs.db"
    conn = sqlite3.connect(str(old))
    conn.execute(
        "CREATE TABLE words (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,"
        " date TEXT NOT NULL, word TEXT NOT NULL, meaning TEXT NOT NULL,"
        " pronunciation TEXT NOT NULL DEFAULT '', example TEXT NOT NULL DEFAULT '',"
        " example_kr TEXT NOT NULL DEFAULT '')"
    )
    conn.execute(
        "INSERT INTO words (created_at, date, word, meaning) VALUES ('2026-06-20T09:00:00', '2026-06-20', 'legacy', '옛날 단어')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DB_PATH", str(old))
    db.init_db()

    due = db.get_due_words(uid=UID)
    assert len(due) == 1
    assert due[0]["next_review"] == "2026-06-20"


def test_migration_preserves_existing_rows(tmp_path, monkeypatch):
    """mode 컬럼이 없던 옛 DB 에 init_db 를 다시 돌려도 기존 행이 talk 로 유지된다."""
    import sqlite3
    old = tmp_path / "old.db"
    conn = sqlite3.connect(str(old))
    conn.execute(
        "CREATE TABLE words (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,"
        " date TEXT NOT NULL, word TEXT NOT NULL, meaning TEXT NOT NULL,"
        " pronunciation TEXT NOT NULL DEFAULT '', example TEXT NOT NULL DEFAULT '',"
        " example_kr TEXT NOT NULL DEFAULT '')"
    )
    conn.execute(
        "INSERT INTO words (created_at, date, word, meaning) VALUES ('2026-01-01T09:00:00', '2026-01-01', 'legacy', '옛날 단어')"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(db, "DB_PATH", str(old))
    db.init_db()

    hist = db.get_history(uid=UID)
    assert hist[0]["words"][0]["word"] == "legacy"
    assert hist[0]["words"][0]["mode"] == "talk"


def test_week_activity_counts_today():
    db.add_word("improve", "향상시키다", mode="vocab", uid=UID)
    db.add_sentence("i go", "I go.", "좋아요", score=90, uid=UID)
    week = db.get_week_activity(uid=UID)
    assert len(week) == 7
    assert week[-1]["is_today"] and week[-1]["date"] == db.today_str()
    assert week[-1]["count"] == 2
    assert all(d["count"] == 0 for d in week[:-1])


def _history_one_day_at_a_time(limit_days, uid):
    """get_history 의 예전 방식(날짜마다 테이블을 따로 읽기) — 결과 비교용."""
    conn = sqlite3.connect(db.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        tables = ("words", "sentences", "opic_answers", "toeic_quiz_log")
        union = " UNION ".join(f"SELECT date FROM {t} WHERE user_id=:u" for t in tables)
        dates = [r["date"] for r in conn.execute(
            f"SELECT date FROM ({union}) ORDER BY date DESC LIMIT :n", {"u": uid, "n": limit_days})]
        out = []
        for d in dates:
            rows = {t: [dict(r) for r in conn.execute(
                f"SELECT * FROM {t} WHERE user_id=? AND date=? ORDER BY id ASC", (uid, d))] for t in tables}
            out.append({
                "date": d, "words": rows["words"], "sentences": rows["sentences"], "opic": rows["opic_answers"],
                "toeic": [{**r, "choices": json.loads(r["choices"])} for r in rows["toeic_quiz_log"]],
            })
        return out
    finally:
        conn.close()


def _set_date(table, row_id, date):
    conn = sqlite3.connect(db.DB_PATH)
    conn.execute(f"UPDATE {table} SET date=? WHERE id=?", (date, row_id))
    conn.commit()
    conn.close()


def test_history_matches_one_day_at_a_time_result():
    """한 번에 읽어 파이썬에서 날짜별로 묶은 결과가 날짜마다 따로 읽은 결과와 똑같아야 한다."""
    choices = ["a", "b", "c", "d"]
    # 날짜 4개에 테이블별 기록을 흩어 놓는다 (날짜마다 있는 테이블이 다르다)
    _set_date("words", db.add_word("alpha", "알파", mode="toeic", uid=UID), "2026-01-01")
    _set_date("words", db.add_word("beta", "베타", uid=UID), "2026-01-03")
    _set_date("words", db.add_word("gamma", "감마", uid=UID), "2026-01-03")
    _set_date("sentences", db.add_sentence("I go.", "I went.", "시제", "갔다", 70, uid=UID), "2026-01-02")
    _set_date("sentences", db.add_sentence("He go.", "He goes.", "수일치", "간다", 60, uid=UID), "2026-01-03")
    _set_date("opic_answers", db.add_opic_answer("집", "Describe your home.", "It is small.", score=65, uid=UID),
              "2026-01-02")
    _set_date("toeic_quiz_log", db.add_toeic_quiz("Q1 ___", choices, 0, 1, "해설", False, uid=UID), "2026-01-01")
    _set_date("toeic_quiz_log", db.add_toeic_quiz("Q2 ___", choices, 2, 2, "해설", True, uid=UID), "2026-01-04")
    # 다른 사용자의 기록은 섞이면 안 된다
    _set_date("words", db.add_word("other", "남의 단어", uid=2), "2026-01-03")
    db.add_sentence("Not mine.", "Not mine.", "", "", 90, uid=2)

    full = db.get_history(limit_days=60, uid=UID)
    assert [day["date"] for day in full] == ["2026-01-04", "2026-01-03", "2026-01-02", "2026-01-01"]
    assert [w["word"] for w in full[1]["words"]] == ["beta", "gamma"]
    assert full[0]["toeic"][0]["choices"] == choices and full[0]["words"] == []
    assert full == _history_one_day_at_a_time(60, uid=1)

    # 날짜 수 제한: 최근 2일만, 그보다 오래된 날의 행은 들어가지 않는다
    recent = db.get_history(limit_days=2, uid=UID)
    assert [day["date"] for day in recent] == ["2026-01-04", "2026-01-03"]
    assert recent == _history_one_day_at_a_time(2, uid=1)

    assert db.get_history(uid=2) == _history_one_day_at_a_time(60, uid=2)
    assert db.get_history(uid=3) == []


def test_history_uses_fixed_number_of_queries(monkeypatch):
    """기록이 있는 날이 늘어도 쿼리 수는 그대로다."""
    for i in range(1, 6):
        _set_date("words", db.add_word(f"word{i}", "뜻", uid=UID), f"2026-02-0{i}")

    statements = []
    real = db._connect

    def traced_connect():
        conn = real()
        conn.set_trace_callback(lambda sql: statements.append(sql) if "SELECT" in sql else None)
        return conn

    monkeypatch.setattr(db, "_connect", traced_connect)
    assert len(db.get_history(uid=UID)) == 5
    assert len(statements) == 5


def test_uid_is_required():
    """uid 를 빠뜨리면 조용히 1번 계정을 쓰지 않고 바로 오류가 난다."""
    with pytest.raises(TypeError):
        db.add_word("hello", "안녕")
    with pytest.raises(TypeError):
        db.get_today_items()
    with pytest.raises(TypeError):
        db.count_due_words(UID)   # 위치 인자로도 받지 않는다 (uid= 로만)


def test_indexes_for_review_and_part5_lookups():
    conn = sqlite3.connect(db.DB_PATH)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    conn.close()
    assert {"idx_words_user_review", "idx_toeic_quiz_log_user_qid"} <= names
