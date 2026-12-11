# -*- coding: utf-8 -*-
"""lib/kaipoke_session.py（接続・段階 2）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_kaipoke_session.py -q
"""

import datetime as _dt
import json
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_session as ks  # noqa: E402

# 旗の既定（段階 4 で予定の反映の旗 apply_* を、段階 5 でイベントの書き込みの旗 events_write を、
# 段階 6 で apply_two_staff・apply_grade_change を、月の展開の旗 expand を足した）
ALL_RPA = {"export": "rpa", "events_read": "rpa", "actual": "rpa", "care_record": "rpa", "events_write": "rpa",
           "apply_edit_staff": "rpa", "apply_edit_time": "rpa", "apply_delete": "rpa", "apply_add": "rpa",
           "apply_date_change": "rpa", "apply_two_staff": "rpa", "apply_grade_change": "rpa", "expand": "rpa",
           # 12/5：残りの RPA の旗（設計 kaipoke-rpa-remaining-http-design-2026-12-05.md）
           "apply_two_staff_change": "rpa", "apply_two_staff_add": "rpa", "apply_psychiatric_30min": "rpa",
           "apply_three_staff": "rpa", "apply_care_insurance": "rpa", "events_delete": "rpa"}

SECRET = "pw-SECRET-xyz"
# 昼（JST 12:00）＝夜に閉じる時間の外
NOON_UTC = _dt.datetime(2026, 12, 4, 3, 0, tzinfo=_dt.timezone.utc).timestamp()


# -----------------------------------------------------------------------------
# 作り物
# -----------------------------------------------------------------------------

class Clock:
    def __init__(self, t=NOON_UTC):
        self.t = t

    def __call__(self):
        return self.t


class FakeResp:
    def __init__(self, status=200, text="{}", url=ks.HEARTBEAT_URL):
        self.status, self._text, self.url = status, text, url

    def text(self):
        return self._text


class FakeRequest:
    def __init__(self):
        self.posts = []
        self.replies = []

    def post(self, url, **kw):
        self.posts.append((url, kw))
        r = self.replies.pop(0) if self.replies else FakeResp()
        if isinstance(r, Exception):
            raise r
        return r


class FakeContext:
    def __init__(self):
        self.request = FakeRequest()


class FakePage:
    def __init__(self):
        self.url = "about:blank"


class FakeBrowser:
    made = []

    def __init__(self, on_driver_pid=None):
        self.context = FakeContext()
        self.page = FakePage()
        self.closed = False
        FakeBrowser.made.append(self)

    def close(self):
        self.closed = True


class FakeLogin:
    def __init__(self, url=ks.STAFF_SCHEDULE_URL, fail=False):
        self.calls = 0
        self.url, self.fail = url, fail

    def __call__(self, page, context):
        self.calls += 1
        if self.fail:
            raise RuntimeError("セットアップに3回失敗しました")
        page.url = self.url


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    FakeBrowser.made = []
    monkeypatch.setenv("KAIPOKE_CORP_ID", "corp1")
    monkeypatch.setenv("KAIPOKE_USER_ID", "user1")
    monkeypatch.setenv("KAIPOKE_PASSWORD", SECRET)
    monkeypatch.setattr(ks, "ENGINE_CONFIG_PATH", tmp_path / "engine.json")


def make(clock=None, login=None, logs=None, **kw):
    return ks.KaipokeSession(browser_factory=FakeBrowser, login_fn=login or FakeLogin(),
                             clock=clock or Clock(), log=(logs.append if logs is not None else (lambda m: None)),
                             **kw)


# -----------------------------------------------------------------------------
# 旗
# -----------------------------------------------------------------------------

def test_engine_defaults_to_rpa_without_file(tmp_path):
    assert ks.load_engine_config() == ALL_RPA
    assert ks.get_engine("export") == "rpa"


def test_engine_unknown_values_fall_back_to_rpa(tmp_path):
    ks.ENGINE_CONFIG_PATH.write_text(json.dumps({"export": "HTTP", "events_read": 1}), encoding="utf-8")
    assert ks.load_engine_config() == ALL_RPA
    ks.ENGINE_CONFIG_PATH.write_text("{broken", encoding="utf-8")
    assert ks.get_engine("events_read") == "rpa"


def test_save_engine_config_round_trip_and_rejects_bad():
    assert ks.save_engine_config({"export": "http"}) == {**ALL_RPA, "export": "http"}
    assert ks.get_engine("export") == "http"
    with pytest.raises(ValueError):
        ks.save_engine_config({"apply": "http"})
    with pytest.raises(ValueError):
        ks.save_engine_config({"events_read": "fast"})
    with pytest.raises(ValueError):
        ks.save_engine_config(["export"])
    assert ks.load_engine_config() == {**ALL_RPA, "export": "http"}


# -----------------------------------------------------------------------------
# 見分け
# -----------------------------------------------------------------------------

def test_is_login_page():
    assert ks.is_login_page('<input id="form:corporation_id">')
    assert ks.is_login_page("", "https://r.kaipoke.biz/kaipokebiz//login/COM020102.do")
    assert ks.is_login_page("", "https://r.kaipoke.biz/biztop/")
    # 訪問看護の画面の隠し欄（COM020102 の URL）だけでは決めない
    assert not ks.is_login_page('<input id="urlLogin" value="/login/COM020102.do">',
                                "https://r.kaipoke.biz/bizhnc/staffSchedule/")


def test_account_fingerprint_hides_values(monkeypatch):
    fp = ks.account_fingerprint()
    assert "corp1" not in fp and "user1" not in fp
    monkeypatch.setenv("KAIPOKE_USER_ID", "user2")
    assert ks.account_fingerprint() != fp
    monkeypatch.setenv("KAIPOKE_PASSWORD", "other")  # パスワードだけ変わってもアカウントは同じ
    monkeypatch.setenv("KAIPOKE_USER_ID", "user1")
    assert ks.account_fingerprint() == fp


def test_in_night_close():
    def jst(h):
        return _dt.datetime(2026, 12, 4, h, 0, tzinfo=ks.JST)
    assert ks.in_night_close(jst(23)) and ks.in_night_close(jst(2)) and ks.in_night_close(jst(4))
    assert not ks.in_night_close(jst(5)) and not ks.in_night_close(jst(7)) and not ks.in_night_close(jst(22))


# -----------------------------------------------------------------------------
# ログイン・読み取り
# -----------------------------------------------------------------------------

def test_read_logs_in_once_and_reuses_session():
    login = FakeLogin()
    s = make(login=login)
    assert s.read(lambda c: "a") == "a"
    assert s.read(lambda c: "b") == "b"
    assert login.calls == 1 and len(FakeBrowser.made) == 1
    st = s.status()
    assert st["logged_in"] is True and st["logins"] == 1 and st["last_login_sec"] == 0.0
    assert s.staff_schedule_url == ks.STAFF_SCHEDULE_URL


def test_read_relogins_once_on_session_lost():
    login = FakeLogin()
    s = make(login=login)
    n = {"i": 0}

    def fn(c):
        n["i"] += 1
        if n["i"] == 1:
            raise ks.SessionLost("x")
        return "ok"
    assert s.read(fn) == "ok"
    assert login.calls == 2 and s.status()["relogins"] == 1


def test_read_gives_up_after_second_session_lost():
    s = make()

    def fn(c):
        raise ks.SessionLost("x")
    with pytest.raises(ks.ConnectorError) as ei:
        s.read(fn)
    assert ei.value.reason == "login_page_returned"
    assert s.status()["logged_in"] is False and FakeBrowser.made[-1].closed


def test_other_errors_are_not_retried():
    login = FakeLogin()
    s = make(login=login)
    with pytest.raises(ValueError):
        s.read(lambda c: (_ for _ in ()).throw(ValueError("boom")))
    assert login.calls == 1


def test_login_failure_closes_browser_and_records_reason_only():
    s = make(login=FakeLogin(fail=True))
    with pytest.raises(RuntimeError):
        s.read(lambda c: 1)
    st = s.status()
    assert st["logged_in"] is False and st["last_error"] == "login:RuntimeError"
    assert FakeBrowser.made[-1].closed


def test_login_not_reaching_bizhnc_is_failure():
    s = make(login=FakeLogin(url="https://r.kaipoke.biz/biztop/"))
    with pytest.raises(ks.ConnectorError) as ei:
        s.read(lambda c: 1)
    assert ei.value.reason == "login_failed"


def test_account_change_discards_session(monkeypatch):
    login = FakeLogin()
    s = make(login=login)
    s.read(lambda c: 1)
    monkeypatch.setenv("KAIPOKE_CORP_ID", "corp2")
    s.read(lambda c: 1)
    assert login.calls == 2 and len(FakeBrowser.made) == 2 and FakeBrowser.made[0].closed


def test_status_has_no_secrets():
    s = make()
    s.read(lambda c: 1)
    text = json.dumps(s.status())
    assert SECRET not in text and "corp1" not in text and "user1" not in text


# -----------------------------------------------------------------------------
# 合図・夜
# -----------------------------------------------------------------------------

def test_heartbeat_due_after_interval():
    clock = Clock()
    s = make(clock=clock)
    s.read(lambda c: 1)
    req = FakeBrowser.made[-1].context.request
    s.tick()
    assert req.posts == []
    clock.t += 599
    s.tick()
    assert req.posts == []
    clock.t += 1
    s.tick()
    assert len(req.posts) == 1
    url, kw = req.posts[0]
    assert url == ks.HEARTBEAT_URL and kw["form"] == {"function": "session_heart_beat"}
    assert s.status()["last_heartbeat_ok"] is True
    clock.t += 300
    s.tick()
    assert len(req.posts) == 1  # 前の合図から 10 分たつまで送らない
    clock.t += 300
    s.tick()
    assert len(req.posts) == 2


def test_heartbeat_login_page_closes_without_relogin():
    login = FakeLogin()
    s = make(login=login)
    s.read(lambda c: 1)
    req = FakeBrowser.made[-1].context.request
    req.replies.append(FakeResp(200, '<input id="form:corporation_id">',
                                "https://r.kaipoke.biz/kaipokebiz//login/COM020102.do"))
    assert s.heartbeat() is False
    st = s.status()
    assert st["logged_in"] is False and st["closed_reason"] == "heartbeat_session_lost"
    assert login.calls == 1  # 合図ではログインし直さない
    s.read(lambda c: 1)       # 次の仕事の中でログインする
    assert login.calls == 2


def test_heartbeat_network_error_keeps_session():
    s = make()
    s.read(lambda c: 1)
    FakeBrowser.made[-1].context.request.replies.append(TimeoutError("t"))
    assert s.heartbeat() is False
    st = s.status()
    assert st["logged_in"] is True and st["heartbeat_failures"] == 1 and st["last_error"] == "heartbeat:TimeoutError"


def test_heartbeat_non_json_is_lost():
    s = make()
    s.read(lambda c: 1)
    FakeBrowser.made[-1].context.request.replies.append(FakeResp(200, "<html>x</html>"))
    assert s.heartbeat() is False and s.status()["logged_in"] is False


def test_tick_closes_at_night():
    clock = Clock(_dt.datetime(2026, 12, 4, 23, 30, tzinfo=ks.JST).timestamp())
    s = make(clock=clock)
    s.read(lambda c: 1)
    s.tick()
    assert s.status()["closed_reason"] == "night" and FakeBrowser.made[-1].closed


def test_tick_does_not_close_at_night_while_a_job_is_open():
    """段階 3：何件もの call にまたがるジョブの間は、夜でも閉じない（1 件ごとにログインし直さない）"""
    clock = Clock(_dt.datetime(2026, 12, 4, 23, 30, tzinfo=ks.JST).timestamp())
    s = make(clock=clock)
    s.read(lambda c: 1)
    with s.job_scope():
        s.tick()
        assert s.status()["logged_in"] is True and not FakeBrowser.made[-1].closed
    s.tick()
    assert s.status()["closed_reason"] == "night"


def test_tick_without_browser_does_nothing():
    s = make()
    s.tick()
    assert FakeBrowser.made == []


# -----------------------------------------------------------------------------
# 専用のスレッド
# -----------------------------------------------------------------------------

def test_call_runs_on_one_dedicated_thread():
    s = make()
    try:
        names = [s.call(lambda c: (c.read(lambda _: 0), threading.current_thread().name)[1]) for _ in range(3)]
        assert names == ["kaipoke-session"] * 3
        assert s.status()["started"] is True and s.status()["busy"] is False
        with pytest.raises(KeyError):
            s.call(lambda c: {}["x"])
    finally:
        s.shutdown()
    assert FakeBrowser.made[-1].closed


def test_session_status_without_session(monkeypatch):
    monkeypatch.setattr(ks, "_session", None)
    assert ks.session_status() == {"started": False, "logged_in": False}
    assert ks.get_session(create=False) is None


# -----------------------------------------------------------------------------
# 読み取りの操作
# -----------------------------------------------------------------------------

def test_export_op_maps_html_and_redirect_to_session_lost(monkeypatch, tmp_path):
    import commands.export as ex
    conn = type("C", (), {"context": object()})()
    for reason in ("HTML が返った", "status=302"):
        monkeypatch.setattr(ex, "try_direct_export", lambda *a, r=reason: (False, r))
        with pytest.raises(ks.SessionLost):
            ks.export_csv_op("2026-12", "plan", tmp_path / "x.csv")(conn)
    monkeypatch.setattr(ex, "try_direct_export", lambda *a: (False, "見出しに無い列: 利用者"))
    with pytest.raises(ks.ConnectorError) as ei:
        ks.export_csv_op("2026-12", "plan", tmp_path / "x.csv")(conn)
    assert ei.value.reason == "export_failed"
    monkeypatch.setattr(ex, "try_direct_export", lambda *a: (True, None))
    assert ks.export_csv_op("2026-12", "plan", tmp_path / "x.csv")(conn) is True


class _Loc:
    def __init__(self, n):
        self.n = n

    def count(self):
        return self.n


class EventPage:
    def __init__(self, url, has_select=True, content_html="<html></html>"):
        self.url = url
        self.has_select = has_select
        self.html = content_html
        self.gotos = []

    def locator(self, sel):
        return _Loc(1 if self.has_select else 0)

    def goto(self, url, timeout=None):
        self.gotos.append(url)
        self.has_select = True

    def wait_for_load_state(self, *a, **k):
        pass

    def content(self):
        return self.html


def test_events_op_uses_read_week_tasks(monkeypatch):
    import commands.individual_tasks as it
    seen = {}
    monkeypatch.setattr(it, "read_week_tasks", lambda page, d: seen.setdefault("r", {"success": True, "d": d}))
    page = EventPage("https://r.kaipoke.biz/bizhnc/staffSchedule/", has_select=False)
    conn = type("C", (), {"page": page, "staff_schedule_url": ""})()
    assert ks.events_read_op("2026-12-07")(conn) == {"success": True, "d": "2026-12-07"}
    assert page.gotos == [ks.STAFF_SCHEDULE_URL]


def test_events_op_login_page_is_session_lost(monkeypatch):
    import commands.individual_tasks as it

    def boom(page, d):
        page.url = "https://r.kaipoke.biz/kaipokebiz//login/COM020102.do"
        raise RuntimeError("週の切替に失敗")
    monkeypatch.setattr(it, "read_week_tasks", boom)
    page = EventPage("https://r.kaipoke.biz/bizhnc/staffSchedule/")
    conn = type("C", (), {"page": page, "staff_schedule_url": ""})()
    with pytest.raises(ks.SessionLost):
        ks.events_read_op("2026-12-07")(conn)
    # ログインの画面でない失敗は、そのまま投げる
    monkeypatch.setattr(it, "read_week_tasks", lambda p, d: (_ for _ in ()).throw(RuntimeError("0件")))
    page2 = EventPage("https://r.kaipoke.biz/bizhnc/staffSchedule/")
    with pytest.raises(RuntimeError):
        ks.events_read_op("2026-12-07")(type("C", (), {"page": page2, "staff_schedule_url": ""})())


class KaipokeWeekPage:
    """職員スケジュールの画面の作り物。カイポケ側の予定（server）は画面を読み込み直したときだけ DOM に入る。"""
    WEEK = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"]

    def __init__(self, server):
        self.server = server
        self.url = "https://r.kaipoke.biz/bizhnc/staffSchedule/"
        self.selected = "－"
        self.current_date = "2026/12/07"
        self.gotos = []
        self.html = self._render()

    def _render(self):
        head = "".join(f'<th><a href="?day={d.replace("-", "")}">x</a></th>' for d in self.WEEK)
        cells = "".join(
            "<td>" + "".join(
                f'<a class="btn btnIndividual" onclick="showIndividualEdit(202612, \'01\', {tid}, {int(d[8:])}, 301)">'
                f'<span class="targetTime">{s}～{e}</span><span class="targetPerson">{t}</span></a>'
                for (ed, tid, s, e, t) in self.server if ed == d) + "</td>" for d in self.WEEK)
        return (f'<html><body><table id="weeklyShifts"><thead><tr><th></th>{head}</tr></thead></table>'
                f'<table id="scheduleShifts"><tbody><tr staff-id="301"><th><span>山田</span><span>花子</span></th>{cells}</tr>'
                "</tbody></table></body></html>")

    def goto(self, url, timeout=None):
        self.gotos.append(url)
        self.html = self._render()

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        pass

    def locator(self, sel):
        page = self

        class L:
            def count(self):
                return 1

            def select_option(self, label):
                page.selected = label
                page.html = page._render()
        return L()

    def eval_on_selector(self, sel, js):
        return self.selected if sel == "#staffSelected" else self.current_date

    def evaluate(self, js, d):  # submitDate(0, ...)：週を切り替えて読み込み直す
        self.current_date = d
        self.html = self._render()

    def content(self):
        return self.html


def test_events_op_reads_same_week_fresh_each_time():
    """同じ週を続けて読んでも、間にカイポケで足した予定が見える（12/7 本番：古い画面のまま返った）"""
    server = [("2026-12-08", 9001, "09:00", "10:00", "朝会")]
    page = KaipokeWeekPage(server)
    conn = type("C", (), {"page": page, "staff_schedule_url": ""})()
    first = ks.events_read_op("2026-12-07")(conn)
    assert [t["title"] for t in first["tasks"]] == ["朝会"]
    server.append(("2026-12-09", 9002, "13:00", "14:00", "会議"))
    second = ks.events_read_op("2026-12-07")(conn)
    assert sorted(t["title"] for t in second["tasks"]) == ["会議", "朝会"]
    assert page.gotos == [ks.STAFF_SCHEDULE_URL, ks.STAFF_SCHEDULE_URL]


# -----------------------------------------------------------------------------
# 振り分け（旗）
# -----------------------------------------------------------------------------

class SessionStub:
    def __init__(self, value=None, error=None):
        self.value, self.error, self.calls = value, error, 0

    def call(self, fn, timeout=None):
        self.calls += 1
        if self.error:
            raise self.error
        return self.value


def _rpa_export(**kw):
    _rpa_export.calls.append(kw)
    return {"success": True, "file_path": kw["out_path"], "drive_file_id": None, "division": kw["division"],
            "export_mode": "direct"}


def test_export_rpa_flag_is_unchanged_and_never_creates_session(monkeypatch):
    _rpa_export.calls = []
    monkeypatch.setattr(ks, "get_session", lambda *a, **k: pytest.fail("rpa では接続を作らない"))
    r = ks.export_with_engine(_rpa_export, month="2026-12", out_path="o.csv", headless=False, division="plan")
    assert r == {"success": True, "file_path": "o.csv", "drive_file_id": None, "division": "plan",
                 "export_mode": "direct"}
    assert _rpa_export.calls == [{"month": "2026-12", "out_path": "o.csv", "headless": False, "division": "plan"}]


def test_export_http_success_skips_rpa():
    _rpa_export.calls = []
    sess = SessionStub(value=True)
    r = ks.export_with_engine(_rpa_export, month="2026-12", out_path="o.csv", headless=False, division="actual",
                              engine="http", session=sess, log=lambda m: None)
    assert r["success"] and r["engine"] == "http" and r["export_mode"] == "direct" and r["division"] == "actual"
    assert _rpa_export.calls == [] and sess.calls == 1


def test_export_http_failure_falls_back_to_rpa():
    _rpa_export.calls = []
    logs = []
    sess = SessionStub(error=ks.ConnectorError("login_page_returned"))
    r = ks.export_with_engine(_rpa_export, month="2026-12", out_path="o.csv", headless=False, division="plan",
                              engine="http", session=sess, log=logs.append)
    assert r["engine"] == "rpa" and r["http_fallback_reason"] == "login_page_returned"
    assert len(_rpa_export.calls) == 1 and any("RPA で取り直します" in m for m in logs)


def test_export_http_unexpected_error_reports_type_only():
    _rpa_export.calls = []
    sess = SessionStub(error=RuntimeError(f"password={SECRET}"))
    logs = []
    r = ks.export_with_engine(_rpa_export, month="2026-12", out_path="o.csv", headless=False, division="plan",
                              engine="http", session=sess, log=logs.append)
    assert r["http_fallback_reason"] == "RuntimeError"
    assert SECRET not in json.dumps(r) and all(SECRET not in m for m in logs)


def test_export_call_timeout_does_not_overlap_rpa():
    _rpa_export.calls = []
    sess = SessionStub(error=ks.ConnectorError("call_timeout", "600s"))
    with pytest.raises(ks.ConnectorError):
        ks.export_with_engine(_rpa_export, month="2026-12", out_path="o.csv", headless=False, division="plan",
                              engine="http", session=sess, log=lambda m: None)
    assert _rpa_export.calls == []


def _rpa_events(date_str, headless):
    _rpa_events.calls.append((date_str, headless))
    return {"success": True, "tasks": [], "week_dates": []}


def test_events_rpa_flag_is_unchanged(monkeypatch):
    _rpa_events.calls = []
    monkeypatch.setattr(ks, "get_session", lambda *a, **k: pytest.fail("rpa では接続を作らない"))
    r = ks.events_with_engine(_rpa_events, "2026-12-07", headless=False)
    assert r == {"success": True, "tasks": [], "week_dates": []}
    assert _rpa_events.calls == [("2026-12-07", False)]


def test_events_http_success_and_fallback():
    _rpa_events.calls = []
    r = ks.events_with_engine(_rpa_events, "2026-12-07", headless=False, engine="http",
                              session=SessionStub(value={"success": True, "tasks": [1]}), log=lambda m: None)
    assert r == {"success": True, "tasks": [1], "engine": "http"} and _rpa_events.calls == []
    r = ks.events_with_engine(_rpa_events, "2026-12-07", headless=True, engine="http",
                              session=SessionStub(error=RuntimeError("x")), log=lambda m: None)
    assert r["engine"] == "rpa" and r["http_fallback_reason"] == "RuntimeError"
    assert _rpa_events.calls == [("2026-12-07", True)]


def test_engine_read_from_config_file(monkeypatch):
    ks.save_engine_config({"events_read": "http"})
    sess = SessionStub(value={"success": True})
    monkeypatch.setattr(ks, "get_session", lambda *a, **k: sess)
    _rpa_events.calls = []
    ks.events_with_engine(_rpa_events, "2026-12-07", headless=False, log=lambda m: None)
    assert sess.calls == 1 and _rpa_events.calls == []


# -----------------------------------------------------------------------------
# api_server の口
# -----------------------------------------------------------------------------

@pytest.fixture
def client():
    import api_server
    api_server.app.config["TESTING"] = True
    with api_server.app.test_client() as c:
        yield c, api_server


def test_status_has_session_block(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(ks, "_session", None)
    j = c.get("/api/status").get_json()
    assert j["session"] == {"started": False, "logged_in": False}
    assert "current_task" in j


def test_config_engine_get_and_post(client, monkeypatch):
    c, api = client
    monkeypatch.setattr(api, "load_drive_config", lambda: {"folder_id": ""})
    monkeypatch.setattr(api, "save_drive_config", lambda cfg: None)
    h = {"Authorization": f"Bearer {api.API_TOKEN}"}
    assert c.get("/api/config", headers=h).get_json()["engine"] == ALL_RPA
    r = c.post("/api/config", json={"engine": {"export": "http"}}, headers=h)
    assert r.status_code == 200 and r.get_json()["engine"]["export"] == "http"
    r = c.post("/api/config", json={"engine": {"export": "turbo"}}, headers=h)
    assert r.status_code == 400
    assert ks.load_engine_config() == {**ALL_RPA, "export": "http"}


def call_in_thread(s, fn, timeout):
    """別のスレッドで s.call を動かす。結果は box に入れ、試験の側で join の後に確かめる
    （スレッドの中の pytest.raises は試験を落とせないため）"""
    box = {}

    def run():
        try:
            box["value"] = s.call(fn, timeout=timeout)
        except BaseException as e:  # noqa: BLE001
            box["error"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


def _reason_of(box):
    return getattr(box.get("error"), "reason", None)


def test_timed_out_call_is_skipped_if_not_started_and_busy_blocks_jobs(monkeypatch):
    """レビュー指摘：時間切れの仕事が後で動かない・動いている間は connector_busy が真"""
    s = make()
    gate, started = threading.Event(), threading.Event()
    ran = []

    def slow(_s):
        started.set()
        gate.wait(5)
        return "slow"

    try:
        t, box = call_in_thread(s, slow, 0.2)
        assert started.wait(2)
        t.join(5)
        assert not t.is_alive() and _reason_of(box) == "call_timeout"
        monkeypatch.setattr(ks, "_session", s)
        assert ks.connector_busy() is True  # 1 回目の時間切れでは、動いている仕事と重ねない
        t2, box2 = call_in_thread(s, lambda _s: ran.append("queued"), 0.2)  # 前の仕事の後ろで待ち切れ
        t2.join(5)
        assert not t2.is_alive() and _reason_of(box2) == "call_timeout"
        gate.set()
        assert s.call(lambda _s: "next", timeout=5) == "next"
        assert ran == []  # 待ち切れた仕事は飛ばされた
        assert ks.connector_busy() is False
    finally:
        gate.set()
        s.shutdown()


# -----------------------------------------------------------------------------
# ブラウザが落ちたとき（12/10 夜：メモリ不足でブラウザが落ち、合図で止まって朝の CSV が 3 回待ち切れた）
# -----------------------------------------------------------------------------

class TargetClosedError(Exception):
    """Playwright の TargetClosedError の作り物（型の名前で見分ける）"""


class LiveBrowser(FakeBrowser):
    """生きているかの印と disconnected の知らせを持つ作り物"""

    def __init__(self, on_driver_pid=None):
        super().__init__()
        self.alive = True
        self.on_lost = None

    def is_alive(self):
        return self.alive

    def die(self, notify=True):
        self.alive = False
        if notify and self.on_lost:
            self.on_lost()


def make_live(**kw):
    return ks.KaipokeSession(browser_factory=LiveBrowser, login_fn=kw.pop("login", None) or FakeLogin(),
                             clock=kw.pop("clock", None) or Clock(), log=lambda m: None, **kw)


def test_is_browser_gone():
    assert ks.is_browser_gone(TargetClosedError("x"))
    # 文の言葉では決めない（ブラウザの生死は印で見る）
    assert not ks.is_browser_gone(Exception("Target page, context or browser has been closed"))
    assert not ks.is_browser_gone(Exception("Connection closed while reading from the driver"))
    assert not ks.is_browser_gone(TimeoutError("Timeout 60000ms exceeded"))


def test_heartbeat_target_closed_closes_session_and_next_read_relogins():
    login = FakeLogin()
    s = make(login=login)
    s.read(lambda c: 1)
    first = FakeBrowser.made[-1]
    first.context.request.replies.append(TargetClosedError("Target page, context or browser has been closed"))
    assert s.heartbeat() is False
    st = s.status()
    assert st["logged_in"] is False and st["closed_reason"] == "browser_lost"
    assert st["last_error"] == "heartbeat:TargetClosedError" and first.closed
    s.read(lambda c: 1)  # 次の仕事で新しいブラウザからログインし直す
    assert login.calls == 2 and FakeBrowser.made[-1] is not first


def test_heartbeat_with_dead_browser_closes_without_posting():
    s = make_live()
    s.read(lambda c: 1)
    b = FakeBrowser.made[-1]
    b.die(notify=False)
    assert s.heartbeat() is False
    assert b.context.request.posts == []  # 落ちたブラウザには送らない（送ると止まることがある）
    assert s.status()["closed_reason"] == "browser_lost" and b.closed


def test_heartbeat_transient_error_closes_on_second_in_a_row():
    s = make()
    s.read(lambda c: 1)
    req = FakeBrowser.made[-1].context.request
    req.replies.append(TimeoutError("t"))
    assert s.heartbeat() is False and s.status()["logged_in"] is True
    req.replies.append(FakeResp())  # 間に成功があれば数え直す
    assert s.heartbeat() is True
    req.replies.append(TimeoutError("t"))
    assert s.heartbeat() is False and s.status()["logged_in"] is True
    req.replies.append(TimeoutError("t"))
    assert s.heartbeat() is False
    st = s.status()
    assert st["logged_in"] is False and st["closed_reason"] == "heartbeat_failed" and st["heartbeat_failures"] == 3


def test_disconnected_event_marks_closed_and_next_call_relogins():
    login = FakeLogin()
    s = make_live(login=login)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        first = FakeBrowser.made[-1]
        first.die()  # ブラウザの disconnected
        st = s.status()
        assert st["logged_in"] is False and st["closed_reason"] == "browser_disconnected"
        assert s.call(lambda c: c.read(lambda _: 2), timeout=5) == 2
        assert login.calls == 2 and first.closed and FakeBrowser.made[-1] is not first
        assert s.status()["logged_in"] is True and s.status()["closed_reason"] is None
    finally:
        s.shutdown()


def test_liveness_checked_before_call_relogins_instead_of_using_dead_browser():
    login = FakeLogin()
    s = make_live(login=login)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        first = FakeBrowser.made[-1]
        first.die(notify=False)  # 知らせが来なくても、仕事の前に見て気づく
        used = s.call(lambda c: c.read(lambda conn: conn.context), timeout=5)
        assert used is not first.context and used is FakeBrowser.made[-1].context
        assert first.closed and login.calls == 2
    finally:
        s.shutdown()


def test_call_timeout_while_stuck_in_heartbeat_restarts_with_new_thread():
    """12/10 の再現：合図が戻らずスレッドが止まる → 次の仕事は時間切れ → その次は新しいブラウザで動く"""
    gate = threading.Event()
    login, clock = FakeLogin(), Clock()
    s = make_live(login=login, clock=clock)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        stuck_browser = FakeBrowser.made[-1]

        class Hang:
            def post(self, url, **kw):
                gate.wait(5)
                raise TargetClosedError("Target page, context or browser has been closed")

        stuck_browser.context.request = Hang()
        clock.t += ks.HEARTBEAT_INTERVAL_SEC
        s.call(lambda c: None, timeout=5)  # この仕事の後の tick で合図を送り、そこで止まる（仕事の外）
        with pytest.raises(ks.ConnectorError) as ei:
            s.call(lambda c: c.read(lambda _: "x"), timeout=0.3)
        assert ei.value.reason == "call_timeout" and ks.CALL_TIMEOUT_MSG in str(ei.value)
        st = s.status()
        assert st["logged_in"] is False and st["closed_reason"] == "call_timeout" and st["busy"] is False
        # 次の仕事は新しいスレッドとブラウザで動く
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        assert login.calls == 2 and FakeBrowser.made[-1] is not stuck_browser
        # 止まっていたスレッドが戻っても、新しい状態に触らず、自分のブラウザだけを閉じる
        gate.set()
        deadline = time.time() + 5
        while not stuck_browser.closed and time.time() < deadline:
            time.sleep(0.05)
        assert stuck_browser.closed
        assert s.status()["logged_in"] is True and not FakeBrowser.made[-1].closed
    finally:
        gate.set()
        s.shutdown()


def test_call_timeout_with_dead_browser_while_busy_is_abandoned():
    gate, started = threading.Event(), threading.Event()
    s = make_live()
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        b = FakeBrowser.made[-1]

        def stuck(_s):
            started.set()
            gate.wait(5)

        t, box = call_in_thread(s, stuck, 0.5)
        assert started.wait(2)
        b.die(notify=False)  # 仕事の途中でブラウザが落ちた（書き込みは重ならない）
        t.join(5)
        assert not t.is_alive() and _reason_of(box) == "call_timeout"
        assert s.status()["busy"] is False and s.status()["closed_reason"] == "call_timeout"
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
    finally:
        gate.set()
        s.shutdown()


def test_call_timeout_with_live_browser_closes_after_the_job():
    gate, started = threading.Event(), threading.Event()
    login = FakeLogin()
    s = make_live(login=login)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        b = FakeBrowser.made[-1]

        def slow(_s):
            started.set()
            gate.wait(5)

        t, box = call_in_thread(s, slow, 0.2)
        assert started.wait(2)
        t.join(5)
        assert not t.is_alive() and _reason_of(box) == "call_timeout"
        assert s.status()["busy"] is True  # 生きているブラウザで動いている仕事とは重ねない
        gate.set()
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        assert b.closed and login.calls == 2  # 終わったら閉じ、次の仕事で立ち上げ直した
    finally:
        gate.set()
        s.shutdown()


# -----------------------------------------------------------------------------
# レビューの指摘（見捨てたスレッド・OS の側から止める・ふつうに閉じたとき）
# -----------------------------------------------------------------------------

class PidBrowser(LiveBrowser):
    """ドライバーの pid を持つ作り物（本物は _PlaywrightBrowser.driver_pid）"""
    next_pid = 4000

    def __init__(self, on_driver_pid=None):
        super().__init__()
        PidBrowser.next_pid += 1
        self.driver_pid = PidBrowser.next_pid
        if on_driver_pid:
            on_driver_pid(self.driver_pid)


def make_pid(kills, **kw):
    return ks.KaipokeSession(browser_factory=PidBrowser, login_fn=kw.pop("login", None) or FakeLogin(),
                             clock=kw.pop("clock", None) or Clock(), log=lambda m: None,
                             kill_tree=lambda pid: kills.append(pid) or [pid], **kw)


def _stick_in_heartbeat(s, clock, gate):
    """合図が戻らずに専用スレッドが止まる形を作る（12/10 の再現）。止まったブラウザを返す"""
    s.call(lambda c: c.read(lambda _: 1), timeout=5)
    b = FakeBrowser.made[-1]

    class Hang:
        def post(self, url, **kw):
            gate.wait(5)
            raise TargetClosedError("Target page, context or browser has been closed")

    b.context.request = Hang()
    clock.t += ks.HEARTBEAT_INTERVAL_SEC
    s.call(lambda c: None, timeout=5)  # この仕事の後の tick で合図を送り、そこで止まる
    return b


def test_second_queued_job_is_rescued_after_first_timeout():
    """待っていた 2 件目は、次の call を待たずに新しいスレッドで動く"""
    gate, clock = threading.Event(), Clock()
    s = make_live(clock=clock)
    try:
        _stick_in_heartbeat(s, clock, gate)
        t1, box1 = call_in_thread(s, lambda c: c.read(lambda _: "first"), 0.3)
        time.sleep(0.05)
        t2, box2 = call_in_thread(s, lambda c: c.read(lambda _: "second"), 5)
        t1.join(5)
        t2.join(5)
        assert not t1.is_alive() and not t2.is_alive()
        assert _reason_of(box1) == "call_timeout"
        assert box2.get("value") == "second", box2
    finally:
        gate.set()
        s.shutdown()


def test_abandon_kills_driver_process_tree():
    gate, clock, kills = threading.Event(), Clock(), []
    s = make_pid(kills, clock=clock)
    try:
        stuck = _stick_in_heartbeat(s, clock, gate)
        t, box = call_in_thread(s, lambda c: c.read(lambda _: "x"), 0.3)
        t.join(5)
        assert not t.is_alive() and _reason_of(box) == "call_timeout"
        assert kills == [stuck.driver_pid]  # 止まったブラウザだけを止める
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        assert kills == [stuck.driver_pid]
    finally:
        gate.set()
        s.shutdown()


def test_busy_timeout_twice_abandons_and_kills():
    """生きているブラウザで仕事が止まったまま、時間切れが 2 回続いたら見捨てて止める"""
    gate, started, kills = threading.Event(), threading.Event(), []
    s = make_pid(kills)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        b = FakeBrowser.made[-1]

        def stuck(_s):
            started.set()
            gate.wait(5)

        t1, box1 = call_in_thread(s, stuck, 0.2)
        assert started.wait(2)
        t1.join(5)
        assert not t1.is_alive() and _reason_of(box1) == "call_timeout"
        assert s.status()["busy"] is True and kills == []
        t2, box2 = call_in_thread(s, lambda c: "queued", 0.2)
        t2.join(5)
        assert not t2.is_alive() and _reason_of(box2) == "call_timeout"
        st = s.status()
        assert st["busy"] is False and st["closed_reason"] == "call_timeout"
        assert kills == [b.driver_pid]
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        assert FakeBrowser.made[-1] is not b
    finally:
        gate.set()
        s.shutdown()


def test_stale_thread_late_close_does_not_clear_new_browser():
    """閉じている途中で見捨てられたスレッドが戻っても、新しいブラウザを消さない"""
    gate, entered = threading.Event(), threading.Event()
    s = make_live()
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        old = FakeBrowser.made[-1]

        def hanging_close():
            old.alive = False  # 閉じる途中で止まる（落ちたブラウザ）
            entered.set()
            gate.wait(5)
            old.closed = True

        old.close = hanging_close
        t, box = call_in_thread(s, lambda c: c._close("test"), 0.3)
        assert entered.wait(2)
        t.join(5)
        assert not t.is_alive() and _reason_of(box) == "call_timeout"
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        new = FakeBrowser.made[-1]
        assert new is not old
        gate.set()  # 見捨てたスレッドの _close が戻る
        deadline = time.time() + 5
        while not old.closed and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.1)
        assert s._b is new and not new.closed and s.status()["logged_in"] is True
        assert s.call(lambda c: c.read(lambda conn: conn.context), timeout=5) is new.context
    finally:
        gate.set()
        s.shutdown()


def test_close_while_replaced_keeps_new_browser():
    s = make_live()
    s.read(lambda c: 1)
    old = FakeBrowser.made[-1]
    other = LiveBrowser()

    def close_and_replace():
        old.closed = True
        s._b = other  # 閉じている間にほかが入れ替えた

    old.close = close_and_replace
    s._close("x")
    assert s._b is other


class NotifyOnClose(LiveBrowser):
    """閉じると disconnected を出す（本物の Playwright と同じ）"""

    def close(self):
        super().close()
        if self.on_lost:
            self.on_lost()


def test_normal_close_is_not_reported_as_browser_disconnected():
    s = ks.KaipokeSession(browser_factory=NotifyOnClose, login_fn=FakeLogin(), clock=Clock(), log=lambda m: None)
    s.read(lambda c: 1)
    s._close("night")
    st = s.status()
    assert st["closed_reason"] == "night" and st["last_error"] is None


def test_playwright_browser_close_ignores_its_own_disconnected():
    lost = []
    pb = object.__new__(ks._PlaywrightBrowser)
    pb.disconnected, pb._closing, pb.on_lost = False, False, lambda: lost.append(1)

    class Closer:
        def close(self):
            pb._on_disconnected()

    pb.context, pb.browser = Closer(), Closer()
    pb._pw = type("P", (), {"stop": lambda self: None})()
    pb.close()
    assert lost == [] and pb.disconnected
    pb2 = object.__new__(ks._PlaywrightBrowser)
    pb2.disconnected, pb2._closing, pb2.on_lost = False, False, lambda: lost.append(2)
    pb2._on_disconnected()  # 閉じていないときの知らせは伝える
    assert lost == [2]


def test_late_disconnected_of_old_browser_is_ignored():
    s = make_live()
    s.read(lambda c: 1)
    old = FakeBrowser.made[-1]
    cb = old.on_lost
    s._close("x")
    s.read(lambda c: 1)
    cb()  # 閉じた古いブラウザの知らせ
    assert s.status()["logged_in"] is True and s.status()["last_error"] is None


def test_job_finished_at_timeout_returns_its_value(monkeypatch):
    """ちょうど時間切れのときに終わっていた仕事は、その返りを返す"""
    s = make()
    real_wait = threading.Event.wait

    def wait_then_miss(self, timeout=None):
        real_wait(self, 5)
        return False  # 時間切れと返るが、仕事はもう終わっている

    try:
        monkeypatch.setattr(threading.Event, "wait", wait_then_miss)
        assert s.call(lambda c: "done", timeout=0.1) == "done"
        monkeypatch.undo()
        assert s.status()["closed_reason"] is None
    finally:
        monkeypatch.undo()
        s.shutdown()


def test_job_taken_by_abandoned_thread_gets_clear_reason():
    s = make_live()
    box, done = {}, threading.Event()
    ran = []

    class FlipQueue(ks.queue.Queue):
        def get(self, *a, **k):
            item = super().get(*a, **k)
            s._gen = 1  # 仕事を取った直後に見捨てられた（時間切れ）
            return item

    q = FlipQueue()
    q.put((lambda c: ran.append(1), box, done))
    t = threading.Thread(target=s._worker, args=(q, 0), daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive() and done.is_set() and ran == []
    assert box["error"].reason == "abandoned" and "もう一度" in str(box["error"])


def test_kill_process_tree_kills_descendants(tmp_path):
    # 100（ドライバー）→ 200（Firefox）→ 300（中身）／ 999 は関係ない
    for pid, ppid in ((100, 1), (200, 100), (300, 200), (999, 1)):
        d = tmp_path / str(pid)
        d.mkdir()
        (d / "stat").write_text(f"{pid} (name with ) paren) S {ppid} 1 1 0", encoding="utf-8")
    (tmp_path / "100" / "cmdline").write_bytes(b"/ms-playwright/node\x00cli.js\x00run-driver\x00")
    (tmp_path / "200" / "cmdline").write_bytes(b"/ms-playwright/firefox-1/firefox/firefox\x00-headless\x00")
    (tmp_path / "300" / "cmdline").write_bytes(b"/ms-playwright/firefox-1/firefox/firefox\x00-contentproc\x00")
    (tmp_path / "999" / "cmdline").write_bytes(b"/usr/bin/firefox\x00")
    (tmp_path / "self").mkdir()
    sent = []
    killed = ks.kill_process_tree(100, proc_root=str(tmp_path), kill=lambda p, sig: sent.append(p))
    assert sorted(killed) == [100, 200, 300] and sent[0] == 100 and 999 not in sent


def test_kill_process_tree_without_proc_kills_pid_only(tmp_path):
    sent = []

    def kill(p, sig):
        sent.append(p)
        raise ProcessLookupError()
    assert ks.kill_process_tree(5, proc_root=str(tmp_path / "none"), kill=kill) == [] and sent == [5]


# -----------------------------------------------------------------------------
# 2 回目のレビューの指摘（見張り・立ち上げ中の pid・錠の中の done・止める前の確かめ）
# -----------------------------------------------------------------------------

def test_busy_timeout_watchdog_abandons_while_api_returns_409(monkeypatch):
    """1 回目の時間切れの後は 409 で次の call が来ない。見張りが同じ仕事の止まりを見て見捨てる"""
    gate, started, kills = threading.Event(), threading.Event(), []
    s = make_pid(kills)
    monkeypatch.setattr(ks, "_session", s)
    monkeypatch.setattr(ks, "CALL_TIMEOUT_SEC", 0.2)  # 見張りの下限（既定 600 秒）を試しの長さに
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        b = FakeBrowser.made[-1]

        def stuck(_s):
            started.set()
            gate.wait(10)

        t, box = call_in_thread(s, stuck, 0.2)
        assert started.wait(2)
        t.join(5)
        assert not t.is_alive() and _reason_of(box) == "call_timeout"
        assert ks.WRITE_UNKNOWN_MSG in str(box["error"])
        assert ks.connector_busy() is True and kills == []  # API はここで 409 を返す（次の call は来ない）
        deadline = time.time() + 5
        while ks.connector_busy() and time.time() < deadline:
            time.sleep(0.02)
        assert ks.connector_busy() is False  # 見張り（0.2 秒）が見捨てた
        assert kills == [b.driver_pid] and s.status()["closed_reason"] == "call_timeout"
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        assert FakeBrowser.made[-1] is not b
    finally:
        gate.set()
        s.shutdown()


def test_watchdog_does_nothing_when_the_job_finishes():
    gate, started, kills = threading.Event(), threading.Event(), []
    login = FakeLogin()
    s = make_pid(kills, login=login)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)

        def slow(_s):
            started.set()
            gate.wait(5)

        t, box = call_in_thread(s, slow, 0.2)
        assert started.wait(2)
        t.join(5)
        gate.set()  # 見張りより先に終わる
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        time.sleep(0.4)  # 見張りの時間を過ぎても、新しい仕事・ブラウザに触らない
        assert kills == [] and s.status()["logged_in"] is True and login.calls == 2
        assert s._watchdog is None
    finally:
        gate.set()
        s.shutdown()


def test_stuck_in_browser_creation_kills_pending_driver_pid(monkeypatch):
    """ブラウザの立ち上げ（launch）で止まった：_b は無いが、先に知らせたドライバーの pid を止める"""
    monkeypatch.setattr(ks, "CALL_TIMEOUT_SEC", 0.2)
    gate, entered, kills = threading.Event(), threading.Event(), []
    made = []

    def factory(on_driver_pid=None):
        if not made:
            made.append("hang")
            on_driver_pid(7777)
            entered.set()
            gate.wait(10)
            raise RuntimeError("launch")
        return LiveBrowser(on_driver_pid)

    s = ks.KaipokeSession(browser_factory=factory, login_fn=FakeLogin(), clock=Clock(), log=lambda m: None,
                          kill_tree=lambda pid: kills.append(pid) or [pid])
    try:
        t, box = call_in_thread(s, lambda c: c.read(lambda _: "x"), 0.2)
        assert entered.wait(2)
        t.join(5)
        assert _reason_of(box) == "call_timeout" and s.status()["busy"] is True
        deadline = time.time() + 5
        while s.status()["busy"] and time.time() < deadline:
            time.sleep(0.02)
        assert s.status()["busy"] is False and kills == [7777] and s._pending_pid is None
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
    finally:
        gate.set()
        s.shutdown()


class _HookLock:
    """_state_lock の作り物：指定の時に、錠を放した直後で止まる（done.set と時間切れの取り合いの窓を開く）"""

    def __init__(self, when):
        self._lock = threading.Lock()
        self._when = when
        self.released = threading.Event()
        self.fired = False

    def acquire(self, *a, **k):
        return self._lock.acquire(*a, **k)

    def release(self):
        self._lock.release()
        if not self.fired and threading.current_thread().name == "kaipoke-session" and self._when():
            self.fired = True
            self.released.set()
            time.sleep(0.3)  # 窓：仕事は終わり busy も下りた。前は done.set() がまだだった

    __enter__ = acquire

    def __exit__(self, *exc):
        self.release()


def test_job_done_between_lock_and_done_set_is_not_abandoned(monkeypatch):
    """仕事の終わりで錠を放した直後に時間切れが来ても、終わった仕事の返りを返し、ブラウザを見捨てない"""
    kills = []
    s = make_pid(kills)
    s.call(lambda c: c.read(lambda _: 1), timeout=5)
    b = FakeBrowser.made[-1]
    marker = []
    hook = _HookLock(lambda: bool(marker) and not s._busy)
    s._state_lock = hook
    real_wait = threading.Event.wait
    main = threading.current_thread()

    def wait_until_window(self, timeout=None):
        if threading.current_thread() is main and not hook.fired:
            real_wait(hook.released, 5)
            return False  # ちょうど窓の中で時間切れ
        return real_wait(self, timeout)

    try:
        monkeypatch.setattr(threading.Event, "wait", wait_until_window)
        assert s.call(lambda c: marker.append(1) or "done", timeout=0.1) == "done"
        monkeypatch.undo()
        assert hook.fired and kills == [] and s._b is b
        assert s.status()["closed_reason"] is None
    finally:
        monkeypatch.undo()
        s.shutdown()


def test_kill_process_tree_guards(tmp_path):
    sent = []

    def kill(p, sig):
        sent.append(p)
    assert ks.kill_process_tree(1, proc_root=str(tmp_path), kill=kill) == []
    assert ks.kill_process_tree(0, proc_root=str(tmp_path), kill=kill) == []
    assert ks.kill_process_tree(ks.os.getpid(), proc_root=str(tmp_path), kill=kill) == []
    d = tmp_path / "500"
    d.mkdir()
    (d / "stat").write_text("500 (bash) S 1 1 1 0", encoding="utf-8")
    (d / "cmdline").write_bytes(b"/bin/bash\x00")
    assert ks.kill_process_tree(500, proc_root=str(tmp_path), kill=kill) == []  # pid が使い回された別物
    assert ks.kill_process_tree(600, proc_root=str(tmp_path), kill=kill) == []  # もう無い
    # Firefox・Chromium・素の node は根としては止めない（ドライバーの印だけ。ブラウザの印は子・孫にだけ）
    for cmd in (b"/usr/lib/firefox/firefox\x00-headless\x00", b"/opt/chrome/chrome\x00", b"/usr/bin/node\x00app.js\x00"):
        (d / "cmdline").write_bytes(cmd)
        assert ks.kill_process_tree(500, proc_root=str(tmp_path), kill=kill) == []
    (d / "cmdline").write_bytes(b"/ms-playwright/node\x00cli.js\x00run-driver\x00")
    assert ks.kill_process_tree(500, proc_root=str(tmp_path), kill=kill) == [500]
    assert sent == [500]


def test_kill_process_tree_skips_children_that_are_not_browsers(tmp_path):
    for pid, ppid, cmd in ((100, 1, b"/ms-playwright/node\x00cli.js\x00run-driver\x00"),
                           (200, 100, b"/ms-playwright/chromium-1/chrome\x00"),
                           (300, 100, b"/bin/sh\x00-c\x00x\x00"), (400, 300, b"/usr/bin/firefox\x00")):
        d = tmp_path / str(pid)
        d.mkdir()
        (d / "stat").write_text(f"{pid} (x) S {ppid} 1 1 0", encoding="utf-8")
        (d / "cmdline").write_bytes(cmd)
    sent = []
    killed = ks.kill_process_tree(100, proc_root=str(tmp_path), kill=lambda p, sig: sent.append(p))
    assert sorted(killed) == [100, 200]  # ブラウザでない子（300）とその先は止めない


# -----------------------------------------------------------------------------
# 3 回目のレビューの指摘（時間切れの判定を錠の中で・立ち上げの失敗・shutdown の後・見張りの下限）
# -----------------------------------------------------------------------------

def test_job_finishing_between_timeout_and_abandon_returns_value(monkeypatch):
    """時間切れを見た後、_on_call_timeout が錠を取る前に仕事が終わった：見捨てずに返りを返す"""
    kills = []
    s = make_pid(kills)
    s.call(lambda c: c.read(lambda _: 1), timeout=5)
    b = FakeBrowser.made[-1]
    gate = threading.Event()
    real_wait = threading.Event.wait
    real_on = s._on_call_timeout
    main = threading.current_thread()

    def wait_miss(self, timeout=None):
        if threading.current_thread() is main and self is not gate:
            return False  # 仕事が始まる前に時間切れと見た
        return real_wait(self, timeout)

    def late_on(timeout, done=None, box=None):
        gate.set()  # ここで仕事を動かし、終わるのを待ってから錠を取る
        real_wait(done, 5)
        return real_on(timeout, done=done, box=box)

    try:
        monkeypatch.setattr(threading.Event, "wait", wait_miss)
        monkeypatch.setattr(s, "_on_call_timeout", late_on)
        assert s.call(lambda c: real_wait(gate, 5) and "done", timeout=0.1) == "done"
        monkeypatch.undo()
        assert kills == [] and s._b is b and s.status()["closed_reason"] is None
        assert s._watchdog is None and s._busy_timeouts == 0
    finally:
        monkeypatch.undo()
        gate.set()
        s.shutdown()


def test_launch_failure_after_driver_pid_clears_pending_pid():
    seen = []

    def factory(on_driver_pid=None):
        on_driver_pid(8888)
        seen.append(s._pending_pid)
        raise RuntimeError("launch")

    s = ks.KaipokeSession(browser_factory=factory, login_fn=FakeLogin(), clock=Clock(), log=lambda m: None)
    with pytest.raises(RuntimeError):
        s.read(lambda c: 1)
    assert seen == [8888] and s._pending_pid is None


def test_after_shutdown_timeouts_and_watchdog_do_nothing(monkeypatch):
    gate, started, kills = threading.Event(), threading.Event(), []
    monkeypatch.setattr(ks, "CALL_TIMEOUT_SEC", 30)  # 見張りは置いたまま、shutdown が来る
    s = make_pid(kills)
    s.call(lambda c: c.read(lambda _: 1), timeout=5)

    def stuck(_s):
        started.set()
        gate.wait(5)

    t, box = call_in_thread(s, stuck, 0.2)
    assert started.wait(2)
    t.join(5)
    assert _reason_of(box) == "call_timeout"
    gen, seq, worker, q = s._gen, s._job_seq, s._thread, s._q
    s.shutdown(timeout=0.1)  # 仕事が止まったまま閉じる：終わりの印は列にある
    assert s._closed and s._watchdog is None
    s._on_watchdog(gen, seq)
    assert s._on_call_timeout(0.1) is False
    with s._start_lock, s._state_lock:
        assert s._abandon_locked("call_timeout") == []
    assert kills == [] and s._gen == gen and s._q is q and q.qsize() == 1  # 印を落としていない
    gate.set()
    worker.join(5)
    assert not worker.is_alive()  # 仕事の後に終わりの印を受け取って終わった


def test_call_after_shutdown_raises_without_new_thread_or_browser():
    s = make()
    s.call(lambda c: c.read(lambda _: 1), timeout=5)
    s.shutdown(timeout=5)
    opened, ran = len(FakeBrowser.made), []
    with pytest.raises(ks.ConnectorError) as ei:
        s.call(lambda c: ran.append(1), timeout=5)
    assert ei.value.reason == "session_closed"
    assert ran == [] and len(FakeBrowser.made) == opened  # 仕事もブラウザーも動かしていない
    assert s._thread is None or not s._thread.is_alive()  # 新しいスレッドを立てていない

def test_abandon_moves_shutdown_sentinel_to_new_queue():
    s = make_live()
    with s._start_lock, s._state_lock:
        s._q.put(None)
        s._abandon_locked("call_timeout")
        thread = s._thread
    thread.join(5)
    assert not thread.is_alive() and s.status()["closed_reason"] == "shutdown"


def test_watchdog_waits_at_least_the_default_call_timeout(monkeypatch):
    """短い待ち時間の call の時間切れでも、前で動く長い仕事を既定の待ち時間より早く見捨てない"""
    made = []

    class FakeTimer:
        def __init__(self, delay, fn, args=()):
            made.append(delay)
            self.daemon = False

        def start(self):
            pass

        def cancel(self):
            pass

    monkeypatch.setattr(ks.threading, "Timer", FakeTimer)
    gate, started = threading.Event(), threading.Event()
    s = make_live()
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)

        def long_write(_s):
            started.set()
            gate.wait(5)

        t, box = call_in_thread(s, long_write, 0.1)
        assert started.wait(2)
        t.join(5)
        assert _reason_of(box) == "call_timeout" and made == [ks.CALL_TIMEOUT_SEC]
        with s._state_lock:
            s._watchdog, s._busy_timeouts = None, 0
        assert s._on_call_timeout(ks.CALL_TIMEOUT_SEC + 30) is False
        assert made[-1] == ks.CALL_TIMEOUT_SEC + 30
    finally:
        gate.set()
        s.shutdown()


def test_abandon_without_driver_pid_is_logged():
    gate, clock, logs = threading.Event(), Clock(), []
    s = make_live(clock=clock)
    s._log = logs.append
    try:
        _stick_in_heartbeat(s, clock, gate)
        t, box = call_in_thread(s, lambda c: c.read(lambda _: "x"), 0.3)
        t.join(5)
        assert _reason_of(box) == "call_timeout"
        assert any("pid が分からない" in m for m in logs)
    finally:
        gate.set()
        s.shutdown()


def test_counters_increment_under_lock():
    s = make()
    s.read(lambda c: 1)
    s.relogin()
    s._set(_inc=("heartbeat_failures",), last_error="x")
    st = s.status()
    assert st["logins"] == 2 and st["relogins"] == 1 and st["heartbeat_failures"] == 1
