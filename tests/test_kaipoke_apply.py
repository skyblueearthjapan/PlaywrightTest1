# -*- coding: utf-8 -*-
"""lib/kaipoke_apply.py（段階 4：予定の反映 /api/apply）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_kaipoke_apply.py -q
"""

import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
import lib.kaipoke_popup as kp  # noqa: E402
import lib.kaipoke_session as ks  # noqa: E402
from lib.diff_engine import Correction  # noqa: E402
from tests.test_http_probe import APPENDIX_48, FakeKaipoke, FakeResp, UID, YM, _est, edit_json  # noqa: E402
from tests.test_kaipoke_actual import FakeConn, FakeSession, page_html  # noqa: E402

MONTH = "2026-12"
ENTRY = "/bizhnc/monthlyShiftsList"
SEARCH = "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/"
EDIT = "/bizhnc/monthlyShiftAssignPopup/doEditPopup/"
INIT = "/bizhnc/monthlyShiftAssignPopup/doInitPopup/"
CLEAR = "/bizhnc/monthlyShiftAssignPopup/doClearHelper/"
DH = "/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"
VALIDATE = "/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/"
POPULATE = "/bizhnc/commonShiftAssignPopup/populateEstimationEndTime/"
INSURANCE = "/bizhnc/commonShiftAssignPopup/populateInsurance/"
CHANGE_EST = "/bizhnc/commonShiftAssignPopup/changeEstimation/"
REGIS = "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"
REL = "/bizhnc/monthlyShiftsList/ajaxCheckHasRelationHelpers/"
CHK = "/bizhnc/monthlyShiftsList/checkDeleteMonthlyShiftsFromPopup/"
DELL = "/bizhnc/monthlyShiftsList/dellMonthlyShiftsFromPopup/"

ALL_HTTP = {op: "http" for op in ks.APPLY_ENGINE_OPS}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(ks, "ENGINE_CONFIG_PATH", tmp_path / "engine.json")
    monkeypatch.setattr(kap, "is_stop_requested", lambda: False)


# -----------------------------------------------------------------------------
# 作り物のデータ
# -----------------------------------------------------------------------------

# 職員：201 熊澤（看護師・既定 03）／202 高岡（准看護師・既定 07）／203 宇田川（看護師・既定 -999＝12/4 の実地）
HELPERS = [{"value": "-999", "text": "-", "defaultJobDivision": "-999"},
           {"value": "201", "text": "熊澤 妙子", "defaultJobDivision": "03"},
           {"value": "202", "text": "高岡 真由美", "defaultJobDivision": "07"},
           {"value": "203", "text": "宇田川 優莉", "defaultJobDivision": "-999"},
           {"value": "204", "text": "表 に無い人", "defaultJobDivision": "03"}]
NAMES = {h["value"]: h["text"] for h in HELPERS}


def plan_row(id_detail, day, time_, staff=("201",), ins="88"):
    staff_html = "".join(
        f'<tr><td class="job-type"><i class="job-type-icon job-type-03"></i></td>'
        f'<td><a onclick="submitLinkTabHelper({s});" href="#">{NAMES[s]}</a></td></tr>' for s in staff)
    cell = (f'<div class="service-detail-area"><div class="service-name">'
            f'<a onclick="showHNC097807Edit(\'{YM}\', \'{UID}\', \'01\', \'{id_detail}\', \'{day}\', \'{ins}\', '
            f'\'HNC097802\')">精神基本療養費Ⅰ・正看</a></div> {time_} </div>')
    return (f'<tr><td class="tac nowrap"> {day} </td><td class="tac">x</td>'
            f'<td><div class="service-detail-flex-container">{cell}</div></td>'
            f'<td class="staff-list"><table><tbody>{staff_html}</tbody></table></td><td></td></tr>')


def ej(start=(9, 0, 0), end=(9, 3, 5), staff1="201", job="03", day="5", two_person=False, est=("01", "01", "03")):
    j = edit_json(start=start, end=end, staff1=staff1, two_person=two_person, est=est)
    dto = j["monthly"]["lsActDateDto"][0]
    dto["listCareHelper"] = HELPERS
    dto["chargeStaff1JobDivision"] = job
    j["monthly"]["listDay"] = [day]  # 12/4 の実地：doEditPopup の listDay は日だけ
    return j


def dh_echo(monthly_from):
    """doDisplayHelper：送った listDayStr の日の 1 行を返す（担当の候補は HELPERS）"""
    def f(data):
        q = dict(parse_qsl(data or "", keep_blank_values=True))
        m = json.loads(json.dumps(monthly_from))
        m["listDay"] = [q.get("listDayStr")] if q.get("listDayStr") else []
        m["lsActDateDto"][0]["listCareHelper"] = HELPERS
        return {"error": "0", "monthly": m}
    return f


BEFORE = page_html([plan_row("5001", 5, "09:00 ～ 09:35")])


def corr(**kw):
    c = dict(user_name="青栁あい", date_from="5", date_to="5", start_time_from="09:00", start_time_to="09:00",
             end_time_from="09:35", end_time_to="09:35", staff1_from="熊澤妙子", staff1_to="熊澤妙子",
             staff2_from="", staff2_to="", service_type="精神基本療養費Ⅰ・正看", action="edit",
             business_type="医療保険")
    c.update(kw)
    return Correction(**c)


def staff_edit(**kw):
    kw.setdefault("staff1_to", "宇田川優莉")
    return corr(**kw)


def edit_routes(after=None, after_json=None, before=BEFORE, first=None):
    j = first or ej()
    return {
        ENTRY: before, SEARCH: before,
        EDIT: [j, after_json or ej(staff1="203")],
        POPULATE: {"result": {**j["result"], "selectedEndHour": 9, "selectedEndMinute1": 4, "selectedEndMinute2": 5,
                              "oneCompanyPlant": None, "monPlanFlag": True}},
        DH: dh_echo(j["monthly"]),
        VALIDATE: {"msg": [], "focus": []},
        REGIS: after if after is not None else page_html([plan_row("5002", 5, "09:00 ～ 09:35", staff=("203",))],
                                                          token="b" * 40),
    }


def add_routes(before=BEFORE, after=None, new_json=None, validate=None):
    """追加の流れ（http_probe の _add_routes と同じ作り）。担当の候補は HELPERS"""
    copy = ej()
    r0 = {"insuranceDivision": "01", "discount": "01", "oneCompanyPlant": "1", "planAchievementsDivision": None,
          "estimationDtoList": [_est(None, ("-999",)) for _ in range(4)], "servicePlant": "900",
          "servicePlantList": [{"value": "900"}], "insuranceOtherCategoryName": "-999"}
    r1 = dict(copy["result"], estimationDtoList=[_est("-999") for _ in range(3)], selectedStartHour=None,
              selectedStartMinute1=None, selectedStartMinute2=None, selectedEndHour=None, selectedEndMinute1=None,
              selectedEndMinute2=None, planAchievementsDivision=None)

    def change_est(data):
        q = dict(parse_qsl(data or "", keep_blank_values=True))
        assert q["inPopupAmplifierCount"] == ""
        return {"result": dict(r1, estimationDtoList=[_est(q.get(f"inPopupEstimate{i}", "-999")) for i in (1, 2, 3)])}

    def end_time(data):
        q = dict(parse_qsl(data or "", keep_blank_values=True))
        h = int(q["inPopupStartHour"])
        return {"result": dict(r1, estimationDtoList=[_est(v) for v in ("01", "01", "03")], selectedStartHour=h,
                               selectedStartMinute1=0, selectedStartMinute2=0, selectedEndHour=h,
                               selectedEndMinute1=9, selectedEndMinute2=0)}

    helper_monthly = {"listDay": [], "enableJobDivisionDropdown": True,
                      "jobDivisionList": [{"code": "-999"}, {"code": "03"}, {"code": "07"}],
                      "lsActDateDto": [{"chargeStaff1Id": None, "chargeStaff1JobDivision": None, "chargeStaff2Id": None,
                                        "chargeStaff2JobDivision": None, "chargeStaff2AccompanyFlag": False,
                                        "chargeStaff3Id": None, "chargeStaff3JobDivision": None,
                                        "chargeStaff3AccompanyFlag": False, "listCareHelper": HELPERS}]}
    after = after or page_html([plan_row("5001", 5, "09:00 ～ 09:35"),
                                plan_row("5100", 6, "10:00 ～ 10:30", staff=("202",))], token="c" * 40)
    nj = new_json or ej(start=(10, 0, 0), end=(10, 3, 0), staff1="202", job="07", day="6", est=("01", "01", "03"))
    return {
        ENTRY: before, SEARCH: [before],
        EDIT: [nj],
        INIT: {"result": r0, "monthly": {"lsActDateDto": []}},
        INSURANCE: {"result": r1},
        CLEAR: {"monthly": {"lsActDateDto": []}},
        CHANGE_EST: change_est,
        POPULATE: end_time,
        DH: dh_echo(helper_monthly),
        VALIDATE: validate or {"msg": [], "focus": []},
        REGIS: after,
    }


def add_corr(**kw):
    c = dict(action="add", date_from="", date_to="6", start_time_from="", end_time_from="", staff1_from="",
             start_time_to="10:00", end_time_to="10:30", staff1_to="高岡真由美", service_type="基本療養費Ⅰ・准看")
    c.update(kw)
    return corr(**c)


class Recorder:
    """rpa_run の作り物（呼ばれた引数と、そのときの順を残す）"""

    def __init__(self, events=None, result=None, exc=None):
        self.calls, self.events, self.result, self.exc = [], events, result, exc

    def __call__(self, **kw):
        sheet = json.loads(Path(kw["correction_sheet"]).read_text(encoding="utf-8"))
        self.calls.append({**kw, "sheet": sheet})
        if self.events is not None:
            self.events.append("rpa")
        if self.exc:
            raise self.exc
        return self.result if self.result is not None else {
            "success": len(sheet["corrections"]), "failed": 0, "skipped": 0, "warnings": [],
            "details": [{"user": c["user_name"], "date": c["date_from"] or c["date_to"], "action": c["action"],
                         "business_type": c["business_type"], "status": "success"}
                        for c in sheet["corrections"]]}


def write_sheet(tmp_path, cs):
    p = tmp_path / "correction_sheet.json"
    p.write_text(json.dumps({"corrections": [c.__dict__ for c in cs]}, ensure_ascii=False), encoding="utf-8")
    return str(p)


def run(tmp_path, kpk, cs, *, engines=None, dry_run=False, rpa=None, session=None, progress=None):
    sess = session or FakeSession(FakeConn(kpk))
    rpa = rpa or Recorder()
    res = kap.apply_with_engine(rpa, correction_sheet=write_sheet(tmp_path, cs), month=MONTH, headless=True,
                                dry_run=dry_run, progress_callback=progress, log=lambda *_: None,
                                engines=engines or ALL_HTTP, session=sess, sleep=lambda s: None)
    return res, rpa, sess


def sent(kpk, path):
    return [dict(parse_qsl(c[2] or "", keep_blank_values=True)) for c in kpk.calls if c[1] == path]


def paths(kpk):
    return [c[1] for c in kpk.calls]


# -----------------------------------------------------------------------------
# 旗：既定は今のまま
# -----------------------------------------------------------------------------

class Boom:
    def call(self, *a, **k):
        raise AssertionError("rpa のときは接続を使わない")


def test_default_flags_call_run_auto_apply_unchanged(tmp_path):
    got = []
    cb = object()

    def rpa(**kw):
        got.append(kw)
        return {"from": "rpa"}
    sheet = write_sheet(tmp_path, [staff_edit()])
    res = kap.apply_with_engine(rpa, correction_sheet=sheet, month=MONTH, headless=False, dry_run=True, limit=3,
                                action_filter="edit", business_type_filter="医療保険", target_users=["x"],
                                progress_callback=cb, session=Boom())
    assert res == {"from": "rpa", "unknown": 0, "failed_only": 0}  # 返りには結果不明の数だけ足す
    assert got == [dict(correction_sheet=sheet, month=MONTH, headless=False, dry_run=True, limit=3,
                        action_filter="edit", business_type_filter="医療保険", target_users=["x"],
                        progress_callback=cb)]
    assert all(v == "rpa" for k, v in ks.load_engine_config().items() if k.startswith("apply_"))


def test_http_flag_without_matching_rows_calls_rpa_unchanged(tmp_path):
    rpa = Recorder()
    sheet = write_sheet(tmp_path, [staff_edit()])
    kap.apply_with_engine(rpa, correction_sheet=sheet, month=MONTH, headless=True, dry_run=False,
                          engines={"apply_add": "http"}, session=Boom())
    assert len(rpa.calls) == 1 and rpa.calls[0]["correction_sheet"] == sheet and rpa.calls[0]["limit"] is None


def test_apply_flags_are_saved_and_validated():
    ks.save_engine_config({"apply_edit_staff": "http"})
    assert ks.get_engine("apply_edit_staff") == "http" and ks.get_engine("apply_add") == "rpa"
    with pytest.raises(ValueError):
        ks.save_engine_config({"apply": "http"})
    with pytest.raises(ValueError):
        ks.save_engine_config({"apply_delete": "fast"})


# -----------------------------------------------------------------------------
# 振り分け
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("c, want", [
    (staff_edit(), "apply_edit_staff"),
    (corr(start_time_to="09:10", end_time_to="09:45"), "apply_edit_time"),
    (corr(start_time_to="9:10", end_time_to="09:45", staff1_to="宇田川優莉"), "apply_edit_time"),
    (corr(action="delete"), "apply_delete"),
    (add_corr(), "apply_add"),
    (corr(action="date_change", date_to="6"), "apply_date_change"),
    # RPA のまま
    (corr(), None),                                           # 何も変わらない
    (staff_edit(business_type="介護保険"), None),
    (staff_edit(business_type=""), None),
    (staff_edit(business_type="会議"), None),
    (staff_edit(grade_change=True), None),                    # 元の区分（service_type_from）が無い
    (staff_edit(staff2_from="高岡真由美", staff2_to="高岡真由美"), "apply_two_staff"),  # 2 名訪問（段階 6）
    (staff_edit(staff2_to="高岡真由美"), None),                # 2 人目を足す（段階 6 でも RPA）
    (corr(staff1_to="未割当"), None),
    (corr(action="delete", staff1_from=""), None),
    (add_corr(service_type=""), None),
    (add_corr(staff1_to="未割当"), None),
    (corr(action="edit", date_to="6", staff1_to="宇田川優莉"), None),  # 変更で日が変わる
    (corr(action="delete", date_from="x"), None),
])
def test_classify(c, want, monkeypatch):
    # 段階 6 の決まり（12/5 の観察の旗がどれも False のとき）。12/6 から True の旗の振り分けは
    # tests/test_kaipoke_apply_remaining.py の test_repo_default_observed_only_what_attended_tests_proved
    monkeypatch.setattr(kap, "HTTP_OBSERVED", {k: False for k in kap.HTTP_OBSERVED})
    assert kap.classify(c) == want


def test_plan_routes_keeps_whole_user_on_rpa_when_any_row_is_rpa():
    a1 = staff_edit()
    a2 = corr(action="delete", date_from="3", date_to="3")
    b1 = staff_edit(user_name="山田太郎")
    b2 = staff_edit(user_name="山田太郎", business_type="介護保険", date_from="7", date_to="7")
    ev = corr(user_name="", business_type="会議", action="add", staff1_to="熊澤妙子")
    http, rpa = kap.plan_routes([a1, b1, a2, b2, ev], ALL_HTTP)
    assert [(u, [c for c, _ in cs]) for u, cs in http] == [("青栁あい", [a2, a1])]  # 日付→削除・変更の順
    assert rpa == [b1, b2, ev]
    http2, rpa2 = kap.plan_routes([a1, a2], {"apply_edit_staff": "http"})  # 削除の旗が rpa
    assert http2 == [] and rpa2 == [a1, a2]


# -----------------------------------------------------------------------------
# 変更：担当だけ／時刻
# -----------------------------------------------------------------------------

def test_edit_staff_sends_48_fields_with_explicit_job_and_finds_new_row_id(tmp_path):
    kpk = FakeKaipoke(edit_routes())
    res, rpa, _ = run(tmp_path, kpk, [staff_edit()])
    (d,) = res["details"]
    assert (d["status"], d["engine"], d["date"], d["user"], d["action"]) == ("success", "http", "5", "青栁あい", "edit")
    assert res["success"] == 1 and res["failed"] == 0 and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert set(body) == APPENDIX_48 and len(body) == 48
    # 宇田川さんは職員の既定が -999。今の RPA と同じ表（STAFF_QUALIFICATIONS：看護師）で 03 を明示する
    assert body["chargeStaff1Id1"] == "203" and body["chargeStaff1JobDivision1"] == "03"
    assert (body["inPopupStartHour"], body["inPopupEndMinute1"], body["inPopupEndMinute2"]) == ("9", "3", "5")
    assert body["idMonthlyDetails"] == "5001"
    # 書いた後は返りの一覧から新しい番号（5002）の行を開き直して確かめる
    assert [b["idMonthlyDetails"] for b in sent(kpk, EDIT)] == ["5001", "5002"]
    assert POPULATE not in paths(kpk)  # 開始が変わらないので呼ばない


def test_edit_time_calls_populate_and_takes_only_end_fields(tmp_path):
    after = page_html([plan_row("5002", 5, "09:10 ～ 09:45")], token="b" * 40)
    kpk = FakeKaipoke(edit_routes(after=after, after_json=ej(start=(9, 1, 0), end=(9, 4, 5))))
    res, _, _ = run(tmp_path, kpk, [corr(start_time_to="09:10", end_time_to="09:45")])
    assert res["details"][0]["status"] == "success"
    (body,) = sent(kpk, REGIS)
    assert len(body) == 48 and body["chargeStaff1Id1"] == "201" and body["chargeStaff1JobDivision1"] == "03"
    assert [body[k] for k in kp._TIME_FIELDS] == ["9", "1", "0", "9", "4", "5"]
    assert body["inPopupOneCompany"] == "1" and body["inPopupMonPlanFlag"] == "false"  # 終了の 3 欄だけ取り込む
    assert POPULATE in paths(kpk)


def test_edit_dry_run_stops_at_validate(tmp_path):
    kpk = FakeKaipoke(edit_routes())
    res, _, _ = run(tmp_path, kpk, [staff_edit()], dry_run=True)
    assert res["details"][0]["status"] == "success"
    assert paths(kpk)[-1] == VALIDATE and REGIS not in paths(kpk)


def test_edit_two_person_row_found_in_popup_reroutes_user_to_rpa(tmp_path):
    """窓を開いてから 2 名訪問と分かった。その利用者にまだ何も書いていないので、利用者の行を全部 RPA へ回す"""
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5002", 6, "09:00 ～ 09:35")])
    kpk = FakeKaipoke(edit_routes(before=before, first=ej(two_person=True)))
    first = staff_edit(date_from="4", date_to="4")  # 先の行は entry_not_found（書いていない）
    second = staff_edit()
    other = staff_edit(user_name="山田太郎", business_type="介護保険")
    res, rpa, _ = run(tmp_path, kpk, [first, second, other])
    assert REGIS not in paths(kpk)
    (call,) = rpa.calls
    assert [(c["user_name"], c["date_from"]) for c in call["sheet"]["corrections"]] == [
        ("青栁あい", "4"), ("青栁あい", "5"), ("山田太郎", "5")]
    d = res["details"]
    assert [x["engine"] for x in d] == ["rpa"] * 3 and [x["status"] for x in d] == ["success"] * 3
    assert d[0]["message"].startswith("rerouted_to_rpa: two_person_row") and "message" not in d[2]
    assert (res["success"], res["failed"], res["skipped"], res["engine"]) == (3, 0, 0, "http+rpa")


def test_unsupported_after_write_for_same_user_fails_the_row(tmp_path):
    """同じ利用者にもう書いたあとで対象外と分かったら、その行は failed（http_not_supported）"""
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5003", 6, "09:00 ～ 09:35")])
    after = page_html([plan_row("5002", 5, "09:00 ～ 09:35", staff=("203",)), plan_row("5003", 6, "09:00 ～ 09:35")],
                      token="b" * 40)
    r = edit_routes(before=before, after=after)
    r[EDIT] = [ej(), ej(staff1="203"), ej(two_person=True, day="6")]
    kpk = FakeKaipoke(r)
    res, rpa, _ = run(tmp_path, kpk, [staff_edit(), staff_edit(date_from="6", date_to="6")])
    d = res["details"]
    assert [(x["status"], x["engine"]) for x in d] == [("success", "http"), ("failed", "http")]
    assert d[1]["reason"] == "register_failed" and d[1]["message"].startswith("http_not_supported: two_person_row")
    assert len(sent(kpk, REGIS)) == 1 and not rpa.calls


def test_psychiatric_30min_body_change_on_edit_is_rerouted(tmp_path):
    """時刻の変更で精神の 30 分の境をまたぎ、本文に inPopupEstimationTimeDivision が増える → RPA へ回す"""
    j = ej(est=("02", "01", "01"))
    kpk = FakeKaipoke(edit_routes(first=j))
    res, rpa, _ = run(tmp_path, kpk, [corr(start_time_to="09:00", end_time_to="09:30")])
    assert REGIS not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: body_changed_outside_edit")
    assert "inPopupEstimationTimeDivision" in res["details"][0]["message"]


def test_psychiatric_30min_add_and_date_change_stay_on_rpa(monkeypatch):
    psy = dict(service_type="精神基本療養費Ⅰ・正看", start_time_to="10:00", end_time_to="10:30")
    assert kap.classify(add_corr(**psy)) is None
    assert kap.classify(add_corr(**dict(psy, end_time_to="10:40"))) == "apply_add"
    assert kap.classify(add_corr(service_type="基本療養費Ⅰ・正看", start_time_to="10:00", end_time_to="10:30")) \
        == "apply_add"
    assert kap.classify(corr(action="date_change", date_to="6", end_time_to="09:30")) is None
    # 元の行を足し直すときに 30 分になる日の変更も RPA
    assert kap.classify(corr(action="date_change", date_to="6", end_time_from="09:30")) is None
    # 実地で確かめただけでは送らない（値が決まっていない）。両方そろうと H の旗が要る行になる
    monkeypatch.setitem(kap.HTTP_OBSERVED, "psychiatric_30min", True)
    assert kap.classify(add_corr(**psy)) is None
    monkeypatch.setattr(kap, "PSYCHIATRIC_30MIN_DIVISION", "01")
    assert kap.route(add_corr(**psy)) == ("apply_add", ("apply_add", "apply_psychiatric_30min"))


def test_job_division_field_missing_is_not_sent(tmp_path, monkeypatch):
    """担当を替えるのに本文に chargeStaff1JobDivision1 が無ければ送らない"""
    real = kp.staff_fields
    monkeypatch.setattr(kp, "staff_fields",
                        lambda *a, **k: [(n, v) for n, v in real(*a, **k) if n != "chargeStaff1JobDivision1"])
    kpk = FakeKaipoke(edit_routes())
    res, _, _ = run(tmp_path, kpk, [staff_edit()])
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("failed", "register_failed", "job_division_field_missing")
    kpk = FakeKaipoke(add_routes())
    res, _, _ = run(tmp_path, kpk, [add_corr()])
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("failed", "register_failed", "job_division_field_missing")
    assert REGIS not in paths(kpk)


def test_edit_staff_not_in_list_and_job_mismatch_and_unset(tmp_path, monkeypatch):
    kpk = FakeKaipoke(edit_routes())
    res, _, _ = run(tmp_path, kpk, [staff_edit(staff1_to="知らない人")])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "staff_not_found")
    # 表（看護師＝03）と職員の既定（07）が違えば止める
    monkeypatch.setitem(__import__("commands.auto_apply", fromlist=["x"]).STAFF_QUALIFICATIONS, "高岡真由美", "看護師")
    kpk = FakeKaipoke(edit_routes())
    res, _, _ = run(tmp_path, kpk, [staff_edit(staff1_to="高岡真由美")])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "register_failed") and "job_division_mismatch" in d["message"]
    # 表に無く、既定も無い（-999）職員は送らない（職種を空・-999 のまま登録しない）
    helpers = [dict(h, defaultJobDivision="-999") if h["value"] == "204" else h for h in HELPERS]
    monkeypatch.setattr(sys.modules[__name__], "HELPERS", helpers)
    kpk = FakeKaipoke(edit_routes())
    res, _, _ = run(tmp_path, kpk, [staff_edit(staff1_to="表に無い人")])
    assert "job_division_unset" in res["details"][0]["message"]
    assert REGIS not in paths(kpk)


def test_job_division_from_default_when_not_in_table():
    m = {"jobDivisionList": [{"code": "03", "name": "看護師"}, {"code": "07", "name": "准看護師"}]}
    assert kap.resolve_job(m, {"defaultJobDivision": "03"}, "表に無い人") == "03"
    assert kap.resolve_job(m, {"defaultJobDivision": "-999"}, "宇田川優莉") == "03"
    assert kap.resolve_job({"jobDivisionList": [{"code": "07"}]}, {"defaultJobDivision": "07"}, "高岡真由美") == "07"


def test_edit_already_applied_is_skipped(tmp_path):
    before = page_html([plan_row("5002", 5, "09:00 ～ 09:35", staff=("203",))])
    kpk = FakeKaipoke(edit_routes(before=before))
    res, _, _ = run(tmp_path, kpk, [staff_edit()])
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("skipped", "", "already_applied")
    assert res["skipped"] == 1 and EDIT not in paths(kpk)


def test_edit_entry_not_found_and_ambiguous(tmp_path):
    kpk = FakeKaipoke(edit_routes(before=page_html([plan_row("5001", 5, "10:00 ～ 10:35")])))
    res, _, _ = run(tmp_path, kpk, [staff_edit()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "entry_not_found")
    two = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5003", 5, "09:00 ～ 09:35")])
    kpk = FakeKaipoke(edit_routes(before=two))
    res, _, _ = run(tmp_path, kpk, [staff_edit()])
    d = res["details"][0]
    assert (d["reason"], d["message"]) == ("entry_not_found", "ambiguous_entry") and EDIT not in paths(kpk)


def test_user_not_found_is_skipped_like_rpa(tmp_path):
    kpk = FakeKaipoke(edit_routes())
    res, _, _ = run(tmp_path, kpk, [staff_edit(user_name="居ない人")])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("skipped", "user_not_found")
    assert (res["failed"], res["skipped"]) == (0, 1)


# -----------------------------------------------------------------------------
# 送った後の失敗：error・流し直さない・残りを送らない
# -----------------------------------------------------------------------------

def test_write_then_verify_failure_is_error_and_skips_only_the_same_user(tmp_path):
    """確かめの違い（接続の仕事は終わっている）：その利用者の残りは送らない（順を保つ）が、ほかの利用者は
    続けて送り、RPA の分も送る（12/5：「1 件の失敗で残りが飛ぶ」の手当て）"""
    r = edit_routes()
    r[REGIS] = [BEFORE, page_html([plan_row("5002", 5, "09:00 ～ 09:35", staff=("203",))], token="b" * 40)]
    r[EDIT] = [ej(), ej(), ej(staff1="203")]  # 1 人目：登録の返りに新しい姿の行が無い

    def other(h):  # 2 人目の利用者（内部 ID 1002）の一覧
        return h.replace(f"'{UID}'", "'1002'").replace(f'class="userId" value="{UID}"', 'class="userId" value="1002"')
    r[SEARCH] = lambda data: other(BEFORE) if "1002" in (data or "") else BEFORE
    r[REGIS][1] = other(r[REGIS][1])
    kpk = FakeKaipoke(r)
    cs = [staff_edit(), corr(action="delete", date_from="9", date_to="9"),
          staff_edit(user_name="山田太郎"), staff_edit(user_name="佐藤花子", business_type="介護保険")]
    res, rpa, _ = run(tmp_path, kpk, cs)
    d = res["details"]
    assert (d[0]["status"], d[0]["reason"]) == ("error", "register_failed")
    assert d[0]["message"].startswith("verify_failed:new_row_not_unique")
    assert [x["action"] for x in d] == ["edit", "delete", "edit", "edit"]
    assert d[0]["date"] == "5" and d[1]["date"] == "9"  # 利用者の中は日付の順
    assert (d[1]["status"], d[1]["reason"]) == ("skipped", "not_attempted_page_broken")  # 同じ利用者の残り
    assert (d[2]["user"], d[2]["status"], d[2]["engine"]) == ("山田太郎", "success", "http")  # ほかの方は続ける
    assert (d[3]["engine"], d[3]["status"], d[3]["user"]) == ("rpa", "success", "佐藤花子")
    (call,) = rpa.calls
    assert [c["user_name"] for c in call["sheet"]["corrections"]] == ["佐藤花子"]
    assert len(sent(kpk, REGIS)) == 2  # 書いたか分からない行は流し直さない
    assert "stopped" not in res and "stop_reason" not in res
    assert (res["success"], res["failed"], res["skipped"]) == (2, 2, 0)  # 送らなかった行も失敗に数える
    # failed は今までどおり error も含む。unknown（書けたか分からない）と failed_only（本当の失敗）を別に返す
    assert (res["unknown"], res["failed_only"]) == (1, 1)  # 送らなかった行は failed_only に入る


def test_exception_after_write_is_error(tmp_path):
    r = edit_routes()

    def boom(data):
        raise RuntimeError("timeout after send")
    r[REGIS] = boom
    res, _, _ = run(tmp_path, FakeKaipoke(r), [staff_edit()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "register_failed") and "RuntimeError" in d["message"]


def test_session_expired_after_send_message(tmp_path):
    r = edit_routes(after='<html><input id="form:corporation_id"></html>')
    res, _, _ = run(tmp_path, FakeKaipoke(r), [staff_edit()])
    d = res["details"][0]
    assert d["status"] == "error" and d["message"].startswith("session_expired_after_send")


def test_call_timeout_is_unknown_and_stops(tmp_path):
    class Slow(FakeSession):
        def call(self, fn, timeout=None):
            self.calls += 1
            if self.calls == 1:
                return fn(self.conn)  # 利用者の一覧
            raise ks.ConnectorError("call_timeout", "300s")
    kpk = FakeKaipoke(edit_routes())
    res, rpa, _ = run(tmp_path, kpk, [staff_edit(), staff_edit(user_name="山田太郎", business_type="介護保険")],
                      session=Slow(FakeConn(kpk)))
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("error", "register_failed")
    # 理由のコードは変えず、途中まで書いたかもしれないことを人が読む文で添える
    # 確かめるお願いは 1 回だけ（UNKNOWN_ADVICE を重ねない）・編集の行でも verify_failed を頭に付けない
    assert res["details"][0]["message"] == f"call_timeout: {ks.WRITE_UNKNOWN_MSG}"
    # 時間切れは接続がまだ書いているかもしれないので、RPA の分も送らない
    assert res["details"][1]["reason"] == "not_attempted_page_broken" and not rpa.calls


def test_transport_failures_twice_stop(tmp_path):
    r = edit_routes(before=page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5002", 6, "09:00 ～ 09:35"),
                                      plan_row("5003", 7, "09:00 ～ 09:35")]))
    r[EDIT] = FakeResp("", status=500)
    cs = [staff_edit(), staff_edit(date_from="6", date_to="6"), staff_edit(date_from="7", date_to="7")]
    res, _, _ = run(tmp_path, FakeKaipoke(r), cs)
    assert [(x["status"], x["reason"]) for x in res["details"]] == [
        ("failed", "register_failed"), ("failed", "register_failed"), ("skipped", "not_attempted_page_broken")]
    assert res["stop_reason"] == "page_broken"


def _two_users(r):
    """2 人目の利用者（内部 ID 1002・山田太郎）の一覧も返す。返りは (r, 2 人目の一覧に変える関数)"""
    def other(h):
        return h.replace(f"'{UID}'", "'1002'").replace(f'class="userId" value="{UID}"', 'class="userId" value="1002"')
    r[SEARCH] = lambda data: other(BEFORE) if "1002" in (data or "") else BEFORE
    return r, other


def test_exception_after_send_counts_as_transport_failure_and_stops(tmp_path):
    """12/5 レビュー M1：送った後の例外（通信が切れた）で書いたか分からない行は、通信の失敗にも数える。
    次の利用者で通信の失敗が続けば止め、RPA の分も送らない（間に挟まった「分からない」で数を戻さない）"""
    r, _ = _two_users(edit_routes())
    edits = [ej()]
    r[EDIT] = lambda data: edits.pop(0) if edits else FakeResp("", status=500)

    def boom(data):
        raise RuntimeError("connection reset after send")
    r[REGIS] = boom
    kpk = FakeKaipoke(r)
    cs = [staff_edit(), staff_edit(user_name="山田太郎"), staff_edit(user_name="佐藤花子", business_type="介護保険")]
    res, rpa, _ = run(tmp_path, kpk, cs)
    d = res["details"]
    assert [(x["status"], x["reason"]) for x in d] == [
        ("error", "register_failed"), ("failed", "register_failed"), ("skipped", "not_attempted_page_broken")]
    assert d[2]["engine"] == "rpa" and not rpa.calls
    assert res["stop_reason"] == "page_broken" and len(sent(kpk, REGIS)) == 1


def test_two_unknown_rows_in_one_run_stop_everything(tmp_path):
    """12/5 レビュー M1：確かめの違いの「書いたか分からない」が 1 回のジョブで 2 件になったら、
    http の残りも RPA の分も送らない（stop_reason: write_unverified）。1 件だけなら続ける
    （test_write_then_verify_failure_is_error_and_skips_only_the_same_user）"""
    r, other = _two_users(edit_routes())
    r[EDIT] = lambda data: ej()
    r[REGIS] = [BEFORE, other(BEFORE)]  # どちらの利用者も、登録の返りに新しい姿の行が無い
    kpk = FakeKaipoke(r)
    cs = [staff_edit(), staff_edit(user_name="山田太郎"), staff_edit(user_name="佐藤花子", business_type="介護保険")]
    res, rpa, _ = run(tmp_path, kpk, cs)
    d = res["details"]
    assert [(x["status"], x["reason"]) for x in d] == [
        ("error", "register_failed"), ("error", "register_failed"), ("skipped", "not_attempted_page_broken")]
    assert not rpa.calls and res["stopped"] and res["stop_reason"] == "write_unverified"
    assert len(sent(kpk, REGIS)) == 2
    # 送らなかった行は、実行中の数でも返りでも失敗に数える（らく助の終わった後の数とそろえる）
    assert (res["failed"], res["skipped"], res["unknown"], res["failed_only"]) == (3, 0, 2, 1)


def test_stop_request_leaves_rest_out_and_skips_rpa(tmp_path, monkeypatch):
    flags = iter([False, False, True])
    monkeypatch.setattr(kap, "is_stop_requested", lambda: next(flags, True))
    kpk = FakeKaipoke(edit_routes())
    res, rpa, _ = run(tmp_path, kpk, [staff_edit(), staff_edit(date_from="6", date_to="6"),
                                      staff_edit(user_name="山田太郎", business_type="介護保険")])
    assert len(res["details"]) == 1 and res["stopped"] and not rpa.calls


def test_stop_request_during_last_http_row_does_not_start_rpa(tmp_path, monkeypatch):
    """最後の http の行の間に止める合図。run_auto_apply は始めに合図を消すので、呼ぶ前に見て呼ばない"""
    flags = iter([False, False])
    monkeypatch.setattr(kap, "is_stop_requested", lambda: next(flags, True))
    kpk = FakeKaipoke(edit_routes())
    res, rpa, _ = run(tmp_path, kpk, [staff_edit(), staff_edit(user_name="山田太郎", business_type="介護保険")])
    assert [(d["status"], d["engine"]) for d in res["details"]] == [("success", "http")]
    assert res["stopped"] and "stop_reason" not in res and not rpa.calls


# -----------------------------------------------------------------------------
# 追加・削除
# -----------------------------------------------------------------------------

def test_add_builds_50_fields_with_service_type_and_explicit_job(tmp_path):
    kpk = FakeKaipoke(add_routes())
    res, _, _ = run(tmp_path, kpk, [add_corr()])
    d = res["details"][0]
    assert (d["status"], d["date"], d["action"]) == ("success", "6", "add")
    (body,) = sent(kpk, REGIS)
    assert set(body) == APPENDIX_48 | {"inPopupDiscount", "inPopupPlanAchievementsDivision"} and len(body) == 50
    assert body["inPopupPopupMode"] == "add" and body["idMonthlyDetails"] == "0" and body["listDayStr"] == "2026/12/06"
    # 区分は service_type（一般・准看）から：今の RPA の resolve_medical_selects と同じ
    assert (body["inPopupEstimate1"], body["inPopupEstimate2"], body["inPopupEstimate3"]) == ("01", "01", "03")
    assert body["chargeStaff1Id1"] == "202" and body["chargeStaff1JobDivision1"] == "07"
    assert (body["inPopupEndHour"], body["inPopupEndMinute1"], body["inPopupEndMinute2"]) == ("10", "3", "0")
    assert body["chargeStaff2Id1"] == "-999"
    names = [p.rsplit("/", 2)[-2] for p in paths(kpk)]
    assert names[names.index("doInitPopup"):] == [
        "doInitPopup", "populateInsurance", "doClearHelper", "changeEstimation", "changeEstimation",
        "changeEstimation", "populateEstimationEndTime", "doDisplayHelper", "validateMonthlyService",
        "regisMonthlyShiftsFromPopup", "doEditPopup"]


def test_add_dry_run_stops_at_validate_and_unknown_service_is_not_sent(tmp_path):
    kpk = FakeKaipoke(add_routes())
    res, _, _ = run(tmp_path, kpk, [add_corr()], dry_run=True)
    assert res["details"][0]["status"] == "success" and paths(kpk)[-1] == VALIDATE
    kpk = FakeKaipoke(add_routes())
    res, _, _ = run(tmp_path, kpk, [add_corr(service_type="精神基本療養費Ⅱ・正看", end_time_to="10:40")])
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("failed", "register_failed", "service_type_unknown")
    assert INIT not in paths(kpk)


def test_add_validate_rejected_and_write_unknown(tmp_path):
    kpk = FakeKaipoke(add_routes(validate={"msg": ["時刻を入れてください"], "focus": []}))
    res, _, _ = run(tmp_path, kpk, [add_corr()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "register_failed") and "validate_rejected" in d["message"]
    kpk = FakeKaipoke(add_routes(after=BEFORE))  # 足した行が返りに無い
    res, _, _ = run(tmp_path, kpk, [add_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("error", "add_may_have_registered")


def del_routes(after=None, chk=None):
    return {ENTRY: BEFORE, SEARCH: [BEFORE], EDIT: [ej()], REL: {"result": 0, "message": ""},
            CHK: chk or {"result": False, "msg": []},
            DELL: after if after is not None else page_html([], token="d" * 40)}


def test_delete_flow_dry_run_and_commit(tmp_path):
    kpk = FakeKaipoke(del_routes())
    res, _, _ = run(tmp_path, kpk, [corr(action="delete")], dry_run=True)
    assert res["details"][0]["status"] == "success" and paths(kpk)[-1] == CHK and DELL not in paths(kpk)
    kpk = FakeKaipoke(del_routes())
    res, _, _ = run(tmp_path, kpk, [corr(action="delete")])
    assert res["details"][0]["status"] == "success"
    assert sent(kpk, REL) == [{"idMonthlyDetails": "5001", "daySelected": "5"}]
    assert len(sent(kpk, DELL)) == 1 and sent(kpk, DELL)[0]["idMonthlyDetails"] == "5001"


def test_delete_rejected_and_not_verified(tmp_path):
    kpk = FakeKaipoke(del_routes(chk={"result": True, "msg": ["x"]}))
    res, _, _ = run(tmp_path, kpk, [corr(action="delete")])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "delete_not_accepted")
    kpk = FakeKaipoke(del_routes(after=BEFORE))  # 消した後も行が残っている
    res, _, _ = run(tmp_path, kpk, [corr(action="delete")])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("error", "delete_not_verified")


# -----------------------------------------------------------------------------
# 日の変更（足して消す）
# -----------------------------------------------------------------------------

AFTER_ADD = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5100", 6, "09:00 ～ 09:35")], token="c" * 40)
AFTER_DEL = page_html([plan_row("5100", 6, "09:00 ～ 09:35")], token="d" * 40)


def dc_corr(**kw):
    return corr(action="date_change", date_to="6", **kw)


def dc_routes(**over):
    r = add_routes(after=AFTER_ADD, new_json=ej(staff1="201", day="6", est=("02", "01", "01")))
    r[SEARCH] = [BEFORE, BEFORE, AFTER_ADD]  # はじめの BEFORE は足す前の確かめ
    r[EDIT] = [ej()] + r[EDIT] + [ej()]  # はじめの ej() は、足す前の元の行の確かめ（書き込みなし）
    r.update({REL: {"result": 0}, CHK: {"result": False, "msg": []}, DELL: AFTER_DEL})
    r.update(over)
    return r


def test_date_change_adds_then_deletes(tmp_path):
    kpk = FakeKaipoke(dc_routes())
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    d = res["details"][0]
    assert (d["status"], d["action"], d["date"]) == ("success", "date_change", "5")
    p = paths(kpk)
    assert p.index(REGIS) < p.index(DELL) and p.count(REGIS) == 1 and p.count(DELL) == 1
    assert sent(kpk, REGIS)[0]["listDayStr"] == "2026/12/06" and sent(kpk, DELL)[0]["idMonthlyDetails"] == "5001"


def test_date_change_add_failed_deletes_nothing(tmp_path):
    kpk = FakeKaipoke(dc_routes(**{VALIDATE: {"msg": ["NG"]}}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "add_failed_nothing_deleted")
    assert REGIS not in paths(kpk) and DELL not in paths(kpk)


def test_date_change_add_unknown_does_not_delete(tmp_path):
    kpk = FakeKaipoke(dc_routes(**{REGIS: BEFORE}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("error", "add_may_have_registered")
    assert DELL not in paths(kpk) and "stop_reason" not in res


def test_date_change_delete_failed_after_add_is_duplicate(tmp_path):
    # 足す前の確かめで削除が断られる → 何も足さない
    kpk = FakeKaipoke(dc_routes(**{CHK: {"result": True, "msg": ["x"]}}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "add_failed_nothing_deleted")
    assert REGIS not in paths(kpk) and DELL not in paths(kpk)
    # 確かめは通ったが、足した後の削除で断られる → 新旧 2 行（人が見る）
    kpk = FakeKaipoke(dc_routes(**{CHK: [{"result": False, "msg": []}, {"result": True, "msg": ["x"]}]}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "old_row_remains_duplicate")
    assert DELL not in paths(kpk)
    two_old = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5009", 5, "09:00 ～ 09:35"),
                         plan_row("5100", 6, "09:00 ～ 09:35")], token="c" * 40)
    # 元の行が 2 行に当たる → 足す前の確かめで止める（何も書かない）
    two = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5009", 5, "09:00 ～ 09:35")])
    kpk = FakeKaipoke(dc_routes(**{SEARCH: [two, two, two_old]}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert res["details"][0]["reason"] == "add_failed_nothing_deleted"
    assert REGIS not in paths(kpk) and DELL not in paths(kpk)


def test_date_change_delete_unknown_is_error(tmp_path):
    kpk = FakeKaipoke(dc_routes(**{DELL: AFTER_ADD}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("error", "delete_not_verified")


def test_date_change_already_applied(tmp_path):
    kpk = FakeKaipoke(dc_routes(**{SEARCH: [AFTER_DEL, AFTER_DEL, AFTER_DEL]}))
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["message"]) == ("skipped", "already_applied")
    kpk = FakeKaipoke(dc_routes(**{SEARCH: [AFTER_ADD, AFTER_ADD, AFTER_ADD]}))  # 新旧とも残っている
    res, _, _ = run(tmp_path, kpk, [dc_corr()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("failed", "old_row_remains_duplicate")
    assert REGIS not in paths(kpk) and DELL not in paths(kpk)


def test_same_key_move_deletes_first_and_rolls_back(tmp_path):
    """キーが同じ（日・開始が同じ）ときは「消す → 足す → だめなら元を足し直す」"""
    restored = page_html([plan_row("5200", 5, "09:00 ～ 09:35")], token="e" * 40)
    r = add_routes(after=restored, new_json=ej(est=("02", "01", "01")),
                   validate=None)
    r[SEARCH] = [BEFORE, page_html([], token="d" * 40), page_html([], token="d" * 40)]
    r[EDIT] = [ej()] + r[EDIT]
    r[VALIDATE] = [{"msg": ["NG"]}, {"msg": []}]  # 足す段は断られ、元を足し直す段は通る
    r.update({REL: {"result": 0}, CHK: {"result": False, "msg": []}, DELL: page_html([], token="d" * 40)})
    c = corr(action="date_change", end_time_to="09:50")
    kpk = FakeKaipoke(r)
    job = kap.ka._Job(FakeSession(FakeConn(kpk)), lambda s: None, time.monotonic)
    job.t = kap.ApplyTransport(sleep=lambda s: None)
    d, sig = kap.move(job, YM, UID, "青栁あい", c, False)
    assert (d["status"], d["reason"]) == ("failed", "add_failed_rolled_back") and sig is None
    p = paths(kpk)
    assert p.index(DELL) < p.index(REGIS) and p.count(REGIS) == 1
    assert (sent(kpk, REGIS)[0]["inPopupEndMinute1"], sent(kpk, REGIS)[0]["inPopupEndMinute2"]) == ("3", "5")
    # 足し直しも断られたら add_failed_row_lost
    r2 = dict(r, **{SEARCH: [BEFORE, page_html([]), page_html([])], EDIT: [ej()], VALIDATE: {"msg": ["NG"]}})
    kpk2 = FakeKaipoke(r2)
    job2 = kap.ka._Job(FakeSession(FakeConn(kpk2)), lambda s: None, time.monotonic)
    job2.t = kap.ApplyTransport(sleep=lambda s: None)
    d2, _ = kap.move(job2, YM, UID, "青栁あい", c, False)
    assert (d2["status"], d2["reason"]) == ("failed", "add_failed_row_lost") and REGIS not in paths(kpk2)


# -----------------------------------------------------------------------------
# 同じジョブで http と RPA を混ぜる
# -----------------------------------------------------------------------------

def test_mixed_job_runs_http_first_then_rpa_once_with_only_rpa_rows(tmp_path):
    events = []

    class Sess(FakeSession):
        def call(self, fn, timeout=None):
            events.append("http")
            return super().call(fn, timeout)
    kpk = FakeKaipoke(edit_routes())
    care = staff_edit(user_name="山田太郎", business_type="介護保険")
    two = staff_edit(user_name="佐藤花子", staff2_from="高岡真由美", staff2_to="高岡真由美")
    unassigned = corr(user_name="佐藤花子", action="add", date_to="8", staff1_to="未割当")
    ev = corr(user_name="", business_type="会議", action="add", date_to="9", staff1_to="熊澤妙子", remarks="会議")
    rpa = Recorder(events=events, result={
        "success": 4, "failed": 0, "skipped": 0, "warnings": [{"type": "unassigned_staff"}], "stopped": False,
        "details": [{"user": "山田太郎", "date": "5", "action": "edit", "business_type": "介護保険",
                     "status": "success"},
                    {"user": "佐藤花子", "date": "5", "action": "edit", "business_type": "医療保険",
                     "status": "success"},
                    {"user": "佐藤花子", "date": "5", "action": "add", "business_type": "医療保険",
                     "status": "success"},
                    {"staff": "熊澤妙子", "date": "9", "action": "event_add", "business_type": "会議",
                     "status": "success"}]})
    prog = []
    res, _, _ = run(tmp_path, kpk, [care, staff_edit(), two, unassigned, ev],
                    session=Sess(FakeConn(kpk)), rpa=rpa, progress=prog.append)
    assert events[-1] == "rpa" and "rpa" not in events[:-1] and events.count("rpa") == 1
    (call,) = rpa.calls
    assert [c["user_name"] for c in call["sheet"]["corrections"]] == ["山田太郎", "佐藤花子", "佐藤花子", ""]
    assert call.get("limit") is None and call.get("action_filter") is None and call["dry_run"] is False
    assert [d["engine"] for d in res["details"]] == ["http", "rpa", "rpa", "rpa", "rpa"]
    assert (res["success"], res["total"], res["schedule_total"], res["event_total"]) == (5, 5, 4, 1)
    assert res["warnings"] == [{"type": "unassigned_staff"}] and res["engine"] == "http+rpa"
    assert prog[-1]["processed"] >= 1 and prog[-1]["total"] == 5


def test_mixed_job_rpa_exception_marks_rpa_rows_error(tmp_path):
    """RPA の分が例外で止まった：送った行は全部 error（要目視）で数える（らく助が通知する）"""
    kpk = FakeKaipoke(edit_routes())
    ev = corr(user_name="", business_type="会議", action="add", date_to="9", staff1_to="熊澤妙子")
    cs = [staff_edit(), staff_edit(user_name="山田太郎", business_type="介護保険"),
          corr(user_name="山田太郎", business_type="介護保険", action="delete", date_from="7", date_to="7"),
          corr(user_name="山田太郎", business_type="介護保険", action="add", date_from="", date_to="8"),
          corr(user_name="山田太郎", business_type="介護保険", action="date_change", date_to="9"), ev]
    res, _, _ = run(tmp_path, kpk, cs, rpa=Recorder(exc=RuntimeError("login failed")))
    d = res["details"]
    assert [x["status"] for x in d] == ["success"] + ["error"] * 5
    assert [x["reason"] for x in d[1:]] == ["register_failed", "delete_not_verified", "add_may_have_registered",
                                           "add_may_have_registered", "add_may_have_registered"]
    assert all(x["message"] == "rpa_part_failed: RuntimeError; 要目視" and x["engine"] == "rpa" for x in d[1:])
    assert (d[5]["action"], d[5]["staff"]) == ("event_add", "熊澤妙子")
    assert (res["success"], res["failed"]) == (1, 5)
    assert (res["unknown"], res["failed_only"]) == (5, 0)
    assert res["rpa_error"] == "login failed" and res["warnings"][0]["type"] == "rpa_error"


def test_mixed_job_rpa_result_missing_rows_are_error(tmp_path):
    kpk = FakeKaipoke(edit_routes())
    rpa = Recorder(result={"success": 1, "failed": 0, "skipped": 0, "warnings": [], "details": [
        {"user": "山田太郎", "date": "5", "action": "edit", "business_type": "介護保険", "status": "success"}]})
    cs = [staff_edit(), staff_edit(user_name="山田太郎", business_type="介護保険"),
          corr(user_name="山田太郎", business_type="介護保険", action="delete", date_from="7", date_to="7")]
    res, _, _ = run(tmp_path, kpk, cs, rpa=rpa)
    d = res["details"]
    assert [(x["status"], x.get("reason")) for x in d] == [
        ("success", None), ("success", None), ("error", "delete_not_verified")]
    assert d[2]["message"] == "rpa_part_failed: not_in_result; 要目視" and (res["success"], res["failed"]) == (2, 1)
    # 止める合図で RPA が止まったとき（stopped・stop_reason なし）は、今の RPA と同じく残りを載せない
    kpk = FakeKaipoke(edit_routes())
    rpa = Recorder(result={"success": 0, "failed": 0, "skipped": 0, "warnings": [], "details": [], "stopped": True})
    res, _, _ = run(tmp_path, kpk, cs, rpa=rpa)
    assert [x["engine"] for x in res["details"]] == ["http"] and res["failed"] == 0


def test_progress_and_result_count_unknown_rows_separately(tmp_path):
    """進み具合と返りに unknown（status=error の行の数）を載せる。RPA の返りの error 行も数える"""
    kpk = FakeKaipoke(edit_routes())
    rpa = Recorder(result={"success": 0, "failed": 2, "skipped": 0, "warnings": [], "details": [
        {"user": "山田太郎", "date": "5", "action": "edit", "business_type": "介護保険", "status": "error",
         "reason": "Timeout"},
        {"user": "山田太郎", "date": "7", "action": "delete", "business_type": "介護保険", "status": "failed",
         "reason": "entry_not_found"}]})
    cs = [staff_edit(), staff_edit(user_name="山田太郎", business_type="介護保険"),
          corr(user_name="山田太郎", business_type="介護保険", action="delete", date_from="7", date_to="7")]
    prog = []
    res, _, _ = run(tmp_path, kpk, cs, rpa=rpa, progress=prog.append)
    assert (res["success"], res["failed"], res["unknown"], res["failed_only"]) == (1, 2, 1, 1)
    assert prog and all("unknown" in p for p in prog) and prog[0]["unknown"] == 0


def test_rpa_only_result_gets_unknown_counts(tmp_path):
    """旗が全部 rpa のときも、返りに unknown と failed_only を付ける（failed は変えない）"""
    rpa = Recorder(result={"success": 1, "failed": 2, "skipped": 0, "warnings": [], "details": [
        {"user": "A", "status": "success"}, {"user": "B", "status": "error"}, {"user": "C", "status": "failed"}]})
    res = kap.apply_with_engine(rpa, correction_sheet=write_sheet(tmp_path, [staff_edit()]), month=MONTH,
                                headless=True, dry_run=False, log=lambda *_: None, engines={})
    assert (res["failed"], res["unknown"], res["failed_only"]) == (2, 1, 1)


def test_filters_are_applied_before_routing(tmp_path):
    kpk = FakeKaipoke(edit_routes())
    rpa = Recorder()
    sess = FakeSession(FakeConn(kpk))
    sheet = write_sheet(tmp_path, [staff_edit(), staff_edit(user_name="山田太郎", business_type="介護保険"),
                                   corr(action="delete", user_name="佐藤花子")])
    res = kap.apply_with_engine(rpa, correction_sheet=sheet, month=MONTH, headless=True, dry_run=True,
                                action_filter="edit", engines=ALL_HTTP, session=sess, log=lambda *_: None,
                                sleep=lambda s: None)
    assert res["total"] == 2 and [c["user_name"] for c in rpa.calls[0]["sheet"]["corrections"]] == ["山田太郎"]


# -----------------------------------------------------------------------------
# 口（api_server の /api/apply）
# -----------------------------------------------------------------------------

def test_api_apply_route_dispatches_through_engine(tmp_path, monkeypatch):
    import api_server
    monkeypatch.chdir(tmp_path)
    got = []

    def fake_rpa(**kw):
        got.append(kw)
        return {"success": 0, "failed": 0, "skipped": 0, "details": [], "warnings": []}
    monkeypatch.setattr(api_server, "run_auto_apply", fake_rpa)
    monkeypatch.setattr(api_server, "apply_request_credentials", lambda data: None)
    api_server.app.config["TESTING"] = True
    with api_server.app.test_client() as c:
        r = c.post("/api/apply", json={"correction_data": [staff_edit().__dict__], "month": MONTH, "dry_run": True,
                                       "headed": False},
                   headers={"Authorization": f"Bearer {api_server.API_TOKEN}"})
        assert r.status_code == 200
        for _ in range(200):
            if not api_server.current_task["running"]:
                break
            time.sleep(0.01)
    assert not api_server.current_task["running"]
    assert len(got) == 1 and got[0]["correction_sheet"] == "data/correction_sheet.json" and got[0]["dry_run"] is True
    assert got[0]["headless"] is True and got[0]["progress_callback"] is not None



def test_date_change_old_row_two_person_found_before_add_reroutes_to_rpa(tmp_path):
    """再レビューの指摘（12/5）：元の行が窓を開いて 2 名訪問と分かったら、足す前に RPA へ回す（新旧 2 行を残さない）"""
    r = dc_routes()
    r[EDIT] = [ej(two_person=True)] + r[EDIT][1:]
    kpk = FakeKaipoke(r)
    res, _, rpa = run(tmp_path, kpk, [dc_corr()])
    assert REGIS not in paths(kpk) and DELL not in paths(kpk)
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: two_person_row")


# -----------------------------------------------------------------------------
# 段階 6：2 名訪問の行（apply_two_staff）
# -----------------------------------------------------------------------------

TWO_BEFORE = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202"))])


def ej2(staff2="202", job2="07", accompany=True, staff3=None, **kw):
    """2 名訪問の窓（12/4 の T2：2 人目 准看 07・同行の印 true）"""
    j = ej(two_person=True, **kw)
    dto = j["monthly"]["lsActDateDto"][0]
    dto.update(chargeStaff2Id=staff2, chargeStaff2JobDivision=job2, chargeStaff2AccompanyFlag=accompany)
    if staff3:
        dto.update(chargeStaff3Id=staff3, chargeStaff3JobDivision="03")
    return j


def two_corr(**kw):
    kw.setdefault("staff2_from", "高岡真由美")
    kw.setdefault("staff2_to", "高岡真由美")
    return corr(**kw)


def two_routes(after_staff=("201", "202"), after_time="09:00 ～ 09:35", after_json=None, first=None):
    after = page_html([plan_row("5002", 5, after_time, staff=after_staff)], token="b" * 40)
    return edit_routes(before=TWO_BEFORE, first=first or ej2(), after=after, after_json=after_json)


@pytest.mark.parametrize("c, want", [
    (two_corr(start_time_to="09:10", end_time_to="09:45"), "apply_two_staff"),
    (two_corr(staff2_to="宇田川優莉"), "apply_two_staff"),
    (two_corr(staff1_to="宇田川優莉"), "apply_two_staff"),
    (two_corr(action="delete"), "apply_two_staff"),
    (two_corr(), None),                                        # 何も変わらない
    (two_corr(staff2_to=""), None),                            # 2 人目を外す → RPA
    (two_corr(staff2_from="", staff2_to="高岡真由美"), None),    # 2 人目を足す → RPA
    (two_corr(staff2_to="未割当"), None),
    (two_corr(action="add", date_from="", date_to="6"), None),  # 2 名訪問の追加 → RPA
    (two_corr(action="date_change", date_to="6"), None),        # 2 名訪問の日の変更 → RPA
    (two_corr(staff2_to="宇田川優莉", business_type="介護保険"), None),
    (two_corr(staff2_to="宇田川優莉", grade_change=True, service_type_from="精神基本療養費Ⅰ・准看"), None),
])
def test_classify_two_staff(c, want, monkeypatch):
    # 段階 6 の決まり（12/5 の観察の旗がどれも False のとき）。12/6 から True の旗の振り分けは
    # tests/test_kaipoke_apply_remaining.py の test_repo_default_observed_only_what_attended_tests_proved
    monkeypatch.setattr(kap, "HTTP_OBSERVED", {k: False for k in kap.HTTP_OBSERVED})
    assert kap.classify(c) == want


def test_two_staff_flag_rpa_keeps_user_on_rpa():
    c = two_corr(staff2_to="宇田川優莉")
    http, rpa = kap.plan_routes([c], {op: "http" for op in ks.APPLY_ENGINE_OPS if op != "apply_two_staff"})
    assert http == [] and rpa == [c]


def test_two_staff_time_change_keeps_staff2_and_accompany(tmp_path):
    """12/4 の T2：2 名訪問の本文は 49 項目（2 人目・同行の印が保たれる）"""
    kpk = FakeKaipoke(two_routes(after_time="09:10 ～ 09:45", after_json=ej2(start=(9, 1, 0), end=(9, 4, 5))))
    res, rpa, _ = run(tmp_path, kpk, [two_corr(start_time_to="09:10", end_time_to="09:45")])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert len(body) == 49 and set(body) == APPENDIX_48 | {"chargeStaff2AccompanyFlag1"}
    assert (body["chargeStaff1Id1"], body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"],
            body["chargeStaff2AccompanyFlag1"]) == ("201", "202", "07", "true")
    assert [body[k] for k in kp._TIME_FIELDS] == ["9", "1", "0", "9", "4", "5"]


def test_two_staff_change_staff2_with_explicit_job(tmp_path):
    """2 人目を宇田川さん（既定 -999・表で看護師 03）へ。同行の印は窓の値のまま"""
    kpk = FakeKaipoke(two_routes(after_staff=("201", "203"), after_json=ej2(staff2="203", job2="03")))
    res, _, _ = run(tmp_path, kpk, [two_corr(staff2_to="宇田川優莉")])
    assert res["details"][0]["status"] == "success"
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff1Id1"], body["chargeStaff1JobDivision1"]) == ("201", "03")
    assert (body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"], body["chargeStaff2AccompanyFlag1"]) == (
        "203", "03", "true")


def test_two_staff_change_staff1_keeps_staff2(tmp_path):
    kpk = FakeKaipoke(two_routes(after_staff=("203", "202"), after_json=ej2(staff1="203")))
    res, _, _ = run(tmp_path, kpk, [two_corr(staff1_to="宇田川優莉")])
    assert res["details"][0]["status"] == "success"
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff1Id1"], body["chargeStaff1JobDivision1"], body["chargeStaff2Id1"],
            body["chargeStaff2JobDivision1"], body["chargeStaff2AccompanyFlag1"]) == ("203", "03", "202", "07", "true")


def test_two_staff_already_applied(tmp_path):
    kpk = FakeKaipoke(two_routes(first=ej2(staff2="203", job2="03")))
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "203"))])
    kpk.routes[ENTRY] = kpk.routes[SEARCH] = before
    res, _, _ = run(tmp_path, kpk, [two_corr(staff2_to="宇田川優莉")])
    d = res["details"][0]
    assert (d["status"], d["message"]) == ("skipped", "already_applied") and REGIS not in paths(kpk)


def test_two_staff_popup_staff2_mismatch_is_not_sent(tmp_path):
    kpk = FakeKaipoke(two_routes())
    res, rpa, _ = run(tmp_path, kpk, [two_corr(staff2_from="宇田川優莉", staff2_to="熊澤妙子")])
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("failed", "register_failed", "staff2_mismatch")
    assert REGIS not in paths(kpk) and not rpa.calls


def test_two_staff_row_without_staff2_in_popup_is_not_sent(tmp_path):
    kpk = FakeKaipoke(two_routes(first=ej()))
    kpk.routes[ENTRY] = kpk.routes[SEARCH] = BEFORE
    res, _, _ = run(tmp_path, kpk, [two_corr(start_time_to="09:10", end_time_to="09:45")])
    assert res["details"][0]["message"] == "staff2_not_in_row" and REGIS not in paths(kpk)


def test_three_person_row_is_rerouted_to_rpa(tmp_path):
    kpk = FakeKaipoke(two_routes(first=ej2(staff3="204")))
    res, rpa, _ = run(tmp_path, kpk, [two_corr(start_time_to="09:10", end_time_to="09:45")])
    assert REGIS not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: three_person_row")


def test_two_staff_accompany_lost_after_write_is_unknown(tmp_path):
    kpk = FakeKaipoke(two_routes(after_time="09:10 ～ 09:45",
                                 after_json=ej2(start=(9, 1, 0), end=(9, 4, 5), accompany=False)))
    res, _, _ = run(tmp_path, kpk, [two_corr(start_time_to="09:10", end_time_to="09:45")])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "register_failed")
    assert "staff_fields_changed_after_write:chargeStaff2AccompanyFlag" in d["message"]


def test_two_staff_staff2_after_write_mismatch_is_unknown(tmp_path):
    kpk = FakeKaipoke(two_routes(after_staff=("201", "203"), after_json=ej2(staff2="203", job2="07")))
    res, _, _ = run(tmp_path, kpk, [two_corr(staff2_to="宇田川優莉")])
    d = res["details"][0]
    assert d["status"] == "error" and "staff2_job_division_after_write" in d["message"]


# 2・3 人の行を消すときの ajaxCheckHasRelationHelpers の返り（12/5 の O-D1a・O-D1b は result 1 と確認の文）
REL_MULTI = {"result": 1, "message": "この予定には複数の職員が登録されています。削除すると該当の職員以外の職員の予定も"
                                     "削除されます。よろしいですか？"}


def two_del_routes(**over):
    r = dict(del_routes(), **{ENTRY: TWO_BEFORE, SEARCH: [TWO_BEFORE], EDIT: [ej2()], REL: REL_MULTI})
    r.update(over)
    return r


def test_two_staff_delete(tmp_path):
    kpk = FakeKaipoke(two_del_routes())
    res, _, _ = run(tmp_path, kpk, [two_corr(action="delete")], dry_run=True)
    assert res["details"][0]["status"] == "success" and paths(kpk)[-1] == CHK
    body = sent(kpk, CHK)[0]
    assert (body["chargeStaff2Id1"], body["chargeStaff2AccompanyFlag1"]) == ("202", "true")
    kpk = FakeKaipoke(two_del_routes())
    res, _, _ = run(tmp_path, kpk, [two_corr(action="delete")])
    assert res["details"][0]["status"] == "success" and len(sent(kpk, DELL)) == 1
    assert sent(kpk, REL) == [{"idMonthlyDetails": "5001", "daySelected": "5"}]


@pytest.mark.parametrize("rel", [{"result": 1}, {"result": "1", "message": ""}, REL_MULTI])
def test_two_staff_delete_accepts_relation_check_1(tmp_path, rel):
    kpk = FakeKaipoke(two_del_routes(**{REL: rel}))
    res, rpa, _ = run(tmp_path, kpk, [two_corr(action="delete")])
    assert res["details"][0]["status"] == "success" and len(sent(kpk, DELL)) == 1 and not rpa.calls


@pytest.mark.parametrize("rel, why", [
    ({"result": 0, "message": ""}, "multi:0"), ({"result": 2, "message": "x"}, "multi:2"),
    ({"message": "x"}, "multi:"), ({"result": 1, "message": "ほかの確認の文"}, "multi:msg_mismatch"),
])
def test_two_staff_delete_relation_check_other_is_rerouted_before_write(tmp_path, rel, why):
    kpk = FakeKaipoke(two_del_routes(**{REL: rel}))
    res, rpa, _ = run(tmp_path, kpk, [two_corr(action="delete")])
    assert CHK not in paths(kpk) and DELL not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"] == f"rerouted_to_rpa: has_relation_helpers_unexpected:{why}"


@pytest.mark.parametrize("rel, why", [
    ({"result": 1, "message": ""}, "single:1"), (REL_MULTI, "single:1"), ({"result": 2}, "single:2"),
    ({"message": ""}, "single:"),
])
def test_single_staff_delete_relation_check_other_than_0_is_rerouted_before_write(tmp_path, rel, why):
    kpk = FakeKaipoke(dict(del_routes(), **{REL: rel}))
    res, rpa, _ = run(tmp_path, kpk, [corr(action="delete")])
    assert CHK not in paths(kpk) and DELL not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"] == f"rerouted_to_rpa: has_relation_helpers_unexpected:{why}"


def test_two_staff_delete_other_row_lost_is_not_verified(tmp_path):
    """消した明細のほかに、同じ日の別の明細まで一覧から消えたら書いた結果を確かめられない（人が見る）"""
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202")),
                        plan_row("5009", 5, "13:00 ～ 13:35")])
    after_ok = page_html([plan_row("5009", 5, "13:00 ～ 13:35")], token="d" * 40)
    after_swapped = page_html([plan_row("5010", 5, "13:00 ～ 13:35")], token="d" * 40)  # 数は合うが 5009 が無い
    kpk = FakeKaipoke(two_del_routes(**{ENTRY: before, SEARCH: [before], DELL: after_ok}))
    res, _, _ = run(tmp_path, kpk, [two_corr(action="delete")])
    assert res["details"][0]["status"] == "success"
    kpk = FakeKaipoke(two_del_routes(**{ENTRY: before, SEARCH: [before], DELL: after_swapped}))
    res, _, _ = run(tmp_path, kpk, [two_corr(action="delete")])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "delete_not_verified") and "other_rows_lost:5009" in d["message"]


def test_single_staff_delete_other_row_lost_is_not_verified(tmp_path):
    """1 人の行を消すときも、同じ日の別の明細が入れ替わって消えたら確かめられない（人が見る）"""
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5009", 5, "13:00 ～ 13:35")])
    after_ok = page_html([plan_row("5009", 5, "13:00 ～ 13:35")], token="d" * 40)
    after_swapped = page_html([plan_row("5010", 5, "13:00 ～ 13:35")], token="d" * 40)  # 数は合うが 5009 が無い
    kpk = FakeKaipoke(dict(del_routes(after=after_ok), **{ENTRY: before, SEARCH: [before]}))
    res, _, _ = run(tmp_path, kpk, [corr(action="delete")])
    assert res["details"][0]["status"] == "success"
    kpk = FakeKaipoke(dict(del_routes(after=after_swapped), **{ENTRY: before, SEARCH: [before]}))
    res, _, _ = run(tmp_path, kpk, [corr(action="delete")])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "delete_not_verified") and "other_rows_lost:5009" in d["message"]


# -----------------------------------------------------------------------------
# 段階 6：請求区分の変更（apply_grade_change）
# -----------------------------------------------------------------------------

def grade_corr(**kw):
    kw.setdefault("service_type", "精神基本療養費Ⅰ・准看")
    kw.setdefault("service_type_from", "精神基本療養費Ⅰ・正看")
    return corr(grade_change=True, **kw)


@pytest.mark.parametrize("c, want", [
    (grade_corr(), "apply_grade_change"),
    (grade_corr(staff1_to="宇田川優莉"), "apply_grade_change"),
    (grade_corr(action="date_change", date_to="6"), "apply_grade_change"),
    (grade_corr(service_type_from=""), None),                  # 元の区分が分からない → RPA
    (grade_corr(service_type=""), None),
    (grade_corr(action="add", date_from="", date_to="6"), None),
    (grade_corr(end_time_to="09:30"), None),                   # 精神の 30 分
    (grade_corr(end_time_from="09:30", end_time_to="09:40"), None),  # 足し直しが精神の 30 分
    (grade_corr(staff2_from="高岡真由美", staff2_to="高岡真由美"), None),
    (grade_corr(business_type="介護保険"), None),
])
def test_classify_grade_change(c, want, monkeypatch):
    # 段階 6 の決まり（12/5 の観察の旗がどれも False のとき）。12/6 から True の旗の振り分けは
    # tests/test_kaipoke_apply_remaining.py の test_repo_default_observed_only_what_attended_tests_proved
    monkeypatch.setattr(kap, "HTTP_OBSERVED", {k: False for k in kap.HTTP_OBSERVED})
    assert kap.classify(c) == want


def grade_routes(validate=None, after_add=None):
    """同じキー（日・開始が同じ）：消す → 足す（新しい区分）→ だめなら元の区分で足し直す"""
    new_row = page_html([plan_row("5200", 5, "09:00 ～ 09:35")], token="e" * 40)
    r = add_routes(after=after_add or new_row, new_json=ej(est=("02", "01", "03")))
    empty = page_html([], token="d" * 40)
    r[SEARCH] = [BEFORE, empty, empty]
    r[EDIT] = [ej(est=("02", "01", "01"))] + r[EDIT]
    if validate is not None:
        r[VALIDATE] = validate
    r.update({REL: {"result": 0}, CHK: {"result": False, "msg": []}, DELL: empty})
    return r


def test_grade_change_deletes_then_adds_with_new_grade(tmp_path):
    kpk = FakeKaipoke(grade_routes())
    res, rpa, _ = run(tmp_path, kpk, [grade_corr()])
    d = res["details"][0]
    assert (d["status"], d["engine"], d["action"]) == ("success", "http", "edit") and not rpa.calls
    p = paths(kpk)
    assert p.index(DELL) < p.index(REGIS) and p.count(REGIS) == 1
    (body,) = sent(kpk, REGIS)
    assert (body["inPopupEstimate1"], body["inPopupEstimate2"], body["inPopupEstimate3"]) == ("02", "01", "03")
    assert (body["chargeStaff1Id1"], body["chargeStaff1JobDivision1"]) == ("201", "03")


def test_grade_change_add_rejected_rolls_back_with_old_grade(tmp_path):
    r = grade_routes(validate=[{"msg": ["NG"]}, {"msg": []}])
    r[EDIT] = r[EDIT][:1] + [ej(est=("02", "01", "01"))]
    kpk = FakeKaipoke(r)
    res, _, _ = run(tmp_path, kpk, [grade_corr()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "grade_change_rollback")  # 今の RPA と同じ理由
    (body,) = sent(kpk, REGIS)
    assert (body["inPopupEstimate1"], body["inPopupEstimate2"], body["inPopupEstimate3"]) == ("02", "01", "01")
    est3 = [b["inPopupEstimate3"] for b in sent(kpk, CHANGE_EST)][2::3]  # 区分 3 を選ぶ段（足す 1 回に 3 段）
    assert est3 == ["03", "01"]  # 1 回目は新しい区分（准看）、足し直しは元の区分（正看）


def test_grade_change_add_unknown_does_not_roll_back(tmp_path):
    kpk = FakeKaipoke(grade_routes(after_add=page_html([], token="e" * 40)))
    res, _, _ = run(tmp_path, kpk, [grade_corr()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "add_may_have_registered") and len(sent(kpk, REGIS)) == 1


def test_grade_change_flag_rpa_keeps_user_on_rpa():
    c = grade_corr()
    http, rpa = kap.plan_routes([c], {op: "http" for op in ks.APPLY_ENGINE_OPS if op != "apply_grade_change"})
    assert http == [] and rpa == [c]


def test_grade_change_with_move_target_already_present_is_not_treated_as_applied(monkeypatch):
    """レビューの指摘（12/5）：区分の変更で新しい行がもうあっても、区分を比べていないので済みにしない"""
    outs = iter([({"o": "done"}, None), ({"o": "already", "message": ""}, None)])
    monkeypatch.setattr(kap, "_step", lambda job, fn: next(outs))
    c = grade_corr(start_time_to="10:00", end_time_to="10:35")
    d, sig = kap.move(None, "202612", "u1", "利用者", c, dry_run=False, grade=True)
    assert (d["status"], d["reason"]) == ("failed", "add_failed_nothing_deleted")
    assert d["message"].startswith("grade_change_target_row_exists") and sig is None
