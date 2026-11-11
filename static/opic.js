// opic.js — OPIC 모드 (질문 받기 → 타이핑/음성 답변 → AI 첨삭 → 간격 반복으로 다시 말하기)
// 공통 유틸(postJSON, show, esc …)은 common.js 에 있다.

// ---- 요소 ----
const topicChips = document.querySelectorAll(".opic-chip");
const questionBtn = document.getElementById("opicQuestionBtn");
const qLoading = document.getElementById("opicQLoading");
const qError = document.getElementById("opicQError");
const questionBox = document.getElementById("opicQuestionBox");
const qText = document.getElementById("opicQText");
const qKr = document.getElementById("opicQKr");
const qSpeak = document.getElementById("opicQSpeak");

const answerCard = document.getElementById("opicAnswerCard");
const micBtn = document.getElementById("micBtn");
const micHint = document.getElementById("micHint");
const answerInput = document.getElementById("opicAnswer");
const submitBtn = document.getElementById("opicSubmitBtn");
const aLoading = document.getElementById("opicALoading");
const aError = document.getElementById("opicAError");

const resultBox = document.getElementById("opicResult");
const scoreEl = document.getElementById("opicScore");
const correctedEl = document.getElementById("opicCorrected");
const feedbackEl = document.getElementById("opicFeedback");
const modelBlock = document.getElementById("opicModelBlock");
const modelEl = document.getElementById("opicModel");
const corrSpeak = document.getElementById("opicCorrSpeak");
const modelSpeak = document.getElementById("opicModelSpeak");
const retryBtn = document.getElementById("opicRetryBtn");

let topic = (document.querySelector(".opic-chip.active") || {}).dataset?.topic || "자기소개";
let currentQuestion = "";
const recentIds = [];
const tipEl = document.getElementById("opicQTip");
const guide = document.getElementById("opicGuide");
const wordsEl = document.getElementById("opicWords");

function renderGuide(data) {
  tipEl.textContent = data.tip ? `팁 · ${data.tip}` : "";
  show(tipEl, Boolean(data.tip));
  if (!data.template) { show(guide, false); return; }
  document.getElementById("opicTemplate").innerHTML = data.template.map((t) => `<li>${esc(t)}</li>`).join("");
  document.getElementById("opicExpr").innerHTML = data.expressions.map((e) => `
    <li class="row"><div class="row-body"><div class="row-text">${esc(e.en)}</div><div class="row-sub">${esc(e.ko)}</div></div>
    <div class="row-actions">${window.speakBtn(e.en)}</div></li>`).join("");
  document.getElementById("opicSampleQ").textContent = data.sample_question;
  document.getElementById("opicSample").textContent = data.sample;
  show(guide, true);
}

function countWords() {
  const t = answerInput.value.trim();
  wordsEl.textContent = t ? t.split(/\s+/).length : 0;
}
answerInput.addEventListener("input", countWords);

// 질문 하나를 화면에 올린다 (새 질문 · 다시 말해 볼 질문 공통)
function showQuestion(q, { speak = true } = {}) {
  currentQuestion = q.question;
  qText.textContent = q.question;
  qKr.textContent = q.question_kr || "";
  qSpeak.dataset.text = q.question;
  show(questionBox, true);
  show(answerCard, true);
  show(resultBox, false);
  answerInput.value = "";
  countWords();
  if (speak && window.speakText) window.speakText(q.question);
}

// ---- 다시 말해 볼 질문 (간격 반복) ----
const dueSection = document.getElementById("review");
const dueList = document.getElementById("opicDueList");
const dueCount = document.getElementById("opicDueCount");
const nextBlock = document.getElementById("opicNextBlock");
const nextText = document.getElementById("opicNextText");
const rateChips = document.querySelectorAll(".rate-chip");
let dueItems = [];

function agoLabel(days) {
  return days <= 0 ? "오늘 답했어요" : days === 1 ? "어제 답했어요" : `${days}일 전에 답했어요`;
}

function renderDue(data) {
  dueItems = data.items || [];
  dueCount.textContent = data.count || 0;
  dueList.innerHTML = dueItems.map((it, i) => `
    <li class="row"><div class="row-body">
      <div class="row-text">${esc(it.question)}</div>
      <div class="row-meta tnum"><span>${esc(it.topic || "기타")}</span><span>${agoLabel(it.days_ago)}</span><span>지난 점수 ${Number(it.last_score) || 0}점</span></div>
    </div>
    <div class="row-actions"><button type="button" class="due-btn" data-i="${i}">다시 말하기</button></div></li>`).join("");
  show(dueSection, dueItems.length > 0);
}

async function loadDue() {
  try { renderDue(await getJSON("/api/opic/due")); } catch (e) { /* 목록을 못 불러와도 새 질문 연습은 그대로 쓴다 */ }
}

dueList.addEventListener("click", (e) => {
  const btn = e.target.closest(".due-btn");
  if (!btn) return;
  const it = dueItems[Number(btn.dataset.i)];
  if (!it) return;
  topic = it.topic || topic;
  topicChips.forEach((c) => {
    const on = c.dataset.topic === topic;
    c.classList.toggle("active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  renderGuide({ tip: it.tip, ...(it.guide || {}) });
  show(document.getElementById("opicQFallback"), false);
  showQuestion(it);
  questionBox.scrollIntoView({ behavior: "smooth", block: "center" });
  answerInput.focus({ preventScroll: true });
});

function nextLabel(review) {
  const when = review.days <= 1 ? "내일" : `${review.days}일 뒤에`;
  return review.grade < 3
    ? `${when} 다시 물어볼게요. 한 번 더 말해 보면 금방 익숙해져요.`
    : `${when} 다시 물어볼게요. 잘할수록 간격이 길어져요.`;
}

function renderReview(review) {
  show(nextBlock, Boolean(review));
  if (!review) return;
  nextText.textContent = nextLabel(review);
  rateChips.forEach((c) => {
    const on = Number(c.dataset.grade) === review.grade;
    c.classList.toggle("active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
}

rateChips.forEach((chip) => {
  chip.addEventListener("click", async () => {
    if (!currentQuestion) return;
    try {
      const data = await postJSON("/api/opic/review", {
        topic, question: currentQuestion, grade: Number(chip.dataset.grade),
      });
      renderReview(data.review);
      loadDue();
    } catch (e) {
      toast(e.message, "error");
    }
  });
});

loadDue();

// ---- 주제 선택 ----
chipGroup(".opic-chip", (chip) => { topic = chip.dataset.topic; recentIds.length = 0; });

// ---- 질문 받기 ----
questionBtn.addEventListener("click", async () => {
  show(qError, false);
  show(qLoading, true);
  setBusy(questionBtn, true, "질문 만드는 중...");
  try {
    const data = await postJSON("/api/opic/question", { topic, recent: recentIds });
    if (data.id) { recentIds.push(data.id); if (recentIds.length > 4) recentIds.shift(); }
    renderGuide(data);
    show(document.getElementById("opicQFallback"), !!data.fallback);
    questionBtn.dataset.idle = "다른 질문 받기";
    showQuestion(data);   // 실전처럼 질문을 읽어준다
  } catch (e) {
    showError(qError, e.message);
  } finally {
    show(qLoading, false);
    setBusy(questionBtn, false);
  }
});

// ---- 음성 인식 (Web Speech API — 무료, 키 불필요) ----
const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognizing = false;
let recognition = null;

if (SpeechRecognition) {
  show(micBtn, true);
  micHint.textContent = "버튼을 누르고 영어로 말하면 글로 받아 적어줍니다.";

  recognition = new SpeechRecognition();
  recognition.lang = "en-US";
  recognition.interimResults = false;
  recognition.continuous = true;   // 말이 끊겨도 계속 듣기

  recognition.onresult = (event) => {
    let text = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      if (event.results[i].isFinal) text += event.results[i][0].transcript + " ";
    }
    if (text) {
      answerInput.value = (answerInput.value + " " + text).trim();
      countWords();
    }
  };
  recognition.onerror = (event) => {
    stopRecognition();
    if (event.error === "not-allowed") {
      micHint.textContent = "마이크 권한이 거부되었어요. 타이핑으로 답해 주세요.";
    } else if (event.error !== "aborted") {
      micHint.textContent = "음성 인식에 문제가 생겼어요. 다시 시도하거나 타이핑해 주세요.";
    }
  };
  recognition.onend = () => {
    if (recognizing) stopRecognition();
  };
} else {
  micHint.textContent = "이 브라우저는 음성 인식을 지원하지 않아요 (Chrome/Edge 권장). 타이핑으로 답해 주세요.";
}

function startRecognition() {
  recognizing = true;
  micBtn.classList.add("recording");
  micBtn.querySelector(".mic-label").textContent = "녹음 끝내기";
  recognition.start();
}
function stopRecognition() {
  recognizing = false;
  micBtn.classList.remove("recording");
  micBtn.querySelector(".mic-label").textContent = "말로 답하기";
  try { recognition.stop(); } catch (e) { /* 이미 멈춤 */ }
}

micBtn.addEventListener("click", () => {
  if (recognizing) stopRecognition();
  else startRecognition();
});

// ---- 첨삭 받기 ----
submitBtn.addEventListener("click", async () => {
  const answer = answerInput.value.trim();
  show(aError, false);
  if (!currentQuestion) { showError(aError, "먼저 질문을 받아 주세요."); return; }
  if (!answer) { showError(aError, "답변을 말하거나 입력해 주세요."); answerInput.focus(); return; }
  if (recognizing) stopRecognition();

  show(aLoading, true);
  setBusy(submitBtn, true, "검토 중...");
  try {
    const data = await postJSON("/api/opic/answer", {
      topic, question: currentQuestion, answer,
    });
    scoreEl.textContent = data.score;
    scoreEl.className = "score-pill " + scoreClass(data.score);
    correctedEl.textContent = data.corrected;
    corrSpeak.dataset.text = data.corrected;
    feedbackEl.textContent = data.feedback;
    modelEl.textContent = data.model_answer || "";
    modelSpeak.dataset.text = data.model_answer || "";
    show(modelBlock, Boolean(data.model_answer));
    renderReview(data.review);
    loadDue();
    show(resultBox, true);
    resultBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (e) {
    showError(aError, e.message);
  } finally {
    show(aLoading, false);
    setBusy(submitBtn, false);
  }
});

// ---- 같은 주제 다시 연습 ----
retryBtn.addEventListener("click", () => {
  answerInput.value = "";
  show(resultBox, false);
  answerInput.focus();
});
