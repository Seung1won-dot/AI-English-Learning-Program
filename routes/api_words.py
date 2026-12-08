"""
routes/api_words.py — 단어 API (JSON, 로그인 필요)

  POST   /api/word             : 단어 분석 + 저장 (중복이면 409)
  DELETE /api/word/<id>        : 단어 삭제
  POST   /api/wordbook/pull    : 단어장에서 새 단어 가져오기
  POST   /api/recommend-words  : 주제별 추천 단어 (저장 안 함)
  GET    /api/review           : 플래시카드 데이터
  GET    /api/quiz             : 오늘 복습할 단어 + 객관식 보기
  POST   /api/quiz/answer      : 퀴즈 결과로 다음 복습일 갱신 (SM-2)
"""

import random

from flask import Blueprint, jsonify, request

import ai_feedback
import content
import db

from .common import (MAX_MEANING_LEN, MAX_PRONUNCIATION_LEN, MAX_SENTENCE_LEN, MAX_TOPIC_LEN, MAX_WORD_LEN,
                     WORDS_GOAL, ai_limited, bad_request, server_error, to_int, uid)

bp = Blueprint("api_words", __name__)

WORDBOOK_PULL_DEFAULT = 10   # 단어장에서 한 번에 가져오는 기본 개수
QUIZ_WORDS = 20              # 퀴즈 한 판에 내는 단어 수
QUIZ_DISTRACTORS = 3         # 객관식 오답 보기 수 (정답과 합쳐 4지선다)
QUIZ_GRADES = (0, 3, 4, 5)   # 직접 고르는 평가: 모름 · 어려움 · 맞힘 · 쉬움


@bp.route("/api/word", methods=["POST"])
@ai_limited
def api_word():
    data = request.get_json(silent=True) or {}
    word = str(data.get("word") or "").strip()
    mode = db.clean_mode(str(data.get("mode") or "talk").strip())
    if not word:
        return bad_request("단어를 입력해 주세요.")
    if len(word) > MAX_WORD_LEN:
        return bad_request(f"단어(구)는 {MAX_WORD_LEN}자 이내로 입력해 주세요.")

    existing = db.find_word(word, uid=uid())
    if existing:
        return jsonify({
            "duplicate": True,
            "error": f"'{existing['word']}'는 {existing['date']}에 이미 저장한 단어예요.",
            "id": existing["id"],
        }), 409

    source_id = str(data.get("id") or "") if str(data.get("id") or "") in content.vocab_by_id() else ""
    if source_id:
        # 토익 어휘 은행 단어는 은행 내용을 그대로 쓴다
        bank = content.vocab_by_id()[source_id]
        analysis = {"meaning": bank["meaning"], "pronunciation": "", "example": bank["example"],
                    "example_kr": bank["example_kr"], "pos": bank["pos"]}
    elif data.get("meaning"):
        analysis = {
            "meaning": str(data.get("meaning", ""))[:MAX_MEANING_LEN],
            "pronunciation": str(data.get("pronunciation", ""))[:MAX_PRONUNCIATION_LEN],
            "example": str(data.get("example", ""))[:MAX_SENTENCE_LEN],
            "example_kr": str(data.get("example_kr", ""))[:MAX_SENTENCE_LEN],
        }
    else:
        try:
            analysis = ai_feedback.explain_word(word)
        except Exception:
            return server_error("단어 분석 중 오류")

    try:
        word_id = db.add_word(
            word=word, meaning=analysis["meaning"], pronunciation=analysis.get("pronunciation", ""),
            example=analysis.get("example", ""), example_kr=analysis.get("example_kr", ""),
            mode=mode, pos=analysis.get("pos", ""), source_id=source_id, uid=uid(),
        )
    except Exception:
        return server_error("단어 저장에 실패했습니다")

    return jsonify({"id": word_id, "word": word, **analysis,
                    "counts": db.get_today_counts(mode=mode, uid=uid())})


@bp.route("/api/word/<int:word_id>", methods=["DELETE"])
def api_delete_word(word_id):
    try:
        deleted = db.delete_word(word_id, uid=uid())
    except Exception:
        return server_error("삭제에 실패했습니다")
    if not deleted:
        return jsonify({"error": "해당 단어를 찾을 수 없습니다."}), 404
    return jsonify({"id": word_id, "deleted": True})


@bp.route("/api/wordbook/pull", methods=["POST"])
def api_wordbook_pull():
    data = request.get_json(silent=True) or {}
    count = to_int(data.get("count") or WORDBOOK_PULL_DEFAULT)
    if count is None or count < 1:
        return bad_request("가져올 단어 수가 올바르지 않습니다.")
    try:
        pulled = db.pull_wordbook(count, uid=uid())
    except Exception:
        return server_error("단어장에서 가져오지 못했습니다")
    return jsonify({"pulled": pulled, "stats": db.wordbook_stats(uid=uid()),
                    "due_count": db.count_due_words(uid=uid())})


@bp.route("/api/recommend-words", methods=["POST"])
@ai_limited
def api_recommend_words():
    data = request.get_json(silent=True) or {}
    topic = str(data.get("topic") or "일상생활").strip()[:MAX_TOPIC_LEN] or "일상생활"
    try:
        words = ai_feedback.recommend_words(topic=topic, count=WORDS_GOAL)
    except Exception:
        return server_error("추천 중 오류")
    return jsonify({"topic": topic, "words": words, "fallback": ai_feedback.consume_fallback_flag()})


# ---------------------------------------------------------------------------
# 복습 카드 / 단어 퀴즈
# ---------------------------------------------------------------------------
@bp.route("/api/review")
def api_review():
    kind = request.args.get("kind", "words")
    if kind not in ("words", "sentences"):
        kind = "words"
    return jsonify({"kind": kind, "cards": db.get_review_items(kind, uid=uid())})


@bp.route("/api/quiz")
def api_quiz():
    words = db.get_due_words(limit=QUIZ_WORDS, uid=uid())
    for w in words:
        choices = db.get_distractors(w["id"], count=QUIZ_DISTRACTORS, uid=uid()) + [w["word"]]
        random.shuffle(choices)
        w["choices"] = choices
    return jsonify({"words": words})


@bp.route("/api/quiz/answer", methods=["POST"])
def api_quiz_answer():
    data = request.get_json(silent=True) or {}
    word_id = to_int(data.get("id"))
    correct = bool(data.get("correct"))
    grade = to_int(data.get("grade"))
    if word_id is None:
        return bad_request("단어 id가 필요합니다.")
    if grade is not None and grade not in QUIZ_GRADES:
        return bad_request("grade 는 0, 3, 4, 5 중 하나입니다.")
    try:
        result = db.update_word_review(word_id, correct, grade=grade, uid=uid())
    except ValueError as e:
        return jsonify({"error": str(e)}), 404
    except Exception:
        return server_error("갱신 실패")
    return jsonify({"id": word_id, **result, "due_count": db.count_due_words(uid=uid())})
