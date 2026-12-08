"""
routes — 주소(라우트)를 기능별 블루프린트로 나눈 묶음

  common.py     여러 블루프린트가 같이 쓰는 것 (입력 제한 상수, uid(), 오류 응답, AI 호출 제한, CSRF)
  auth.py       계정 — 로그인 · 가입 · 로그아웃 · 설정, 그리고 모든 요청 앞의 접근 보호
  pages.py      화면(HTML) — 홈 · 모드별 화면 · 기록 · 단어 CSV
  api_words.py  단어 API — 저장 · 삭제 · 단어장 · 추천 · 복습 카드 · 단어 퀴즈
  api_toeic.py  TOEIC API — 어휘 · Part 5 · 오답 복습 · 모의고사
  api_opic.py   OPIC API — 질문 · 답변 첨삭 · 다시 말하기
  api_talk.py   회화 API — 문장 첨삭 · AI 프리토킹

app.py 가 BLUEPRINTS 를 차례로 등록한다. 주소(URL)는 블루프린트로 나눠도 그대로다.
url_for 에 쓰는 이름만 '블루프린트.함수' 꼴이 된다 (예: url_for("auth.login")).
"""

from . import api_opic, api_talk, api_toeic, api_words, auth, pages

BLUEPRINTS = (auth.bp, pages.bp, api_words.bp, api_toeic.bp, api_opic.bp, api_talk.bp)
