"""/api/expand の守り（2026-12-05）：試しの指定と月の欠けは、展開を押す前に 400 で断る"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import datetime as _dt  # noqa: E402

import api_server  # noqa: E402
import lib.kaipoke_expand as kx  # noqa: E402
from lib.kaipoke_session import JST  # noqa: E402

NOW = _dt.datetime(2026, 12, 5, 10, 0, tzinfo=JST)


@pytest.fixture
def client(monkeypatch):
    calls = []
    monkeypatch.setattr(api_server, "run_expand", lambda **kw: calls.append(kw) or {"ok": True})
    monkeypatch.setattr(api_server, "apply_request_credentials", lambda data: None)
    real_check = kx.check_month
    monkeypatch.setattr(kx, "check_month", lambda month, **kw: real_check(month, **{**kw, "now": NOW}))
    api_server.app.config["TESTING"] = True
    c = api_server.app.test_client()
    c.calls = calls
    return c


def post(c, body):
    return c.post("/api/expand", json=body, headers={"Authorization": f"Bearer {api_server.API_TOKEN}"})


@pytest.mark.parametrize("body", [
    {"month": "2026-12", "dryRun": True},
    {"month": "2026-12", "dry_run": True},
    {},
    {"month": ""},
    {"month": "2026-13"},
    {"month": "202612"},
])
def test_expand_refuses_before_running(client, body):
    r = post(client, body)
    assert r.status_code == 400 and r.get_json()["success"] is False
    assert client.calls == []
    assert api_server.current_task["running"] is False


def test_expand_runs_with_month(client):
    r = post(client, {"month": "2027-01", "dryRun": False})
    assert r.status_code == 200 and r.get_json()["success"] is True
    assert client.calls == [{"month": "2027-01", "headless": False}]


def test_old_gas_run_endpoint_is_closed(client, monkeypatch):
    called = []
    for name in ("run_expand", "run_export", "run_auto_apply"):
        monkeypatch.setattr(api_server, name, lambda *a, **kw: called.append(1))
    r = client.post("/api/kaipoke/run", json={"mode": "expand", "params": {"month": "2026-12"}},
                    headers={"Authorization": f"Bearer {api_server.API_TOKEN}"})
    assert r.status_code == 410 and called == []


# ---- async:true（12/5）：即応答し、結果は /api/expand/result で取る ----

def get_result(c):
    return c.get("/api/expand/result", headers={"Authorization": f"Bearer {api_server.API_TOKEN}"})


def _wait_idle(timeout=5.0):
    end = time.time() + timeout
    while api_server.current_task["running"] and time.time() < end:
        time.sleep(0.01)
    assert api_server.current_task["running"] is False


def test_expand_async_returns_started_and_result_is_polled(client, monkeypatch):
    gate = threading.Event()
    users = [{"index": 1, "name": "A", "user_id": "11", "status": "exists", "reason": "rows_present"}]

    def fake_engine(run_expand, **kw):
        gate.wait(5)
        return {"success": 0, "skipped": 0, "exists": 1, "users": users, "engine": "http", "month": kw["month"]}

    monkeypatch.setattr(kx, "expand_with_engine", fake_engine)

    r = post(client, {"month": "2027-01", "async": True, "job_id": "j-1"})
    body = r.get_json()
    assert r.status_code == 200 and body["status"] == "started" and body["job_id"] == "j-1"

    running = get_result(client).get_json()
    assert running["status"] == "running" and running["job_id"] == "j-1" and running["month"] == "2027-01"
    # 走っている間は別のタスクを受けない
    assert post(client, {"month": "2027-02"}).status_code == 409

    gate.set()
    _wait_idle()
    done = get_result(client).get_json()
    assert done["status"] == "completed" and done["job_id"] == "j-1"
    assert done["result"]["users"] == users


def test_expand_async_failure_is_reported_as_failed(client, monkeypatch):
    def boom(run_expand, **kw):
        raise RuntimeError("ログインできませんでした")

    monkeypatch.setattr(kx, "expand_with_engine", boom)
    r = post(client, {"month": "2027-01", "async": True, "job_id": "j-2"})
    assert r.status_code == 200
    _wait_idle()
    res = get_result(client).get_json()
    assert res["status"] == "failed" and res["job_id"] == "j-2" and "ログイン" in res["error"]


def test_expand_async_refusal_before_start_is_still_400(client):
    r = post(client, {"month": "2026-12", "async": True})
    assert r.status_code == 400
    assert api_server.current_task["running"] is False


def test_expand_sync_still_returns_result_directly(client):
    r = post(client, {"month": "2027-01"})
    body = r.get_json()
    assert r.status_code == 200 and body["success"] is True and "result" in body
    assert api_server.current_task["running"] is False


def test_expand_result_before_any_run_is_no_result(client, monkeypatch):
    monkeypatch.setattr(api_server, "expand_result_store",
                        {"result": None, "completed_at": None, "error": None, "job_id": None, "month": None})
    assert get_result(client).get_json()["status"] == "no_result"


# ---- レビュー指摘（12/5）：async の判定・スレッドの後始末・同期の結果も /result へ ----

@pytest.mark.parametrize("flag", ["false", "true", 1, "yes"])
def test_expand_async_only_when_true_boolean(client, flag):
    r = post(client, {"month": "2027-01", "async": flag})
    body = r.get_json()
    assert r.status_code == 200 and "result" in body and body.get("status") != "started"
    assert api_server.current_task["running"] is False


def test_expand_async_releases_task_on_base_exception(client, monkeypatch):
    def die(run_expand, **kw):
        raise SystemExit("止まった")

    monkeypatch.setattr(kx, "expand_with_engine", die)
    monkeypatch.setattr(threading, "excepthook", lambda args: None)
    r = post(client, {"month": "2027-01", "async": True, "job_id": "j-3"})
    assert r.status_code == 200
    _wait_idle()
    res = get_result(client).get_json()
    assert res["status"] == "failed" and res["job_id"] == "j-3"
    assert "expand_interrupted" in res["error"]


def test_expand_sync_replaces_previous_async_result(client, monkeypatch):
    monkeypatch.setattr(api_server, "expand_result_store",
                        {"result": {"old": True}, "completed_at": "x", "error": None,
                         "job_id": "old-job", "month": "2027-02"})
    r = post(client, {"month": "2027-01", "job_id": "j-4"})
    assert r.status_code == 200
    res = get_result(client).get_json()
    assert res["status"] == "completed" and res["job_id"] == "j-4" and res["month"] == "2027-01"
    assert res["result"] == {"ok": True}


def test_expand_sync_failure_replaces_previous_result(client, monkeypatch):
    monkeypatch.setattr(api_server, "expand_result_store",
                        {"result": {"old": True}, "completed_at": "x", "error": None,
                         "job_id": "old-job", "month": "2027-02"})

    def boom(run_expand, **kw):
        raise RuntimeError("つながりません")

    monkeypatch.setattr(kx, "expand_with_engine", boom)
    r = post(client, {"month": "2027-01"})
    assert r.status_code == 500
    res = get_result(client).get_json()
    assert res["status"] == "failed" and res["job_id"] is None and "つながりません" in res["error"]
