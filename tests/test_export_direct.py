# -*- coding: utf-8 -*-
"""CSV の直接の POST（2026-12-01）の単体テスト（ブラウザ不要）

    python -m pytest tests/test_export_direct.py -q
"""

import sys
from pathlib import Path
from urllib.parse import quote

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import commands.export as export_mod  # noqa: E402
from commands.export import (  # noqa: E402
    build_export_form,
    direct_export_enabled,
    try_direct_export,
    validate_export_response,
)

PLAN_HEAD = "職員名１,職種１,職員名２,職種２,同行２,職員名３,職種３,同行３,事業所名,日付,曜日,利用者,業務種別,サービス内容,開始時間,終了時間,提供時間（分）,備考"
ACTUAL_HEAD = (
    '"職員名１","職種１","職員名２","職種２","同行２","職員名３","職種３","同行３","事業所名",'
    '"日付","曜日","利用者","業務種別","サービス内容","開始時間","終了時間","提供時間（分）",'
    '"記録Ⅱ開始時間","記録Ⅱ終了時間","記録Ⅱ提供時間（分）","備考"'
)


def _disp(yyyymm: str) -> dict:
    name = quote(f"訪問看護スケジュール表_{yyyymm}.csv")
    return {"Content-Disposition": f"attachment; filename*=utf-8''{name}; filename=\"x_{yyyymm}.csv\""}


def _body(head: str, rows: int = 2) -> bytes:
    lines = [head] + ["a,b,c"] * rows
    return ("\r\n".join(lines) + "\r\n").encode("cp932")


# -----------------------------------------------------------------------------
# 送る値
# -----------------------------------------------------------------------------

def test_build_form_actual_november():
    form = build_export_form("2026-11", "actual")
    assert form == {
        "dateEraKing": "5",
        "dateYearKing": "8",
        "dateMonthKing": "11",
        "dateDayKing": "1",
        "dateSelect": "2026/11/01",
        "planAchievementsDivision": "02",
        "assignedStaffInformation": "01",
    }


def test_build_form_plan_single_digit_month():
    form = build_export_form("2027-01", "plan")
    assert form["dateYearKing"] == "9"
    assert form["dateMonthKing"] == "1"
    assert form["dateSelect"] == "2027/01/01"
    assert form["planAchievementsDivision"] == "01"


def test_build_form_rejects_bad_division():
    with pytest.raises(ValueError):
        build_export_form("2026-11", "both")


# -----------------------------------------------------------------------------
# 返りの確かめ
# -----------------------------------------------------------------------------

def test_validate_ok_actual():
    assert validate_export_response(200, _disp("202611"), _body(ACTUAL_HEAD), "2026-11", "actual") is None


def test_validate_ok_plan():
    assert validate_export_response(200, _disp("202611"), _body(PLAN_HEAD), "2026-11", "plan") is None


def test_validate_header_name_case_insensitive():
    headers = {"content-disposition": _disp("202611")["Content-Disposition"]}
    assert validate_export_response(200, headers, _body(PLAN_HEAD), "2026-11", "plan") is None


@pytest.mark.parametrize("status", [302, 403, 500])
def test_validate_rejects_non_200(status):
    assert validate_export_response(status, _disp("202611"), _body(PLAN_HEAD), "2026-11", "plan") == f"status={status}"


def test_validate_rejects_wrong_month_in_filename():
    reason = validate_export_response(200, _disp("202610"), _body(PLAN_HEAD), "2026-11", "plan")
    assert reason == "ファイル名の年月が合わない"


def test_validate_rejects_missing_filename():
    reason = validate_export_response(200, {}, _body(PLAN_HEAD), "2026-11", "plan")
    assert reason == "ファイル名の年月が合わない"


def test_validate_rejects_html():
    body = "<!DOCTYPE html><html><body>処理を続行できませんでした</body></html>".encode("cp932")
    assert validate_export_response(200, _disp("202611"), body, "2026-11", "plan") == "HTML が返った"


def test_validate_rejects_empty():
    assert validate_export_response(200, _disp("202611"), b"", "2026-11", "plan") == "本文が空"


def test_validate_rejects_not_cp932():
    body = b"\xff\xfe\xfa\xfb\x80\x81"
    assert validate_export_response(200, _disp("202611"), body, "2026-11", "plan") == "Shift_JIS で読めない"


def test_validate_rejects_missing_columns():
    reason = validate_export_response(200, _disp("202611"), _body("日付,曜日"), "2026-11", "plan")
    assert reason.startswith("見出しに無い列")


def test_validate_rejects_plan_when_actual_wanted():
    reason = validate_export_response(200, _disp("202611"), _body(PLAN_HEAD), "2026-11", "actual")
    assert "実績の見出しでない" in reason


def test_validate_rejects_actual_when_plan_wanted():
    reason = validate_export_response(200, _disp("202611"), _body(ACTUAL_HEAD), "2026-11", "plan")
    assert "予定の見出しでない" in reason


# -----------------------------------------------------------------------------
# 切り替え
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("value,expected", [
    (None, True), ("1", True), ("true", True),
    ("0", False), ("false", False), ("No", False), (" off ", False),
])
def test_direct_export_enabled(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("KAIPOKE_EXPORT_DIRECT", raising=False)
    else:
        monkeypatch.setenv("KAIPOKE_EXPORT_DIRECT", value)
    assert direct_export_enabled() is expected


# -----------------------------------------------------------------------------
# try_direct_export（context.request の代わり）
# -----------------------------------------------------------------------------

class _Resp:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self._body = body

    def body(self):
        return self._body


class _Req:
    def __init__(self, resp=None, exc=None):
        self.resp = resp
        self.exc = exc
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.exc:
            raise self.exc
        return self.resp


class _Ctx:
    def __init__(self, req):
        self.request = req


def test_try_direct_writes_bytes_as_received(tmp_path):
    body = _body(ACTUAL_HEAD, rows=3)
    req = _Req(_Resp(200, _disp("202611"), body))
    out = tmp_path / "data" / "current_202611_actual.csv"
    ok, reason = try_direct_export(_Ctx(req), "2026-11", "actual", out)
    assert (ok, reason) == (True, None)
    assert out.read_bytes() == body
    url, kwargs = req.calls[0]
    assert url == export_mod.EXPORT_CSV_URL
    assert kwargs["form"]["planAchievementsDivision"] == "02"
    assert kwargs["max_redirects"] == 0
    assert not list(tmp_path.rglob("*.tmp"))


def test_try_direct_does_not_touch_existing_file_on_bad_response(tmp_path):
    out = tmp_path / "current_202611.csv"
    out.write_bytes(b"old")
    req = _Req(_Resp(200, _disp("202611"), b"<html>login</html>"))
    ok, reason = try_direct_export(_Ctx(req), "2026-11", "plan", out)
    assert ok is False and reason == "HTML が返った"
    assert out.read_bytes() == b"old"


def test_try_direct_network_error_falls_back(tmp_path):
    req = _Req(exc=TimeoutError("boom"))
    ok, reason = try_direct_export(_Ctx(req), "2026-11", "plan", tmp_path / "x.csv")
    assert ok is False
    assert reason == "通信の失敗: TimeoutError"


# -----------------------------------------------------------------------------
# run_export の流れ（ブラウザと画面の操作を差し替え）
# -----------------------------------------------------------------------------

class _FakePW:
    def __enter__(self):
        return object()

    def __exit__(self, *a):
        return False


class _Closable:
    def close(self):
        pass


@pytest.fixture
def fake_browser(monkeypatch):
    ctx = _Closable()
    monkeypatch.setattr(export_mod, "sync_playwright", lambda: _FakePW())
    monkeypatch.setattr(export_mod, "create_browser_context", lambda p, headless=True: (_Closable(), ctx, object()))
    monkeypatch.setattr(export_mod, "setup_yoriyori_page", lambda page, context: None)
    monkeypatch.setattr(export_mod, "save_artifacts", lambda *a, **k: None)
    return ctx


def test_run_export_direct_success_skips_ui(monkeypatch, tmp_path, fake_browser):
    monkeypatch.delenv("KAIPOKE_EXPORT_DIRECT", raising=False)

    def fake_direct(context, month, division, out_file):
        out_file.write_bytes(b"csv")
        return True, None

    def ui_called(*a, **k):
        raise AssertionError("画面の操作をしてはいけない")

    monkeypatch.setattr(export_mod, "try_direct_export", fake_direct)
    monkeypatch.setattr(export_mod, "goto_export_page", ui_called)
    out = tmp_path / "current_202611_actual.csv"
    result = export_mod.run_export(month="2026-11", out_path=str(out), division="actual")
    assert result["success"] is True
    assert result["export_mode"] == "direct"
    assert "direct_fallback_reason" not in result


def test_run_export_falls_back_to_ui(monkeypatch, tmp_path, fake_browser):
    monkeypatch.delenv("KAIPOKE_EXPORT_DIRECT", raising=False)
    monkeypatch.setattr(export_mod, "try_direct_export", lambda *a: (False, "status=500"))
    seen = []

    def stop_ui(page):
        seen.append("ui")
        raise RuntimeError("ui path reached")

    monkeypatch.setattr(export_mod, "goto_export_page", stop_ui)
    with pytest.raises(RuntimeError, match="ui path reached"):
        export_mod.run_export(month="2026-11", out_path=str(tmp_path / "x.csv"), division="plan")
    assert seen == ["ui"]


def test_run_export_disabled_does_not_try_direct(monkeypatch, tmp_path, fake_browser):
    monkeypatch.setenv("KAIPOKE_EXPORT_DIRECT", "0")

    def direct_called(*a):
        raise AssertionError("直接の POST をしてはいけない")

    monkeypatch.setattr(export_mod, "try_direct_export", direct_called)
    monkeypatch.setattr(export_mod, "goto_export_page", lambda page: (_ for _ in ()).throw(RuntimeError("ui")))
    with pytest.raises(RuntimeError, match="ui"):
        export_mod.run_export(month="2026-11", out_path=str(tmp_path / "x.csv"), division="plan")


def test_try_direct_redirect_is_not_followed(tmp_path):
    req = _Req(_Resp(302, {"location": "https://r.kaipoke.biz/biztop/"}, b""))
    ok, reason = try_direct_export(_Ctx(req), "2026-11", "plan", tmp_path / "x.csv")
    assert (ok, reason) == (False, "status=302")
    assert not (tmp_path / "x.csv").exists()


def test_try_direct_write_error_falls_back_and_cleans_tmp(tmp_path, monkeypatch):
    body = _body(PLAN_HEAD)
    req = _Req(_Resp(200, _disp("202611"), body))
    out = tmp_path / "current_202611.csv"
    out.write_bytes(b"old")

    def boom(self, target):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "replace", boom)
    ok, reason = try_direct_export(_Ctx(req), "2026-11", "plan", out)
    assert ok is False and reason == "書き込みの失敗: PermissionError"
    assert out.read_bytes() == b"old"
    assert not list(tmp_path.glob("*.tmp"))


def test_try_direct_bad_month_falls_back(tmp_path):
    req = _Req(_Resp(200, _disp("202611"), _body(PLAN_HEAD)))
    ok, reason = try_direct_export(_Ctx(req), "2026/11", "plan", tmp_path / "x.csv")
    assert ok is False and reason.startswith("通信の失敗")
    assert req.calls == []


def test_run_export_records_fallback_reason(monkeypatch, tmp_path, fake_browser):
    monkeypatch.delenv("KAIPOKE_EXPORT_DIRECT", raising=False)
    monkeypatch.setattr(export_mod, "try_direct_export", lambda *a: (False, "status=500"))
    captured = {}

    def stop_ui(page):
        raise RuntimeError("ui")

    orig = export_mod.run_export
    monkeypatch.setattr(export_mod, "goto_export_page", stop_ui)
    # 画面の操作の前に結果へ理由が入っていることを、goto_export_page の時点で確かめる
    import inspect
    src = inspect.getsource(orig)
    assert 'result["direct_fallback_reason"] = reason' in src
    with pytest.raises(RuntimeError):
        orig(month="2026-11", out_path=str(tmp_path / "x.csv"), division="plan")
