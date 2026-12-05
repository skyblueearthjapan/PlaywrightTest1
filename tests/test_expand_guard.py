"""/api/expand の守り（2026-12-05）：試しの指定と月の欠けは、展開を押す前に 400 で断る"""
import os
import sys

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
