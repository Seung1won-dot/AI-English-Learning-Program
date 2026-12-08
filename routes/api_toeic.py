"""
routes/api_toeic.py — TOEIC API (JSON, 로그인 필요)

  POST /api/toeic/words     : 토익 어휘 추천 (아직 안 외운 것)
  POST /api/vocab/daily     : 목표 수준의 새 토익 어휘를 오늘 단어로 담기
  POST /api/toeic/question  : Part 5 문제 (유형·난이도 필터, 안 푼 문제 우선)
  POST /api/toeic/answer    : 풀이 저장 (틀리면 오답 복습 큐로)
  GET  /api/toeic/review    : 오늘 복습할 오답
  GET  /api/toeic/wrong     : (예전) 다시 풀 오답 목록
  GET  /api/toeic/test      : 모의고사 문제 (정답 없이)
  POST /api/toeic/test      : 모의고사 채점 + 저장
"""

import random

from flask import Blueprint, g, jsonify, request

import ai_feedback
import content
import db

from .common import (MAX_CHOICE_LEN, MAX_EXPLANATION_LEN, MAX_QUESTION_LEN, TEST_SECONDS_PER_Q, WORDS_GOAL,
                     ai_limit_response, bad_request, server_error, to_int, uid)

bp = Blueprint("api_toeic", __name__)

DAILY_WORDS_DEFAULT = 10     # 하루 목표가 0 인 사용자가 '오늘의 단어'를 누르면 담는 개수
DAILY_WORDS_MAX = 50         # 한 번에 담을 수 있는 최대 단어 수
RECENT_QUESTIONS = 30        # 같은 문제를 다시 내지 않으려고 받는 '최근 본 문제' 개수
RECENT_QUESTION_LEN = 300    # 최근 본 문제 한 개(문제 id 또는 문장)의 최대 길이
REVIEW_QUESTIONS = 20        # 오답 복습 한 판의 문제 수
TEST_SIZES = (10, 20, 30)    # 모의고사 문제 수 선택지
TEST_SIZE_DEFAULT = 10
TEST_MAX_ANSWERS = max(TEST_SIZES)
TEST_MAX_SECONDS = 3600      # 기록하는 풀이 시간의 상한 (잘못된 값 방지)


def _level(value):
    value = str(value or "").strip()
    return value if value in content.VOCAB_LEVELS else g.user["target_level"]


def _bank_word(w):
    return {"id": w["id"], "word": w["word"], "pos": w["pos"], "meaning": w["meaning"], "pronunciation": "",
            "example": w["example"], "example_kr": w["example_kr"], "level": w["level"], "topic": w["topic"]}


@bp.route("/api/toeic/words", methods=["POST"])
def api_toeic_words():
    """아직 외우지 않은 토익 어휘 추천 (미리보기 — 담으면 /api/word 로 저장)."""
    data = request.get_json(silent=True) or {}
    level = _level(data.get("level"))
    words = [_bank_word(w) for w in db.unseen_vocab(level, WORDS_GOAL, uid=uid(), shuffle=True)]
    return jsonify({"level": level, "words": words, "fallback": False,
                    "progress": db.vocab_progress(uid=uid())[level]})


@bp.route("/api/vocab/daily", methods=["POST"])
def api_vocab_daily():
    """오늘의 단어 — 목표 수준의 새 어휘를 순서대로 담는다."""
    data = request.get_json(silent=True) or {}
    level = _level(data.get("level"))
    count = to_int(data["count"]) if "count" in data else (g.user["goal_words"] or DAILY_WORDS_DEFAULT)
    if count is None or not 1 <= count <= DAILY_WORDS_MAX:
        return bad_request(f"담을 단어 수는 1~{DAILY_WORDS_MAX} 사이로 정해 주세요.")
    added = db.add_bank_words(level, count, uid=uid())
    return jsonify({"level": level, "added": added, "progress": db.vocab_progress(uid=uid())[level],
                    "due_count": db.count_due_words(uid=uid())})


# ---------------------------------------------------------------------------
# Part 5
# ---------------------------------------------------------------------------
def _with_meta(q):
    return {**q, "level_label": content.P5_LEVEL_LABEL.get(q.get("level"), "")}


@bp.route("/api/toeic/question", methods=["POST"])
def api_toeic_question():
    """Part 5 문제 1개. 기본은 문제 은행(안 푼 문제 우선), ai=true 이고 AI 키가 있으면 새로 생성."""
    data = request.get_json(silent=True) or {}
    category = str(data.get("category") or "").strip()
    level = str(data.get("level") or "").strip()
    if category and category not in content.P5_CATEGORIES:
        return bad_request("알 수 없는 문제 유형입니다.")
    if level and level not in content.P5_LEVEL_LABEL:
        return bad_request("알 수 없는 난이도입니다.")
    recent = data.get("recent") or []
    if not isinstance(recent, list):
        recent = []
    recent = [str(q)[:RECENT_QUESTION_LEN] for q in recent[-RECENT_QUESTIONS:]]

    if data.get("ai") and ai_feedback.is_using_real_ai():
        limited = ai_limit_response()
        if limited:
            return limited
        try:
            q = ai_feedback.generate_part5_question(recent_questions=recent)
        except Exception:
            return server_error("문제 생성 중 오류")
        return jsonify({**q, "id": "", "category": "", "level": "", "source": "ai",
                        "fallback": ai_feedback.consume_fallback_flag()})

    picked = db.pick_p5(uid=uid(), category=category or None, level=level or None, exclude=set(recent))
    if not picked:  # 조건에 맞는 문제를 최근에 다 풀었으면 제외 목록 없이 다시
        picked = db.pick_p5(uid=uid(), category=category or None, level=level or None)
    if not picked:
        return jsonify({"error": "조건에 맞는 문제가 없어요."}), 404
    return jsonify({**_with_meta(picked[0]), "source": "bank", "fallback": False})


def _clean_answer_payload(data):
    """풀이 저장 요청을 검사한다. 은행 문제면 정답·해설은 서버 값을 쓴다. (payload, error)"""
    my_answer = to_int(data.get("my_answer"))
    if my_answer not in range(4):
        return None, "문제 정보가 올바르지 않습니다."
    qid = str(data.get("id") or data.get("qid") or "")
    bank = content.part5_by_id().get(qid)
    if bank:
        return {"question": bank["question"], "choices": bank["choices"], "correct_answer": bank["answer"],
                "explanation": bank["explanation"], "qid": qid, "category": bank["category"],
                "my_answer": my_answer}, None
    question = str(data.get("question") or "").strip()[:MAX_QUESTION_LEN]
    choices = data.get("choices") or []
    correct_answer = to_int(data.get("correct_answer"))
    if not question or not isinstance(choices, list) or len(choices) != 4 or correct_answer not in range(4):
        return None, "문제 정보가 올바르지 않습니다."
    return {"question": question, "choices": [str(c)[:MAX_CHOICE_LEN] for c in choices],
            "correct_answer": correct_answer,
            "explanation": str(data.get("explanation") or "").strip()[:MAX_EXPLANATION_LEN],
            "qid": "", "category": "", "my_answer": my_answer}, None


@bp.route("/api/toeic/answer", methods=["POST"])
def api_toeic_answer():
    data = request.get_json(silent=True) or {}
    p, err = _clean_answer_payload(data)
    if err:
        return bad_request(err)
    source = data.get("source") if data.get("source") in ("practice", "review") else "practice"
    is_correct = p["my_answer"] == p["correct_answer"]
    try:
        qid = db.add_toeic_quiz(
            question=p["question"], choices=p["choices"], my_answer=p["my_answer"],
            correct_answer=p["correct_answer"], explanation=p["explanation"], is_correct=is_correct,
            qid=p["qid"], category=p["category"], source=source, uid=uid(),
        )
    except Exception:
        return server_error("풀이 저장에 실패했습니다")
    return jsonify({"id": qid, "is_correct": is_correct, "correct_answer": p["correct_answer"],
                    "due_p5": db.count_due_p5(uid=uid()), "p5_solved": db.p5_progress(uid=uid())["solved"]})


@bp.route("/api/toeic/review")
def api_toeic_review():
    return jsonify({"questions": [_with_meta(q) for q in db.get_due_p5(uid=uid(), limit=REVIEW_QUESTIONS)]})


@bp.route("/api/toeic/wrong")
def api_toeic_wrong():
    return jsonify({"questions": db.get_wrong_toeic(limit=REVIEW_QUESTIONS, uid=uid())})


# ---------------------------------------------------------------------------
# 모의고사
# ---------------------------------------------------------------------------
@bp.route("/api/toeic/test", methods=["GET"])
def api_toeic_test_questions():
    """모의고사 문제 — 유형이 고르게 섞이도록 뽑고, 정답·해설은 보내지 않는다."""
    count = to_int(request.args.get("count")) or TEST_SIZE_DEFAULT
    if count not in TEST_SIZES:
        return bad_request("문제 수는 10, 20, 30 중에서 골라 주세요.")
    per_cat = max(1, count // len(content.P5_CATEGORIES))
    picked = []
    for cat in content.P5_CATEGORIES:
        picked += db.pick_p5(uid=uid(), category=cat, count=per_cat)
    if len(picked) < count:
        picked += db.pick_p5(uid=uid(), exclude={q["id"] for q in picked}, count=count - len(picked))
    random.shuffle(picked)
    return jsonify({"questions": [content.public_question(q) for q in picked[:count]],
                    "limit_sec": count * TEST_SECONDS_PER_Q})


@bp.route("/api/toeic/test", methods=["POST"])
def api_toeic_test_submit():
    data = request.get_json(silent=True) or {}
    answers = data.get("answers")
    if not isinstance(answers, list) or not 1 <= len(answers) <= TEST_MAX_ANSWERS:
        return bad_request("답안 형식이 올바르지 않습니다.")
    bank = content.part5_by_id()
    results, seen = [], set()
    for a in answers:
        if not isinstance(a, dict):
            return bad_request("답안 형식이 올바르지 않습니다.")
        qid = str(a.get("id") or "")
        q = bank.get(qid)
        if not q or qid in seen:
            return bad_request("알 수 없는 문제가 섞여 있습니다.")
        seen.add(qid)
        choice = to_int(a.get("choice"))
        choice = choice if choice in range(4) else None
        results.append({"q": q, "choice": choice})

    seconds = max(0, min(to_int(data.get("seconds")) or 0, TEST_MAX_SECONDS))
    limit_sec = len(results) * TEST_SECONDS_PER_Q
    detail, correct, out, quizzes = {}, 0, [], []
    for r in results:
        q, choice = r["q"], r["choice"]
        ok = choice == q["answer"]
        correct += ok
        d = detail.setdefault(q["category"], [0, 0])
        d[0] += 1
        d[1] += 1 if ok else 0
        # 안 푼 문제는 틀린 것으로 기록 (복습 큐에 들어간다). 기록상 내 답은 정답이 아닌 보기로 남긴다.
        quizzes.append({"question": q["question"], "choices": q["choices"],
                        "my_answer": choice if choice is not None else (q["answer"] + 1) % 4,
                        "correct_answer": q["answer"], "explanation": q["explanation"], "is_correct": ok,
                        "qid": q["id"], "category": q["category"]})
        out.append({**_with_meta(q), "choice": choice, "is_correct": ok})
    # 풀이 기록과 결과를 한 트랜잭션으로 저장한다 (중간에 실패하면 아무것도 남지 않는다)
    test_id = db.save_mock_test(quizzes, seconds, limit_sec, detail, uid=uid())
    return jsonify({"id": test_id, "total": len(results), "correct": correct, "seconds": seconds,
                    "limit_sec": limit_sec, "results": out,
                    "by_category": [{"category": k, "total": v[0], "correct": v[1]} for k, v in detail.items()]})
