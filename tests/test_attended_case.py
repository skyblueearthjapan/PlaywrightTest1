# -*- coding: utf-8 -*-
"""tools/attended_case.py（立ち会いの書き込みの試し）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_attended_case.py -q
"""

import io
import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
import tools.attended_case as ac  # noqa: E402
from tests.test_http_probe import FakeKaipoke  # noqa: E402
from tests.test_kaipoke_actual import FakeConn, FakeSession, page_html  # noqa: E402
from tests.test_kaipoke_apply import (  # noqa: E402
    CHANGE_EST, CHK, DELL, EDIT, ENTRY, INIT, REGIS, REL, REL_MULTI, SEARCH, TWO_BEFORE, VALIDATE, add_routes,
    edit_routes, ej, ej2, paths, plan_row, sent, two_routes)
from tests.test_kaipoke_apply_remaining import new_two_json  # noqa: E402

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
    code = ac.main(argv + ["--work", str(tmp_path / "w"), "--state-dir", str(tmp_path / "state"),
                           "--prod-config", str(tmp_path / "engine.json")],
                   out=ac.Out(buf), session_factory=lambda: FakeSession(FakeConn(kpk)),
                   fetch=lambda: status or IDLE, csv_fn=lambda sess, month, work: queue.pop(0))
    text = buf.getvalue()
    steps = [json.loads(line) for line in text.splitlines()]
    return code, steps, text


def step(steps, name, **match):
    return [s for s in steps if s["step"] == name and all(s.get(k) == v for k, v in match.items())]


def need_t_c(tmp_path, **row):
    """T-D・T-E の --write は T-C で足した試しの行に書く（state/T-C.json が要る）。既定は D_ARGS・E_ARGS の行
    （12/5 09:00〜09:35・職員 201/202・精神の正看）。T-C の前向きが残す形と同じ"""
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    r = {"day": 5, "to_day": None, "start": "09:00", "end": "09:35", "staff1": "201", "staff2": "202",
         "service": "精神基本療養費Ⅰ・正看", "to_service": "", **row}
    (state / "T-C.json").write_text(json.dumps({"case": "T-C", "month": "2026-12", "user_id": "1001", "row": r},
                                               ensure_ascii=False), encoding="utf-8")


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
    assert kap.HTTP_OBSERVED == before  # プロセスの中で戻した（ファイルの既定のまま）
    assert [s["step"] for s in steps] == ["start", "status", "target", "csv", "precheck", "route", "dryrun",
                                          "note", "end"]
    r = step(steps, "route")[0]
    # 12/6 の T-A・T-B から two_staff_change はリポジトリの既定でも True
    assert (r["kind"], r["flags"], r["repo_default_route"]) == ("apply_two_staff_change", ["apply_two_staff_change"],
                                                                 "apply_two_staff_change")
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
    assert not (tmp_path / "state" / "T-A.json").exists()


def test_write_sends_once_records_state_and_diff(tmp_path):
    kpk = FakeKaipoke(a_routes())
    code, steps, text = run_main(tmp_path, kpk, ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    assert code == 0 and paths(kpk).count(REGIS) == 1
    w = step(steps, "write")[0]
    assert w["status"] == "success" and [q["what"] for q in w["requests"]].count("regisMonthlyShiftsFromPopup") == 1
    diff = step(steps, "diff")[0]
    assert diff["same_sha256"] is False and diff["others_changed"] == 0
    assert diff["target_staff2_after"][0]["staff2"] == "staff:202" and diff["target_staff2_before"][0]["staff2"] == ""
    assert [s["when"] for s in step(steps, "status")] == ["before", "before_write", "after_write"]
    names = [s["step"] for s in steps]
    assert names.index("write") < names.index("status", names.index("write")) < len(names) - 1
    assert step(steps, "precheck")[0]["ok"] is True
    assert w["write_body_check"]["blocked"] == [] and [x["what"] for x in w["write_body_check"]["sent"]] == [
        "regisMonthlyShiftsFromPopup"]
    assert (tmp_path / "state" / "T-A.json").exists()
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
    assert (tmp_path / "state" / "T-A.reverted.json").exists()
    assert not (tmp_path / "state" / "T-A.json").exists()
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
    assert not (tmp_path / "state" / "T-A.json").exists()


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
    ("T-E", False, "apply_grade_change", ("apply_grade_change", "apply_two_staff", "apply_two_staff_add")),
    ("T-E", True, "apply_grade_change", ("apply_grade_change", "apply_two_staff", "apply_two_staff_add")),
])
def test_cases_route_to_http_only_when_observed_in_process(case, revert, kind, flags):
    c = ac.build_correction(case, revert, **KW)
    keys = ac.CASES[case][1 if revert else 0]
    repo = dict(kap.HTTP_OBSERVED)
    # リポジトリの既定（12/6 の試しの後）：T-A・T-B・T-C・T-E は確かめたので http、T-D は効かなかったので RPA
    assert kap.route(c) == (None if case == "T-D" else (kind, flags))
    with ac.forced_observed(keys):
        assert kap.route(c) == (kind, flags)
    assert kap.HTTP_OBSERVED == repo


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
    state = tmp_path / "state"
    (state / "T-A.json").replace(state / "T-A.reverted.json")
    kpk = FakeKaipoke(b_routes())
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--case", "T-B", "--write", "--compare-to", "T-A"],
                              [csv_bytes(staff2="高岡 真由美"), csv_bytes()])
    assert code == 0 and paths(kpk).count(REGIS) == 1 and (state / "T-B.json").exists()
    assert step(steps, "compare")[0]["same_sha256"] is True


# -----------------------------------------------------------------------------
# T-C・T-D・T-E を main で（前向き・戻し）。一覧は書き込みのたびに次へ進み、窓は明細の番号で返す
# -----------------------------------------------------------------------------

NAME = {"201": "熊澤 妙子", "202": "高岡 真由美"}
SERVICE = {"psy-sei": "精神基本療養費Ⅰ・正看", "psy-jun": "精神基本療養費Ⅰ・准看", "gen-jun": "基本療養費Ⅰ・准看"}


def csv_of(*target, other_day=6):
    """対象の方の行 (日, 開始, 終了, 区分の略, 職員1, 職員2) と、ほかの方の 1 行"""
    def row(user, s1, s2, day, start, end, service):
        return [s1, "看護師", s2, "准看護師" if s2 else "", "", "", "", "", "事業所", f"2026/12/{day:02d}", "土", user,
                "医療保険", service, start, end, "35", ""]
    rows = [HEADER] + [row("青栁 あい", NAME[s1], NAME.get(s2, ""), d, st, en, SERVICE[sv])
                       for d, st, en, sv, s1, s2 in target]
    rows.append(row("山田 太郎", "宇田川 優莉", "", other_day, "09:00", "09:35", "精神基本療養費Ⅰ・正看"))
    return "\r\n".join(",".join(f'"{v}"' for v in r) for r in rows).encode("cp932") + b"\r\n"


def flow(routes, lists, edits):
    """一覧（SEARCH）は lists の今の 1 枚。登録・削除を送るたびに次の 1 枚へ進み、それを返す。
    窓（doEditPopup）は送った idMonthlyDetails で edits から返す"""
    st = {"i": 0}

    def advance(data):
        st["i"] += 1
        return lists[st["i"]]

    def edit(data):
        return edits[dict(parse_qsl(data or "", keep_blank_values=True))["idMonthlyDetails"]]
    routes.update({ENTRY: lists[0], SEARCH: lambda d: lists[st["i"]], EDIT: edit, REGIS: advance, DELL: advance,
                   REL: REL_MULTI, CHK: {"result": False, "msg": []}})
    return FakeKaipoke(routes)


def case_args(case, day, start, end, s1, s2, service, *extra):
    return ["--case", case, "--user-id", "1001", "--month", "2026-12", "--day", str(day), "--start", start,
            "--end", end, "--staff1", s1, "--staff2", s2, "--service", service, *extra]


C_ARGS = case_args("T-C", 6, "10:00", "10:30", "202", "201", "gen-jun", "--ref-day", "5", "--ref-start", "09:00",
                   "--ref-end", "09:35")
C_BEFORE = [(5, "09:00", "09:35", "psy-sei", "201", "")]
C_AFTER = C_BEFORE + [(6, "10:00", "10:30", "gen-jun", "202", "201")]
ONE = page_html([plan_row("5001", 5, "09:00 ～ 09:35")])
ONE_PLUS_TWO = page_html([plan_row("5001", 5, "09:00 ～ 09:35"),
                          plan_row("5100", 6, "10:00 ～ 10:30", staff=("202", "201"))], token="c" * 40)


def c_forward():
    return flow(add_routes(), [ONE, ONE_PLUS_TWO], {"5001": ej(), "5100": new_two_json()})


def test_t_c_add_two_person_row_then_revert_deletes_it(tmp_path):
    kpk = c_forward()
    code, steps, text = run_main(tmp_path, kpk, C_ARGS + ["--write"], [csv_of(*C_BEFORE), csv_of(*C_AFTER)])
    assert code == 0 and paths(kpk).count(REGIS) == 1 and DELL not in paths(kpk)
    assert step(steps, "precheck")[0]["ok"] is True
    (body,) = sent(kpk, REGIS)
    assert (body["listDayStr"], body["chargeStaff1Id1"], body["chargeStaff2Id1"]) == ("2026/12/06", "202", "201")
    w = step(steps, "write")[0]
    assert w["status"] == "success" and len(w["write_body_check"]["sent"]) == 1
    assert (tmp_path / "state" / "T-C.json").exists() and not any(n in text for n in NAMES)
    saved = json.loads((tmp_path / "state" / "T-C.json").read_text(encoding="utf-8"))
    assert (saved["month"], saved["user_id"]) == ("2026-12", "1001")
    assert {k: saved["row"][k] for k in ("day", "start", "end", "staff1", "staff2", "service")} == {
        "day": 6, "start": "10:00", "end": "10:30", "staff1": "202", "staff2": "201", "service": "基本療養費Ⅰ・准看"}

    kpk2 = flow({}, [ONE_PLUS_TWO, ONE], {"5001": ej(), "5100": new_two_json()})
    code, steps, text = run_main(tmp_path, kpk2, C_ARGS + ["--revert", "--write"],
                                 [csv_of(*C_AFTER), csv_of(*C_BEFORE)])
    assert code == 0 and paths(kpk2).count(DELL) == 1 and REGIS not in paths(kpk2)
    assert step(steps, "precheck")[0]["ok"] is True
    (dele,) = sent(kpk2, DELL)
    assert (dele["idMonthlyDetails"], dele["chargeStaff2Id1"]) == ("5100", "201")
    rc = step(steps, "revert_check")[0]
    assert (rc["restored"], rc["rows_equal"], rc["concurrent_edit_suspected"]) == (True, True, False)
    state = tmp_path / "state"
    assert (state / "T-C.reverted.json").exists() and not (state / "T-C.json").exists()
    assert not (state / "T-C.revert_sent.json").exists() and not any(n in text for n in NAMES)


TWO_ON5 = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202"))])
TWO_ON6 = page_html([plan_row("5003", 6, "09:00 ～ 09:35", staff=("201", "202"))], token="b" * 40)
TWO_BACK5 = page_html([plan_row("5004", 5, "09:00 ～ 09:35", staff=("201", "202"))], token="c" * 40)
D_ARGS = case_args("T-D", 5, "09:00", "09:35", "201", "202", "psy-sei", "--to-day", "6")
D_ON5 = [(5, "09:00", "09:35", "psy-sei", "201", "202")]
D_ON6 = [(6, "09:00", "09:35", "psy-sei", "201", "202")]


def test_t_d_moves_by_one_edit_then_revert_moves_back(tmp_path):
    need_t_c(tmp_path)
    kpk = flow(edit_routes(before=TWO_ON5, first=ej2()), [TWO_ON5, TWO_ON6], {"5001": ej2(), "5003": ej2(day="6")})
    code, steps, text = run_main(tmp_path, kpk, D_ARGS + ["--write"], [csv_of(*D_ON5, other_day=7),
                                                                       csv_of(*D_ON6, other_day=7)])
    assert code == 0 and paths(kpk).count(REGIS) == 1 and DELL not in paths(kpk)
    (body,) = sent(kpk, REGIS)
    assert (body["listDayStr"], body["daySelected"], body["idMonthlyDetails"]) == ("2026/12/06", "5", "5001")
    assert step(steps, "precheck")[0]["ok"] is True and not any(n in text for n in NAMES)
    # dry_run の送る列にも、画面（O-D2）と同じく新しい日の doDisplayHelper が出る（12/6 の T-D は無かった）
    want = ["doDisplayHelper", "ajaxCheckHasRelationHelpers", "validateMonthlyService"]
    assert [q["what"] for q in step(steps, "dryrun")[0]["requests"]] == want
    dh, _, v = step(steps, "dryrun")[0]["requests"]
    assert (dh["write"], dh["values"]["listDayStr"], dh["values"]["daySelected"]) == (False, "2026/12/06", "5")
    assert (dh["fields"], dh["values"]) == (v["fields"], v["values"])  # 登録（validate）と同じ本文
    assert [q["what"] for q in step(steps, "write")[0]["requests"]] == want + ["regisMonthlyShiftsFromPopup"]

    kpk2 = flow(edit_routes(before=TWO_ON6, first=ej2(day="6")), [TWO_ON6, TWO_BACK5],
                {"5003": ej2(day="6"), "5004": ej2()})
    code, steps, _ = run_main(tmp_path, kpk2, D_ARGS + ["--revert", "--write"],
                              [csv_of(*D_ON6, other_day=7), csv_of(*D_ON5, other_day=7)])
    assert code == 0 and paths(kpk2).count(REGIS) == 1
    (body,) = sent(kpk2, REGIS)
    assert (body["listDayStr"], body["daySelected"], body["idMonthlyDetails"]) == ("2026/12/05", "6", "5003")
    pc = step(steps, "precheck")[0]
    assert pc["ok"] is True and (pc["expect"]["source_day"], pc["expect"]["destination_day"]) == (6, 5)
    assert step(steps, "revert_check")[0]["restored"] is True


E_ARGS = case_args("T-E", 5, "09:00", "09:35", "201", "202", "psy-sei", "--to-service", "psy-jun")
EMPTY = page_html([], token="d" * 40)
NEW5 = page_html([plan_row("5200", 5, "09:00 ～ 09:35", staff=("201", "202"))], token="e" * 40)
BACK5 = page_html([plan_row("5300", 5, "09:00 ～ 09:35", staff=("201", "202"))], token="f" * 40)
E_SEI = [(5, "09:00", "09:35", "psy-sei", "201", "202")]
E_JUN = [(5, "09:00", "09:35", "psy-jun", "201", "202")]


def test_t_e_deletes_then_adds_with_new_grade_then_revert_restores(tmp_path):
    need_t_c(tmp_path)
    kpk = flow(add_routes(), [TWO_ON5, EMPTY, NEW5],
               {"5001": ej2(est=("02", "01", "01")), "5200": ej2(accompany=False, est=("02", "01", "03"))})
    code, steps, text = run_main(tmp_path, kpk, E_ARGS + ["--write"], [csv_of(*E_SEI), csv_of(*E_JUN)])
    assert code == 0, step(steps, "write")
    p = paths(kpk)
    assert p.count(DELL) == 1 and p.count(REGIS) == 1 and p.index(DELL) < p.index(REGIS)
    w = step(steps, "write")[0]
    assert [x["what"] for x in w["write_body_check"]["sent"]] == ["dellMonthlyShiftsFromPopup",
                                                                 "regisMonthlyShiftsFromPopup"]
    assert sent(kpk, REGIS)[0]["inPopupEstimate3"] == "03" and not any(n in text for n in NAMES)

    kpk2 = flow(add_routes(), [NEW5, EMPTY, BACK5],
                {"5200": ej2(accompany=False, est=("02", "01", "03")),
                 "5300": ej2(accompany=False, est=("02", "01", "01"))})
    code, steps, _ = run_main(tmp_path, kpk2, E_ARGS + ["--revert", "--write"], [csv_of(*E_JUN), csv_of(*E_SEI)])
    assert code == 0 and sent(kpk2, REGIS)[0]["inPopupEstimate3"] == "01"
    assert step(steps, "precheck")[0]["expect"]["service"] == "精神基本療養費Ⅰ・准看"
    assert step(steps, "revert_check")[0]["restored"] is True


# -----------------------------------------------------------------------------
# 守り（HIGH-1・HIGH-2・M-4・M-5・L-6）
# -----------------------------------------------------------------------------

def test_write_body_differs_from_dry_run_is_not_sent(tmp_path):
    """書く run の窓の値が dry_run と違う（区分 3）→ 登録を送らずに止め、state も残さない"""
    r = a_routes()
    other = single_row_popup()
    other["result"]["estimationDtoList"][2]["estimationSelected"] = "01"
    r[EDIT] = [single_row_popup(), single_row_popup(), other, ej2(accompany=False)]
    kpk = FakeKaipoke(r)
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--write"], [csv_bytes()])
    assert code == 2 and REGIS not in paths(kpk)
    ab = step(steps, "abort")[0]
    assert ab["reason"] == "write_body_mismatch"
    (b,) = ab["blocked"]
    assert (b["what"], b["problem"]) == ("regisMonthlyShiftsFromPopup", "body_differs")
    assert b["fields"] == ["inPopupEstimate3"] and b["values"]["inPopupEstimate3"] == ["03", "01"]
    assert not (tmp_path / "state" / "T-A.json").exists() and not step(steps, "csv", when="after")


def test_write_without_dry_run_step_is_refused():
    ac.RecordingTransport.expected, ac.RecordingTransport.writes, ac.RecordingTransport.mismatch = [], [], []
    with pytest.raises(ac.WriteBodyMismatch):
        ac.RecordingTransport._compare("dellMonthlyShiftsFromPopup", [("a", "1")])
    ac.RecordingTransport.expected = [("validateMonthlyService", [("a", "1")])]
    ac.RecordingTransport.mismatch = []
    with pytest.raises(ac.WriteBodyMismatch) as e:
        ac.RecordingTransport._compare("dellMonthlyShiftsFromPopup", [("a", "1")])
    assert e.value.info["problem"] == "step_differs"
    # 一度止めたら、その run の後の書き込みは比べずに送らない
    with pytest.raises(ac.WriteBodyMismatch) as e:
        ac.RecordingTransport._compare("regisMonthlyShiftsFromPopup", [("a", "1")])
    assert e.value.info["problem"] == "after_blocked" and len(ac.RecordingTransport.mismatch) == 1
    ac.RecordingTransport.mismatch = []
    ac.RecordingTransport._compare("regisMonthlyShiftsFromPopup", [("a", "1")])
    assert ac.RecordingTransport.writes[0]["matched"] is True


@pytest.mark.parametrize("argv, csv, problem", [
    (ARGS, csv_bytes(staff2="高岡 真由美"), "staff2"),                       # T-A：もう 2 人目がいる
    (ARGS[:-1] + ["psy-jun"], csv_bytes(), "service"),                      # 区分が違う
    (ARGS, csv_of((5, "10:00", "10:35", "psy-sei", "201", "")), "source_rows:0"),  # CSV に元の行が無い
    (ARGS[:13] + ["203"] + ARGS[14:], csv_bytes(), "staff1"),                # 職員１が違う（203 は窓の候補にいる）
])
def test_precheck_mismatch_aborts_before_any_write(tmp_path, argv, csv, problem):
    kpk = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk, argv + ["--write"], [csv])
    ab = step(steps, "abort")[0]
    assert code == 2 and ab["reason"] == "precheck_failed" and problem in ab["problems"]
    assert REGIS not in paths(kpk) and VALIDATE not in paths(kpk)
    assert not (tmp_path / "state" / "T-A.json").exists()


def test_precheck_t_d_destination_has_row_aborts(tmp_path):
    need_t_c(tmp_path)
    kpk = flow(edit_routes(before=TWO_ON5, first=ej2()), [TWO_ON5, TWO_ON6], {"5001": ej2(), "5003": ej2(day="6")})
    code, steps, _ = run_main(tmp_path, kpk, D_ARGS + ["--write"], [csv_of(*D_ON5, *D_ON6, other_day=7)])
    ab = step(steps, "abort")[0]
    assert code == 2 and ab["reason"] == "precheck_failed" and ab["problems"] == ["destination_has_row"]
    assert REGIS not in paths(kpk)


def test_precheck_without_write_only_reports(tmp_path):
    code, steps, _ = run_main(tmp_path, FakeKaipoke(a_routes()), ARGS, [csv_bytes(staff2="高岡 真由美")])
    assert code == 0 and step(steps, "precheck")[0]["problems"] == ["staff2"]


def revert_a(tmp_path, post_csv, extra=(), status=None):
    kpk = FakeKaipoke(b_routes())
    return kpk, run_main(tmp_path, kpk, ARGS + ["--revert", "--write", *extra],
                         [csv_bytes(staff2="高岡 真由美"), post_csv], status=status)


def test_revert_only_others_changed_warns_exit5_and_marks_reverted(tmp_path):
    """対象の方の行は戻ったが、ほかの方の行が変わった（試しの間にだれかが書いた疑い）→ 警告・数字 5・戻し済み"""
    run_main(tmp_path, FakeKaipoke(a_routes()), ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    state = tmp_path / "state"
    assert len(json.loads((state / "T-A.json").read_text(encoding="utf-8"))["status_points"]) == 3
    moved = csv_bytes().replace("2026/12/06".encode("cp932"), "2026/12/07".encode("cp932"))
    ran = dict(IDLE, job={"state": "idle", "id": "job-9", "started_at": "2026-12-06T10:00:00"})
    kpk, (code, steps, _) = revert_a(tmp_path, moved, status=ran)
    assert code == 5 and paths(kpk).count(REGIS) == 1
    rc = step(steps, "revert_check")[0]
    assert (rc["restored"], rc["target_restored"], rc["rows_equal"]) == (False, True, False)
    assert rc["concurrent_edit_suspected"] is True and rc["others_changed"] == 2 and "diff" in rc
    assert rc["rpa_job_ran_during_test"] is True and "rpa_ran_during_test" not in rc
    w = step(steps, "warning")[0]
    assert w["reason"] == "concurrent_edit_suspected" and w["others_changed"] == 2
    assert step(steps, "end")[0]["exit_code"] == 5
    assert (state / "T-A.reverted.json").exists() and not (state / "T-A.json").exists()
    assert not (state / "T-A.revert_sent.json").exists()


def test_revert_target_not_restored_keeps_state_and_second_revert_needs_retry(tmp_path):
    run_main(tmp_path, FakeKaipoke(a_routes()), ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    state = tmp_path / "state"
    # 送ったが、CSV では対象の方の行がまだ 2 人のまま
    kpk, (code, steps, _) = revert_a(tmp_path, csv_bytes(staff2="高岡 真由美"))
    assert code == 3 and paths(kpk).count(REGIS) == 1
    rc = step(steps, "revert_check")[0]
    assert (rc["restored"], rc["target_restored"], rc["concurrent_edit_suspected"]) == (False, False, False)
    assert rc["rpa_job_ran_during_test"] is False and rc["rpa_task_seen_at_checks"] is False
    assert not step(steps, "warning")
    assert (state / "T-A.json").exists() and (state / "T-A.revert_sent.json").exists()
    # 2 回目の戻しは --retry-revert が無ければ何も送らない
    kpk2, (code, steps, _) = revert_a(tmp_path, csv_bytes())
    assert code == 2 and step(steps, "abort")[0]["reason"] == "revert_already_sent" and kpk2.calls == []
    kpk3, (code, steps, _) = revert_a(tmp_path, csv_bytes(), extra=("--retry-revert",))
    assert code == 0 and paths(kpk3).count(REGIS) == 1
    rc = step(steps, "revert_check")[0]
    assert rc["restored"] is True and rc["rpa_job_ran_during_test"] is False
    assert not (state / "T-A.revert_sent.json").exists() and (state / "T-A.reverted.json").exists()


def test_retry_revert_that_sends_nothing_keeps_previous_marker(tmp_path):
    """L3：--retry-revert（2 回目）で何も送らずに止まったら、前の回の印（attempt 1）を残す"""
    run_main(tmp_path, FakeKaipoke(a_routes()), ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    state = tmp_path / "state"
    revert_a(tmp_path, csv_bytes(staff2="高岡 真由美"))
    mark = state / "T-A.revert_sent.json"
    assert json.loads(mark.read_text(encoding="utf-8"))["attempt"] == 1
    r = b_routes()
    other = ej2(accompany=False)
    other["result"]["estimationDtoList"][2]["estimationSelected"] = "02"
    r[EDIT] = [ej2(accompany=False), ej2(accompany=False), other, ej()]
    kpk = FakeKaipoke(r)
    code, steps, _ = run_main(tmp_path, kpk, ARGS + ["--revert", "--write", "--retry-revert"],
                              [csv_bytes(staff2="高岡 真由美")])
    assert code == 2 and step(steps, "abort")[0]["reason"] == "write_body_mismatch" and REGIS not in paths(kpk)
    assert json.loads(mark.read_text(encoding="utf-8"))["attempt"] == 1 and (state / "T-A.json").exists()


def test_rpa_activity_is_null_when_a_point_is_unreadable():
    a = dict(ac.status_view(IDLE))
    b = ac.status_view(dict(IDLE, job={"state": "idle", "id": "job-2", "started_at": "t"}))
    gone = {"busy": "rpa_status_unreachable", "error": "URLError"}
    assert ac.rpa_activity([a, a, a]) == {"rpa_job_ran_during_test": False, "rpa_task_seen_at_checks": False}
    assert ac.rpa_activity([a, gone, b])["rpa_job_ran_during_test"] is True
    assert ac.rpa_activity([a, a, gone]) == {"rpa_job_ran_during_test": None, "rpa_task_seen_at_checks": None}
    assert ac.rpa_activity([None, a]) == {"rpa_job_ran_during_test": None, "rpa_task_seen_at_checks": None}
    busy = ac.status_view(dict(IDLE, current_task={"running": True, "command": "apply", "started_at": "t"}))
    assert ac.rpa_activity([a, busy, a])["rpa_task_seen_at_checks"] is True


def test_restored_by_rows_even_when_csv_order_differs(tmp_path):
    run_main(tmp_path, FakeKaipoke(a_routes()), ARGS + ["--write"], [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    lines = csv_bytes().split(b"\r\n")
    swapped = b"\r\n".join([lines[0], lines[2], lines[1]] + lines[3:])
    _, (code, steps, _) = revert_a(tmp_path, swapped)
    rc = step(steps, "revert_check")[0]
    assert code == 0 and (rc["restored"], rc["same_sha256"], rc["rows_equal"]) == (True, False, True)


def test_compare_to_missing_case_is_reported(tmp_path):
    code, steps, _ = run_main(tmp_path, FakeKaipoke(a_routes()), ARGS + ["--write", "--compare-to", "T-B"],
                              [csv_bytes(), csv_bytes(staff2="高岡 真由美")])
    assert code == 0 and step(steps, "compare")[0] == {"step": "compare", "to": "T-B", "missing": True}


def test_state_dir_is_outside_work_dir_by_default():
    a = ac.parse_args(ARGS)
    assert a.state_dir == "/tmp/attended_state" and not a.state_dir.startswith(str(ac.ROOT).replace("\\", "/"))


# -----------------------------------------------------------------------------
# T-E：削除を送った後の追加・足し直し（業務の欄で比べる）と、T-C の行の守り
# -----------------------------------------------------------------------------

def e_forward(change_est=None, validate=None, lists=None, edits=None):
    r = add_routes()
    if change_est is not None:
        r[CHANGE_EST] = change_est(r[CHANGE_EST])
    if validate is not None:
        r[VALIDATE] = validate
    return flow(r, lists or [TWO_ON5, EMPTY, NEW5],
                edits or {"5001": ej2(est=("02", "01", "01")), "5200": ej2(accompany=False, est=("02", "01", "03"))})


@pytest.mark.parametrize("case, argv", [("T-D", D_ARGS), ("T-E", E_ARGS)])
def test_t_d_t_e_write_needs_t_c_state(tmp_path, case, argv):
    kpk = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk, argv + ["--write"], [])
    assert code == 2 and step(steps, "abort")[0]["reason"] == "t_c_row_required" and kpk.calls == []
    assert not (tmp_path / "state" / f"{case}.json").exists()


def test_t_e_add_blocked_after_delete_sent_stops_without_readd(tmp_path):
    """L1：削除を送った後、追加の本文の業務の欄（事業所）が dry_run と違う → 追加も足し直しも送らない"""
    need_t_c(tmp_path)
    calls = []

    def wrap(orig):
        def change_est(data):
            calls.append(1)
            j = orig(data)
            if len(calls) > 3:  # dry_run の追加の 3 回のあと（書く run の追加）
                j["result"].update(servicePlant="901", servicePlantList=[{"value": "901"}])
            return j
        return change_est
    kpk = e_forward(change_est=wrap)
    code, steps, text = run_main(tmp_path, kpk, E_ARGS + ["--write"], [csv_of(*E_SEI), csv_of()])
    assert code == 3
    p = paths(kpk)
    assert p.count(DELL) == 1 and REGIS not in p
    wb = step(steps, "write")[0]["write_body_check"]
    assert [x["what"] for x in wb["sent"]] == ["dellMonthlyShiftsFromPopup"]
    (b,) = wb["blocked"]
    assert (b["what"], b["problem"], b["mode"], b["fields"]) == ("regisMonthlyShiftsFromPopup", "body_differs",
                                                                "after_delete", ["inPopupServicePlant"])
    assert [x["problem"] for x in wb["refused"]] == ["after_blocked"]  # 足し直しは送らない
    assert (tmp_path / "state" / "T-E.json").exists() and not step(steps, "abort")
    assert not any(n in text for n in NAMES)


def test_t_e_add_after_delete_with_day_selected_changed_passes_as_soft_diff(tmp_path):
    """L2：削除の後の一覧で daySelected が替わっても、業務の欄が同じなら送り、soft_diff に出す"""
    need_t_c(tmp_path)
    empty = EMPTY.replace('name="daySelected" value=""', 'name="daySelected" value="5"')
    assert empty != EMPTY
    kpk = e_forward(lists=[TWO_ON5, empty, NEW5])
    code, steps, _ = run_main(tmp_path, kpk, E_ARGS + ["--write"], [csv_of(*E_SEI), csv_of(*E_JUN)])
    assert code == 0, step(steps, "write")
    assert paths(kpk).count(REGIS) == 1 and sent(kpk, REGIS)[0]["daySelected"] == "5"
    wb = step(steps, "write")[0]["write_body_check"]
    assert wb["blocked"] == [] and wb["refused"] == []
    d, a = wb["sent"]
    assert "mode" not in d and (a["mode"], a["soft_diff"]) == ("after_delete", ["daySelected"])


def test_t_e_readd_with_original_grade_is_allowed(tmp_path):
    """追加が送る前に止まった（validate が断った）→ 元の区分での足し直しは、dry_run の追加と区分の欄のほかが同じで、
    区分の欄が元の行と同じなので送る"""
    need_t_c(tmp_path)
    n = []

    def validate(data):
        n.append(1)
        return {"msg": ["エラー"], "focus": []} if len(n) == 2 else {"msg": [], "focus": []}
    kpk = e_forward(validate=validate, lists=[TWO_ON5, EMPTY, BACK5],
                    edits={"5001": ej2(est=("02", "01", "01")), "5300": ej2(accompany=False, est=("02", "01", "01"))})
    code, steps, text = run_main(tmp_path, kpk, E_ARGS + ["--write"], [csv_of(*E_SEI), csv_of(*E_SEI)])
    assert code == 3
    w = step(steps, "write")[0]
    assert w["status"] == "failed" and w["details"][0]["reason"] == "grade_change_rollback"
    assert paths(kpk).count(DELL) == 1 and paths(kpk).count(REGIS) == 1
    assert sent(kpk, REGIS)[0]["inPopupEstimate3"] == "01"
    wb = w["write_body_check"]
    assert wb["blocked"] == [] and [x.get("mode") for x in wb["sent"]] == [None, "readd"]
    assert not any(n in text for n in NAMES)


def test_readd_compare_refuses_grade_other_than_original():
    """足し直しの区分の欄が元の行と違えば送らない（区分のほかの業務の欄は dry_run の追加と同じでも）"""
    R = ac.RecordingTransport
    orig = [("inPopupEstimate1", "02"), ("inPopupEstimate3", "01"), ("listDayStr", "2026/12/05")]
    add = [("inPopupEstimate1", "02"), ("inPopupEstimate3", "03"), ("listDayStr", "2026/12/05")]
    R.expected = [("checkDeleteMonthlyShiftsFromPopup", orig), ("validateMonthlyService", add)]
    R.writes, R.mismatch, R.refused = [{"what": "dellMonthlyShiftsFromPopup"}], [], []
    R.adds_after_delete = 2
    with pytest.raises(ac.WriteBodyMismatch) as e:
        R._compare("regisMonthlyShiftsFromPopup", [("inPopupEstimate1", "02"), ("inPopupEstimate3", "03"),
                                                   ("listDayStr", "2026/12/05")])
    assert e.value.info["grade_not_original"] == ["inPopupEstimate3"] and e.value.info["fields"] == []
    R.mismatch = []
    with pytest.raises(ac.WriteBodyMismatch) as e:
        R._compare("regisMonthlyShiftsFromPopup", [("inPopupEstimate1", "02"), ("inPopupEstimate3", "01"),
                                                   ("listDayStr", "2026/12/06")])
    assert e.value.info["fields"] == ["listDayStr"]
    R.mismatch = []
    R._compare("regisMonthlyShiftsFromPopup", [("inPopupEstimate1", "02"), ("inPopupEstimate3", "01"),
                                               ("listDayStr", "2026/12/05"), ("nameScreen", "x")])
    assert R.writes[-1]["mode"] == "readd" and R.writes[-1]["soft_diff"] == ["nameScreen"]


# -----------------------------------------------------------------------------
# 削除の後の比べ方は許す欄を名指し（_SCREEN_STATE だけ）・T-C の行の守り・doInitPopup の数
# -----------------------------------------------------------------------------

ORIG = [("inPopupEstimate3", "01"), ("listDayStr", "2026/12/05"), ("daySelected", ""), ("insuranceDivOff", "0"),
        ("inPopupAmount", "100"), ("userId", "1001"), ("inPopupDiscountRate", "0")]
ADD = [(k, "03" if k == "inPopupEstimate3" else v) for k, v in ORIG]


def after_delete(adds):
    R = ac.RecordingTransport
    R.expected = [("checkDeleteMonthlyShiftsFromPopup", ORIG), ("validateMonthlyService", ADD)]
    R.writes, R.mismatch, R.refused = [{"what": "dellMonthlyShiftsFromPopup"}], [], []
    R.adds_after_delete = adds
    return R


@pytest.mark.parametrize("field", ["insuranceDivOff", "inPopupAmount", "userId", "inPopupDiscountRate"])
@pytest.mark.parametrize("adds, base, mode", [(1, ADD, "after_delete"), (2, ORIG, "readd")])
def test_after_delete_blocks_any_field_other_than_screen_state(field, adds, base, mode):
    """削除の後の追加・足し直しは、画面の状態（daySelected・nameScreen）のほかの欄が 1 つでも違えば送らない"""
    R = after_delete(adds)
    body = [(k, "9" if k == field else v) for k, v in base]
    with pytest.raises(ac.WriteBodyMismatch) as e:
        R._compare("regisMonthlyShiftsFromPopup", body)
    assert (e.value.info["mode"], e.value.info["fields"]) == (mode, [field])
    assert R.writes == [{"what": "dellMonthlyShiftsFromPopup"}]


@pytest.mark.parametrize("adds, base, mode", [(1, ADD, "after_delete"), (2, ORIG, "readd")])
def test_after_delete_day_selected_only_passes_as_soft_diff(adds, base, mode):
    R = after_delete(adds)
    R._compare("regisMonthlyShiftsFromPopup", [(k, "5" if k == "daySelected" else v) for k, v in base])
    assert (R.writes[-1]["mode"], R.writes[-1]["soft_diff"]) == (mode, ["daySelected"]) and R.mismatch == []


def test_after_delete_field_order_only_difference_is_blocked():
    """削除の後の追加で、値は同じでも欄の並びだけが違えば送らない（替わる証拠が無い）"""
    R = after_delete(1)
    with pytest.raises(ac.WriteBodyMismatch) as e:
        R._compare("regisMonthlyShiftsFromPopup", list(reversed(ADD)))
    assert (e.value.info["problem"], e.value.info["fields"]) == ("body_differs", ["<order_or_duplicates>"])
    assert "soft_diff" not in e.value.info and R.writes == [{"what": "dellMonthlyShiftsFromPopup"}]
    R = after_delete(1)  # 画面の状態の違いがあっても、並びが違えば止める
    body = [(k, "5" if k == "daySelected" else v) for k, v in ADD]
    with pytest.raises(ac.WriteBodyMismatch) as e:
        R._compare("regisMonthlyShiftsFromPopup", body[1:] + body[:1])
    assert e.value.info["fields"] == ["<order_or_duplicates>"]


def test_screen_state_is_only_day_selected_and_name_screen():
    allowed = [k for k in ("daySelected", "nameScreen", "listDayStr", "inPopupAmount", "insuranceDivOff", "userId",
                           "inPopupDiscountRate", "idMonthlyDetails") if ac._SCREEN_STATE.match(k)]
    assert allowed == ["daySelected", "nameScreen"]


@pytest.mark.parametrize("case, argv, row, problems", [
    ("T-D", D_ARGS, {"day": 6}, ["day"]),
    ("T-E", E_ARGS, {"staff2": "203"}, ["staff2"]),
    ("T-E", E_ARGS, {"start": "10:00", "end": "10:35"}, ["start", "end"]),
    ("T-D", D_ARGS, {"service": "精神基本療養費Ⅰ・准看"}, ["service"]),
])
def test_t_d_t_e_write_refuses_row_other_than_t_c(tmp_path, case, argv, row, problems):
    need_t_c(tmp_path, **row)
    kpk = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk, argv + ["--write"], [])
    ab = step(steps, "abort")[0]
    assert code == 2 and (ab["reason"], ab["problems"]) == ("t_c_row_mismatch", problems) and kpk.calls == []
    assert not (tmp_path / "state" / f"{case}.json").exists()


def test_t_c_state_without_row_is_refused(tmp_path):
    state = tmp_path / "state"
    state.mkdir(parents=True)
    (state / "T-C.json").write_text("{}", encoding="utf-8")
    kpk = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk, E_ARGS + ["--write"], [])
    assert code == 2 and step(steps, "abort")[0]["problems"] == ["t_c_row_missing"] and kpk.calls == []


def test_t_d_revert_and_t_e_after_t_d_use_the_moved_day(tmp_path):
    """T-D で日を替えた後は、T-D の戻しは --to-day が T-D.json の to_day、T-E は替えた先の日（--day）でないと止める"""
    need_t_c(tmp_path)
    state = tmp_path / "state"
    (state / "T-D.json").write_text(json.dumps({"case": "T-D", "row": {"day": 5, "to_day": 6}}), encoding="utf-8")
    p = ac.parse_args
    assert ac.t_c_row_check(p(D_ARGS + ["--revert"]), state) == []
    assert ac.t_c_row_check(p(case_args("T-D", 5, "09:00", "09:35", "201", "202", "psy-sei", "--to-day", "7",
                                        "--revert")), state) == ["to_day"]
    e6 = case_args("T-E", 6, "09:00", "09:35", "201", "202", "psy-sei", "--to-service", "psy-jun")
    assert ac.t_c_row_check(p(e6), state) == [] and ac.t_c_row_check(p(E_ARGS), state) == ["day"]
    (state / "T-D.json").replace(state / "T-D.reverted.json")  # 戻した後は T-C の日
    assert ac.t_c_row_check(p(E_ARGS), state) == [] and ac.t_c_row_check(p(e6), state) == ["day"]


def test_add_op_calls_do_init_popup_once_per_add(tmp_path):
    """RecordingTransport は、削除の後の 2 つ目の追加（足し直し）を doInitPopup の数で見分ける。add_op が 1 回の
    追加で doInitPopup をちょうど 1 回呼ぶことを押さえる（増えたら足し直しの見分けが狂う）"""
    kpk = c_forward()  # T-C：dry_run の追加 1 回・書く追加 1 回
    assert run_main(tmp_path / "c", kpk, C_ARGS + ["--write"], [csv_of(*C_BEFORE), csv_of(*C_AFTER)])[0] == 0
    assert paths(kpk).count(INIT) == 2 and paths(kpk).count(REGIS) == 1
    need_t_c(tmp_path / "e")  # T-E：dry_run の追加 1 回・書く追加 1 回（削除の後）
    kpk = e_forward()
    assert run_main(tmp_path / "e", kpk, E_ARGS + ["--write"], [csv_of(*E_SEI), csv_of(*E_JUN)])[0] == 0
    assert paths(kpk).count(INIT) == 2 and ac.RecordingTransport.adds_after_delete == 1
    need_t_c(tmp_path / "r")  # T-E の足し直し：dry_run の追加 1 回・書く追加 1 回・足し直し 1 回
    n = []

    def validate(data):
        n.append(1)
        return {"msg": ["エラー"], "focus": []} if len(n) == 2 else {"msg": [], "focus": []}
    kpk = e_forward(validate=validate, lists=[TWO_ON5, EMPTY, BACK5],
                    edits={"5001": ej2(est=("02", "01", "01")), "5300": ej2(accompany=False, est=("02", "01", "01"))})
    assert run_main(tmp_path / "r", kpk, E_ARGS + ["--write"], [csv_of(*E_SEI), csv_of(*E_SEI)])[0] == 3
    assert paths(kpk).count(INIT) == 3 and ac.RecordingTransport.adds_after_delete == 2


def test_t_d_while_t_e_forward_compares_service_with_t_e_to_service(tmp_path):
    """T-E を戻す前（T-E.json がある）の T-D は、T-E で替えた先の区分と比べる。戻した後は T-C の区分"""
    need_t_c(tmp_path)
    state = tmp_path / "state"
    (state / "T-E.json").write_text(json.dumps({"case": "T-E", "row": {"day": 5, "service": "精神基本療養費Ⅰ・正看",
                                                                      "to_service": "精神基本療養費Ⅰ・准看"}},
                                               ensure_ascii=False), encoding="utf-8")
    p = ac.parse_args
    d_jun = case_args("T-D", 5, "09:00", "09:35", "201", "202", "psy-jun", "--to-day", "6")
    assert ac.t_c_row_check(p(d_jun), state) == [] and ac.t_c_row_check(p(D_ARGS), state) == ["service"]
    assert ac.t_c_row_check(p(E_ARGS + ["--revert"]), state) == []  # T-E 自身は T-C の区分と比べる
    (state / "T-E.json").replace(state / "T-E.reverted.json")
    assert ac.t_c_row_check(p(D_ARGS), state) == [] and ac.t_c_row_check(p(d_jun), state) == ["service"]


def test_t_e_revert_refuses_to_service_other_than_t_e_state(tmp_path):
    """T-E の戻しは --to-service が T-E.json の替えた先の区分と同じでないと止める"""
    need_t_c(tmp_path)
    state = tmp_path / "state"
    (state / "T-E.json").write_text(json.dumps({"case": "T-E", "row": {"day": 5, "service": "精神基本療養費Ⅰ・正看",
                                                                      "to_service": "精神基本療養費Ⅰ・准看"}},
                                               ensure_ascii=False), encoding="utf-8")
    p = ac.parse_args
    other = case_args("T-E", 5, "09:00", "09:35", "201", "202", "psy-sei", "--to-service", "gen-jun", "--revert")
    assert ac.t_c_row_check(p(other), state) == ["to_service"]
    assert ac.t_c_row_check(p(E_ARGS + ["--revert"]), state) == []
    kpk = FakeKaipoke(a_routes())
    code, steps, _ = run_main(tmp_path, kpk, other + ["--write"], [])
    ab = step(steps, "abort")[0]
    assert code == 2 and (ab["reason"], ab["problems"]) == ("t_c_row_mismatch", ["to_service"]) and kpk.calls == []


def test_csv_day_reads_bare_day_and_full_date():
    """本番の CSV の日付は日だけ（"28"・"3"）。年月つきも読み、ほかの月なら None"""
    assert [ac._csv_day(v, "2026", "12") for v in ("28", "3", "03", "2026/12/28", "12/28", "2026-12-28")] == \
        [28, 3, 3, 28, 28, 28]
    assert [ac._csv_day(v, "2026", "12") for v in ("2026/11/28", "11/28", "", "x")] == [None, None, None, None]


def test_precheck_matches_bare_day_rows_like_production():
    """12/6 の本番の T-A の dry_run：CSV の日付が "28" だけで source_rows:0 になった。日を int にそろえて比べる"""
    row = {"date": "28", "start": "09:30", "end": "10:05", "service": "精神基本療養費Ⅰ・准看",
           "staff1": "staff:4592005", "staff2": ""}
    pre = {"target_rows": [row, {**row, "date": "3"}]}
    a = ac.parse_args(["--case", "T-A", "--user-id", "11801866", "--month", "2026-12", "--day", "28", "--start",
                       "09:30", "--end", "10:05", "--staff1", "4592005", "--staff2", "4465191", "--service", "psy-jun"])
    assert ac.precheck(a, pre) == {"ok": True, "problems": [], "expect": {
        "source_day": 28, "destination_day": None, "start": "09:30", "end": "10:05",
        "service": "精神基本療養費Ⅰ・准看", "staff1": "staff:4592005", "staff2": ""}}
    two = {**row, "date": "30", "staff2": "staff:4465191"}
    d = ac.parse_args(["--case", "T-D", "--user-id", "11801866", "--month", "2026-12", "--day", "30", "--to-day",
                       "31", "--start", "09:30", "--end", "10:05", "--staff1", "4592005", "--staff2", "4465191",
                       "--service", "psy-jun"])
    assert ac.precheck(d, {"target_rows": [two]})["ok"] is True
    assert ac.precheck(d, {"target_rows": [two, {**two, "date": "31"}]})["problems"] == ["destination_has_row"]
    c = ac.parse_args(["--case", "T-C", "--user-id", "11801866", "--month", "2026-12", "--day", "30", "--start",
                       "09:30", "--end", "10:05", "--staff1", "4592005", "--staff2", "4465191", "--service", "psy-jun"])
    assert ac.precheck(c, {"target_rows": [two]})["problems"] == ["destination_has_row"]
