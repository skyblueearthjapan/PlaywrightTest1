# -*- coding: utf-8 -*-
"""lib/kaipoke_session.py（接続・段階 2）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_kaipoke_session.py -q
"""

import datetime as _dt
import json
import sys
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

    def __init__(self):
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
    import threading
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


def test_timed_out_call_is_skipped_if_not_started_and_busy_blocks_jobs(monkeypatch):
    """レビュー指摘：時間切れの仕事が後で動かない・動いている間は connector_busy が真"""
    import threading
    s = make()
    gate, started = threading.Event(), threading.Event()
    ran = []

    def slow(_s):
        started.set()
        gate.wait(5)
        return "slow"

    t = threading.Thread(target=lambda: pytest.raises(ks.ConnectorError, s.call, slow, timeout=0.2))
    t.start()
    assert started.wait(2)
    with pytest.raises(ks.ConnectorError):
        s.call(lambda _s: ran.append("queued"), timeout=0.2)  # 前の仕事の後ろで待ち切れ
    monkeypatch.setattr(ks, "_session", s)
    assert ks.connector_busy() is True
    gate.set()
    t.join(5)
    assert s.call(lambda _s: "next", timeout=5) == "next"
    assert ran == []  # 待ち切れた仕事は飛ばされた
    assert ks.connector_busy() is False
    s.shutdown()


# -----------------------------------------------------------------------------
# ブラウザが落ちたとき（12/10 夜：メモリ不足でブラウザが落ち、合図で止まって朝の CSV が 3 回待ち切れた）
# -----------------------------------------------------------------------------

class TargetClosedError(Exception):
    """Playwright の TargetClosedError の作り物（型の名前で見分ける）"""


class LiveBrowser(FakeBrowser):
    """生きているかの印と disconnected の知らせを持つ作り物"""

    def __init__(self):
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
    assert ks.is_browser_gone(Exception("Target page, context or browser has been closed"))
    assert ks.is_browser_gone(Exception("Connection closed while reading from the driver"))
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
    import threading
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
    import threading
    gate, started = threading.Event(), threading.Event()
    s = make_live()
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        b = FakeBrowser.made[-1]

        def stuck(_s):
            started.set()
            gate.wait(5)

        def go():
            with pytest.raises(ks.ConnectorError):
                s.call(stuck, timeout=0.5)

        t = threading.Thread(target=go)
        t.start()
        assert started.wait(2)
        b.die(notify=False)  # 仕事の途中でブラウザが落ちた（書き込みは重ならない）
        t.join(5)
        assert s.status()["busy"] is False and s.status()["closed_reason"] == "call_timeout"
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
    finally:
        gate.set()
        s.shutdown()


def test_call_timeout_with_live_browser_closes_after_the_job():
    import threading
    gate, started = threading.Event(), threading.Event()
    login = FakeLogin()
    s = make_live(login=login)
    try:
        s.call(lambda c: c.read(lambda _: 1), timeout=5)
        b = FakeBrowser.made[-1]

        def slow(_s):
            started.set()
            gate.wait(5)

        t = threading.Thread(target=lambda: pytest.raises(ks.ConnectorError, s.call, slow, timeout=0.2))
        t.start()
        assert started.wait(2)
        t.join(5)
        assert s.status()["busy"] is True  # 生きているブラウザで動いている仕事とは重ねない
        gate.set()
        assert s.call(lambda c: c.read(lambda _: "ok"), timeout=5) == "ok"
        assert b.closed and login.calls == 2  # 終わったら閉じ、次の仕事で立ち上げ直した
    finally:
        gate.set()
        s.shutdown()
