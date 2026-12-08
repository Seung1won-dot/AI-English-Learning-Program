"""
routes/pages.py — 화면(HTML). 모두 로그인이 필요하다.

  /            : 홈 — 오늘 할 일(목표·진행률) + 연속 학습 + 주간 활동
  /vocab       : 단어 암기 (직접 추가·AI 추천·단어장)
  /toeic       : TOEIC — 오늘의 단어 · Part 5 (유형·난이도별) · 오답 복습
  /toeic/test  : 미니 모의고사 (시간 제한)
  /opic        : OPIC — 주제별 질문 은행 + 답변 틀·표현 + 첨삭
  /talk        : 회화 (문장 첨삭 + AI 프리토킹) — /chat 은 예전 주소라 /talk 로 보낸다
  /quiz        : 단어 복습 퀴즈 (간격 반복)
  /review      : 플래시카드
  /history     : 약점 분석 + 모의고사 결과 + 날짜별 기록, /history/words.csv 는 단어 내려받기
"""

import csv
import io
from datetime import datetime

from flask import Blueprint, Response, g, redirect, render_template, request

import content
import db

from .common import SENTENCES_GOAL, TEST_SECONDS_PER_Q, WORDS_GOAL, ai_context, uid

bp = Blueprint("pages", __name__)

HISTORY_DAYS = 60          # 기록 화면에 보여 주는 최근 학습일 수
HISTORY_TESTS = 10         # 기록 화면에 보여 주는 최근 모의고사 수
TEST_PAGE_TESTS = 5        # 모의고사 화면에 보여 주는 최근 결과 수
WEAK_MIN_ATTEMPTS = 3      # 홈의 '약한 유형'은 이만큼은 풀어 본 유형만 보여 준다
WEAK_SHOWN = 3             # 홈에 보여 주는 약한 유형 수


def _greeting(hour):
    if 5 <= hour < 12:
        return "좋은 아침이에요"
    if 12 <= hour < 18:
        return "좋은 오후예요"
    if 18 <= hour < 23:
        return "오늘 하루도 수고했어요"
    return "늦은 시간까지 열공 중이네요"


@bp.route("/")
def home():
    now = datetime.now()
    week = db.get_week_activity(uid=uid())
    weakness = db.get_weakness(uid=uid())
    weak = [c for c in weakness["categories"]
            if c["rate"] is not None and c["total"] >= WEAK_MIN_ATTEMPTS][:WEAK_SHOWN]
    return render_template(
        "home.html",
        plan=db.get_today_plan(uid=uid()),
        summary=db.get_today_mode_summary(uid=uid()),
        today_total=week[-1]["count"],
        week=week,
        week_max=max([d["count"] for d in week] + [1]),
        stats=db.get_stats(uid=uid()),
        weak=weak,
        greeting=_greeting(now.hour),
        today_label=f"{now.month}월 {now.day}일 {'월화수목금토일'[now.weekday()]}요일",
        due_count=db.count_due_words(uid=uid()),
        **ai_context(),
    )


@bp.route("/vocab")
def vocab():
    return render_template(
        "vocab.html",
        items=db.get_today_items(mode="vocab", uid=uid()),
        due_count=db.count_due_words(uid=uid()),
        wordbook=db.wordbook_stats(uid=uid()),
        **ai_context(),
    )


@bp.route("/toeic")
def toeic():
    user = g.user
    weakness = db.get_weakness(uid=uid())
    return render_template(
        "toeic.html",
        items=db.get_today_items(mode="toeic", uid=uid()),
        categories=weakness["categories"],
        category_order=content.P5_CATEGORIES,
        level_label=content.P5_LEVEL_LABEL,
        vocab_progress=db.vocab_progress(uid=uid()),
        p5_progress=db.p5_progress(uid=uid()),
        due_p5=db.count_due_p5(uid=uid()),
        target_level=user["target_level"],
        goal_words=user["goal_words"],
        start_review=request.args.get("review") == "1",
        start_category=request.args.get("cat", "") if request.args.get("cat") in content.P5_CATEGORIES else "",
        **ai_context(),
    )


@bp.route("/toeic/test")
def toeic_test():
    return render_template("test.html", tests=db.get_mock_tests(uid=uid(), limit=TEST_PAGE_TESTS),
                           seconds_per_q=TEST_SECONDS_PER_Q)


@bp.route("/opic")
def opic():
    return render_template("opic.html", topics=content.opic_topics(), kinds=content.OPIC_KINDS,
                           **ai_context())


@bp.route("/talk")
def talk():
    return render_template(
        "talk.html",
        counts=db.get_today_counts(mode="talk", uid=uid()),
        items=db.get_today_items(mode="talk", uid=uid()),
        words_goal=WORDS_GOAL,
        sentences_goal=SENTENCES_GOAL,
        today=db.today_str(),
        **ai_context(),
    )


@bp.route("/chat")
def chat_redirect():
    return redirect("/talk")


@bp.route("/history")
def history():
    return render_template(
        "history.html",
        history=db.get_history(limit_days=HISTORY_DAYS, uid=uid()),
        stats=db.get_stats(uid=uid()),
        weakness=db.get_weakness(uid=uid()),
        tests=db.get_mock_tests(uid=uid(), limit=HISTORY_TESTS),
    )


# 스프레드시트는 = + - @ 로 시작하는 칸을 수식으로 실행한다. 사용자가 적은 단어·뜻이
# 그대로 들어가는 파일이므로, 그런 칸은 앞에 작은따옴표를 붙여 글자로만 읽히게 한다.
_CSV_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value):
    text = str(value or "")
    return "'" + text if text.startswith(_CSV_FORMULA_START) else text


@bp.route("/history/words.csv")
def history_words_csv():
    """내가 저장한 단어 전부를 CSV 파일로 내려받는다 (엑셀·구글 시트·Anki 로 가져가기)."""
    mode_label = {"toeic": "TOEIC", "opic": "OPIC", "talk": "회화", "vocab": "단어"}
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["날짜", "모드", "단어", "뜻", "발음", "예문", "예문 해석"])
    for w in db.get_all_words(uid=uid()):
        writer.writerow([
            w["date"], mode_label.get(w["mode"], w["mode"]),
            _csv_cell(w["word"]), _csv_cell(w["meaning"]), _csv_cell(w["pronunciation"]),
            _csv_cell(w["example"]), _csv_cell(w["example_kr"]),
        ])
    # 맨 앞의 BOM(﻿)이 있어야 엑셀이 한글을 깨뜨리지 않고 연다
    return Response(
        "﻿" + buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="english-world-words-{db.today_str()}.csv"'},
    )


@bp.route("/review")
def review():
    return render_template("review.html")


@bp.route("/quiz")
def quiz():
    return render_template("quiz.html", due_count=db.count_due_words(uid=uid()))
