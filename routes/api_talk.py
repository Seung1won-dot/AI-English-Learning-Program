"""
routes/api_talk.py — 회화 API (JSON, 로그인 필요)

  POST /api/sentence : 문장 첨삭 + 저장
  POST /api/chat     : AI 프리토킹 응답 (저장 안 함)
"""

from flask import Blueprint, jsonify, request

import ai_feedback
import db

from .common import MAX_SENTENCE_LEN, MAX_TOPIC_LEN, ai_limited, bad_request, server_error, uid

bp = Blueprint("api_talk", __name__)

CHAT_HISTORY_TURNS = 12   # AI 에 넘기는 최근 대화 수 (토큰 절약)


@bp.route("/api/sentence", methods=["POST"])
@ai_limited
def api_sentence():
    data = request.get_json(silent=True) or {}
    sentence = str(data.get("sentence") or "").strip()
    mode = db.clean_mode(str(data.get("mode") or "talk").strip())
    if not sentence:
        return bad_request("문장을 입력해 주세요.")
    if len(sentence) > MAX_SENTENCE_LEN:
        return bad_request(f"문장은 {MAX_SENTENCE_LEN}자 이내로 입력해 주세요.")
    try:
        result = ai_feedback.get_feedback(sentence)
    except Exception:
        return server_error("첨삭 중 오류")
    try:
        sid = db.add_sentence(original=sentence, corrected=result["corrected"], feedback=result["feedback"],
                              meaning=result.get("meaning", ""), score=result["score"], mode=mode, uid=uid())
    except Exception:
        return server_error("문장 저장에 실패했습니다")
    return jsonify({"id": sid, "original": sentence, **result,
                    "counts": db.get_today_counts(mode=mode, uid=uid())})


@bp.route("/api/chat", methods=["POST"])
@ai_limited
def api_chat():
    data = request.get_json(silent=True) or {}
    history = data.get("history") or []
    topic = str(data.get("topic") or "").strip()[:MAX_TOPIC_LEN]
    if not isinstance(history, list):
        return bad_request("대화 형식이 올바르지 않습니다.")
    history = [
        {"role": m.get("role"), "content": str(m.get("content", ""))[:MAX_SENTENCE_LEN]}
        for m in history[-CHAT_HISTORY_TURNS:] if isinstance(m, dict)
    ]
    if not history or not history[-1]["content"].strip():
        return bad_request("메시지가 비어 있습니다.")
    try:
        reply = ai_feedback.chat_reply(history, topic)
    except Exception:
        return server_error("대화 생성 중 오류")
    return jsonify({"reply": reply})
