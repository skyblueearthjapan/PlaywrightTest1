"""
カイポケ自動化 API サーバー

GASアプリケーションからHTTPリクエストを受け取り、
Playwright自動化スクリプトを実行します。
VNC/noVNC経由でブラウザ画面をリアルタイム配信します。

起動方法:
    python api_server.py

エンドポイント:
    POST /api/expand  - 月間スケジュール展開（async対応）
    GET  /api/expand/result - 展開の結果取得（ポーリング用）
    POST /api/export  - CSV出力（async対応）
    GET  /api/export/result - CSV出力結果取得（ポーリング用）
    POST /api/apply   - 差分適用
    GET  /api/apply/result  - 差分適用結果取得（ポーリング用）
    POST /api/actual-time/apply  - 実績時刻の書き換え（常に非同期・202）
    GET  /api/actual-time/result - 実績時刻の書き換え結果取得（ポーリング用）
    POST /api/care-record-time/apply  - 記録書Ⅱの時刻の書き換え（常に非同期・202）
    GET  /api/care-record-time/result - 記録書Ⅱの時刻の書き換え結果取得（ポーリング用）
    POST /api/allocate - 配置エンジン実行
    GET  /api/status  - サーバー状態確認

    # VNC/ジョブ管理API
    POST /api/kaipoke/run    - Playwright実行開始
    POST /api/kaipoke/stop   - 実行停止
    GET  /api/kaipoke/status - 状態取得（VNC URL含む）
    GET  /api/kaipoke/logs   - ログ取得
"""

import re
import sys
import os
import secrets
import subprocess
import threading
import time
import logging
import hashlib
from pathlib import Path
from datetime import datetime, timezone
from functools import wraps
from collections import deque
from flask import Flask, request, jsonify, Response
from flask_cors import CORS

# エンジンログをstdoutに出力（docker logsで確認可能に）
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logging.getLogger("lib.allocation_engine").setLevel(logging.INFO)

# プロジェクトルートをパスに追加
sys.path.insert(0, str(Path(__file__).parent))

from commands.expand import run_expand
from commands.export import (
    run_export,
    default_export_path,
    validate_division,
)
from commands.auto_apply import run_auto_apply
from commands.individual_tasks import run_individual_tasks
from lib.kaipoke_session import (
    connector_busy,
    events_with_engine,
    export_with_engine,
    load_engine_config,
    save_engine_config,
    session_status,
)
from lib.stop_signal import request_stop, clear_stop, is_stop_requested
from lib.diff_engine import (
    compare_schedules,
    compare_schedules_from_content,
    generate_correction_sheet,
    load_correction_sheet,
    validate_correction_data,
    Correction,
    correction_from_dict,
)
from lib.google_drive import (
    load_drive_config,
    save_drive_config,
    upload_to_drive,
    download_from_drive,
    find_file_by_name,
    list_files_in_folder,
)

app = Flask(__name__)
CORS(app, resources={
    r"/api/*": {
        "origins": "*",
        "methods": ["GET", "POST", "OPTIONS"],
        "allow_headers": ["Content-Type", "Authorization"]
    }
})

# ====== 設定 ======
API_TOKEN = os.environ.get("KAIPOKE_API_TOKEN", "default-dev-token")
if API_TOKEN in ("default-dev-token", "your-secure-token-here"):
    logging.warning(
        "KAIPOKE_API_TOKEN がプレースホルダのままです。"
        "全 /api/* が Bearer 必須のため、強いトークンを .env に設定してください。"
    )
VPS_HOST = os.environ.get("VPS_HOST", "kaipoke-api.net")
NOVNC_PORT = os.environ.get("NOVNC_PORT", "6080")

# ====== ジョブ管理 ======
job_state = {
    "id": None,
    "state": "idle",  # idle, running, failed, stopped
    "progress": None,
    "started_at": None,
    "ended_at": None,
    "last_error": None,
    "mode": None,
}

# ログリングバッファ（5000行）
log_buffer = deque(maxlen=5000)
log_lock = threading.Lock()

# noVNCトークン管理
vnc_tokens = {}  # {token: expiry_time}

# job_state / current_task の排他ロック
job_state_lock = threading.Lock()


def add_log(message: str):
    """ログを追加"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    with log_lock:
        log_buffer.append(f"{timestamp} {message}")


def generate_vnc_token(ttl_minutes: int = 30) -> str:
    """VNCトークンを生成"""
    token = secrets.token_urlsafe(16)
    expiry = time.time() + (ttl_minutes * 60)
    vnc_tokens[token] = expiry
    # 期限切れトークンをクリーンアップ
    current_time = time.time()
    expired = [t for t, exp in vnc_tokens.items() if exp < current_time]
    for t in expired:
        del vnc_tokens[t]
    return token


def validate_vnc_token(token: str) -> bool:
    """VNCトークンを検証"""
    if token not in vnc_tokens:
        return False
    if vnc_tokens[token] < time.time():
        del vnc_tokens[token]
        return False
    return True


def require_auth(f):
    """Bearer認証デコレータ"""
    @wraps(f)
    def decorated(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify({"ok": False, "error": "Missing Authorization header"}), 401
        token = auth_header[7:]
        if token != API_TOKEN:
            return jsonify({"ok": False, "error": "Invalid token"}), 401
        return f(*args, **kwargs)
    return decorated


# 認証なしで公開する API パス。
# /api/status はコンテナ healthcheck (curl) が叩くため公開を維持する（機微情報は含まない）。
PUBLIC_API_PATHS = {"/api/status"}


@app.before_request
def enforce_bearer_auth():
    """全 /api/* エンドポイントに Bearer 認証を強制する。

    従来は /api/kaipoke/* のみ @require_auth で保護され、中核 API
    (apply/diff/export/expand/stop/allocate 等) が無認証だった。
    Cloudflare Tunnel 経由でインターネットに露出しているため全面必須化する。
    /novnc/verify など /api/ 以外のパスは対象外。CORS preflight (OPTIONS) は素通し。
    """
    if request.method == "OPTIONS":
        return None
    path = request.path
    if not path.startswith("/api/") or path in PUBLIC_API_PATHS:
        return None
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer ") or auth_header[7:] != API_TOKEN:
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    return None


def add_security_headers(response: Response) -> Response:
    """セキュリティヘッダーを追加（iframe埋め込み許可）"""
    # X-Frame-Options は設定しない（iframe許可のため）
    response.headers["Content-Security-Policy"] = (
        "frame-ancestors https://script.google.com https://*.googleusercontent.com"
    )
    return response


@app.after_request
def after_request(response):
    return add_security_headers(response)


# ====== 既存のAPIエンドポイント ======

# 実行中のタスクを追跡（レガシー互換）
current_task = {
    "running": False,
    "command": None,
    "started_at": None,
}

# apply結果を保存（非同期完了後にGASが取得可能）
apply_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
}

# apply進捗を保存（実行中にGASがポーリングで取得）
apply_progress = {
    "processed": 0,
    "total": 0,
    "phase": "",
    "current_name": "",
    "success": 0,
    "failed": 0,
    "skipped": 0,
    "updated_at": None,
}

# export結果を保存（非同期完了後にGASが取得可能）
export_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
}

# individual-tasks(イベント取得)結果を保存（非同期完了後にCareFlowがポーリング取得）
# job_id = 呼び出し側(CareFlow)発行の相関ID。RPA再起動や別ジョブによる
# 結果の取り違えをポーリング側で検知できるようにエコーバックする。
individual_tasks_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
    "job_id": None,
}

# expand(月の展開)結果ストア（12/5・async:true のとき。/api/expand/result でポーリング）
# job_id = 呼び出し側(CareFlow)発行の相関ID。取り違えをポーリング側で検知できるようにエコーバックする。
expand_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
    "job_id": None,
    "month": None,
}

# individual-tasks-apply(イベント書き込み・Phase 3)結果ストア (同上の流儀)
individual_tasks_apply_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
    "job_id": None,
}


def apply_request_credentials(data):
    """CareFlow から payload で渡されたログイン情報をプロセス環境へ反映する (C-3).

    lib/common.login() は環境変数を都度読むため、ここで上書きすれば既存の
    全フロー (expand/export/apply/diff) がそのまま新しい認証情報でログインする。
    単一スロット (同時実行1) なのでプロセス env の差し替えで競合しない。
    payload に credentials が無い場合は何もしない (.env フォールバック互換)。
    値は絶対にログへ出さない。

    アカウントが切り替わった場合 (corp_id/user_id が変化) は state.json を破棄し、
    旧アカウントのセッションで別法人のデータを操作する事故を防ぐ。
    """
    creds = (data or {}).get("credentials") or {}
    if not isinstance(creds, dict):
        return
    corp_id = str(creds.get("corp_id") or "").strip()
    user_id = str(creds.get("user_id") or "").strip()
    password = str(creds.get("password") or "")
    if not (corp_id and user_id and password):
        return

    prev_corp = os.environ.get("KAIPOKE_CORP_ID", "").strip()
    prev_user = os.environ.get("KAIPOKE_USER_ID", "").strip()
    account_changed = (prev_corp and prev_corp != corp_id) or (
        prev_user and prev_user != user_id
    )

    os.environ["KAIPOKE_CORP_ID"] = corp_id
    os.environ["KAIPOKE_USER_ID"] = user_id
    os.environ["KAIPOKE_PASSWORD"] = password
    add_log("payload の認証情報を適用しました")

    if account_changed and Path("state.json").exists():
        try:
            Path("state.json").unlink()
            add_log("アカウント変更を検知したため state.json を破棄しました (次回新規ログイン)")
        except OSError as e:
            add_log(f"state.json の破棄に失敗: {e}")


@app.route('/api/login-test', methods=['POST'])
def api_login_test():
    """接続テスト API (C-3): payload の認証情報で実ログインを1回試す (同期 ~60s)。

    成功時は state.json も更新するため、以後のジョブはこのセッションを再利用できる。
    失敗も HTTP 200 + ok:false で返す (CareFlow 側でメッセージ表示するため)。
    """
    global current_task

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409
        current_task = {
            "running": True,
            "command": "login-test",
            "started_at": datetime.now().isoformat(),
        }

    try:
        data = request.get_json() or {}
        apply_request_credentials(data)
        clear_stop()
        add_log("login-test 開始")

        from playwright.sync_api import sync_playwright

        from lib.common import create_browser_context, login

        with sync_playwright() as p:
            # headed (Xvfb) で起動し noVNC で目視できるようにする。
            # use_state=False + force=True で必ずログインフォームから試す。
            browser, context, page = create_browser_context(
                p, headless=False, use_state=False
            )
            try:
                ok = login(page, save_state=True, context=context, force=True)
            finally:
                browser.close()

        add_log(f"login-test 完了: ok={ok}")
        message = (
            "ログイン成功 (セッションを保存しました)"
            if ok
            else "ログイン失敗 (法人ID・ユーザーID・パスワードを確認してください)"
        )
        return jsonify({"ok": bool(ok), "message": message})

    except Exception as e:
        add_log(f"login-test エラー: {type(e).__name__}")
        # レビュー指摘 (MED-2): 例外メッセージに入力値が混入し得るため、
        # レスポンス/CareFlow側DBへは例外の型名のみ返す (詳細はサーバーログ)。
        return jsonify({
            "ok": False,
            "message": f"接続テスト中にエラーが発生しました ({type(e).__name__})。"
                       "詳細は実行ログを確認してください。",
        })

    finally:
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}


@app.route('/api/status', methods=['GET'])
def api_status():
    """サーバー状態確認"""
    with job_state_lock:
        return jsonify({
            "status": "running",
            "current_task": dict(current_task),
            "job": dict(job_state),
            "stop_requested": is_stop_requested(),
            "timestamp": datetime.now().isoformat(),
            "session": session_status(),
        })


@app.route('/api/stop', methods=['POST'])
def api_stop():
    """
    非常停止 API

    実行中のPlaywright処理を安全に停止します。
    現在処理中の利用者の操作が完了した後に停止します。
    """
    global current_task, job_state

    request_stop()
    add_log("非常停止が要求されました")

    with job_state_lock:
        if current_task["running"]:
            current_task["command"] = f"{current_task['command']}(停止中)"
            add_log(f"実行中のタスクを停止します: {current_task['command']}")

        if job_state["state"] == "running":
            job_state["state"] = "stopped"
            job_state["progress"] = "stopped"
            job_state["ended_at"] = datetime.now().isoformat()

        return jsonify({
            "success": True,
            "message": "非常停止を要求しました。現在の利用者の処理完了後に停止します。",
            "current_task": dict(current_task),
            "job": dict(job_state),
        })


@app.route('/api/expand', methods=['POST'])
def api_expand():
    """月間スケジュール展開 API

    async: true（任意・12/5）で即応答し、結果は /api/expand/result でポーリングする。
    job_id（任意）は相関 ID として結果にエコーバックする。async が無ければ従来どおり同期。
    """
    global current_task, expand_result_store

    # 展開は月全体・全員の上書きで元に戻せない（8/31 の事故）。試しの指定と月の欠けは、押す前に断る（12/5）
    data = request.get_json(silent=True) or {}
    if data.get("dryRun") or data.get("dry_run"):
        return jsonify({"success": False, "error": "expand_has_no_dry_run（展開に試しの段はありません）"}), 400
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", str(data.get("month") or "")):
        return jsonify({"success": False, "error": "month_required（month は YYYY-MM で指定してください）"}), 400
    # 旗 engine.expand（既定 rpa）。mode・user_ids・limit は任意（12/5・lib/kaipoke_expand.py）
    from lib.kaipoke_expand import MODES, ExpandRefused, check_month, expand_with_engine
    # 12/5 PO：展開する月は来月〜いまの月＋3 か月だけ。いまの月と過ぎた月は、どちらの道でも断る
    if "allow_past" in data:
        return jsonify({"success": False, "error": "allow_past_not_accepted（いまの月と過ぎた月は展開できません）"}), 400
    try:
        check_month(data["month"])
    except ExpandRefused as e:
        return jsonify({"success": False, "error": str(e)}), 400
    mode, user_ids, limit = data.get("mode"), data.get("user_ids"), data.get("limit")
    if user_ids is not None and limit is not None:
        return jsonify({"success": False, "error": "limit_with_user_ids（limit と user_ids は一緒に使えません）"}), 400
    if mode is not None and mode not in MODES:
        return jsonify({"success": False, "error": f"mode_unknown（mode は {' / '.join(MODES)}）"}), 400
    if user_ids is not None and (not isinstance(user_ids, list) or not user_ids
                                 or not all(re.fullmatch(r"\d+", str(u)) for u in user_ids)):
        return jsonify({"success": False, "error": "user_ids_invalid（利用者の内部 ID の並び）"}), 400
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
        return jsonify({"success": False, "error": "limit_invalid（1 以上の整数）"}), 400

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409

        current_task = {
            "running": True,
            "command": "expand",
            "started_at": datetime.now().isoformat(),
        }

    thread_started = False
    try:
        apply_request_credentials(data)  # C-3: アプリ内設定の認証情報を反映
        month = data["month"]
        # 文字列の "false" などを async と取り違えないよう、真偽値の true だけを async とする
        async_mode = data.get("async") is True
        job_id = str(data.get("job_id") or "") or None

        clear_stop()  # 非常停止フラグをクリア
        add_log(f"expand 開始 (month={month}, async={async_mode})")
        print(f"\n=== API: expand 開始 (month={month}, async={async_mode}) ===")

        # headed=Trueで実行（VNCで見えるように）
        headless = data.get("headless", False)
        run_kwargs = dict(month=month, headless=headless, mode=mode,
                          user_ids=[str(u) for u in user_ids] if user_ids is not None else None,
                          limit=limit, log=add_log)

        # 走らせる前に store を初期化する（同期・async とも。/result が前回の結果を返さないように）
        with job_state_lock:
            expand_result_store = {"result": None, "completed_at": None, "error": None,
                                   "job_id": job_id, "month": month}

        if async_mode:
            def run_expand_async():
                global current_task, expand_result_store
                # BaseException（SystemExit など）でも store を置き、current_task を必ず空ける
                stored = {"result": None, "error": "expand_interrupted（展開が途中で止まりました）"}
                try:
                    try:
                        res = expand_with_engine(run_expand, **run_kwargs)
                        add_log(f"expand 完了: { {k: v for k, v in res.items() if k != 'users'} }")
                        stored = {"result": res, "error": None}
                    except ExpandRefused as e:
                        add_log(f"expand 断り: {e.reason}")
                        stored = {"result": None, "error": str(e)}
                    except Exception as e:
                        add_log(f"expand エラー: {e}")
                        print(f"エラー: {e}")
                        stored = {"result": None, "error": str(e)}
                finally:
                    # 結果を置いてから空ける（間のポーリングが no_result を見ないように）
                    with job_state_lock:
                        expand_result_store = {**stored, "completed_at": datetime.now().isoformat(),
                                               "job_id": job_id, "month": month}
                        current_task = {"running": False, "command": None, "started_at": None}

            threading.Thread(target=run_expand_async, daemon=True).start()
            thread_started = True
            return jsonify({
                "success": True,
                "async": True,
                "status": "started",
                "job_id": job_id,
                "month": month,
                "message": "展開を開始しました。/api/expand/result でポーリングしてください。",
            })

        try:
            result = expand_with_engine(run_expand, **run_kwargs)
        except BaseException as e:
            # 同期で走らせた結果も /result に置く（前の async の結果を返さないように）
            with job_state_lock:
                expand_result_store = {"result": None, "error": str(e) or type(e).__name__,
                                       "completed_at": datetime.now().isoformat(),
                                       "job_id": job_id, "month": month}
            raise
        with job_state_lock:
            expand_result_store = {"result": result, "error": None,
                                   "completed_at": datetime.now().isoformat(),
                                   "job_id": job_id, "month": month}

        # 記録に利用者のお名前（users[]）は書かない
        add_log(f"expand 完了: { {k: v for k, v in result.items() if k != 'users'} }")
        return jsonify({
            "success": True,
            "result": result,
        })

    except ExpandRefused as e:
        add_log(f"expand 断り: {e.reason}")
        return jsonify({"success": False, "error": str(e)}), 400

    except Exception as e:
        add_log(f"expand エラー: {e}")
        print(f"エラー: {e}")
        return jsonify({
            "success": False,
            "error": str(e),
        }), 500

    finally:
        # スレッドを起こしたときはスレッドの中で空ける。それ以外（同期・起こす前の例外）はここで空ける
        if not thread_started:
            with job_state_lock:
                current_task = {"running": False, "command": None, "started_at": None}


@app.route('/api/expand/result', methods=['GET'])
def api_expand_result():
    """月の展開の結果を取得（ポーリング用・12/5）

    - status=running: まだ実行中
    - status=completed: 完了（result あり。users[] にお名前と結果）
    - status=failed: エラーで終了（error あり）
    - status=no_result: まだ一度も実行されていない（RPA 再起動後を含む）
    job_id は起動時に渡された相関 ID のエコーバック。呼び出し側は一致を確かめること。
    """
    with job_state_lock:
        running = current_task.get("running", False) and current_task.get("command") == "expand"
        started_at = current_task.get("started_at")
        store = dict(expand_result_store)

    base = {"job_id": store.get("job_id"), "month": store.get("month")}
    if running:
        return jsonify({"success": True, "status": "running", "started_at": started_at, **base})
    if store.get("error"):
        return jsonify({"success": False, "status": "failed", "error": store["error"],
                        "completed_at": store.get("completed_at"), **base})
    if store.get("result") is not None:
        return jsonify({"success": True, "status": "completed", "result": store["result"],
                        "completed_at": store.get("completed_at"), **base})
    return jsonify({"success": False, "status": "no_result", **base,
                    "message": "expand の結果がありません。先に /api/expand を async で呼び出してください。"})


STALE_CSV_ERROR = "CSV が更新されませんでした (stale)"
EXPORT_FAILED_ERROR = "CSV出力に失敗しました"
UNREADABLE_CSV_ERROR = "CSV を読めませんでした"

# ファイル更新時刻の粒度対策の許容誤差（秒）。
# NTFS のタイムスタンプ粒度は約15.6msあり、time.time() より僅かに古い値になり得るため、
# 直前に書かれたファイルを stale と誤判定しないよう余裕を持たせる。
# 実際の stale（前回実行の残骸）は分〜日単位で古いので判定には影響しない。
MTIME_TOLERANCE_SEC = 2.0


def _file_sha256(path: Path) -> str:
    """ファイル内容の SHA-256（16進）"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_csv_text(path: Path):
    """CSVをエンコーディング総当たりで読む。読めなければ None。"""
    for enc in ["cp932", "utf-8-sig", "utf-8"]:
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return None


def _drive_name_for_division(filename: str, division: str) -> str:
    """実績は予定と別名にする（Drive上でも予定を上書きしない）。"""
    if division != "actual":
        return filename
    if filename.endswith(".csv"):
        return f"{filename[:-4]}_actual.csv"
    return f"{filename}_actual"


def _run_export_core(data):
    """export処理の共通ロジック。結果dictを返す。"""
    month = data.get("month", "2026-04")
    out_path = data.get("out_path")
    auto_drive_upload = data.get("auto_drive_upload", False)
    week_start = data.get("week_start")  # "2026-04-06" or "20260406"
    week_end = data.get("week_end")       # "2026-04-12" or "20260412"
    division = data.get("division", "plan")

    try:
        validate_division(division)
    except ValueError as e:
        add_log(f"export division 不正: {division!r}")
        return {
            "success": False,
            "status_code": 400,
            "error": str(e),
            "division": division,
            "csv_content": None,
            "row_count": None,
            "file_size_bytes": None,
            "export_timestamp": datetime.now(timezone.utc).isoformat(),
        }

    if out_path is None:
        out_path = str(default_export_path(month, division))

    headless = data.get("headless", False)
    add_log(f"export 実行 division={division} path={out_path}")

    # stale 判定用: run_export 呼び出し前の時刻を記録
    started_ts = time.time()

    # 旗 engine.export（既定 "rpa"＝今のまま run_export を呼ぶ）
    result = export_with_engine(
        run_export,
        month=month,
        out_path=out_path,
        headless=headless,
        division=division,
        log=add_log,
    )

    result["division"] = division

    # CSVのハッシュ・更新時刻（存在すれば常に付ける＝stale調査用）
    csv_path = Path(result.get("file_path", out_path))
    csv_mtime_ts = None
    if csv_path.exists():
        csv_mtime_ts = csv_path.stat().st_mtime
        result["csv_sha256"] = _file_sha256(csv_path)
        result["csv_mtime"] = datetime.fromtimestamp(
            csv_mtime_ts, tz=timezone.utc
        ).isoformat()
    else:
        result["csv_sha256"] = None
        result["csv_mtime"] = None

    # CSV内容をレスポンスに含める（成功 かつ ファイルが今回更新された場合のみ）
    is_fresh = (
        csv_mtime_ts is not None
        and csv_mtime_ts >= started_ts - MTIME_TOLERANCE_SEC
    )
    csv_content = None
    if result.get("success") and is_fresh:
        csv_content = _read_csv_text(csv_path)

    if csv_content is not None:
        result["csv_content"] = csv_content
        result["row_count"] = csv_content.count("\n")
        result["file_size_bytes"] = csv_path.stat().st_size
    else:
        # 古いファイル・失敗・読めないファイルの中身は返さない（STALE事故の防止）
        result["csv_content"] = None
        result["row_count"] = None
        result["file_size_bytes"] = None

        if not result.get("success"):
            # run_export 自体が失敗
            error = result.get("error") or EXPORT_FAILED_ERROR
        elif not is_fresh:
            # 成功と言っているのにファイルが更新されていない
            error = STALE_CSV_ERROR
        else:
            # 新しいファイルはあるがデコードできない
            error = UNREADABLE_CSV_ERROR

        result["success"] = False
        result["error"] = error
        add_log(f"export 失敗 division={division} error={error}")

    # export_timestamp を追加（ISO 8601・UTC）
    result["export_timestamp"] = datetime.now(timezone.utc).isoformat()

    # drive_file 情報を追加（GAS側でDriveアップロードする際に使用）
    try:
        config = load_drive_config()
        folder_id = config.get("folder_id")
        if folder_id:
            month_str = month.replace("-", "")
            drive_filename = config.get("current_csv_name", "kaipoke_export_{month}.csv")
            drive_filename = drive_filename.replace("{month}", month_str)
            drive_filename = _drive_name_for_division(drive_filename, division)
            result["drive_file"] = {
                "filename": drive_filename,
                "folder_id": folder_id,
            }
            # week_start/week_end が指定された場合、検証用ファイル名も追加
            if week_start and week_end:
                ws = week_start.replace("-", "")
                we = week_end.replace("-", "")
                result["drive_file"]["verification_filename"] = f"kaipoke_current_{ws}_{we}_post_apply.csv"
    except Exception:
        pass

    # Google Driveに自動アップロード（Shared Drive使用時のみ有効）
    if auto_drive_upload and result.get("success"):
        try:
            config = load_drive_config()
            folder_id = config.get("folder_id")
            if folder_id:
                month_str = month.replace("-", "")
                drive_filename = config.get("current_csv_name", "kaipoke_export_{month}.csv")
                drive_filename = drive_filename.replace("{month}", month_str)
                drive_filename = _drive_name_for_division(drive_filename, division)
                file_id = upload_to_drive(
                    str(csv_path), folder_id, filename=drive_filename
                )
                if file_id:
                    result["drive_file_id"] = file_id
                    result["drive_filename"] = drive_filename
                    add_log(f"Driveアップロード完了: {drive_filename}")
                else:
                    add_log("Driveアップロードに失敗（サービスアカウント未設定の可能性）")
            else:
                add_log("Drive folder_idが未設定です")
        except Exception as e:
            add_log(f"Driveアップロードエラー: {e}")
            result["drive_error"] = str(e)

    return result


@app.route('/api/export', methods=['POST'])
def api_export():
    """CSV出力 API（Drive自動保存対応・非同期モード対応）"""
    global current_task, export_result_store

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409
        current_task = {
            "running": True,
            "command": "export",
            "started_at": datetime.now().isoformat(),
        }

    async_mode = False
    try:
        data = request.get_json() or {}
        apply_request_credentials(data)  # C-3: アプリ内設定の認証情報を反映
        month = data.get("month", "2026-04")
        async_mode = data.get("async", False)
        division = data.get("division", "plan")

        # division の検証はスレッド起動前に行う（非同期でも即400を返す）
        try:
            validate_division(division)
        except ValueError as e:
            add_log(f"export division 不正: {division!r}")
            async_mode = False  # finally で current_task を解放させる
            return jsonify({
                "success": False,
                "error": str(e),
                "division": division,
            }), 400

        clear_stop()  # 非常停止フラグをクリア
        add_log(f"export 開始 (month={month}, division={division}, async={async_mode})")
        print(f"\n=== API: export 開始 (month={month}, division={division}, async={async_mode}) ===")

        if async_mode:
            # 非同期モード: バックグラウンドスレッドで実行し即座にレスポンス
            export_result_store = {"result": None, "completed_at": None, "error": None}

            # リクエストデータをコピー（Flaskリクエストコンテキスト外で使用するため）
            request_data = dict(data)

            def run_export_async():
                global current_task, export_result_store
                try:
                    result = _run_export_core(request_data)
                    add_log(f"CSV出力完了 division={result.get('division')} path={result.get('file_path')} success={result.get('success')}")
                    with job_state_lock:
                        export_result_store = {
                            "result": result,
                            "completed_at": datetime.now().isoformat(),
                            "error": None,
                        }
                except Exception as e:
                    add_log(f"export エラー: {e}")
                    print(f"エラー: {e}")
                    import traceback
                    traceback.print_exc()
                    with job_state_lock:
                        export_result_store = {
                            "result": None,
                            "completed_at": datetime.now().isoformat(),
                            "error": str(e),
                        }
                finally:
                    with job_state_lock:
                        current_task = {"running": False, "command": None, "started_at": None}

            thread = threading.Thread(target=run_export_async, daemon=True)
            thread.start()

            return jsonify({
                "success": True,
                "async": True,
                "message": "CSV出力を開始しました。/api/export/result でポーリングしてください。",
            })

        else:
            # 同期モード: 従来どおり結果を直接返す
            result = _run_export_core(data)
            add_log(f"CSV出力完了 division={result.get('division')} path={result.get('file_path')} success={result.get('success')}")
            return jsonify({
                "success": True,
                "result": result,
            })

    except Exception as e:
        add_log(f"export エラー: {e}")
        print(f"エラー: {e}")
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}
        return jsonify({
            "success": False,
            "error": str(e),
        }), 500

    finally:
        # 同期モードの場合のみここでリセット（非同期はスレッド内でリセット）
        if not async_mode:
            with job_state_lock:
                current_task = {"running": False, "command": None, "started_at": None}


@app.route('/api/export/result', methods=['GET'])
def api_export_result():
    """CSV出力の結果を取得（ポーリング用）

    GASから定期的に呼び出し、exportが完了したかを確認する。
    - status=running: まだ実行中
    - status=completed: 完了（結果あり、csv_content含む）
    - status=error: エラーで終了
    - status=no_result: まだ一度も実行されていない
    """
    with job_state_lock:
        running = current_task.get("running", False) and current_task.get("command") == "export"

    if running:
        return jsonify({
            "success": True,
            "status": "running",
            "message": "CSV出力中...",
            "started_at": current_task.get("started_at"),
        })

    # 完了済み
    with job_state_lock:
        store = dict(export_result_store)

    if store.get("error"):
        return jsonify({
            "success": False,
            "status": "error",
            "error": store["error"],
            "completed_at": store.get("completed_at"),
        })

    if store.get("result"):
        return jsonify({
            "success": True,
            "status": "completed",
            "result": store["result"],
            "completed_at": store.get("completed_at"),
        })

    # まだ一度も実行されていない
    return jsonify({
        "success": False,
        "status": "no_result",
        "message": "export結果がありません。先に /api/export を呼び出してください。",
    })


@app.route('/api/individual-tasks', methods=['POST'])
def api_individual_tasks():
    """個別業務(イベント)取得 API — read-only・非同期モード対応 (~60-90s)

    職員スケジュール画面(週間)から個別業務 (onclick が showIndividualEdit の行) をパースして返す。
    カイポケへの書込は一切しない。CareFlow「イベント取り込み」の取得側。

    payload: { "date": "YYYY-MM-DD"(必須・この日を含む週を取得),
               "credentials": {...}(任意・C-3),
               "async": true(任意・即応答し /api/individual-tasks/result でポーリング),
               "job_id": "..."(任意・asyncの相関ID・resultにエコーバック) }
    """
    global current_task, individual_tasks_result_store

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409
        current_task = {
            "running": True,
            "command": "individual_tasks",
            "started_at": datetime.now().isoformat(),
        }

    async_mode = False
    try:
        data = request.get_json() or {}
        apply_request_credentials(data)  # C-3: アプリ内設定の認証情報を反映
        date_str = str(data.get("date") or "")
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            return jsonify({
                "success": False,
                "error": "date (YYYY-MM-DD) が必要です",
            }), 400

        async_mode = bool(data.get("async", False))
        job_id = str(data.get("job_id") or "") or None

        clear_stop()
        add_log(f"individual-tasks 開始 (date={date_str}, async={async_mode})")
        print(f"\n=== API: individual-tasks 開始 (date={date_str}, async={async_mode}) ===")

        # 他オペ (export/expand) と同じく既定は headed — Xvfb 上に描画され
        # ライブモニター (VNC) で進行が見える。payload で headless 上書き可。
        headless = data.get("headless", False)

        if async_mode:
            # 非同期モード: スレッド起動前に store を初期化しておく (起動直後の
            # ポーリングが前回ジョブの残骸を拾わないように job_id をここで確定)。
            with job_state_lock:
                individual_tasks_result_store = {
                    "result": None,
                    "completed_at": None,
                    "error": None,
                    "job_id": job_id,
                }

            def run_individual_tasks_async():
                global current_task, individual_tasks_result_store
                try:
                    result = events_with_engine(run_individual_tasks, date_str, headless=headless, log=add_log)
                    add_log(
                        f"individual-tasks 完了: {len(result.get('tasks', []))}件 "
                        f"(週 {result.get('week_start')}〜{result.get('week_end')})"
                    )
                    with job_state_lock:
                        individual_tasks_result_store = {
                            "result": result,
                            "completed_at": datetime.now().isoformat(),
                            "error": None,
                            "job_id": job_id,
                        }
                except Exception as e:
                    add_log(f"individual-tasks エラー: {e}")
                    print(f"エラー: {e}")
                    import traceback
                    traceback.print_exc()
                    with job_state_lock:
                        individual_tasks_result_store = {
                            "result": None,
                            "completed_at": datetime.now().isoformat(),
                            "error": str(e),
                            "job_id": job_id,
                        }
                finally:
                    with job_state_lock:
                        current_task = {"running": False, "command": None, "started_at": None}

            thread = threading.Thread(target=run_individual_tasks_async, daemon=True)
            thread.start()

            return jsonify({
                "success": True,
                "async": True,
                "job_id": job_id,
                "message": "個別業務の取得を開始しました。/api/individual-tasks/result でポーリングしてください。",
            })

        # 同期モード: 従来どおり結果を直接返す (旧CareFlow互換)
        result = events_with_engine(run_individual_tasks, date_str, headless=headless, log=add_log)
        add_log(
            f"individual-tasks 完了: {len(result.get('tasks', []))}件 "
            f"(週 {result.get('week_start')}〜{result.get('week_end')})"
        )
        return jsonify({"success": True, "result": result})

    except Exception as e:
        add_log(f"individual-tasks エラー: {e}")
        print(f"エラー: {e}")
        import traceback
        traceback.print_exc()
        # async スレッド起動前の例外でスロットが塞がったままにならないよう明示リセット
        # (export と同型。thread.start() 後は即 return するためここには来ない)
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}
        return jsonify({"success": False, "error": str(e)}), 500

    finally:
        # 同期モードの場合のみここでリセット（非同期はスレッド内でリセット）
        if not async_mode:
            with job_state_lock:
                current_task = {"running": False, "command": None, "started_at": None}


@app.route('/api/individual-tasks/result', methods=['GET'])
def api_individual_tasks_result():
    """個別業務(イベント)取得の結果を取得（ポーリング用・/api/export/result の同型）

    - status=running: まだ実行中
    - status=completed: 完了（result あり）
    - status=error: エラーで終了
    - status=no_result: まだ一度も実行されていない（RPA再起動後を含む）
    job_id は起動時に渡された相関IDのエコーバック。呼び出し側は一致を検証すること。
    """
    with job_state_lock:
        running = (
            current_task.get("running", False)
            and current_task.get("command") == "individual_tasks"
        )
        started_at = current_task.get("started_at")
        store = dict(individual_tasks_result_store)

    if running:
        return jsonify({
            "success": True,
            "status": "running",
            "job_id": store.get("job_id"),
            "started_at": started_at,
        })

    if store.get("error"):
        return jsonify({
            "success": False,
            "status": "error",
            "job_id": store.get("job_id"),
            "error": store["error"],
            "completed_at": store.get("completed_at"),
        })

    if store.get("result"):
        return jsonify({
            "success": True,
            "status": "completed",
            "job_id": store.get("job_id"),
            "result": store["result"],
            "completed_at": store.get("completed_at"),
        })

    return jsonify({
        "success": False,
        "status": "no_result",
        "job_id": store.get("job_id"),
        "message": "individual-tasks 結果がありません。先に /api/individual-tasks を呼び出してください。",
    })


@app.route('/api/individual-tasks-apply', methods=['POST'])
def api_individual_tasks_apply():
    """個別業務(イベント)書き込み API — Phase 3 (kaipoke-event-two-way-design.md §3-①)

    職員スケジュール画面へ個別業務を新規登録する (更新・削除はしない)。
    重複 (同 staff×日×時刻×名称) は skip。async:true + job_id 推奨 (CareFlow は
    /api/individual-tasks-apply/result でポーリング)。

    payload: { "items": [{external_ref, staff_internal_id, date, start, end, title}],
               "deletes": [{external_ref, external_key, date, start, end, title}](任意・12/6),
               "credentials": {...}(任意), "async": true, "job_id": "..." }

    deletes（12/6・kaipoke-event-delete-design-2026-12-06.md §3-4）は items とは別の欄で、旗 events_delete が
    http のときだけ items より先に消す。deletes があれば items は空でもよい。
    """
    global current_task, individual_tasks_apply_result_store
    from commands.individual_tasks_apply import run_individual_tasks_apply
    # 旗 engine.events_write（既定 rpa＝今のまま run_individual_tasks_apply を呼ぶ）。http は lib/kaipoke_events.py（段階 5）
    from lib.kaipoke_events import individual_tasks_apply_with_engine

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409
        current_task = {
            "running": True,
            "command": "individual_tasks_apply",
            "started_at": datetime.now().isoformat(),
        }

    async_mode = False
    try:
        data = request.get_json() or {}
        apply_request_credentials(data)
        items = data.get("items")
        deletes = data.get("deletes")
        if deletes is not None and not isinstance(deletes, list):
            return jsonify({"success": False, "error": "deletes は配列です"}), 400
        if deletes and items is None:
            items = []
        if not isinstance(items, list) or not (items or deletes):
            return jsonify({"success": False, "error": "items (非空配列) が必要です"}), 400
        apply_kw = {"deletes": deletes} if deletes else {}

        async_mode = bool(data.get("async", False))
        job_id = str(data.get("job_id") or "") or None
        headless = data.get("headless", False)

        clear_stop()
        add_log(f"individual-tasks-apply 開始 ({len(items)}件, async={async_mode})"
                + (f"・削除 {len(deletes)}件" if deletes else ""))
        print(f"=== API: individual-tasks-apply 開始 ({len(items)}件) ===")

        if async_mode:
            with job_state_lock:
                individual_tasks_apply_result_store = {
                    "result": None, "completed_at": None, "error": None, "job_id": job_id,
                }

            def run_apply_async_events():
                global current_task, individual_tasks_apply_result_store
                try:
                    result = individual_tasks_apply_with_engine(
                        run_individual_tasks_apply, items, headless=headless, log=add_log, **apply_kw)
                    add_log(f"individual-tasks-apply 完了: ok={result.get('ok')}/{result.get('total')}")
                    with job_state_lock:
                        individual_tasks_apply_result_store = {
                            "result": result, "completed_at": datetime.now().isoformat(),
                            "error": None, "job_id": job_id,
                        }
                except Exception as e:
                    add_log(f"individual-tasks-apply エラー: {e}")
                    import traceback
                    traceback.print_exc()
                    with job_state_lock:
                        individual_tasks_apply_result_store = {
                            "result": None, "completed_at": datetime.now().isoformat(),
                            "error": str(e), "job_id": job_id,
                        }
                finally:
                    with job_state_lock:
                        current_task = {"running": False, "command": None, "started_at": None}

            thread = threading.Thread(target=run_apply_async_events, daemon=True)
            thread.start()
            return jsonify({"success": True, "async": True, "job_id": job_id})

        result = individual_tasks_apply_with_engine(
            run_individual_tasks_apply, items, headless=headless, log=add_log, **apply_kw)
        add_log(f"individual-tasks-apply 完了: ok={result.get('ok')}/{result.get('total')}")
        return jsonify({"success": True, "result": result})

    except Exception as e:
        add_log(f"individual-tasks-apply エラー: {e}")
        import traceback
        traceback.print_exc()
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}
        return jsonify({"success": False, "error": str(e)}), 500

    finally:
        if not async_mode:
            with job_state_lock:
                current_task = {"running": False, "command": None, "started_at": None}


@app.route('/api/individual-tasks-apply/result', methods=['GET'])
def api_individual_tasks_apply_result():
    """イベント書き込みの結果取得（ポーリング用・individual-tasks/result と同型）"""
    with job_state_lock:
        running = (
            current_task.get("running", False)
            and current_task.get("command") == "individual_tasks_apply"
        )
        started_at = current_task.get("started_at")
        store = dict(individual_tasks_apply_result_store)

    if running:
        return jsonify({"success": True, "status": "running",
                        "job_id": store.get("job_id"), "started_at": started_at})
    if store.get("error"):
        return jsonify({"success": False, "status": "error",
                        "job_id": store.get("job_id"), "error": store["error"],
                        "completed_at": store.get("completed_at")})
    if store.get("result"):
        return jsonify({"success": True, "status": "completed",
                        "job_id": store.get("job_id"), "result": store["result"],
                        "completed_at": store.get("completed_at")})
    return jsonify({"success": False, "status": "no_result",
                    "job_id": store.get("job_id"),
                    "message": "individual-tasks-apply 結果がありません。"})


@app.route('/api/apply', methods=['POST'])
def api_apply():
    """差分適用 API（非同期実行 — Cloudflare 524タイムアウト対策）

    即座にレスポンスを返し、バックグラウンドで適用処理を実行する。
    GASは /api/apply/result でポーリングして結果を取得する。
    """
    global current_task, apply_result_store

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409

        current_task = {
            "running": True,
            "command": "apply",
            "started_at": datetime.now().isoformat(),
        }

    try:
        data = request.get_json() or {}
        apply_request_credentials(data)  # C-3: アプリ内設定の認証情報を反映
        month = data.get("month", "2026-04")
        correction_sheet = data.get("correction_sheet", "data/correction_sheet.json")
        correction_data = data.get("correction_data")  # インラインデータ
        dry_run = data.get("dry_run", True)
        headed = data.get("headed", True)  # デフォルトでVNC表示
        limit = data.get("limit")
        action_filter = data.get("action_filter")  # "edit", "add", "delete", "date_change"
        business_type_filter = data.get("business_type_filter")  # "医療保険", "介護保険", "イベント"
        target_users = data.get("target_users")  # ["山田太郎", "佐藤花子"]

        # インラインデータが提供された場合、ファイルに保存
        if correction_data:
            import json
            # correction_data が配列の場合は dict でラップ
            if isinstance(correction_data, list):
                correction_data = {"corrections": correction_data}
            correction_sheet = "data/correction_sheet.json"
            Path("data").mkdir(parents=True, exist_ok=True)
            with open(correction_sheet, "w", encoding="utf-8") as f:
                json.dump(correction_data, f, ensure_ascii=False, indent=2)
            add_log("インラインcorrectionデータをファイルに保存")

        if not Path(correction_sheet).exists():
            with job_state_lock:
                current_task = {"running": False, "command": None, "started_at": None}
            return jsonify({
                "success": False,
                "error": f"修正シートが見つかりません: {correction_sheet}",
            }), 404

        clear_stop()  # 非常停止フラグをクリア
        filter_info = ""
        if action_filter:
            filter_info += f", action={action_filter}"
        if business_type_filter:
            filter_info += f", business_type={business_type_filter}"
        if target_users:
            filter_info += f", users={target_users}"
        if limit:
            filter_info += f", limit={limit}"
        add_log(f"apply 開始 (month={month}, dry_run={dry_run}{filter_info})")
        print(f"\n=== API: apply 開始 (month={month}, dry_run={dry_run}{filter_info}) ===")

        # 結果ストア・進捗をリセット
        apply_result_store = {"result": None, "completed_at": None, "error": None}
        apply_progress = {
            "processed": 0, "total": 0, "phase": "starting",
            "current_name": "", "success": 0, "failed": 0, "skipped": 0, "unknown": 0,
            "updated_at": datetime.now().isoformat(),
        }

        # バックグラウンドスレッドで実行
        def run_apply_async():
            global current_task, apply_result_store, apply_progress

            # 進捗コールバック
            def on_progress(progress_data):
                with job_state_lock:
                    apply_progress.update(progress_data)
                    apply_progress["updated_at"] = datetime.now().isoformat()

            try:
                # 旗 engine.apply_*（既定 rpa＝今のまま run_auto_apply をそのまま呼ぶ）。
                # http の行は lib/kaipoke_apply.py（段階 4）で先に送り、残りを run_auto_apply へ
                from lib.kaipoke_apply import apply_with_engine
                result = apply_with_engine(
                    run_auto_apply,
                    correction_sheet=correction_sheet,
                    month=month,
                    headless=not headed,
                    dry_run=dry_run,
                    limit=limit,
                    action_filter=action_filter,
                    business_type_filter=business_type_filter,
                    target_users=target_users,
                    progress_callback=on_progress,
                    log=add_log,
                )
                # 2026-08-21 (#8): 実行ログの尻尾を結果に添付 (失敗解析用)。
                # エンジンの print は supervisor 経由で api.log へ入るため、
                # 完了直後の末尾 ~30KB がこの実行のログをほぼ確実に含む。
                try:
                    with open("/var/log/supervisor/api.log", "rb") as _lf:
                        _lf.seek(0, 2)
                        _sz = _lf.tell()
                        _lf.seek(max(0, _sz - 30000))
                        result["log_tail"] = _lf.read().decode("utf-8", errors="replace")
                except Exception as _le:
                    result["log_tail"] = f"(log capture failed: {_le})"
                add_log(f"apply 完了: success={result.get('success', 0)}, failed={result.get('failed', 0)}")
                with job_state_lock:
                    apply_result_store = {
                        "result": result,
                        "completed_at": datetime.now().isoformat(),
                        "error": None,
                    }
            except Exception as e:
                add_log(f"apply エラー: {e}")
                print(f"エラー: {e}")
                import traceback
                traceback.print_exc()
                with job_state_lock:
                    apply_result_store = {
                        "result": None,
                        "completed_at": datetime.now().isoformat(),
                        "error": str(e),
                    }
            finally:
                with job_state_lock:
                    current_task = {"running": False, "command": None, "started_at": None}

        thread = threading.Thread(target=run_apply_async, daemon=True)
        thread.start()

        return jsonify({
            "success": True,
            "async": True,
            "message": "差分適用を開始しました。/api/apply/result でポーリングしてください。",
        })

    except Exception as e:
        add_log(f"apply 開始エラー: {e}")
        print(f"エラー: {e}")
        import traceback
        traceback.print_exc()
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}
        return jsonify({
            "success": False,
            "error": str(e),
        }), 500


@app.route('/api/apply/result', methods=['GET'])
def api_apply_result():
    """差分適用の結果を取得（ポーリング用）

    GASから定期的に呼び出し、適用が完了したかを確認する。
    - running=true: まだ実行中
    - running=false + result: 完了（結果あり）
    - running=false + error: エラーで終了
    """
    with job_state_lock:
        running = current_task.get("running", False) and current_task.get("command") == "apply"

    if running:
        with job_state_lock:
            progress = dict(apply_progress)
        return jsonify({
            "success": True,
            "status": "running",
            "message": "適用処理を実行中です...",
            "started_at": current_task.get("started_at"),
            "progress": progress,
        })

    # 完了済み
    with job_state_lock:
        store = dict(apply_result_store)

    if store.get("error"):
        return jsonify({
            "success": False,
            "status": "error",
            "error": store["error"],
            "completed_at": store.get("completed_at"),
        })

    if store.get("result"):
        return jsonify({
            "success": True,
            "status": "completed",
            "result": store["result"],
            "completed_at": store.get("completed_at"),
        })

    # まだ一度も実行されていない
    return jsonify({
        "success": False,
        "status": "no_result",
        "message": "適用結果がありません。先に /api/apply を呼び出してください。",
    })


# actual-time(実績時刻の書き換え)結果ストア (individual-tasks-apply と同じ流儀)
actual_time_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
    "job_id": None,
}
actual_time_progress = {}


@app.route('/api/actual-time/apply', methods=['POST'])
def api_actual_time_apply():
    """実績時刻の書き換え API (ACTUAL_TIME_EDIT_SPEC.md)

    月間スケジュール一覧の実績側の行の開始・終了時刻を、その場で書き換える。
    常に非同期: 202 を返し、結果は /api/actual-time/result でポーリングする。

    payload: { "month": "2026-10", "dry_run": true(既定),
               "items": [{item_id, user_name, date, old_start, old_end, staff1, new_start, new_end}],
               "job_id": "...", "headed": true, "credentials": {...}(任意) }
    """
    global current_task, actual_time_result_store, actual_time_progress
    from commands.actual_time_edit import validate_request, run_actual_time_edit
    from lib.kaipoke_actual import actual_time_with_engine

    data = request.get_json(silent=True) or {}
    month = data.get("month")
    items, errors = validate_request(month, data.get("items"))
    if errors:
        return jsonify({"success": False, "error": "入力が不正です", "errors": errors[:50]}), 400
    dry_run = data.get("dry_run", True)
    if not isinstance(dry_run, bool):
        return jsonify({"success": False, "error": "dry_run は true/false で指定してください"}), 400
    job_id = str(data.get("job_id") or "") or None
    headed = data.get("headed", True)
    if not isinstance(headed, bool):
        return jsonify({"success": False, "error": "headed は true/false で指定してください"}), 400

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409
        current_task = {
            "running": True,
            "command": "actual_time",
            "started_at": datetime.now().isoformat(),
        }
        actual_time_result_store = {
            "result": None, "completed_at": None, "error": None, "job_id": job_id,
        }
        actual_time_progress = {"processed": 0, "total": len(items),
                                "updated_at": datetime.now().isoformat()}

    try:
        apply_request_credentials(data)
        clear_stop()
        add_log(f"actual-time 開始 (month={month}, {len(items)}件, dry_run={dry_run}, job_id={job_id})")

        def on_progress(p):
            with job_state_lock:
                actual_time_progress.update(p)
                actual_time_progress["updated_at"] = datetime.now().isoformat()

        def run_actual_time_async():
            global current_task, actual_time_result_store
            try:
                # 旗 engine.actual（既定 rpa＝今のまま）。http は lib/kaipoke_actual.py（段階 3）
                result = actual_time_with_engine(run_actual_time_edit, items, month, dry_run=dry_run,
                                                 headless=not headed, progress_callback=on_progress,
                                                 log=add_log)
                add_log(f"actual-time 完了: success={result.get('success')} "
                        f"dry_run_ok={result.get('dry_run_ok')} failed={result.get('failed')}")
                with job_state_lock:
                    actual_time_result_store = {
                        "result": result, "completed_at": datetime.now().isoformat(),
                        "error": None, "job_id": job_id,
                    }
            except Exception as e:
                add_log(f"actual-time エラー: {e}")
                import traceback
                traceback.print_exc()
                with job_state_lock:
                    actual_time_result_store = {
                        "result": None, "completed_at": datetime.now().isoformat(),
                        "error": str(e), "job_id": job_id,
                    }
            finally:
                with job_state_lock:
                    current_task = {"running": False, "command": None, "started_at": None}

        threading.Thread(target=run_actual_time_async, daemon=True).start()
        return jsonify({"success": True, "async": True, "job_id": job_id,
                        "total": len(items), "dry_run": dry_run}), 202

    except Exception as e:
        add_log(f"actual-time 開始エラー: {e}")
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/actual-time/result', methods=['GET'])
def api_actual_time_result():
    """実績時刻の書き換えの結果取得（ポーリング用・individual-tasks-apply/result と同型）"""
    with job_state_lock:
        running = (
            current_task.get("running", False)
            and str(current_task.get("command") or "").startswith("actual_time")
        )
        started_at = current_task.get("started_at")
        store = dict(actual_time_result_store)
        progress = dict(actual_time_progress)

    if running:
        return jsonify({"success": True, "status": "running", "job_id": store.get("job_id"),
                        "started_at": started_at, "progress": progress})
    if store.get("error"):
        return jsonify({"success": False, "status": "error", "job_id": store.get("job_id"),
                        "error": store["error"], "completed_at": store.get("completed_at")})
    if store.get("result"):
        return jsonify({"success": True, "status": "completed", "job_id": store.get("job_id"),
                        "result": store["result"], "completed_at": store.get("completed_at")})
    return jsonify({"success": False, "status": "no_result", "job_id": store.get("job_id"),
                    "message": "actual-time 結果がありません。"})


# care-record-time(記録書Ⅱの時刻の書き換え)結果ストア (actual-time と同じ流儀)
care_record_time_result_store = {
    "result": None,
    "completed_at": None,
    "error": None,
    "job_id": None,
}
care_record_time_progress = {}


@app.route('/api/care-record-time/apply', methods=['POST'])
def api_care_record_time_apply():
    """記録書Ⅱの「実際の訪問時間」だけを書き換える API (実績はそろえ済みの分のあとから)

    月間スケジュールの実績の行 (日付・実績の時刻・職員1) の記録書Ⅱを開き、時刻だけを選ぶ。
    常に非同期: 202 を返し、結果は /api/care-record-time/result でポーリングする。

    payload: { "month": "2026-10", "dry_run": true(既定),
               "items": [{item_id, date, patient, staff1, actual_start, actual_end,
                          old_start, old_end, new_start, new_end}],
               "job_id": "...", "headed": true, "credentials": {...}(任意) }
    """
    global current_task, care_record_time_result_store, care_record_time_progress
    from commands.care_record_time_edit import validate_request, run_care_record_time_edit
    from lib.kaipoke_actual import care_record_with_engine

    data = request.get_json(silent=True) or {}
    month = data.get("month")
    items, errors = validate_request(month, data.get("items"))
    if errors:
        return jsonify({"success": False, "error": "入力が不正です", "errors": errors[:50]}), 400
    dry_run = data.get("dry_run", True)
    if not isinstance(dry_run, bool):
        return jsonify({"success": False, "error": "dry_run は true/false で指定してください"}), 400
    job_id = str(data.get("job_id") or "") or None
    headed = data.get("headed", True)
    if not isinstance(headed, bool):
        return jsonify({"success": False, "error": "headed は true/false で指定してください"}), 400

    with job_state_lock:
        if current_task["running"] or connector_busy():
            return jsonify({
                "success": False,
                "error": "別のタスクが実行中です",
                "current_task": dict(current_task),
            }), 409
        current_task = {
            "running": True,
            "command": "care_record_time",
            "started_at": datetime.now().isoformat(),
        }
        care_record_time_result_store = {
            "result": None, "completed_at": None, "error": None, "job_id": job_id,
        }
        care_record_time_progress = {"processed": 0, "total": len(items),
                                     "updated_at": datetime.now().isoformat()}

    try:
        apply_request_credentials(data)
        clear_stop()
        add_log(f"care-record-time 開始 (month={month}, {len(items)}件, dry_run={dry_run}, job_id={job_id})")

        def on_progress(p):
            with job_state_lock:
                care_record_time_progress.update(p)
                care_record_time_progress["updated_at"] = datetime.now().isoformat()

        def run_care_record_time_async():
            global current_task, care_record_time_result_store
            try:
                # 旗 engine.care_record（既定 rpa＝今のまま）。http は接続のブラウザの画面（段階 3）
                result = care_record_with_engine(run_care_record_time_edit, items, month, dry_run=dry_run,
                                                 headless=not headed, progress_callback=on_progress,
                                                 log=add_log)
                add_log(f"care-record-time 完了: success={result.get('success')} "
                        f"dry_run_ok={result.get('dry_run_ok')} failed={result.get('failed')}")
                with job_state_lock:
                    care_record_time_result_store = {
                        "result": result, "completed_at": datetime.now().isoformat(),
                        "error": None, "job_id": job_id,
                    }
            except Exception as e:
                add_log(f"care-record-time エラー: {e}")
                import traceback
                traceback.print_exc()
                with job_state_lock:
                    care_record_time_result_store = {
                        "result": None, "completed_at": datetime.now().isoformat(),
                        "error": str(e), "job_id": job_id,
                    }
            finally:
                with job_state_lock:
                    current_task = {"running": False, "command": None, "started_at": None}

        threading.Thread(target=run_care_record_time_async, daemon=True).start()
        return jsonify({"success": True, "async": True, "job_id": job_id,
                        "total": len(items), "dry_run": dry_run}), 202

    except Exception as e:
        add_log(f"care-record-time 開始エラー: {e}")
        with job_state_lock:
            current_task = {"running": False, "command": None, "started_at": None}
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/care-record-time/result', methods=['GET'])
def api_care_record_time_result():
    """記録書Ⅱの時刻の書き換えの結果取得（ポーリング用・actual-time/result と同型）"""
    with job_state_lock:
        running = (
            current_task.get("running", False)
            and str(current_task.get("command") or "").startswith("care_record_time")
        )
        started_at = current_task.get("started_at")
        store = dict(care_record_time_result_store)
        progress = dict(care_record_time_progress)

    if running:
        return jsonify({"success": True, "status": "running", "job_id": store.get("job_id"),
                        "started_at": started_at, "progress": progress})
    if store.get("error"):
        return jsonify({"success": False, "status": "error", "job_id": store.get("job_id"),
                        "error": store["error"], "completed_at": store.get("completed_at")})
    if store.get("result"):
        return jsonify({"success": True, "status": "completed", "job_id": store.get("job_id"),
                        "result": store["result"], "completed_at": store.get("completed_at")})
    return jsonify({"success": False, "status": "no_result", "job_id": store.get("job_id"),
                    "message": "care-record-time 結果がありません。"})


@app.route('/api/config', methods=['GET', 'POST'])
def api_config():
    """設定 API"""
    if request.method == 'GET':
        config = load_drive_config()
        return jsonify({
            "success": True,
            "config": config,
            "engine": load_engine_config(),
        })

    else:  # POST
        try:
            data = request.get_json() or {}
            config = load_drive_config()

            # 旗 engine.*（"rpa" か "http"）。値が正しくなければ何も変えずに 400
            engine = None
            if "engine" in data:
                try:
                    engine = save_engine_config(data["engine"])
                except ValueError as e:
                    return jsonify({"success": False, "error": str(e)}), 400
                add_log(f"engine を変えました: {engine}")

            if "folder_id" in data:
                config["folder_id"] = data["folder_id"]

            save_drive_config(config)

            return jsonify({
                "success": True,
                "config": config,
                "engine": engine or load_engine_config(),
            })

        except Exception as e:
            return jsonify({
                "success": False,
                "error": str(e),
            }), 500


@app.route('/api/diff', methods=['POST'])
def api_diff():
    """差分確認 API（CSV内容受信 / Drive自動読み込み対応）"""
    try:
        import json as json_module
        data = request.get_json() or {}
        apply_request_credentials(data)  # C-3: アプリ内設定の認証情報を反映

        # パターンA: Driveから自動読み込み
        use_drive = data.get("use_drive", False)
        # パターンB: CSVコンテンツ直接送信
        current_csv_content = data.get("current_csv_content")
        optimized_csv_content = data.get("optimized_csv_content")
        # パターンC: 既存のファイルパス指定
        current_csv = data.get("current_csv")
        optimized_csv = data.get("optimized_csv")

        month = data.get("month", "2026-04")
        week_start = data.get("week_start")
        week_end = data.get("week_end")
        output_path = data.get("output_path", "data/correction_sheet.json")

        # week_start/week_end を日の数値(int)に変換
        # YYYYMMDD形式 (例: "20260202") → 日のみ (例: 2)
        # YYYY-MM-DD形式 (例: "2026-02-02") → 日のみ (例: 2)
        # 数値のみ (例: "2") → そのまま
        week_start_day = None
        week_end_day = None
        if week_start:
            ws_clean = str(week_start).replace("-", "")
            if len(ws_clean) == 8:  # YYYYMMDD
                week_start_day = int(ws_clean[6:8])
            else:
                week_start_day = int(ws_clean)
        if week_end:
            we_clean = str(week_end).replace("-", "")
            if len(we_clean) == 8:  # YYYYMMDD
                week_end_day = int(we_clean[6:8])
            else:
                week_end_day = int(we_clean)

        add_log(f"diff 開始 (month={month}, week={week_start_day}-{week_end_day})")
        print(f"[DEBUG /api/diff] リクエストパラメータ:")
        print(f"  use_drive={use_drive}, month={month}")
        print(f"  week_start={week_start} → day={week_start_day}")
        print(f"  week_end={week_end} → day={week_end_day}")
        print(f"  current_csv={current_csv}, optimized_csv={optimized_csv}")
        print(f"  current_csv_content: {'あり (' + str(len(current_csv_content)) + '文字)' if current_csv_content else 'なし'}")
        print(f"  optimized_csv_content: {'あり (' + str(len(optimized_csv_content)) + '文字)' if optimized_csv_content else 'なし'}")

        corrections = None

        # パターンA: Driveから自動ダウンロード
        if use_drive:
            config = load_drive_config()
            folder_id = config.get("folder_id")
            if not folder_id:
                return jsonify({"success": False, "error": "Drive folder_idが未設定です"}), 400

            month_str = month.replace("-", "")
            current_name = config.get("current_csv_name", "kaipoke_current_{month}.csv").replace("{month}", month_str)

            # 最適化CSVは週単位: week_start, week_end (YYYYMMDD) が必要
            if not week_start or not week_end:
                return jsonify({"success": False, "error": "use_drive=true の場合、week_start と week_end (YYYYMMDD形式) が必要です"}), 400
            ws = week_start.replace("-", "")
            we = week_end.replace("-", "")
            optimized_name = config.get("optimized_csv_name", "gas_optimized_{week_start}_{week_end}.csv")
            optimized_name = optimized_name.replace("{week_start}", ws).replace("{week_end}", we)

            print(f"[DEBUG /api/diff] パターンA: Drive自動ダウンロード")
            print(f"  current_name: {current_name}")
            print(f"  optimized_name: {optimized_name}")
            print(f"  folder_id: {folder_id}")

            # Driveからダウンロード
            current_file_id = find_file_by_name(folder_id, current_name)
            optimized_file_id = find_file_by_name(folder_id, optimized_name)
            print(f"  current_file_id: {current_file_id}")
            print(f"  optimized_file_id: {optimized_file_id}")

            if not current_file_id:
                return jsonify({"success": False, "error": f"Driveに {current_name} が見つかりません"}), 404
            if not optimized_file_id:
                return jsonify({"success": False, "error": f"Driveに {optimized_name} が見つかりません"}), 404

            Path("data").mkdir(parents=True, exist_ok=True)
            current_local = f"data/{current_name}"
            optimized_local = f"data/{optimized_name}"

            if not download_from_drive(current_file_id, current_local):
                return jsonify({"success": False, "error": f"{current_name} のダウンロードに失敗"}), 500
            if not download_from_drive(optimized_file_id, optimized_local):
                return jsonify({"success": False, "error": f"{optimized_name} のダウンロードに失敗"}), 500

            # ダウンロードしたファイルのサイズを確認
            cur_size = os.path.getsize(current_local) if os.path.exists(current_local) else 0
            opt_size = os.path.getsize(optimized_local) if os.path.exists(optimized_local) else 0
            print(f"  [DEBUG] ダウンロード完了: current={cur_size}bytes, optimized={opt_size}bytes")

            corrections = compare_schedules(
                current_csv=current_local,
                optimized_csv=optimized_local,
                target_week_start=week_start_day,
                target_week_end=week_end_day,
            )

        # パターンB: CSVコンテンツ直接送信
        elif current_csv_content and optimized_csv_content:
            print(f"[DEBUG /api/diff] パターンB: CSVコンテンツ直接送信")
            corrections = compare_schedules_from_content(
                current_content=current_csv_content,
                optimized_content=optimized_csv_content,
                target_week_start=week_start_day,
                target_week_end=week_end_day,
            )

        # パターンC: ファイルパス指定
        elif current_csv and optimized_csv:
            print(f"[DEBUG /api/diff] パターンC: ファイルパス指定 current={current_csv}, optimized={optimized_csv}")
            corrections = compare_schedules(
                current_csv=current_csv,
                optimized_csv=optimized_csv,
                target_week_start=week_start_day,
                target_week_end=week_end_day,
            )

        else:
            return jsonify({
                "success": False,
                "error": "use_drive=true、current_csv_content+optimized_csv_content、または current_csv+optimized_csv のいずれかが必要です",
            }), 400

        # 修正シートを生成・保存
        generate_correction_sheet(corrections, output_path, format="json")
        csv_path = output_path.replace(".json", ".csv")
        generate_correction_sheet(corrections, csv_path, format="csv")

        # 差分結果CSVの内容を読み込み（GAS側でDriveアップロード用）
        csv_content = ""
        drive_upload_info = None
        try:
            csv_abs_path = str(Path(csv_path).resolve())
            if os.path.exists(csv_abs_path):
                with open(csv_abs_path, "r", encoding="utf-8-sig") as f:
                    csv_content = f.read()

            # GAS側でアップロードする際の推奨ファイル名を生成
            config = load_drive_config()
            folder_id = config.get("folder_id", "")
            ws = str(week_start).replace("-", "") if week_start else "unknown"
            we = str(week_end).replace("-", "") if week_end else "unknown"
            name_template = config.get("diff_result_csv_name", "diff_result_{week_start}_{week_end}.csv")
            drive_filename = name_template.format(week_start=ws, week_end=we)
            drive_upload_info = {
                "filename": drive_filename,
                "folder_id": folder_id,
            }
            add_log(f"[Drive] CSV準備完了: {drive_filename} ({len(csv_content)}bytes), GAS側でアップロード予定")
        except Exception as e:
            add_log(f"警告: CSV読み込み中にエラー: {e}")
            print(f"[WARN] CSV read error: {e}", flush=True)

        # サマリーテキスト生成
        time_changes = sum(1 for c in corrections if c.has_time_change())
        staff_changes = sum(1 for c in corrections if c.has_staff_change())
        date_changes = sum(1 for c in corrections if c.has_date_change())
        additions = sum(1 for c in corrections if c.action == "add")
        deletions = sum(1 for c in corrections if c.action == "delete")
        edits = sum(1 for c in corrections if c.action == "edit")
        date_change_actions = sum(1 for c in corrections if c.action == "date_change")

        events = sum(1 for c in corrections if c.is_event())
        by_business_type = {}
        for c in corrections:
            bt = c.business_type or "(未設定)"
            by_business_type[bt] = by_business_type.get(bt, 0) + 1

        summary_text = f"編集: {edits}件, 日付移動: {date_change_actions}件, 時間変更: {time_changes}件, スタッフ変更: {staff_changes}件, 日付変更: {date_changes}件, 追加: {additions}件, 削除: {deletions}件, イベント: {events}件"

        # correction_sheet JSONを文字列として含める
        correction_sheet_data = {
            "total_corrections": len(corrections),
            "summary": {
                "time_changes": time_changes,
                "staff_changes": staff_changes,
                "date_changes": date_changes,
                "additions": additions,
                "deletions": deletions,
                "edits": edits,
                "date_change_actions": date_change_actions,
                "events": events,
                "by_business_type": by_business_type,
            },
            "corrections": [
                {
                    "user_name": c.user_name,
                    "date_from": c.date_from,
                    "date_to": c.date_to,
                    "start_time_from": c.start_time_from,
                    "start_time_to": c.start_time_to,
                    "end_time_from": c.end_time_from,
                    "end_time_to": c.end_time_to,
                    "staff1_from": c.staff1_from,
                    "staff1_to": c.staff1_to,
                    "staff2_from": c.staff2_from,
                    "staff2_to": c.staff2_to,
                    "service_type": c.service_type,
                    "action": c.action,
                    "business_type": c.business_type,
                    "remarks": c.remarks,
                }
                for c in corrections
            ],
        }

        result = {
            "total_corrections": len(corrections),
            "summary": {
                "time_changes": time_changes,
                "staff_changes": staff_changes,
                "date_changes": date_changes,
                "additions": additions,
                "deletions": deletions,
                "edits": edits,
                "date_change_actions": date_change_actions,
                "events": events,
                "by_business_type": by_business_type,
                "summary_text": summary_text,
            },
            "corrections": correction_sheet_data["corrections"],
            "correction_sheet_json": json_module.dumps(correction_sheet_data, ensure_ascii=False),
            "output_files": {
                "json": output_path,
                "csv": csv_path,
            },
            "drive_file": drive_upload_info,
            "csv_content": csv_content,
        }

        add_log(f"diff 完了: {summary_text}")
        return jsonify({
            "success": True,
            "result": result,
        })

    except FileNotFoundError as e:
        return jsonify({
            "success": False,
            "error": f"ファイルが見つかりません: {str(e)}",
        }), 404

    except Exception as e:
        add_log(f"diff エラー: {e}")
        print(f"エラー: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            "success": False,
            "error": str(e),
        }), 500


@app.route('/api/diff/validate', methods=['POST'])
def api_diff_validate():
    """差分データ検証 API - Playwright適用に十分なデータかを検証"""
    try:
        import json as json_module
        data = request.get_json() or {}
        correction_data = data.get("correction_data")
        correction_sheet = data.get("correction_sheet")

        corrections = []

        if correction_data:
            # インラインデータから読み込み（配列/dict両対応）
            items = correction_data if isinstance(correction_data, list) else correction_data.get("corrections", [])
            for item in items:
                corrections.append(correction_from_dict(item))
        elif correction_sheet and Path(correction_sheet).exists():
            # ファイルから読み込み
            corrections = load_correction_sheet(correction_sheet)
        else:
            # デフォルトファイル
            default_path = "data/correction_sheet.json"
            if Path(default_path).exists():
                corrections = load_correction_sheet(default_path)
            else:
                return jsonify({
                    "success": False,
                    "error": "correction_data または correction_sheet が必要です",
                }), 400

        result = validate_correction_data(corrections)
        add_log(f"diff/validate: valid={result['valid']}, total={result['total_corrections']}")

        return jsonify({
            "success": True,
            "result": result,
        })

    except Exception as e:
        print(f"エラー: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({
            "success": False,
            "error": str(e),
        }), 500


@app.route('/api/drive/files', methods=['GET'])
def api_drive_files():
    """Driveフォルダ内のファイル一覧を取得"""
    try:
        config = load_drive_config()
        folder_id = config.get("folder_id")
        if not folder_id:
            return jsonify({"success": False, "error": "Drive folder_idが未設定です"}), 400

        files = list_files_in_folder(folder_id)
        return jsonify({
            "success": True,
            "files": files,
            "folder_id": folder_id,
        })

    except Exception as e:
        return jsonify({
            "success": False,
            "error": str(e),
        }), 500


@app.route('/api/test', methods=['GET', 'POST'])
def api_test():
    """接続テスト API"""
    result = {
        "success": True,
        "message": "接続テスト成功 - Playwrightサーバーは正常に動作しています",
        "server_time": datetime.now().isoformat(),
        "api_version": "2.0.0",
        "vnc_enabled": True,
        "endpoints": [
            "GET  /api/status        - サーバー状態確認",
            "GET  /api/test          - 接続テスト",
            "POST /api/expand        - 月間スケジュール展開",
            "POST /api/export        - CSV出力（async対応・Drive自動保存）",
            "GET  /api/export/result - CSV出力結果取得（ポーリング用）",
            "POST /api/diff          - 差分確認（CSV内容/Drive/ファイルパス対応）",
            "POST /api/diff/validate - 差分データ検証",
            "POST /api/apply         - 差分適用（インラインデータ対応）",
            "GET  /api/drive/files   - Driveファイル一覧",
            "GET/POST /api/config    - 設定取得/更新",
        ]
    }

    if request.method == 'POST':
        data = request.get_json() or {}
        result["received_data"] = data
        result["message"] = "接続テスト成功 - POSTデータを受信しました"

    return jsonify(result)


# ====== 配置エンジンAPI ======

@app.route('/api/allocate', methods=['POST'])
def api_allocate():
    """Run the allocation engine with provided data."""
    try:
        data = request.get_json()
        if not data:
            return jsonify({"success": False, "error": "No JSON data"}), 400

        # Lazy imports to avoid startup issues
        from lib.allocation_models import (
            Patient, Staff, VisitRequest, Event, StaffChange,
            PatientChange, SpecialWeekHeader, SpecialWeekDetail, MentorPair,
            WeeklyPattern, ConfirmedHistory
        )
        from lib.allocation_engine import AllocationEngine

        add_log("allocate 開始")
        print("\n=== API: allocate 開始 ===")

        # Parse staff masters
        staff_list = []
        for s in data.get("staff_masters", []):
            staff_list.append(Staff(
                sid=s["staff_id"],
                name=s.get("staff_name", ""),
                gender=s.get("gender", ""),
                lat=s.get("latitude"),
                lng=s.get("longitude"),
                shift_start_min=s.get("shift_start_minutes", 540),
                shift_end_min=s.get("shift_end_minutes", 1080),
                work_days=s.get("work_days", []),
                areas=s.get("areas", []),
                max_per_day=s.get("max_per_day", 999),
                alloc_pref=s.get("alloc_pref", "均等"),
            ))

        # Parse patient masters
        patient_map = {}
        for p in data.get("patient_masters", []):
            patient_map[p["patient_id"]] = Patient(
                pid=p["patient_id"],
                name=p.get("patient_name", ""),
                area=p.get("area", ""),
                lat=p.get("latitude"),
                lng=p.get("longitude"),
                service_minutes=p.get("service_minutes", 60),
                need_staff=p.get("need_staff", 1),
                sex_limit=p.get("sex_limit", ""),
                cont_pref=p.get("continuation_pref", p.get("cont_pref", "")),
                day_priority=p.get("day_priority", "低"),
            )

        # Parse events
        events = []
        for e in data.get("events", []):
            events.append(Event(
                event_id=e["event_id"],
                staff_id=e["staff_id"],
                date_str=e["date"],
                event_type=e.get("event_type", ""),
                title=e.get("title", ""),
                start_min=e.get("start_time_minutes"),
                end_min=e.get("end_time_minutes"),
                duration_min=e.get("duration_minutes", 60),
                fixed_slot=e.get("fixed_slot", True),
            ))

        # Parse staff changes
        staff_changes = []
        for sc in data.get("staff_changes", []):
            staff_changes.append(StaffChange(
                staff_id=sc["staff_id"],
                date_str=sc["date"],
                restriction_type=sc["restriction_type"],
                start_min=sc.get("start_time_minutes"),
                end_min=sc.get("end_time_minutes"),
            ))

        # Parse weekly patterns (optional)
        weekly_patterns = []
        for wp in data.get("weekly_patterns", []):
            weekly_patterns.append(WeeklyPattern(
                pid=wp["patient_id"],
                pname=wp.get("patient_name", ""),
                day_code=wp.get("day_code", ""),
                start_min=wp.get("start_time_minutes"),
                end_min=wp.get("end_time_minutes"),
                service_min=wp.get("service_minutes", 60),
                need_staff=wp.get("need_staff", 1),
                note=wp.get("note", ""),
            ))

        # Parse confirmed history (optional)
        confirmed_history = []
        for ch in data.get("confirmed_history", []):
            confirmed_history.append(ConfirmedHistory(
                week_start=ch.get("week_start", ""),
                date_str=ch.get("date", ""),
                pid=ch.get("patient_id", ""),
                staff_id=ch.get("staff_id", ""),
                staff_name=ch.get("staff_name", ""),
            ))

        # Parse weekly requests
        requests = []
        for r in data.get("weekly_requests", []):
            requests.append(VisitRequest(
                request_id=r.get("request_id", ""),
                date_str=r["date"],
                weekday=r.get("weekday", ""),
                pid=r["patient_id"],
                pname=r.get("patient_name", ""),
                area=r.get("area", ""),
                start_min=r.get("start_time_minutes"),
                end_min=r.get("end_time_minutes"),
                service_min=r.get("service_minutes", 60),
                need_staff=r.get("need_staff", 1),
                specified_staff_ids=r.get("specified_staff_ids", []),
                specified_type=r.get("specified_type", ""),
                ng_staff_ids=r.get("ng_staff_ids", []),
                sex_limit=r.get("sex_limit", ""),
                cont_pref=r.get("continuation_pref", ""),
                time_type=r.get("time_type", ""),
                earliest_min=r.get("earliest_time_minutes"),
                latest_min=r.get("latest_time_minutes"),
                prev_staff_id=r.get("prev_staff_id", ""),
                prev_staff_name=r.get("prev_staff_name", ""),
                change_type=r.get("change_type", "通常"),
                note=r.get("notes", ""),
            ))

        # Parse patient changes (個別変更リクエスト)
        patient_changes = []
        for pc in data.get("patient_changes", []):
            patient_changes.append(PatientChange(
                pid=pc["patient_id"],
                date_str=pc["date"],
                operation=pc.get("operation", ""),
                time_type=pc.get("time_type", ""),
                start_min=pc.get("start_time_minutes"),
                end_min=pc.get("end_time_minutes"),
                earliest_min=pc.get("earliest_time_minutes"),
                latest_min=pc.get("latest_time_minutes"),
                service_min=pc.get("service_minutes"),
                need_staff=pc.get("need_staff"),
                specified_staff_ids=pc.get("specified_staff_ids", []),
                specified_type=pc.get("specified_type", ""),
                ng_staff_ids=pc.get("ng_staff_ids", []),
                note=pc.get("note", ""),
            ))

        # Parse special week (特別訪問週間)
        special_week_data = data.get("special_week", {})
        special_week_headers = []
        for sh in special_week_data.get("headers", []):
            special_week_headers.append(SpecialWeekHeader(
                special_week_id=sh["special_week_id"],
                pid=sh.get("patient_id", ""),
                pname=sh.get("patient_name", ""),
                week_start=sh.get("week_start", ""),
                mode=sh.get("mode", "ADD"),
                reason=sh.get("reason", ""),
            ))
        special_week_details = []
        for sd in special_week_data.get("details", []):
            special_week_details.append(SpecialWeekDetail(
                special_week_id=sd["special_week_id"],
                pid=sd.get("patient_id", ""),
                date_str=sd.get("date", ""),
                time_type=sd.get("time_type", ""),
                start_min=sd.get("start_time_minutes"),
                end_min=sd.get("end_time_minutes"),
                earliest_min=sd.get("earliest_time_minutes"),
                latest_min=sd.get("latest_time_minutes"),
                service_min=sd.get("service_minutes", 60),
                need_staff=sd.get("need_staff", 1),
                note=sd.get("note", ""),
                change_policy=sd.get("change_policy", ""),
            ))

        # Parse mentor pairs (スタッフ同行割付)
        mentor_pairs = []
        for mp in data.get("mentor_pairs", []):
            mentor_pairs.append(MentorPair(
                trainee_staff_id=mp["trainee_staff_id"],
                mentor_staff_id=mp.get("mentor_staff_id", ""),
                start_date=mp.get("start_date", ""),
                end_date=mp.get("end_date", ""),
                band=mp.get("band", ""),
                start_min=mp.get("start_time_minutes"),
                end_min=mp.get("end_time_minutes"),
                day_condition=mp.get("day_condition", ""),
                priority=mp.get("priority", ""),
            ))

        # Run engine
        engine = AllocationEngine(
            staff_list=staff_list,
            patient_map=patient_map,
            events=events,
            staff_changes=staff_changes,
            weekly_patterns=weekly_patterns,
            confirmed_history=confirmed_history,
            patient_changes=patient_changes,
            special_week_headers=special_week_headers,
            special_week_details=special_week_details,
            mentor_pairs=mentor_pairs,
        )
        result = engine.allocate(requests)

        # Convert results to JSON-serializable format
        assignment_results = []
        for r in result["results"]:
            assignment_results.append({
                "visit_id": r.visit_id,
                "date": r.date_str,
                "weekday": r.weekday,
                "staff_id": r.staff_id,
                "staff_name": r.staff_name,
                "patient_id": r.pid,
                "patient_name": r.pname,
                "area": r.area,
                "start_time_minutes": r.start_min,
                "end_time_minutes": r.end_min,
                "service_minutes": r.service_min,
                "time_type": r.time_type,
                "earliest_time_minutes": r.earliest_min,
                "latest_time_minutes": r.latest_min,
                "notes": r.note,
                "is_event": r.is_event,
                "movement_km": round(r.movement_km, 2) if r.movement_km else None,
            })

        add_log(f"allocate 完了: {len(assignment_results)}件割当")
        return jsonify({
            "success": True,
            "result": {
                "assignment_results": assignment_results,
                "unassigned": result["unassigned"],
                "summary": result["summary"],
            }
        })

    except Exception as e:
        add_log(f"allocate エラー: {e}")
        print(f"エラー: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500



@app.route("/api/allocate/debug", methods=["POST"])
def api_allocate_debug():
    """受信データの件数・サンプルを返す検証用エンドポイント"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({"success": False, "error": "No JSON data"}), 400

        sw = data.get("special_week", {})
        summary = {
            "week_start": data.get("week_start", ""),
            "staff_masters": len(data.get("staff_masters", [])),
            "patient_masters": len(data.get("patient_masters", [])),
            "weekly_requests": len(data.get("weekly_requests", [])),
            "events": len(data.get("events", [])),
            "staff_changes": len(data.get("staff_changes", [])),
            "weekly_patterns": len(data.get("weekly_patterns", [])),
            "confirmed_history": len(data.get("confirmed_history", [])),
            "patient_changes": len(data.get("patient_changes", [])),
            "special_week_headers": len(sw.get("headers", [])),
            "special_week_details": len(sw.get("details", [])),
            "mentor_pairs": len(data.get("mentor_pairs", [])),
        }

        samples = {}
        for key in ["staff_masters", "patient_masters", "weekly_requests",
                    "events", "staff_changes", "weekly_patterns",
                    "confirmed_history", "patient_changes", "mentor_pairs"]:
            arr = data.get(key, [])
            if arr:
                samples[key + "_sample"] = arr[0]
        if sw.get("headers"):
            samples["special_week_headers_sample"] = sw["headers"][0]
        if sw.get("details"):
            samples["special_week_details_sample"] = sw["details"][0]

        add_log("allocate/debug: " + str(summary))
        return jsonify({"success": True, "counts": summary, "samples": samples})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

# ====== VNC/ジョブ管理API ======

@app.route('/api/kaipoke/run', methods=['POST'])
@require_auth
def kaipoke_run():
    """
    Playwright実行開始 API

    リクエスト:
        Authorization: Bearer <TOKEN>
        {
            "mode": "expand" | "export" | "apply",
            "params": { ... }
        }

    レスポンス:
        {
            "ok": true,
            "job": { "id": "...", "state": "running", ... },
            "vnc": { "ready": true, "url": "https://.../novnc/?token=..." }
        }
    """
    # GAS は閉じている（12/2 PO 決定）。この口は旗も排他（current_task）も通らずに展開・反映を動かすので閉じる（12/5）
    return jsonify({"success": False, "error": "gone: /api/kaipoke/run は使えません（らく助の /api/expand・/api/apply を使ってください）"}), 410

    global job_state

    # 既に実行中なら現状を返す（冪等）
    with job_state_lock:
        if job_state["state"] == "running":
            vnc_token = generate_vnc_token()
            return jsonify({
                "ok": True,
                "job": dict(job_state),
                "vnc": {
                    "ready": True,
                    "url": f"https://{VPS_HOST}/novnc/vnc.html?token={vnc_token}"
                },
                "message": "既に実行中です"
            })

    try:
        data = request.get_json() or {}
        mode = data.get("mode", "default")
        params = data.get("params", {})

        # ジョブ状態を更新
        job_id = f"job_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        with job_state_lock:
            job_state.update({
                "id": job_id,
                "state": "running",
                "progress": "starting",
                "started_at": datetime.now().isoformat(),
                "ended_at": None,
                "last_error": None,
                "mode": mode,
            })

        add_log(f"ジョブ開始: {job_id} (mode={mode})")

        # VNCトークンを生成
        vnc_token = generate_vnc_token()

        # バックグラウンドでPlaywrightを実行
        def run_playwright():
            global job_state
            try:
                with job_state_lock:
                    job_state["progress"] = "running"
                add_log(f"Playwright実行中... (mode={mode})")

                if mode == "expand":
                    month = params.get("month", "2026-04")
                    result = run_expand(month=month, headless=False)
                elif mode == "export":
                    month = params.get("month", "2026-04")
                    result = run_export(month=month, headless=False)
                elif mode == "apply":
                    month = params.get("month", "2026-04")
                    correction_sheet = params.get("correction_sheet", "data/correction_sheet.json")
                    dry_run = params.get("dry_run", True)
                    result = run_auto_apply(
                        correction_sheet=correction_sheet,
                        month=month,
                        headless=False,
                        dry_run=dry_run
                    )
                else:
                    # デフォルト: 待機状態（VNC確認用）
                    add_log("待機モード - VNC接続を確認できます")
                    time.sleep(5)
                    result = {"message": "待機モード完了"}

                with job_state_lock:
                    job_state["state"] = "idle"
                    job_state["progress"] = "done"
                    job_state["ended_at"] = datetime.now().isoformat()
                add_log(f"ジョブ完了: {result}")

            except Exception as e:
                with job_state_lock:
                    job_state["state"] = "failed"
                    job_state["progress"] = "error"
                    job_state["last_error"] = str(e)
                    job_state["ended_at"] = datetime.now().isoformat()
                add_log(f"ジョブエラー: {e}")

        # スレッドで実行
        thread = threading.Thread(target=run_playwright, daemon=True)
        thread.start()

        return jsonify({
            "ok": True,
            "job": dict(job_state),
            "vnc": {
                "ready": True,
                "url": f"https://{VPS_HOST}/novnc/vnc.html?token={vnc_token}"
            }
        })

    except Exception as e:
        add_log(f"run エラー: {e}")
        return jsonify({
            "ok": False,
            "error": str(e)
        }), 500


@app.route('/api/kaipoke/stop', methods=['POST'])
@require_auth
def kaipoke_stop():
    """
    Playwright実行停止 API
    """
    global job_state

    with job_state_lock:
        if job_state["state"] != "running":
            return jsonify({
                "ok": True,
                "job": dict(job_state),
                "message": "実行中のジョブはありません"
            })

        job_state["state"] = "stopped"
        job_state["progress"] = "stopped"
        job_state["ended_at"] = datetime.now().isoformat()

    try:
        add_log("停止リクエスト受信")
        add_log("ジョブを停止しました")

        with job_state_lock:
            return jsonify({
                "ok": True,
                "job": dict(job_state)
            })

    except Exception as e:
        add_log(f"stop エラー: {e}")
        return jsonify({
            "ok": False,
            "error": str(e)
        }), 500


@app.route('/api/kaipoke/status', methods=['GET'])
@require_auth
def kaipoke_status():
    """
    状態取得 API
    """
    with job_state_lock:
        vnc_url = None
        if job_state["state"] == "running":
            vnc_token = generate_vnc_token()
            vnc_url = f"https://{VPS_HOST}/novnc/vnc.html?token={vnc_token}"

        return jsonify({
            "ok": True,
            "server": {
                "name": "kaipoke-rpa",
                "time": datetime.now().isoformat(),
                "host": VPS_HOST
            },
            "job": dict(job_state),
            "vnc": {
                "ready": job_state["state"] == "running",
                "url": vnc_url
            }
        })


@app.route('/api/kaipoke/logs', methods=['GET'])
@require_auth
def kaipoke_logs():
    """
    ログ取得 API

    クエリパラメータ:
        tail: 末尾N行を取得（デフォルト: 200）
    """
    tail = request.args.get("tail", 200, type=int)

    with log_lock:
        lines = list(log_buffer)[-tail:]

    return jsonify({
        "ok": True,
        "lines": lines,
        "total": len(log_buffer)
    })


@app.route('/api/kaipoke/vnc-url', methods=['GET'])
@require_auth
def kaipoke_vnc_url():
    """
    VNC URL取得 API
    """
    vnc_token = generate_vnc_token()
    return jsonify({
        "ok": True,
        "url": f"https://{VPS_HOST}/novnc/vnc.html?token={vnc_token}"
    })


# noVNC用のトークン検証エンドポイント
@app.route('/novnc/verify', methods=['GET'])
def verify_vnc_token():
    """noVNCトークン検証"""
    token = request.args.get("token", "")
    if validate_vnc_token(token):
        return jsonify({"valid": True})
    return jsonify({"valid": False}), 401


if __name__ == '__main__':
    print("=" * 50)
    print("カイポケ自動化 API サーバー v2.0")
    print("VNC/noVNC対応版")
    print("=" * 50)
    print("")
    print("エンドポイント:")
    print("  GET/POST /api/test   - 接続テスト")
    print("  GET  /api/status     - サーバー状態確認")
    print("  POST /api/expand     - 月間スケジュール展開")
    print("  POST /api/export     - CSV出力（async対応）")
    print("  GET  /api/export/result - CSV出力結果取得")
    print("  POST /api/diff       - 差分確認")
    print("  POST /api/apply      - 差分適用")
    print("  GET/POST /api/config - 設定取得/更新")
    print("")
    print("VNC/ジョブ管理API（Bearer認証必須）:")
    print("  POST /api/kaipoke/run    - 実行開始")
    print("  POST /api/kaipoke/stop   - 実行停止")
    print("  GET  /api/kaipoke/status - 状態取得")
    print("  GET  /api/kaipoke/logs   - ログ取得")
    print("")
    print(f"VPS Host: {VPS_HOST}")
    print(f"noVNC Port: {NOVNC_PORT}")
    print("")
    print("サーバーを起動しています...")
    print("")

    add_log("APIサーバー起動")
    app.run(host='0.0.0.0', port=5000, debug=False)
