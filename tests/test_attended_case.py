# -*- coding: utf-8 -*-
"""tools/attended_case.py（立ち会いの書き込みの試し）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_attended_case.py -q
"""

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
import tools.attended_case as ac  # noqa: E402
from tests.test_http_probe import FakeKaipoke  # noqa: E402
from tests.test_kaipoke_actual import FakeConn, FakeSession, page_html  # noqa: E402
from tests.test_kaipoke_apply import (  # noqa: E402
    EDIT, REGIS, SEARCH, TWO_BEFORE, VALIDATE, edit_routes, ej, ej2, paths, plan_row, two_routes)

HEADER = ["職員名１", "職種１", "職員名２", "職種２", "同行２", "職員名３", "職種３", "同行３", "事業所名", "日付", "曜日",
          "利用者", "業務種別", "サービス内容", "開始時間", "終了時間", "提供時間（分）", "備考"]
NAMES = ("青栁", "青柳", "熊澤", "高岡", "山田", "宇田川")


def csv_bytes(staff2=""):
    def row(user, s1, s2, job2, day):
        return [s1, "看護師", s2, job2, "", "", "", "", "事業所", f"2026/12/{day:02d}", "土", user, "医療保険",
                "精神基本療養費Ⅰ・正看", "09:00", "09:35", "35", ""]
    rows = [HEADER, row("青栁 あい", "熊澤 妙子", staff2, "准看護師" if staff2 else "", 5),
            row("山田 太郎", "宇田川 優莉", "", "", 6)]
    return "\r\n".join(",".join(f'"{v}"' for v in r) for r in rows).encode("cp932") + b"\r\n"


IDLE = {"current_task": {"running": False, "command": None}, "job": {"state": "idle"}, "stop_requested": False,
        "session": {"started": True, "busy": False, "logged_in": True, "logins": 3}}

ARGS = ["--case", "T-A", "--user-id", "1001", "--month", "2026-12", "--day", "5", "--start", "09:00",
        "--end", "09:35", "--staff1", "201", "--staff2", "202", "--service", "psy-sei"]


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(kap, "is_stop_requested", lambda: False)


def single_row_popup():
    """12/5 の O-A1：1 人の行の窓には chargeStaff2Id・JobDivision の鍵が無い（印の鍵だけ）"""
    j = ej()
    for k in ("chargeStaff2Id", "chargeStaff2JobDivision", "chargeStaff3Id", "chargeStaff3JobDivision"):
        del j["monthly"]["lsActDateDto"][0][k]
    return j


def run_main(tmp_path, kpk, argv, csvs, status=None):
    buf = io.StringIO()
    queue = list(csvs)
    code = ac.main(argv + ["--work", str(tmp_path / "w"), "--prod-config", str(tmp_path / "engine.json")],
                   out=ac.Out(buf), session_factory=lambda: FakeSession(FakeConn(kpk)),
                   fetch=lambda: status or IDLE, csv_fn=lambda sess, month, work: queue.pop(0))
    text = buf.getvalue()
    steps = [json.loads(line) for line in text.splitlines()]
    return code, steps, text


def step(steps, name, **match):
    return [s for s in steps if s["step"] == name and all(s.get(k) == v for k, v in match.items())]


def a_routes():
    after = page_html([plan_row("5002", 5, "09:00 ～ 09:35", staff=("201", "202"))], token="b" * 40)
    r = edit_routes(first=single_row_popup(), after=after, after_json=ej2(accompany=False))
    # 名前を引く窓・dry_run の窓・書く窓・書いた後の窓
    r[EDIT] = [single_row_popup(), single_row_popup(), single_row_popup(), ej2(accompany=False)]
    return r


def test_dry_run_only_never_writes_and_prints_route_and_body(tmp_path):
    kpk = FakeKaipoke(a_routes())
    before = dict(kap.HTTP_OBSERVED)
    code, steps, text = run_main(tmp_path, kpk, ARGS, [csv_bytes()])
    assert code == 0 and REGIS not in paths(kpk)
    assert kap.HTTP_OBSERVED == before and not any(before.values())  # プロセスの中で戻した・既定は False のまま
    assert [s["step"] for s in steps] == ["start", "status", "target", "csv", "route", "dryrun", "note", "end"]
    r = step(steps, "route")[0]
    assert (r["kind"], r["flags"], r["repo_default_route"]) == ("apply_two_staff_change", ["apply_two_staff_change"],
                                                                 "rpa")
    assert (r["with_forced_flags"], r["with_prod_flags"]) == ("http", "rpa")
    d = step(steps, "dryrun")[0]
    assert d["status"] == "success" and d["details"][0]["user"] == "target"
    (v,) = [q for q in d["requests"] if q["what"] == "validateMonthlyService"]
    assert v["values"]["chargeStaff2Id1"] == "202" and v["values"]["chargeStaff2JobDivision1"] == "07"
    assert "chargeStaff2AccompanyFlag1" not in v["fields"] and "tokenValue" not in v["values"]
    c = step(steps, "csv")[0]
    assert c["rows"] == 2 and len(c["target_rows"]) == 1 and c["target_rows"][0]["staff1"] == "staff:201"
    assert not any(n in text for n in NAMES) and "a" * 40 not in text
    assert step(steps, "end")[0]["config_unchanged"] is True and step(steps, "end")[0]["rpa_state_unchanged"] is True
    assert not (tmp_path / "w" / "state" / "T-A.json").exists()


def test_write_sends_once_records_state_and_diff(tmp_path):
    kpk = FakeKaipoke(a_routes())
    code, steps, text = run_main(tmp_path, kpk, ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    assert code == 0 and paths(kpk).count(REGIS) == 1
    w = step(steps, "write")[0]
    assert w["status"] == "success" and [q["what"] for q in w["requests"]].count("regisMonthlyShiftsFromPopup") == 1
    diff = step(steps, "diff")[0]
    assert diff["same_sha256"] is False and diff["others_changed"] == 0
    assert diff["target_staff2_after"][0]["staff2"] == "staff:202" and diff["target_staff2_before"][0]["staff2"] == ""
    assert len(step(steps, "status")) == 2  # 書く前にもう一度見る
    assert (tmp_path / "w" / "state" / "T-A.json").exists()
    assert not any(n in text for n in NAMES)
    # 同じケースをもう一度書こうとすると止まる（何も送らない）
    kpk2 = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk2, ARGS + ["--write"], [csv_bytes()])
    assert code == 2 and step(steps, "abort")[0]["reason"] == "already_written" and kpk2.calls == []


def test_revert_removes_staff2_and_confirms_pre_test_hash(tmp_path):
    kpk = FakeKaipoke(a_routes())
    run_main(tmp_path, kpk, ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    r = two_routes(first=ej2(accompany=False), after_staff=("201",), after_json=ej())
    r[EDIT] = [ej2(accompany=False), ej2(accompany=False), ej2(accompany=False), ej()]
    r[SEARCH] = TWO_BEFORE
    r[REGIS] = page_html([plan_row("5003", 5, "09:00 ～ 09:35")], token="c" * 40)
    kpk2 = FakeKaipoke(r)
    code, steps, text = run_main(tmp_path, kpk2, ARGS + ["--revert", "--write"],
                                 [csv_bytes(staff2="高岡 真由美"), csv_bytes()])
    assert code == 0 and paths(kpk2).count(REGIS) == 1
    (v,) = [q for q in step(steps, "write")[0]["requests"] if q["what"] == "regisMonthlyShiftsFromPopup"]
    assert (v["values"]["chargeStaff2Id1"], v["values"]["chargeStaff2JobDivision1"]) == ("-999", "-999")
    assert step(steps, "revert_check")[0]["restored"] is True
    assert (tmp_path / "w" / "state" / "T-A.reverted.json").exists()
    assert not (tmp_path / "w" / "state" / "T-A.json").exists()
    assert not any(n in text for n in NAMES)


def test_revert_without_state_and_busy_rpa_stop_before_login(tmp_path):
    kpk = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--revert"], [])
    assert code == 2 and step(steps, "abort")[0]["reason"] == "no_state_for_revert" and kpk.calls == []
    busy = dict(IDLE, current_task={"running": True, "command": "apply"})
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--write"], [], status=busy)
    assert code == 2 and step(steps, "abort")[0]["reason"] == "rpa_running" and kpk.calls == []


def test_dry_run_failure_blocks_write(tmp_path):
    r = a_routes()
    r[VALIDATE] = {"msg": ["エラー"], "focus": []}
    kpk = FakeKaipoke(r)
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--write"], [csv_bytes()])
    assert code == 2 and step(steps, "abort")[0]["reason"] == "dry_run_not_success" and REGIS not in paths(kpk)
    assert not (tmp_path / "w" / "state" / "T-A.json").exists()


KW = dict(user="青栁あい", staff1="熊澤妙子", staff2="高岡真由美", day=5, start="09:00", end="09:35",
          to_day=6, service="精神基本療養費Ⅰ・准看", to_service="精神基本療養費Ⅰ・正看")


@pytest.mark.parametrize("case, revert, kind, flags", [
    ("T-A", False, "apply_two_staff_change", ("apply_two_staff_change",)),
    ("T-A", True, "apply_two_staff_change", ("apply_two_staff_change",)),
    ("T-B", False, "apply_two_staff_change", ("apply_two_staff_change",)),
    ("T-C", False, "apply_two_staff_add", ("apply_two_staff_add",)),
    ("T-C", True, "apply_two_staff", ("apply_two_staff",)),
    ("T-D", False, "apply_date_change", ("apply_date_change", "apply_two_staff_add")),
    ("T-D", True, "apply_date_change", ("apply_date_change", "apply_two_staff_add")),
    ("T-E", False, "apply_grade_change", ("apply_grade_change", "apply_two_staff_add")),
    ("T-E", True, "apply_grade_change", ("apply_grade_change", "apply_two_staff_add")),
])
def test_cases_route_to_http_only_when_observed_in_process(case, revert, kind, flags):
    c = ac.build_correction(case, revert, **KW)
    keys = ac.CASES[case][1 if revert else 0]
    if keys:
        assert kap.route(c) is None  # リポジトリの既定（観察前）は RPA
    with ac.forced_observed(keys):
        assert kap.route(c) == (kind, flags)
    assert not any(kap.HTTP_OBSERVED.values())


def test_t_d_uses_one_edit_move_and_t_b_shape_matches_t_a_revert():
    c = ac.build_correction("T-D", False, **KW)
    assert (c.date_from, c.date_to) == ("5", "6") and kap._only_day_moves(c)
    assert ac.build_correction("T-A", True, **KW) == ac.build_correction("T-B", False, **KW)
    r = ac.build_correction("T-E", True, **KW)
    assert (r.service_type_from, r.service_type, r.grade_change) == (KW["to_service"], KW["service"], True)


def test_snapshot_hides_names_and_diff_finds_only_target_row():
    pre = ac.snapshot(csv_bytes(), "青柳あい", {ac._norm("熊澤 妙子"): "201"}, "salt")
    post = ac.snapshot(csv_bytes("高岡 真由美"), "青柳あい", {ac._norm("熊澤 妙子"): "201"}, "salt")
    d = ac.diff_snaps(pre, post)
    assert (len(d["removed"]), len(d["added"]), d["others_changed"]) == (1, 1, 0)
    assert d["added"][0]["staff2"].startswith("s:") and d["added"][0]["job2"] == "准看護師"
    text = json.dumps([pre, post, d], ensure_ascii=False)
    assert not any(n in text for n in NAMES)
    assert ac.diff_snaps(pre, ac.snapshot(csv_bytes(), "青柳あい", {}, "salt"))["same_sha256"] is True


def b_routes():
    r = two_routes(first=ej2(accompany=False), after_staff=("201",), after_json=ej())
    r[EDIT] = [ej2(accompany=False), ej2(accompany=False), ej2(accompany=False), ej()]
    r[SEARCH] = TWO_BEFORE
    r[REGIS] = page_html([plan_row("5003", 5, "09:00 ～ 09:35")], token="c" * 40)
    return r


def test_compare_to_reverted_case_uses_its_pre_test_csv(tmp_path):
    """T-B を前向きに流すとき、戻し済みの T-A の試しの前（最初の CSV）とも比べられる"""
    run_main(tmp_path, FakeKaipoke(a_routes()), ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    state = tmp_path / "w" / "state"
    (state / "T-A.json").replace(state / "T-A.reverted.json")
    kpk = FakeKaipoke(b_routes())
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--case", "T-B", "--write", "--compare-to", "T-A"],
                              [csv_bytes(staff2="高岡 真由美"), csv_bytes()])
    assert code == 0 and paths(kpk).count(REGIS) == 1 and (state / "T-B.json").exists()
    assert step(steps, "compare")[0]["same_sha256"] is True
