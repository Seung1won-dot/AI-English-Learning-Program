"""
routes/auth.py — 계정과 접근 보호

  GET/POST /login, /signup : 로그인 / 가입 (INVITE_CODE 를 정하면 가입에 초대 코드 필요)
  POST     /logout         : 로그아웃
  GET/POST /account        : 하루 목표 · 목표 점수 · 비밀번호 변경

접근 보호 (guard — 모든 요청 앞에서 실행)
  1) APP_PASSWORD (선택): 사이트 전체에 브라우저 비밀번호 창을 한 겹 더 건다.
  2) 계정 로그인: 학습 기록은 사람마다 따로 저장된다.
"""

import hashlib
import hmac
import os
import re
import time
from urllib.parse import urlparse

from flask import Blueprint, Response, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import content
import db

from .common import check_csrf, csrf_token, to_int, uid

bp = Blueprint("auth", __name__)

PUBLIC_PATHS = ("/healthz", "/static/", "/favicon.ico")
AUTH_PATHS = ("/login", "/signup")

USERNAME_RE = re.compile(r"^[A-Za-z0-9_가-힣]{2,20}$")
MIN_PASSWORD = 8
MAX_PASSWORD = 128

# 로그인 실패 제한 (worker 별 메모리) — IP 당 10분에 10번
_LOGIN_FAILS = {}
LOGIN_WINDOW = 600
LOGIN_MAX_FAILS = 10

# 하루 목표로 정할 수 있는 범위 (최소, 최대)
GOAL_LIMITS = {"goal_words": (0, 50), "goal_p5": (0, 100), "goal_opic": (0, 10)}


def hash_password(password):
    """pbkdf2-sha256 — 어느 파이썬/OpenSSL 에서도 동작한다 (scrypt 는 일부 환경에 없음)."""
    return generate_password_hash(password, method="pbkdf2:sha256:600000")


def _client_ip():
    return request.remote_addr or "?"


def _login_blocked():
    now = time.time()
    fails = [t for t in _LOGIN_FAILS.get(_client_ip(), []) if now - t < LOGIN_WINDOW]
    if fails:
        _LOGIN_FAILS[_client_ip()] = fails
    else:
        _LOGIN_FAILS.pop(_client_ip(), None)  # 기한이 지난 기록은 지워 사전이 계속 커지지 않게 한다
    return len(fails) >= LOGIN_MAX_FAILS


def _note_login_fail():
    _LOGIN_FAILS.setdefault(_client_ip(), []).append(time.time())


def _safe_next(target):
    """로그인 후 돌아갈 주소 — 같은 사이트 경로만 허용."""
    if not target:
        return "/"
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/") or target.startswith("//"):
        return "/"
    return target


def _invite_code():
    return os.getenv("INVITE_CODE", "").strip()


def _pw_mark(user):
    """세션이 어느 비밀번호로 로그인했는지 가리는 표시. 비밀번호를 바꾸면 값이 달라진다."""
    return hashlib.sha256(user["password_hash"].encode()).hexdigest()[:16]


def _login_user(user):
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["pw"] = _pw_mark(user)
    csrf_token()


# ---------------------------------------------------------------------------
# 접근 보호 — 블루프린트에 달았지만 before_app_request 라서 앱의 모든 요청 앞에서 실행된다
# ---------------------------------------------------------------------------
@bp.before_app_request
def guard():
    password = os.getenv("APP_PASSWORD", "")
    if password and not request.path.startswith(PUBLIC_PATHS):
        auth = request.authorization
        if not (auth and hmac.compare_digest((auth.password or "").encode(), password.encode())):
            return Response(
                "비밀번호가 필요합니다.", 401,
                {"WWW-Authenticate": 'Basic realm="English World", charset="UTF-8"'},
            )

    g.user = None
    user_id = session.get("uid")
    if user_id:
        g.user = db.get_user(user_id)
        if g.user is None:
            session.pop("uid", None)
        elif "pw" not in session:
            # 이 기능이 생기기 전에 로그인한 세션: 지금 비밀번호 기준으로 표시만 붙인다
            session["pw"] = _pw_mark(g.user)
        elif not hmac.compare_digest(session["pw"], _pw_mark(g.user)):
            # 로그인한 뒤 비밀번호가 바뀌었다 → 다른 기기에 남아 있던 로그인은 끊는다
            session.clear()
            g.user = None

    if request.path.startswith(PUBLIC_PATHS) or request.path.startswith(AUTH_PATHS):
        return None
    if g.user is None:
        if request.path.startswith("/api/"):
            return jsonify({"error": "로그인이 필요해요. 페이지를 새로고침해 주세요."}), 401
        return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))

    # 다른 사이트가 몰래 보내는 요청 차단: 상태를 바꾸는 API 는 JSON 으로만 받는다
    # (브라우저는 다른 사이트에서 JSON 요청을 보낼 때 사전 확인을 거치므로 막힌다)
    if request.path.startswith("/api/") and request.method == "POST" and not request.is_json:
        return jsonify({"error": "JSON 형식으로 보내 주세요."}), 415
    if request.method == "POST" and not request.path.startswith("/api/"):
        check_csrf()
    return None


# ---------------------------------------------------------------------------
# 로그인 · 가입 · 로그아웃
# ---------------------------------------------------------------------------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect("/")
    next_url = _safe_next(request.values.get("next"))
    error = None
    username = ""
    if request.method == "POST":
        check_csrf()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if _login_blocked():
            error = "로그인 시도가 너무 많아요. 10분 뒤에 다시 시도해 주세요."
        else:
            user = db.get_user_by_name(username) if username else None
            if user and check_password_hash(user["password_hash"], password):
                _login_user(user)
                return redirect(next_url)
            _note_login_fail()
            error = "아이디 또는 비밀번호가 맞지 않아요."
    return render_template("login.html", error=error, username=username, next_url=next_url,
                           first_run=db.count_users() == 0), (400 if error else 200)


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect("/")
    need_invite = bool(_invite_code())
    error = None
    form = {"username": ""}
    if request.method == "POST":
        check_csrf()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("password2", "")
        form["username"] = username
        if need_invite and not hmac.compare_digest(request.form.get("invite", "").strip().encode(),
                                                   _invite_code().encode()):
            error = "초대 코드가 맞지 않아요. 앱을 소개한 친구에게 물어보세요."
        elif not USERNAME_RE.match(username):
            error = "아이디는 한글·영문·숫자·밑줄(_)로 2~20자로 정해 주세요."
        elif len(password) < MIN_PASSWORD:
            error = f"비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요."
        elif len(password) > MAX_PASSWORD:
            error = f"비밀번호는 {MAX_PASSWORD}자 이하로 정해 주세요."
        elif password != confirm:
            error = "비밀번호 확인이 일치하지 않아요."
        else:
            try:
                new_id = db.create_user(username, hash_password(password),
                                        owner_username=os.getenv("OWNER_USERNAME", "").strip() or None)
            except ValueError as e:
                error = str(e)
            else:
                _login_user(db.get_user(new_id))
                flash("가입을 환영해요. 오늘 할 일부터 시작해 볼까요?")
                return redirect("/")
    counts = {"vocab": len(content.vocab()), "p5": len(content.part5()),
              "opic": sum(len(t["questions"]) for t in content.opic_topics())}
    return render_template("signup.html", error=error, form=form, need_invite=need_invite,
                           counts=counts), (400 if error else 200)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


# ---------------------------------------------------------------------------
# 내 계정 — 하루 목표 · 비밀번호
# ---------------------------------------------------------------------------
@bp.route("/account", methods=["GET", "POST"])
def account():
    error = None
    if request.method == "POST":
        action = request.form.get("action")
        if action == "goals":
            values = {}
            for key, (lo, hi) in GOAL_LIMITS.items():
                v = to_int(request.form.get(key))
                if v is None or not lo <= v <= hi:
                    error = f"목표는 {lo}~{hi} 사이 숫자로 입력해 주세요."
                    break
                values[key] = v
            level = request.form.get("target_level", "800")
            if level not in content.VOCAB_LEVELS:
                error = "목표 점수대를 다시 골라 주세요."
            if not error:
                db.update_goals(uid(), target_level=level, **values)
                flash("목표를 저장했어요.")
                return redirect(url_for("auth.account"))
        elif action == "password":
            current = request.form.get("current", "")
            new = request.form.get("new", "")
            if not check_password_hash(g.user["password_hash"], current):
                error = "현재 비밀번호가 맞지 않아요."
            elif len(new) < MIN_PASSWORD:
                error = f"새 비밀번호는 {MIN_PASSWORD}자 이상으로 정해 주세요."
            elif len(new) > MAX_PASSWORD:
                error = f"새 비밀번호는 {MAX_PASSWORD}자 이하로 정해 주세요."
            elif new != request.form.get("new2", ""):
                error = "새 비밀번호 확인이 일치하지 않아요."
            else:
                db.update_password(uid(), hash_password(new))
                session["pw"] = _pw_mark(db.get_user(uid()))  # 지금 이 기기는 로그인 유지
                flash("비밀번호를 바꿨어요. 다른 기기에서는 다시 로그인해야 해요.")
                return redirect(url_for("auth.account"))
        else:
            error = "알 수 없는 요청이에요."
    return render_template("account.html", user=db.get_user(uid()), error=error,
                           stats=db.get_stats(uid=uid())), (400 if error else 200)
