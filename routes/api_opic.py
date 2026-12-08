"""
routes/api_opic.py — OPIC API (JSON, 로그인 필요)

  POST /api/opic/question : 질문 받기 (질문 은행, 없는 주제는 AI)
  POST /api/opic/answer   : 답변 첨삭 + 저장 + 다음에 다시 말해 볼 날 잡기
  GET  /api/opic/due      : 오늘 다시 말해 볼 질문
  POST /api/opic/review   : 방금 답한 질문의 평가를 직접 골라 복습 날짜 다시 잡기
"""

import random

from flask import Blueprint, current_app, jsonify, request

import ai_feedback
import content
import db

from .common import (MAX_ANSWER_LEN, MAX_QUESTION_LEN, MAX_TOPIC_LEN, ai_limited, bad_request, server_error,
                     to_int, uid)

bp = Blueprint("api_opic", __name__)

DUE_QUESTIONS = 5   # '다시 말해 볼 질문'으로 한 번에 보여 주는 개수


def _topic_guide(t):
    return {"template": t["template"], "expressions": t["expressions"], "sample": t["sample"],
            "sample_question": t["questions"][0]["q"], "kind": t["kind"], "topic_id": t["id"]}


@bp.route("/api/opic/question", methods=["POST"])
@ai_limited
def api_opic_question():
    """오픽 질문 — 질문 은행에서 최근에 안 받은 질문을 고른다. 은행에 없는 주제는 AI(또는 예비 질문)."""
    data = request.get_json(silent=True) or {}
    topic = str(data.get("topic") or "자기소개").strip()[:MAX_TOPIC_LEN] or "자기소개"
    recent = data.get("recent") if isinstance(data.get("recent"), list) else []
    t = content.opic_topic(topic)
    if t and not data.get("ai"):
        pool = [q for q in t["questions"] if q["id"] not in recent] or list(t["questions"])
        q = random.choice(pool)
        return jsonify({"topic": t["name"], "id": q["id"], "question": q["q"], "question_kr": q["q_kr"],
                        "type": q["type"], "tip": q["tip"], **_topic_guide(t), "fallback": False})
    try:
        q = ai_feedback.opic_question(topic)
    except Exception:
        return server_error("질문 생성 중 오류")
    extra = _topic_guide(t) if t else {}
    return jsonify({"topic": topic, **q, **extra, "fallback": ai_feedback.consume_fallback_flag()})


@bp.route("/api/opic/answer", methods=["POST"])
@ai_limited
def api_opic_answer():
    data = request.get_json(silent=True) or {}
    topic = str(data.get("topic") or "").strip()[:MAX_TOPIC_LEN]
    question = str(data.get("question") or "").strip()
    answer = str(data.get("answer") or "").strip()
    if not question or not answer:
        return bad_request("질문과 답변이 모두 필요합니다.")
    if len(answer) > MAX_ANSWER_LEN or len(question) > MAX_QUESTION_LEN:
        return bad_request(f"답변은 {MAX_ANSWER_LEN}자 이내로 입력해 주세요.")
    try:
        result = ai_feedback.opic_feedback(question, answer)
    except Exception:
        return server_error("첨삭 중 오류")

    # AI 가 모범답변을 못 줄 때(목업 모드)는 질문 은행의 예시 답변을 보여 준다
    t = content.opic_topic(topic)
    if not result.get("model_answer") and t and question == t["questions"][0]["q"]:
        result["model_answer"] = t["sample"]
    try:
        oid = db.add_opic_answer(topic=topic, question=question, answer=answer, corrected=result["corrected"],
                                 feedback=result["feedback"], model_answer=result.get("model_answer", ""),
                                 score=result["score"], uid=uid())
    except Exception:
        return server_error("답변 저장에 실패했습니다")
    # 답한 질문은 단어처럼 간격 반복 일정에 넣는다 (점수 → 다음에 다시 말해 볼 날)
    try:
        review = db.schedule_opic(topic, question, score=result["score"], uid=uid())
    except Exception:
        current_app.logger.exception("오픽 복습 일정 저장 실패")
        review = None
    words = len(answer.split())
    return jsonify({"id": oid, "answer": answer, "word_count": words, **result, "review": review,
                    "due_count": db.count_due_opic(uid=uid())})


def _opic_due_payload():
    items = db.get_due_opic(uid=uid(), limit=DUE_QUESTIONS)
    for it in items:
        t = content.opic_topic(it["topic"])
        it["guide"] = _topic_guide(t) if t else None
    return {"items": items, "count": db.count_due_opic(uid=uid())}


@bp.route("/api/opic/due")
def api_opic_due():
    """오늘 다시 말해 볼 오픽 질문 (최대 5개) + 남은 개수."""
    return jsonify(_opic_due_payload())


@bp.route("/api/opic/review", methods=["POST"])
def api_opic_review():
    """방금 답한 질문이 어땠는지 직접 골라 다음 복습 날짜를 다시 잡는다."""
    data = request.get_json(silent=True) or {}
    topic = str(data.get("topic") or "").strip()[:MAX_TOPIC_LEN]
    question = str(data.get("question") or "").strip()
    grade = to_int(data.get("grade"))
    if not question or len(question) > MAX_QUESTION_LEN:
        return bad_request("질문이 필요합니다.")
    if grade not in db.OPIC_GRADES:
        return bad_request("grade 는 0, 3, 4, 5 중 하나입니다.")
    if not db.has_opic_schedule(question, uid=uid()):
        return jsonify({"error": "아직 답한 적이 없는 질문이에요."}), 404
    try:
        review = db.schedule_opic(topic, question, grade=grade, uid=uid())
    except Exception:
        return server_error("복습 일정 저장에 실패했습니다")
    return jsonify({"review": review, "due_count": db.count_due_opic(uid=uid())})
