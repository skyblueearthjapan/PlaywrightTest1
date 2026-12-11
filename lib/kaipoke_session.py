# -*- coding: utf-8 -*-
"""カイポケの接続（ログインを保つ部品）と、読み取りの振り分け（段階 2）。

設計: CareFlow02 docs/plans/kaipoke-rpa-full-replacement-design-2026-12-02.md（§3・§7・§9 の段階 2）
      CareFlow02 docs/plans/kaipoke-http-connector-design-2026-12-02.md（§3-1・§4-2・§4-3・§4-6）
試しの道具: tools/http_probe.py（12/4 夜の T1 で、ログイン・合図・CSV の直接の取得を確かめた）

- ブラウザ（Playwright の sync）は、作ったスレッドの外から使えない。そこで、ブラウザを持つ専用の
  スレッドを 1 本にし、ジョブ・合図・ログインし直しはすべて「仕事の列」に入れて 1 つずつ動かす。
  合図はジョブの 1 件と 1 件の間にしか入らない。ログインし直しも、ジョブの始めか読み取りの間だけ。
- api_server.py の current_task（一度に 1 本）はそのまま使う。この部品はその内側で動く。
- 送信は context.request（ブラウザと Cookie を共有。Imperva・AWS ALB の Cookie のため）。
  イベントの週の読み取りだけは、今の RPA と同じ画面の操作（commands/individual_tasks.read_week_tasks）。
- この段階では読み取りだけ（CSV・イベント）。書き込みの送り先は呼ばない。
- ログイン情報は、今の RPA と同じく環境変数（apply_request_credentials が頼むたびに置く）から
  lib.common.login が読む。この部品は値を持たず、記録にも出さない。アカウントが変わったかは
  法人 ID・ユーザー ID のハッシュで見分ける。
- 旗（engine.export・engine.events_read、段階 3 の engine.actual・engine.care_record）は config/engine.json に置く
  （/api/config で動いたまま変えられる）。段階 3 の月の実績の操作は lib/kaipoke_actual.py。
  段階 4 の予定の反映は行の種類ごとの旗 apply_edit_staff・apply_edit_time・apply_delete・apply_add・
  apply_date_change、段階 6 の apply_two_staff・apply_grade_change（lib/kaipoke_apply.py）。
  12/5 の残りの旗 apply_two_staff_change・apply_two_staff_add・apply_psychiatric_30min・apply_three_staff・
  apply_care_insurance（実地で確かめるまでは旗が http でも RPA。kaipoke_apply.HTTP_OBSERVED）。
  段階 5 のイベントの書き込みは engine.events_write、イベントの削除は engine.events_delete
  （lib/kaipoke_events.py）。月の展開は engine.expand
  （lib/kaipoke_expand.py）。
  既定は "rpa"（今のまま）。"rpa" の間は、この部品のスレッドもブラウザも作らない。
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import os
import queue
import signal
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENGINE_CONFIG_PATH = PROJECT_ROOT / "config" / "engine.json"

BASE = "https://r.kaipoke.biz"
HEARTBEAT_URL = BASE + "/kaipokebiz/servlet/ajaxservlet"
STAFF_SCHEDULE_URL = BASE + "/bizhnc/staffSchedule/"

HEARTBEAT_INTERVAL_SEC = 600      # 画面と同じ 10 分ごと（何もしないと 35〜65 分で切れる・合図ありで 70 分保てた）
REQUEST_TIMEOUT_MS = 60000
CALL_TIMEOUT_SEC = 600            # 1 件の仕事を待つ上限（ログイン 20〜26 秒＋読み取り）
HEARTBEAT_MAX_FAILURES = 2       # 通信の失敗がこの回数続いたら閉じる（次の仕事でブラウザから立ち上げ直す）
NIGHT_CLOSE_HOURS_JST = (23, 5)   # この間（23:00〜翌 5:00 JST）は、ジョブが無ければ閉じる
JST = _dt.timezone(_dt.timedelta(hours=9))
# 時間切れの仕事が書き込みだったかは接続では分からないので、どの時間切れにも添える
WRITE_UNKNOWN_MSG = "カイポケに途中まで書いた可能性があります。画面で確かめてください。"
CALL_TIMEOUT_MSG = "ブラウザーが応答しないため、立ち上げ直します。書き込みの途中だったときは、" + WRITE_UNKNOWN_MSG
ABANDONED_MSG = "前のブラウザーが応答しなかったため、この仕事は動かしていません。もう一度お試しください"
SESSION_CLOSED_MSG = "接続を閉じた後のため、この仕事は動かしていません（ブラウザーは立ち上げません）"
BUSY_TIMEOUT_MAX = 2              # 生きているブラウザで仕事が止まったまま、時間切れがこの回数続いたら見捨てる
# 1 回目の時間切れの後は connector_busy() が真で API が 409 を返し、2 回目の時間切れが来ない。そこで 1 回目に
# 見張りを置き、同じ仕事がこの時間（その call の待ち時間。CALL_TIMEOUT_SEC より短くしない）の後も動いていたら見捨てる
# 止める前に確かめる（pid の使い回しで別物を止めない）。渡された pid（ドライバー）は Playwright のものだけ。
# Firefox・Chromium の印は、その子・孫にだけ使う（ドライバーでない Firefox などを根として止めない）
KILL_CMDLINE_MARKS = (b"playwright", b"run-driver")
KILL_CHILD_MARKS = KILL_CMDLINE_MARKS + (b"firefox", b"chrom")

# 段階 4（予定の反映 /api/apply）は行の種類ごとに旗を分ける（lib/kaipoke_apply.py）。段階 6 で 2 名訪問の行と
# 請求区分の変更の旗を足した。12/5 に残りの RPA の旗（2 人目を足す・外す、2 名訪問の追加・日の変更・区分の変更、
# 精神の 30 分ちょうど、3 人の行、介護保険）を足した（設計 kaipoke-rpa-remaining-http-design-2026-12-05.md）
APPLY_ENGINE_OPS = ("apply_edit_staff", "apply_edit_time", "apply_delete", "apply_add", "apply_date_change",
                    "apply_two_staff", "apply_grade_change",
                    "apply_two_staff_change", "apply_two_staff_add", "apply_psychiatric_30min",
                    "apply_three_staff", "apply_care_insurance")
# 段階 5：イベント（個別業務）の書き込み（/api/individual-tasks-apply と /api/apply のイベントの行）
# events_delete：/api/apply のイベントの削除の行（12/5 に足した。今の RPA は送らない）
# expand：月の展開（/api/expand・lib/kaipoke_expand.py）
ENGINE_OPS = ("export", "events_read", "actual", "care_record", "events_write") + APPLY_ENGINE_OPS + ("expand", "events_delete")
ENGINE_VALUES = ("rpa", "http")
DEFAULT_ENGINE = "rpa"


# =============================================================================
# 旗（engine.*）
# =============================================================================

def load_engine_config(path: Path | None = None) -> dict:
    """旗を読む。ファイルが無い・読めない・知らない値は既定の "rpa"（今のまま）。"""
    path = path or ENGINE_CONFIG_PATH
    raw = {}
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {op: (raw.get(op) if raw.get(op) in ENGINE_VALUES else DEFAULT_ENGINE) for op in ENGINE_OPS}


def get_engine(op: str, path: Path | None = None) -> str:
    return load_engine_config(path).get(op, DEFAULT_ENGINE)


def save_engine_config(updates: dict, path: Path | None = None) -> dict:
    """旗を変える。知らない操作・知らない値は ValueError（何も書かない）。"""
    if not isinstance(updates, dict):
        raise ValueError("engine は {操作: \"rpa\"|\"http\"} の形で送ってください")
    for op, val in updates.items():
        if op not in ENGINE_OPS:
            raise ValueError(f"知らない操作: {op}（使えるもの: {', '.join(ENGINE_OPS)}）")
        if val not in ENGINE_VALUES:
            raise ValueError(f"{op} の値は rpa か http です")
    path = path or ENGINE_CONFIG_PATH
    cfg = load_engine_config(path)
    cfg.update(updates)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return cfg


# =============================================================================
# 見分け
# =============================================================================

class SessionLost(Exception):
    """ログインの画面が返った（セッション切れ）"""


class ConnectorError(Exception):
    """接続の部品での失敗（reason は短い理由のコード。ログイン情報・患者様のお名前は入れない）"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def is_login_page(text: str, url: str = "") -> bool:
    """ログインの画面か（tools/http_probe.is_login_page と同じ見分け）。

    訪問看護の画面は隠し欄 #urlLogin に COM020102 の URL を持つので、その文字だけでは決めない。
    """
    u = (url or "").lower()
    return "corporation_id" in (text or "") or "/biztop" in u or "/login/com020102" in u


def account_fingerprint() -> str:
    """今の環境変数の法人 ID・ユーザー ID のハッシュ（値そのものは持たない・出さない）。"""
    corp = os.environ.get("KAIPOKE_CORP_ID", "").strip()
    user = os.environ.get("KAIPOKE_USER_ID", "").strip()
    return hashlib.sha256(f"{corp}\x00{user}".encode("utf-8")).hexdigest()[:16]


def in_night_close(now: _dt.datetime) -> bool:
    start, end = NIGHT_CLOSE_HOURS_JST
    h = now.astimezone(JST).hour
    return h >= start or h < end


def is_browser_gone(e: BaseException) -> bool:
    """ブラウザ・画面・context が無くなったときの例外か（12/10 夜にメモリ不足でブラウザが落ちた）。

    Playwright の TargetClosedError だけを見る（文の言葉では決めない。ほかはブラウザの生死の印で見る）。
    """
    return type(e).__name__ == "TargetClosedError"


def kill_process_tree(pid: int, *, proc_root: str = "/proc", kill=os.kill) -> list:
    """pid とその子・孫を OS の側から止める（SIGKILL）。止めたものの pid を返す。

    見捨てたスレッドのブラウザは Playwright の物で閉じられない（作ったスレッドの外から使えない）。
    止まったスレッドが戻るまで、ドライバー（node）と Firefox がメモリを持ち続けるので、ここで止める。
    子・孫は /proc の stat の親の pid でたどる（psutil は使わない。/proc が無いときは pid だけ止める）。
    プロセスグループでは止めない（同じグループに API サーバーがいる）。
    pid が 1 以下・自分のプロセスのときは止めない。/proc があるときは、pid の cmdline が Playwright の
    ドライバーのものか（KILL_CMDLINE_MARKS）を確かめてから止める（無い・違うときは止めない。/proc の無い OS
    では pid だけ）。子・孫は Playwright・Firefox・Chromium のもの（KILL_CHILD_MARKS）だけを止める。
    """
    if not isinstance(pid, int) or pid <= 1 or pid == os.getpid():
        return []

    def _marked(p, marks):
        try:
            with open(os.path.join(proc_root, str(p), "cmdline"), "rb") as f:
                cmdline = f.read().lower()
        except OSError:
            return False  # もう無い
        return any(m in cmdline for m in marks)

    if os.path.isdir(proc_root) and not _marked(pid, KILL_CMDLINE_MARKS):
        return []  # もう無い・pid が別のプロセスに使い回された
    children = {}
    try:
        names = os.listdir(proc_root)
    except OSError:
        names = []
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(proc_root, name, "stat"), "rb") as f:
                data = f.read().decode("utf-8", "replace")
            ppid = int(data[data.rindex(")") + 2:].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(ppid, []).append(int(name))
    order, seen, stack = [], set(), [pid]
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        if p != pid and not _marked(p, KILL_CHILD_MARKS):
            continue  # ブラウザでない子（とその先）は止めない
        order.append(p)
        stack.extend(children.get(p, []))
    sig = getattr(signal, "SIGKILL", signal.SIGTERM)
    killed = []
    for p in order:  # 親（ドライバー）から止める。子の pid は先に集めてある
        if p <= 1 or p == os.getpid():
            continue
        try:
            kill(p, sig)
            killed.append(p)
        except OSError:
            pass
    return killed


def _iso(ts):
    return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).isoformat() if ts else None


# =============================================================================
# 既定のブラウザとログイン（試験では作り物に替える）
# =============================================================================

class _PlaywrightBrowser:
    """専用のスレッドの中でだけ作り・使い・閉じる"""

    def __init__(self, on_driver_pid=None):
        from playwright.sync_api import sync_playwright
        self.disconnected = False
        self._closing = False
        self.on_lost = None  # 接続が置く（ブラウザが落ちたらすぐ知らせる）
        cm = sync_playwright()
        self._pw = cm.start()
        # ドライバー（node）の pid。見捨てたときに OS の側から止める（Firefox はこの子・孫）
        self.driver_pid = None
        with contextlib.suppress(Exception):
            self.driver_pid = int(cm._connection._transport._proc.pid)
        if on_driver_pid is not None and self.driver_pid is not None:
            # 立ち上げの途中（launch）で止まっても、接続がこの pid を止められるように先に知らせる
            on_driver_pid(self.driver_pid)
        try:
            self.browser = self._pw.firefox.launch(headless=True)
            self.browser.on("disconnected", self._on_disconnected)
            self.context = self.browser.new_context()
            self.page = self.context.new_page()
        except Exception:
            self._pw.stop()
            raise

    def _on_disconnected(self, *_):
        self.disconnected = True
        if self.on_lost and not self._closing:
            with contextlib.suppress(Exception):
                self.on_lost()

    def is_alive(self) -> bool:
        """手元の印だけを見る（通信しない）。落ちたブラウザに問い合わせると、返りが来ずに止まることがある。

        時間切れのときは、呼んだ側のスレッドからも読むだけで呼ぶ（_on_call_timeout）。is_connected・is_closed は
        手元の印を返すだけで通信しないので、作ったスレッドの外からでも止まらない。失敗は「落ちている」とみなす
        """
        try:
            return (not self.disconnected and self.browser.is_connected()
                    and not self.page.is_closed())
        except Exception:
            return False

    def close(self):
        # ふつうに閉じたときの disconnected を「落ちた」と数えない
        self._closing = True
        self.on_lost = None
        for fn in (lambda: self.context.close(), lambda: self.browser.close(), lambda: self._pw.stop()):
            with contextlib.suppress(Exception):
                fn()


def _default_login(page, context) -> None:
    """今の RPA と同じ道（lib.common.setup_yoriyori_page：ログイン→レセプト→訪問看護）。"""
    from lib.common import setup_yoriyori_page
    setup_yoriyori_page(page, context)


# =============================================================================
# 接続
# =============================================================================

class KaipokeSession:
    """ログインした context を 1 つ持ち、合図で保つ。使い方は call(fn) だけ（fn(self) を専用のスレッドで動かす）。"""

    def __init__(self, *, browser_factory=_PlaywrightBrowser, login_fn=_default_login,
                 clock=time.time, heartbeat_sec: int = HEARTBEAT_INTERVAL_SEC, log=print,
                 night_close: bool = True, kill_tree=kill_process_tree):
        self._browser_factory = browser_factory
        self._login_fn = login_fn
        self._clock = clock
        self._heartbeat_sec = heartbeat_sec
        self._log = log
        self._night_close = night_close
        self._kill_tree = kill_tree
        self._q: queue.Queue = queue.Queue()
        self._thread = None
        self._start_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._busy = False
        self._jobs = 0  # 何件もの call にまたがるジョブ（段階 3 の月の実績）の数。0 でないと夜に閉じない
        # 時間切れで見捨てたスレッドと分けるための世代。共有の欄（_b・_account など）を書くのは、
        # _state_lock の中で世代が今のものと確かめてから。見捨てたスレッドは戻っても状態とブラウザに触らない
        self._gen = 0
        self._tl = threading.local()
        self._orphans = {}             # 世代 → 見捨てたスレッドのブラウザ（そのスレッドが戻ったら自分で閉じる）
        self._close_after_job = False  # 時間切れの仕事が終わったら閉じる
        self._busy_timeouts = 0        # 生きているブラウザで仕事が動いたままの時間切れが続いた回数
        self._job_seq = 0              # 始めた仕事の通し番号（見張りが「同じ仕事がまだ動いているか」を見る）
        self._watchdog = None          # 1 回目の時間切れで置く見張り（threading.Timer）
        self._pending_pid = None       # 立ち上げ中のブラウザのドライバーの pid（_b に入るまで。止まったら止める）
        self._hb_streak = 0            # 合図の通信の失敗が続いた回数
        self._closed = False           # shutdown の後は、時間切れ・見張りで見捨てない（終わりの印を列に残す）
        # ブラウザを使う（ページ・通信）のは専用のスレッドだけ。書くのは _state_lock の中。
        # 時間切れのときは呼んだ側のスレッドも _state_lock の中で読み、生きているかの手元の印だけを見る
        self._b = None
        self._account = None
        self.staff_schedule_url = ""
        # 状態（/api/status に出す。秘密は入れない）
        self._st = {"logged_in": False, "since": None, "last_ok": None, "last_heartbeat": None,
                    "last_heartbeat_ok": None, "last_login_sec": None, "logins": 0, "relogins": 0,
                    "heartbeat_failures": 0, "last_error": None, "closed_reason": None}

    # ---- 外から ---------------------------------------------------------------

    def status(self) -> dict:
        with self._state_lock:
            st = dict(self._st)
            busy = self._busy
        alive = bool(self._thread and self._thread.is_alive())
        return {"started": alive, "busy": busy, "logged_in": st["logged_in"],
                "since": _iso(st["since"]), "last_ok": _iso(st["last_ok"]),
                "last_heartbeat": _iso(st["last_heartbeat"]), "last_heartbeat_ok": st["last_heartbeat_ok"],
                "last_login_sec": st["last_login_sec"], "logins": st["logins"], "relogins": st["relogins"],
                "heartbeat_failures": st["heartbeat_failures"], "last_error": st["last_error"],
                "closed_reason": st["closed_reason"], "heartbeat_interval_sec": self._heartbeat_sec}

    def call(self, fn, timeout: float = CALL_TIMEOUT_SEC):
        """fn(self) を専用のスレッドで動かし、返りを返す（例外はそのまま投げ直す）。"""
        done = threading.Event()
        box = {}
        with self._start_lock:  # 列の入れ替え（時間切れ）と重ならないように、スレッドの用意と入れるのを一度に
            if self._closed:  # shutdown の後は新しいスレッドもブラウザも立ち上げない
                raise ConnectorError("session_closed", SESSION_CLOSED_MSG)
            self._ensure_thread_locked()
            self._q.put((fn, box, done))
        if not done.wait(timeout) and not self._on_call_timeout(timeout, done=done, box=box):
            raise ConnectorError("call_timeout", f"{timeout}s・{CALL_TIMEOUT_MSG}")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    @contextlib.contextmanager
    def job_scope(self):
        """何件もの call にまたがるジョブの間は、夜でも閉じない（設計 §7：夜はジョブが無いときだけ閉じる）"""
        with self._state_lock:
            self._jobs += 1
        try:
            yield self
        finally:
            with self._state_lock:
                self._jobs -= 1

    def _on_call_timeout(self, timeout: float = CALL_TIMEOUT_SEC, done=None, box=None) -> bool:
        """時間切れのあと、次の仕事が立ち上げ直せるようにする（12/10：落ちたブラウザへの合図で止まり、朝の CSV が 3 回待ち切れた）。

        - 仕事が動いていて、ブラウザも生きている（または立ち上げ中）：1 回目は止めない（終わるまで connector_busy() が
          真で、次のジョブ（RPA を含む）を 409 にする）。終わったらブラウザを閉じる。409 の間は次の call が来ないので、
          見張りを置き、同じ仕事が timeout の後も動いていたら、止まったとみなして下と同じく見捨てる。
          時間切れが BUSY_TIMEOUT_MAX 回続いたとき（409 を見ない呼び手）も見捨てる。
        - 仕事が動いていない（合図などで止まっている）か、ブラウザが落ちている：そのスレッドを見捨て、
          ドライバーとブラウザを OS の側から止め、次の仕事は新しいスレッドとブラウザで動かす。

        仕事が終わったか（done）は、見捨てるかを決めるのと同じ錠の中で見る（終わった仕事を見捨てない）。
        終わっていたら何もせず真を返す（呼んだ側はその返りを返す）。shutdown の後は飛ばさせるだけ。
        """
        with self._start_lock, self._state_lock:
            if done is not None and done.is_set():
                return True  # ちょうど時間切れのときに終わった仕事は、その返りを返す
            if box is not None:
                box["cancelled"] = True  # まだ始まっていなければ飛ばさせる
            if self._closed:
                return False
            abandon = True
            if self._busy and (self._b is None or self._alive(self._b)):
                self._busy_timeouts += 1
                self._st["last_error"] = "call_timeout"
                if self._busy_timeouts < BUSY_TIMEOUT_MAX:
                    self._close_after_job = True
                    abandon = False
                    if self._watchdog is None:
                        # 短い待ち時間の call が、前で動いている長い書き込みを早く見捨てないように、既定より短くしない
                        delay = max(timeout, CALL_TIMEOUT_SEC)
                        self._watchdog = threading.Timer(delay, self._on_watchdog, args=(self._gen, self._job_seq))
                        self._watchdog.daemon = True
                        self._watchdog.start()
            victims = self._abandon_locked("call_timeout") if abandon else []
        self._kill_victims(victims)
        self._log(f"接続: {CALL_TIMEOUT_MSG}" + ("" if abandon else "（いまの仕事が終わってから）"))
        return False

    def _on_watchdog(self, gen, seq):
        """1 回目の時間切れの見張り：同じ世代の同じ仕事がまだ動いていたら見捨てる"""
        with self._start_lock, self._state_lock:
            if self._closed or self._gen != gen or not self._busy or self._job_seq != seq:
                return  # 終わった・もう見捨てた・閉じた
            self._watchdog = None
            victims = self._abandon_locked("call_timeout")
        self._kill_victims(victims)
        self._log(f"接続: 時間切れの仕事が終わらないので、ブラウザーを止めて立ち上げ直します（{WRITE_UNKNOWN_MSG}）")

    def _abandon_locked(self, reason: str) -> list:
        """今の専用スレッドを見捨て、次の仕事を新しいスレッドで動かす（_start_lock と _state_lock を持って呼ぶ）。

        OS の側から止めるもの（ブラウザ・立ち上げ中のドライバーの pid）を返す。止めるのは錠の外で。
        shutdown の後は何もしない（終わりの印を新しい列へ移さずに落とさないため）
        """
        if self._closed:
            return []
        old_gen = self._gen
        self._gen += 1
        victims = []
        orphan = self._b
        if orphan is not None:
            self._orphans[old_gen] = orphan
            victims.append(orphan)
        if self._pending_pid is not None:
            victims.append(self._pending_pid)
        self._pending_pid = None
        if self._watchdog is not None:
            self._watchdog.cancel()
            self._watchdog = None
        self._b = None
        self._account = None
        self._busy = False
        self._close_after_job = False
        self._busy_timeouts = 0
        self._hb_streak = 0
        old_q, self._q = self._q, queue.Queue()
        moved = 0
        with contextlib.suppress(queue.Empty):
            while True:  # 待っている仕事は新しいスレッドへ移す
                item = old_q.get_nowait()
                self._q.put(item)  # 終わりの印（None）も落とさない
                moved += 1
        self._thread = None
        if moved:  # 移した仕事を動かすスレッドを立てる（次の call を待たない）
            self._ensure_thread_locked()
        self._st.update(logged_in=False, closed_reason=reason, last_error=reason)
        return victims

    def _kill_victims(self, victims):
        for v in victims:
            if isinstance(v, int):
                self._kill_pid(v, "立ち上げ中のブラウザ")
            else:
                self._kill_browser(v)

    def _kill_browser(self, b):
        """見捨てたブラウザのドライバーとブラウザを OS の側から止める（Playwright の物は使わない）"""
        pid = getattr(b, "driver_pid", None)
        if not isinstance(pid, int):
            self._log("接続: 見捨てたブラウザのドライバーの pid が分からないため、OS の側からは止めていません")
            return
        self._kill_pid(pid, "見捨てたブラウザ")

    def _kill_pid(self, pid: int, what: str):
        try:
            killed = self._kill_tree(pid)
            self._log(f"接続: {what}のプロセスを止めました（{len(killed or [])} 個）")
        except Exception as e:  # noqa: BLE001（止められなくても次の仕事は進める）
            self._log(f"接続: {what}のプロセスを止められませんでした（{type(e).__name__}）")

    def shutdown(self, timeout: float = 30):
        with self._start_lock, self._state_lock:  # 列の入れ替え（見捨てる）と重ならないように
            self._closed = True
            wd, self._watchdog = self._watchdog, None
            thread = self._thread
            if thread and thread.is_alive():
                self._q.put(None)
        if wd is not None:
            wd.cancel()
        if thread and thread.is_alive():
            thread.join(timeout)

    # ---- 専用のスレッド -------------------------------------------------------

    def _ensure_thread(self):
        with self._start_lock:
            self._ensure_thread_locked()

    def _ensure_thread_locked(self):
        """_start_lock を持って呼ぶ"""
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._worker, args=(self._q, self._gen),
                                            name="kaipoke-session", daemon=True)
            self._thread.start()

    def _stale(self) -> bool:
        """時間切れで見捨てたスレッドの中か"""
        gen = getattr(self._tl, "gen", None)
        return gen is not None and gen != self._gen

    def _abandoned(self) -> ConnectorError:
        return ConnectorError("abandoned", ABANDONED_MSG)

    def _worker(self, q=None, gen=0):
        q = q if q is not None else self._q
        self._tl.gen = gen
        while True:
            if self._stale():
                break
            try:
                item = q.get(timeout=self._wait_sec())
            except queue.Empty:
                if self._stale():
                    break
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001（合図の失敗でスレッドを止めない）
                    self._set(last_error=f"tick:{type(e).__name__}")
                continue
            if item is None:
                self._close("shutdown")
                return
            fn, box, done = item
            with self._state_lock:
                if box.get("cancelled") or self._gen != gen:
                    if self._gen != gen and not box.get("cancelled"):
                        box["error"] = self._abandoned()
                    done.set()
                    continue
                self._busy = True
                self._job_seq += 1
            close_after = False
            try:
                self._check_alive()
                box["value"] = fn(self)
            except BaseException as e:  # noqa: BLE001（呼んだ側へ渡す）
                box["error"] = e
            finally:
                with self._state_lock:
                    if self._gen == gen:
                        self._busy = False
                        self._busy_timeouts = 0
                        close_after, self._close_after_job = self._close_after_job, False
                        if self._watchdog is not None:
                            self._watchdog.cancel()
                            self._watchdog = None
                    # 錠の中で知らせる（call の時間切れは錠の中で done を見るので、終わった仕事を見捨てない）
                    done.set()
            if self._stale():
                break
            if close_after:
                self._close("call_timeout")
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001（合図の失敗でスレッドを止めない）
                self._set(last_error=f"tick:{type(e).__name__}")
        # 見捨てられた：自分のブラウザ（このスレッドで作ったもの）だけを閉じて終わる
        with self._state_lock:
            orphan = self._orphans.pop(gen, None)
        if orphan is not None:
            with contextlib.suppress(Exception):
                orphan.close()

    def _wait_sec(self) -> float:
        if self._current() is None:
            return 60.0
        last = self._st["last_heartbeat"] or self._st["last_ok"] or self._clock()
        return max(1.0, min(60.0, last + self._heartbeat_sec - self._clock()))

    def tick(self):
        """仕事と仕事の間：夜は閉じる・期限が来ていれば合図を送る"""
        if not self._check_alive():
            return
        now = _dt.datetime.fromtimestamp(self._clock(), tz=_dt.timezone.utc)
        if self._night_close and self._jobs == 0 and in_night_close(now):
            self._close("night")
            return
        last = self._st["last_heartbeat"] or self._st["last_ok"] or 0
        if self._st["logged_in"] and self._clock() - last >= self._heartbeat_sec:
            self.heartbeat()

    def heartbeat(self) -> bool:
        """POST /kaipokebiz/servlet/ajaxservlet function=session_heart_beat（返り {}・200）。

        ログインの画面が返ったら、ここではログインし直さずに閉じる（次のジョブがその中でログインする）。
        ブラウザが落ちていたら閉じる（12/10：落ちたまま合図を送り続け、次の合図で止まった）。
        通信の失敗は HEARTBEAT_MAX_FAILURES 回続いたら閉じる。
        """
        now = self._clock()
        if not self._check_alive():
            return False
        try:
            resp = self.context.request.post(HEARTBEAT_URL, form={"function": "session_heart_beat"},
                                                headers={"X-Requested-With": "XMLHttpRequest",
                                                         "Referer": BASE + "/bizhnc/monthlyShiftsList/"},
                                                timeout=REQUEST_TIMEOUT_MS)
            status, text, url = resp.status, resp.text(), getattr(resp, "url", "")
        except Exception as e:
            self._set(_inc=("heartbeat_failures",), last_heartbeat=now, last_heartbeat_ok=False,
                      last_error=f"heartbeat:{type(e).__name__}")
            if is_browser_gone(e) or not self._browser_alive():
                self._close("browser_lost")
                return False
            with self._state_lock:  # 通信の失敗は 1 回では閉じない（次の合図でまた試す）
                if self._stale():
                    return False
                self._hb_streak += 1
                streak = self._hb_streak
            if streak >= HEARTBEAT_MAX_FAILURES:
                self._close("heartbeat_failed")
            return False
        if status == 200 and not is_login_page(text, url):
            try:
                json.loads(text or "{}")
                self._assign(_hb_streak=0)
                self._set(last_heartbeat=now, last_heartbeat_ok=True)
                return True
            except ValueError:
                pass
        self._set(_inc=("heartbeat_failures",), last_heartbeat=now, last_heartbeat_ok=False,
                  last_error=f"heartbeat:status={status}")
        self._close("heartbeat_session_lost")
        return False

    # ---- ログイン ---------------------------------------------------------------

    def _current(self):
        """今のブラウザ（見捨てたスレッドの中では None。ほかのスレッドのブラウザを使わない）"""
        with self._state_lock:
            return None if self._stale() else self._b

    @property
    def context(self):
        if self._stale():
            raise self._abandoned()
        return self._current().context

    @property
    def page(self):
        if self._stale():
            raise self._abandoned()
        return self._current().page

    @staticmethod
    def _alive(b) -> bool:
        """ブラウザが生きているか（手元の印だけ。is_alive を持たない作り物は生きているとみなす）"""
        if b is None:
            return False
        fn = getattr(b, "is_alive", None)
        if fn is None:
            return True
        try:
            return bool(fn())
        except Exception:
            return False

    def _browser_alive(self) -> bool:
        return self._alive(self._current())

    def _check_alive(self) -> bool:
        """ブラウザが落ちていたら閉じる（次のログインで立ち上げ直す）。ブラウザがあって生きていれば真"""
        b = self._current()
        if b is None:
            return False
        if self._alive(b):
            return True
        self._set(last_error="browser_lost")
        self._close("browser_lost")
        return False

    def _on_browser_lost(self, b):
        """ブラウザの disconnected の知らせ（Playwright の中から呼ばれるので、ここでは閉じずに印だけ）"""
        with self._state_lock:
            if self._b is not b:  # 閉じた・見捨てたブラウザの知らせは数えない
                return
            self._st.update(logged_in=False, closed_reason="browser_disconnected", last_error="browser_disconnected")
        self._log("接続: ブラウザが落ちました。次の仕事で立ち上げ直します")

    def _on_driver_pid(self, pid):
        """ブラウザの立ち上げ中に、ドライバーの pid を受け取る（立ち上げで止まって見捨てたときに止めるため）"""
        with self._state_lock:
            stale = self._stale()
            if not stale:
                self._pending_pid = pid
        if stale:  # 立ち上げの途中で見捨てられた：作りかけのブラウザをすぐ止める
            self._kill_pid(pid, "見捨てた後に立ち上がったブラウザ")

    def ensure_login(self):
        """ログインしていなければログインする。アカウントが変わっていれば捨ててログインし直す。"""
        fp = account_fingerprint()
        self._check_alive()
        if self._current() is not None and self._account != fp:
            self._log("接続: アカウントが変わったので、セッションを捨ててログインし直します")
            self._close("account_changed")
        if self._current() is not None and self._st["logged_in"]:
            return
        self._login(fp)

    def relogin(self):
        self._set(_inc=("relogins",))
        self._login(account_fingerprint())

    def _login(self, fp: str):
        if self._stale():
            raise self._abandoned()
        self._check_alive()
        b = self._current()
        if b is None:
            try:
                nb = self._browser_factory(on_driver_pid=self._on_driver_pid)
            except BaseException:
                # 立ち上げに失敗した（ドライバーは止めてある）：その pid を後で止めない（使い回された別物を止めない）
                with self._state_lock:
                    if not self._stale():
                        self._pending_pid = None
                raise
            with self._state_lock:
                installed = not self._stale()
                if installed:
                    self._b = nb
                    self._pending_pid = None
            if not installed:  # 作っている間に見捨てられた：共有の欄に置かず、自分で閉じる
                with contextlib.suppress(Exception):
                    nb.close()
                raise self._abandoned()
            b = nb
            with contextlib.suppress(Exception):
                b.on_lost = lambda: self._on_browser_lost(b)
        self._assign(_hb_streak=0)
        self._set(logged_in=False)
        t0 = self._clock()
        try:
            self._login_fn(b.page, b.context)
            url = b.page.url or ""
            if "/bizhnc/" not in url:
                raise ConnectorError("login_failed", urlsplit(url).path)
        except Exception as e:
            self._set(last_error=f"login:{getattr(e, 'reason', type(e).__name__)}")
            self._close("login_failed")
            raise
        now = self._clock()
        attrs = {"_account": fp}
        if "/bizhnc/staffSchedule" in url:
            attrs["staff_schedule_url"] = url
        if not self._assign(**attrs):
            raise self._abandoned()
        self._set(logged_in=True, since=now, last_ok=now, last_heartbeat=None, last_heartbeat_ok=None,
                  last_login_sec=round(now - t0, 1), closed_reason=None, _inc=("logins",))
        self._log(f"接続: ログインしました（{now - t0:.1f}s）")

    def read(self, fn):
        """読み取りを 1 回。ログインの画面が返ったら、1 回だけログインし直して送り直す。"""
        self.ensure_login()
        try:
            value = fn(self)
        except SessionLost:
            self._log("接続: セッションが切れていたので、ログインし直して読み直します")
            self.relogin()
            try:
                value = fn(self)
            except SessionLost:
                self._set(last_error="login_page_returned")
                self._close("session_lost")
                raise ConnectorError("login_page_returned") from None
        self._set(last_ok=self._clock(), last_error=None)
        return value

    def _close(self, reason: str):
        with self._state_lock:
            if self._stale():
                return  # 見捨てたスレッドのブラウザは、そのスレッドの終わりに閉じる（_orphans）
            b, gen = self._b, self._gen
        if b is not None:
            with contextlib.suppress(Exception):
                b.on_lost = None  # ふつうに閉じたときの disconnected を「落ちた」と数えない
            with contextlib.suppress(Exception):
                b.close()
            self._log(f"接続: ブラウザを閉じました（{reason}）")
        with self._state_lock:
            if self._gen != gen or self._b is not b:
                return  # 閉じている間に見捨てられた・入れ替わった：新しいブラウザを消さない
            self._b = None
            self._account = None
            self._st.update(logged_in=False, closed_reason=reason)

    def _assign(self, **attrs) -> bool:
        """共有の欄を、今の世代のときだけ書く（見捨てたスレッドからは書かない）。書けたら真"""
        with self._state_lock:
            if self._stale():
                return False
            for k, v in attrs.items():
                setattr(self, k, v)
            return True

    def _set(self, _inc=(), **kw):
        """状態を書く。_inc の欄は錠の中で 1 足す（ほかのスレッドの書き込みと取り合わない）"""
        with self._state_lock:
            if self._stale():
                return
            for k in _inc:
                self._st[k] = (self._st.get(k) or 0) + 1
            self._st.update(kw)


# =============================================================================
# 読み取りの操作（段階 2）
# =============================================================================

_REDIRECT_STATUSES = ("status=301", "status=302", "status=303", "status=307")


def export_csv_op(month: str, division: str, out_file: Path):
    """CSV の直接の取得（commands.export.try_direct_export を接続のセッションで）。"""
    def op(conn: KaipokeSession):
        from commands.export import try_direct_export
        ok, reason = try_direct_export(conn.context, month, division, out_file)
        if ok:
            return True
        # HTML（ログインの画面）や転送が返ったらセッション切れとみなす（読み取りなので 1 回だけやり直す）
        if reason and ("HTML" in reason or reason in _REDIRECT_STATUSES):
            raise SessionLost("export")
        raise ConnectorError("export_failed", reason or "")
    return op


def events_read_op(date_str: str):
    """職員スケジュールの週を、接続の画面（page）で読む（今の RPA と同じ手順・読み取りだけ）。"""
    def op(conn: KaipokeSession):
        from commands.individual_tasks import read_week_tasks
        page = conn.page
        if is_login_page("", page.url or ""):
            raise SessionLost("events")
        # 毎回開き直す。同じ週・全職員の画面のままだと read_week_tasks は読み込み直さず、
        # 前に読んだ画面（間にカイポケで足した予定が無い）を返してしまう（12/7 本番）
        page.goto(conn.staff_schedule_url or STAFF_SCHEDULE_URL, timeout=REQUEST_TIMEOUT_MS)
        page.wait_for_load_state("domcontentloaded")
        if is_login_page(page.content(), page.url or ""):
            raise SessionLost("events")
        try:
            return read_week_tasks(page, date_str)
        except Exception:
            # 途中で切れて画面がログインに移ったときは、セッション切れとして扱う（1 回だけ読み直す）
            try:
                lost = is_login_page(page.content(), page.url or "")
            except Exception:
                lost = False
            if lost:
                raise SessionLost("events") from None
            raise
    return op


# =============================================================================
# 旗を見て振り分ける（api_server.py から呼ぶ）
# =============================================================================

def _reason(e: BaseException) -> str:
    """失敗の理由（短いコード。例外の文はログイン情報を含みうるので出さない）"""
    return getattr(e, "reason", None) or type(e).__name__


def export_with_engine(rpa_export, *, month: str, out_path: str, headless: bool, division: str,
                       log=print, engine: str | None = None, session=None) -> dict:
    """engine.export が "http" なら接続のセッションで CSV を取る。だめなら同じジョブの中で RPA で取り直す。

    "rpa"（既定）のときは rpa_export をそのまま呼ぶだけ（返りも今のまま）。
    """
    engine = engine or get_engine("export")
    if engine != "http":
        return rpa_export(month=month, out_path=out_path, headless=headless, division=division)
    out_file = Path(out_path)
    try:
        sess = session or get_session()
        sess.call(lambda conn: conn.read(export_csv_op(month, division, out_file)))
        log(f"export: 接続のセッションで取得しました division={division}")
        return {"success": True, "file_path": str(out_file), "drive_file_id": None, "division": division,
                "export_mode": "direct", "engine": "http"}
    except Exception as e:
        reason = _reason(e)
        if reason == "call_timeout":  # 接続の仕事がまだ動いているかもしれないので、RPA を重ねない
            raise
        log(f"export: 接続での取得に失敗しました（{reason}）。RPA で取り直します")
    result = rpa_export(month=month, out_path=out_path, headless=headless, division=division)
    result["engine"] = "rpa"
    result["http_fallback_reason"] = reason
    return result


def events_with_engine(rpa_read, date_str: str, *, headless: bool, log=print, engine: str | None = None,
                       session=None) -> dict:
    """engine.events_read が "http" なら接続の画面で週を読む。だめなら同じジョブの中で RPA で読み直す。

    "rpa"（既定）のときは rpa_read をそのまま呼ぶだけ（返りも今のまま）。
    """
    engine = engine or get_engine("events_read")
    if engine != "http":
        return rpa_read(date_str, headless=headless)
    try:
        sess = session or get_session()
        result = sess.call(lambda conn: conn.read(events_read_op(date_str)))
        result["engine"] = "http"
        return result
    except Exception as e:
        reason = _reason(e)
        if reason == "call_timeout":  # 接続の仕事がまだ動いているかもしれないので、RPA を重ねない
            raise
        log(f"individual-tasks: 接続での読み取りに失敗しました（{reason}）。RPA で読み直します")
    result = rpa_read(date_str, headless=headless)
    result["engine"] = "rpa"
    result["http_fallback_reason"] = reason
    return result


# =============================================================================
# プロセスに 1 つ
# =============================================================================

_session = None
_session_lock = threading.Lock()


def get_session(create: bool = True):
    """接続はプロセスに 1 つ。create=False なら、まだ作っていなければ None（状態を見るだけのとき）。"""
    global _session
    with _session_lock:
        if _session is None and create:
            _session = KaipokeSession()
        return _session


def connector_busy() -> bool:
    """接続の専用スレッドが仕事中か（時間切れの後も動いている間は真）。作っていなければ False"""
    s = get_session(create=False)
    return bool(s is not None and s.status().get("busy"))


def session_status() -> dict:
    s = get_session(create=False)
    if s is None:
        return {"started": False, "logged_in": False}
    return s.status()
