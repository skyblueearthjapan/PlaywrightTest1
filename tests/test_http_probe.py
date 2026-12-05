# -*- coding: utf-8 -*-
"""tools/http_probe.py の単体テスト（通信なし・作り物のデータだけ）

    python -m pytest tests/test_http_probe.py -q
"""

import io
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from tools import http_probe as hp  # noqa: E402

YM = "202612"
UID = "1001"
TOKEN = "a" * 40

# 付録 I の編集の 48 項目（1 人で訪問する医療保険の行）
APPENDIX_48 = {
    "tokenValue", "inPopupPopupMode", "inPopupPopupDivision", "inPopupServiceOfferYm", "inPopupMonthlyOrWeekly",
    "inPopupIsFirst", "inPopupOneCompany", "inPopupUserInternalId",
    "inPopupMonPlanFlag", "inPopupTuePlanFlag", "inPopupWedPlanFlag", "inPopupThuPlanFlag", "inPopupFriPlanFlag",
    "inPopupSatPlanFlag", "inPopupSunPlanFlag", "inPopupWeekUnitAssignmentDivision", "inPopupInsuranceDivision",
    "insuranceDivOff", "inPopupServiceCd", "inPopupServicePlant", "inPopupInsuranceOtherCategoryName",
    "inPopupEstimate1", "inPopupEstimate2", "inPopupEstimate3", "inPopupAmplifierCount", "inPopupUnit",
    "inPopupDiscountRate", "inPopupEstimationTime", "inPopupStartHour", "inPopupStartMinute1", "inPopupStartMinute2",
    "inPopupEndHour", "inPopupEndMinute1", "inPopupEndMinute2", "inPopupAmount", "planAchievementDivision",
    "listDayStr", "chargeStaff1Id1", "chargeStaff2Id1", "chargeStaff3Id1", "chargeStaff1JobDivision1",
    "chargeStaff2JobDivision1", "chargeStaff3JobDivision1", "nameScreen", "idMonthlyDetails", "daySelected",
    "userId", "isBoxSearch",
}


# -----------------------------------------------------------------------------
# 作り物のデータ
# -----------------------------------------------------------------------------

def _helpers():
    return [{"value": "-999", "text": "-", "defaultJobDivision": "-999", "selected": False},
            {"value": "201", "text": "A", "defaultJobDivision": "03", "selected": True},
            {"value": "202", "text": "B", "defaultJobDivision": "07", "selected": False},
            {"value": "203", "text": "C", "defaultJobDivision": "03", "selected": False}]


def _est(selected, options=("-999", "01", "02", "03")):
    return {"estimationSelected": selected, "lsEstimationDivision": [{"value": v, "text": v} for v in options]}


def edit_json(start=(9, 0, 0), end=(9, 3, 5), staff1="201", two_person=False, est=("01", "01", "03"),
              division="01"):
    R = {"oneCompanyPlant": "1", "monPlanFlag": False, "tuePlanFlag": False, "wedPlanFlag": False,
         "thuPlanFlag": False, "friPlanFlag": False, "satPlanFlag": False, "sunPlanFlag": False,
         "weekUnitAssignmentDivision": None, "insuranceDivision": "88", "fixedFormMedical": 0,
         "serviceKindId": None, "serviceCd": None, "servicePlant": "900",
         "servicePlantList": [{"value": "900", "text": "P"}], "insuranceOtherCategoryName": "-999",
         "estimationDtoList": [_est(v) for v in est],
         "selectedStartHour": start[0], "selectedStartMinute1": start[1], "selectedStartMinute2": start[2],
         "selectedEndHour": end[0], "selectedEndMinute1": end[1], "selectedEndMinute2": end[2],
         "planAchievementsDivision": division}
    dto = {"chargeStaff1Id": staff1, "chargeStaff1JobDivision": "03",
           "chargeStaff2Id": "202" if two_person else None, "chargeStaff2JobDivision": "07" if two_person else None,
           "chargeStaff2AccompanyFlag": True if two_person else False,
           "chargeStaff3Id": None, "chargeStaff3JobDivision": None, "chargeStaff3AccompanyFlag": False,
           "listCareHelper": _helpers()}
    M = {"listDay": ["2026/12/05"], "enableJobDivisionDropdown": True,
         "jobDivisionList": [{"code": "-999"}, {"code": "01"}, {"code": "03"}, {"code": "07"}],
         "lsActDateDto": [dto]}
    return {"result": R, "monthly": M}


STATIC = {"inPopupPopupDivision": "", "inPopupAmplifierCount": "", "inPopupDiscountRate": "", "userId": UID,
          "isBoxSearch": "0"}


def body_for(j, **kw):
    return hp.build_popup_body(STATIC, j["result"], j["monthly"], mode="edit", ym=YM, user_id=UID,
                               radio_insurance="88", token=TOKEN, name_screen="HNC097802", id_detail="5001",
                               day_selected="5", **kw)


POPUP_FORM = """
<form id="formPopup" method="POST">
<input type="hidden" name="tokenValue" id="tokenValue" value="%(token)s">
<input type="hidden" id="formMainLink" value="/bizhnc/monthlyShiftAssignPopup/">
<input type="hidden" name="inPopupPopupMode" value="">
<input type="hidden" name="inPopupPopupDivision" value="">
<input type="hidden" name="inPopupServiceOfferYm" value="">
<input type="hidden" name="inPopupMonthlyOrWeekly" value="">
<input type="hidden" name="inPopupIsFirst" value="">
<input type="hidden" name="inPopupOneCompany" value="">
<input type="hidden" name="inPopupUserInternalId" value="">
<input type="hidden" name="inPopupMonPlanFlag" value=""><input type="hidden" name="inPopupTuePlanFlag" value="">
<input type="hidden" name="inPopupWedPlanFlag" value=""><input type="hidden" name="inPopupThuPlanFlag" value="">
<input type="hidden" name="inPopupFriPlanFlag" value=""><input type="hidden" name="inPopupSatPlanFlag" value="">
<input type="hidden" name="inPopupSunPlanFlag" value="">
<input type="hidden" name="inPopupWeekUnitAssignmentDivision" value="">
<input type="radio" name="inPopupInsuranceDivision" value="01"><input type="radio" name="inPopupInsuranceDivision" value="88">
<input type="radio" name="insuranceDivOff" value="01"><input type="radio" name="insuranceDivOff" value="88">
<select name="inPopupServiceKindId"></select>
<input type="text" name="inPopupServiceCd" value="">
<input type="button" id="inPopupSearchServiceCd" value="x">
<select name="inPopupServicePlant"></select>
<select name="inPopupInsuranceOtherCategoryName"></select>
<select name="inPopupEstimate1"></select>
<input type="hidden" name="inPopupAmplifierCount" value="">
<input type="text" name="inPopupUnit" value="">
<input type="radio" name="inPopupDiscount" value="01"><input type="radio" name="inPopupDiscount" value="02">
<input type="text" name="inPopupDiscountRate" value="">
<input type="text" name="inPopupEstimationTime" value="">
<select name="inPopupStartHour"></select>
<input type="text" name="inPopupAmount" value="">
<input type="hidden" name="planAchievementDivision" value="">
<input type="radio" name="inPopupPlanAchievementsDivision" value="01"><input type="radio" name="inPopupPlanAchievementsDivision" value="02">
<input type="hidden" name="listDayStr" value="">
<input type="button" id="btnRegisPop" value="r">
<input type="hidden" name="nameScreen" value="">
<input type="hidden" name="idMonthlyDetails" value="">
<input type="hidden" name="daySelected" value="">
<input type="hidden" name="userId" value="%(uid)s">
<input type="hidden" name="isBoxSearch" value="0">
</form>
"""


def plan_row(id_detail, day, time, staff=("201",), division="01", ins="88"):
    staff_html = "".join(
        f'<tr><td class="job-type"><i class="job-type-icon job-type-03"></i></td>'
        f'<td><a onclick="submitLinkTabHelper({s});" href="#">X</a><span>(x)</span></td></tr>' for s in staff)
    if division == "01":
        cell = (f'<div class="service-detail-area"><div class="service-name">'
                f'<a onclick="showHNC097807Edit(\'{YM}\', \'{UID}\', \'01\', \'{id_detail}\', \'{day}\', \'{ins}\', '
                f'\'HNC097802\')">S</a></div> {time} </div>')
    else:
        cell = (f'<div class="service-detail-area"><div class="service-name">'
                f'<a onclick="showHNC097807Edit(\'{YM}\', \'{UID}\', \'02\', \'{id_detail}\', \'{day}\', \'{ins}\', '
                f'\'HNC097802\')">S</a></div><div class="service-time-flex-container">'
                f'<div class="achievement-service">{time}</div><div class="record-time">'
                f'<a onclick="submitForm123({UID}, 7001)"><span class="time-difference-care-record-document2">'
                f'08:00 ～ 08:30</span></a></div></div></div>')
    return (f'<tr><td class="tac nowrap"> {day} </td><td class="tac">x</td>'
            f'<td><div class="service-detail-flex-container">{cell}</div></td>'
            f'<td class="staff-list"><table><tbody>{staff_html}</tbody></table></td><td></td></tr>')


def list_html(rows, token=TOKEN, uid=UID, ym=YM):
    return (f'<html><body><input type="hidden" id="urlLogin" value="https://r.kaipoke.biz/kaipokebiz//login/COM020102.do">'
            f'<form action="/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/" method="POST" id="monthlyShiftsForm">'
            f'<input type="hidden" name="tokenValue" value="{token}">'
            f'<input type="hidden" name="serviceOfferYm" value="{ym}">'
            f'<input type="hidden" name="serviceStringOfferYmd" value="{ym}">'
            f'<input type="hidden" name="userId" class="userId" value="{uid}">'
            f'<input type="hidden" name="isDelete" value="0">'
            f'<input type="hidden" name="planAchivementDivision" value="$monthlyShiftsForm.planAchivementDivision">'
            f'<select class="form-control"><option value="1001">x</option></select>'
            f'<table><tbody>{"".join(rows)}</tbody></table></form>'
            + POPUP_FORM % {"token": token, "uid": uid} + "</body></html>")


# -----------------------------------------------------------------------------
# 一覧の行・onclick
# -----------------------------------------------------------------------------

def test_onclick_parser_with_spaces():
    p = hp.parse_edit_onclick("showHNC097807Edit('202612', '1001', '02', '5001', '5', '88', 'HNC097802')")
    assert p == {"ym": "202612", "user_id": "1001", "division": "02", "id_detail": "5001", "day": 5,
                 "insurance": "88", "screen": "HNC097802"}


def test_onclick_parser_without_spaces_and_empty_cell():
    p = hp.parse_edit_onclick("showHNC097807Edit('202612','1001','01','5001','12','01','HNC097802')")
    assert p["day"] == 12 and p["insurance"] == "01"
    empty = hp.parse_edit_onclick("showHNC097807Edit('202612', '1001', '02', '', '', '', 'HNC097802')")
    assert empty["id_detail"] == "" and empty["day"] is None
    assert hp.parse_edit_onclick("showIndividualEdit(202612, '01', 1, 2, 3)") is None


def test_list_rows_plan_and_actual():
    html = list_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202")),
                      plan_row("6001", 5, "09:10 ～ 09:40", division="02")])
    rows = hp.parse_list_rows(html)
    assert [(r["division"], r["id_detail"], r["day"], r["start"], r["end"]) for r in rows] == [
        ("01", "5001", 5, "09:00", "09:35"), ("02", "6001", 5, "09:10", "09:40")]
    assert [s["id"] for s in rows[0]["staff"]] == ["201", "202"]
    assert rows[0]["staff"][0]["job"] == "03"
    assert rows[1]["has_record"] is True and rows[0]["has_record"] is False
    # 患者様のお名前は読まない（要約にも出ない）
    assert set(hp.summarize_rows(rows)[0]) == {"div", "id", "day", "ins", "time", "staff", "job", "record"}


# -----------------------------------------------------------------------------
# 時刻
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("hhmm,parts", [("09:40", ("9", "4", "0")), ("0:05", ("0", "0", "5")),
                                        ("23:59", ("23", "5", "9")), ("10:00", ("10", "0", "0"))])
def test_time_split_and_join(hhmm, parts):
    assert hp.split_hhmm(hhmm) == parts
    assert hp.join_hhmm(*parts) == hp.normalize_hhmm(hhmm)


def test_time_invalid():
    with pytest.raises(ValueError):
        hp.split_hhmm("25:00")
    assert hp.join_hhmm("-999", "-999", "-999") == ""
    assert hp.join_hhmm(None, 1, 2) == ""
    assert hp.minutes_between("23:45", "00:15") == 30


# -----------------------------------------------------------------------------
# 本文の組み立て
# -----------------------------------------------------------------------------

def test_body_one_person_medical_matches_appendix_a():
    j = edit_json()
    body = body_for(j)
    names = [k for k, _ in body]
    assert len(names) == 48 and len(set(names)) == 48
    assert set(names) == APPENDIX_48
    d = dict(body)
    assert d["inPopupInsuranceDivision"] == "88" and d["insuranceDivOff"] == "88"
    assert (d["inPopupEstimate1"], d["inPopupEstimate2"], d["inPopupEstimate3"]) == ("01", "01", "03")
    assert (d["inPopupStartHour"], d["inPopupStartMinute1"], d["inPopupStartMinute2"]) == ("9", "0", "0")
    assert (d["inPopupEndHour"], d["inPopupEndMinute1"], d["inPopupEndMinute2"]) == ("9", "3", "5")
    assert d["inPopupMonPlanFlag"] == "false" and d["inPopupWeekUnitAssignmentDivision"] == ""
    assert d["inPopupOneCompany"] == "1" and d["inPopupServicePlant"] == "900"
    assert d["inPopupInsuranceOtherCategoryName"] == "-999" and d["inPopupServiceCd"] == ""
    assert d["planAchievementDivision"] == "01" and d["listDayStr"] == "2026/12/05"
    assert d["chargeStaff1Id1"] == "201" and d["chargeStaff1JobDivision1"] == "03"
    assert d["chargeStaff2Id1"] == "-999" and d["chargeStaff2JobDivision1"] == "-999"
    assert d["chargeStaff3Id1"] == "-999" and d["chargeStaff3JobDivision1"] == "-999"
    assert "inPopupPlanAchievementsDivision" not in d and "inPopupEstimationTimeDivision" not in d
    assert d["inPopupPopupMode"] == "edit" and d["idMonthlyDetails"] == "5001" and d["daySelected"] == "5"


def test_body_two_person_keeps_staff2_and_accompany():
    j = edit_json(two_person=True)
    body = body_for(j)
    d = dict(body)
    assert d["chargeStaff2Id1"] == "202" and d["chargeStaff2JobDivision1"] == "07"
    assert d["chargeStaff2AccompanyFlag1"] == "true"
    assert "chargeStaff3AccompanyFlag1" not in d
    assert len(body) == 49
    # 時刻だけ替えても 2 人目・同行は変わらない
    changed = body_for(j, times={"start": "09:10", "end": "09:45"})
    assert hp.snapshot_diff(hp.staff_snapshot(body), hp.staff_snapshot(changed)) == []


def test_body_staff_change_uses_listcarehelper_default_job():
    j = edit_json()
    assert hp.helper_entry(j["monthly"], "202")["defaultJobDivision"] == "07"
    assert hp.helper_entry(j["monthly"], "999") is None
    assert hp.helper_entry(j["monthly"], "-999") is None
    body = body_for(j, staff_overrides={(1, 1): "202"})
    d = dict(body)
    assert d["chargeStaff1Id1"] == "202" and d["chargeStaff1JobDivision1"] == "07"
    base = body_for(j)
    assert hp.snapshot_diff(hp.staff_snapshot(base, exclude_staff1=True),
                            hp.staff_snapshot(body, exclude_staff1=True)) == []


def test_body_estimation_time_division_only_for_psychiatric_30min():
    j = edit_json(start=(9, 0, 0), end=(9, 3, 0), est=("02", "01", "01"))
    j["result"]["selectedEstimationTimeDivision"] = None
    d = dict(body_for(j))
    assert d["inPopupEstimationTimeDivision"] == "01"
    d2 = dict(body_for(edit_json(start=(9, 0, 0), end=(9, 3, 5), est=("02", "01", "01"))))
    assert "inPopupEstimationTimeDivision" not in d2


def test_body_actual_row_and_fixed_form():
    j = edit_json(division="02")
    d = dict(body_for(j))
    assert d["planAchievementDivision"] == "02"
    j["result"]["fixedFormMedical"] = 1
    assert "insuranceDivOff" not in dict(body_for(j))


def test_week_flags_and_list_day_formats():
    base = {f"inPopup{d}PlanFlag": "" for d in hp._DAYS}
    flags = hp.week_flags_for_days("202612", [5], base)
    assert flags["inPopupSatPlanFlag"] == "false"  # 2026-12-05 は土曜
    all_sat = hp.week_flags_for_days("202612", [5, 12, 19, 26], base)
    assert all_sat["inPopupSatPlanFlag"] == "true"
    assert hp.format_list_day("2026/12/05") == "2026/12/05"
    assert hp.format_list_day("20261205") == "2026/12/05"
    assert hp.format_list_day("2026-12-5") == "2026/12/05"
    with pytest.raises(hp.StopProbe):
        hp.check_list_day({"listDay": ["2026/12/06"]}, "202612", 5)


def test_form_serialize_rules():
    html = """<form id="f"><input type="hidden" name="a" value="1"><input type="text" name="b" value="x" disabled>
    <input type="checkbox" name="c" value="on1"><input type="checkbox" name="d" value="v" checked>
    <input type="radio" name="r" value="1"><input type="radio" name="r" value="2" checked>
    <select name="s"><option value="p">P</option><option value="q">Q</option></select>
    <select name="t"><option value="p">P</option><option value="q" selected>Q</option></select>
    <select name="empty"></select><input type="button" name="btn" value="b"><input type="hidden" value="noname">
    <textarea name="ta">hello</textarea></form><input type="hidden" name="outside" value="z">"""
    assert hp.serialize_controls(hp.form_controls(hp.parse_html(html), "f")) == [
        ("a", "1"), ("d", "v"), ("r", "2"), ("s", "p"), ("t", "q"), ("ta", "hello")]
    ctrls = hp.form_controls(hp.parse_html(html), "f")
    assert hp.compose_static(ctrls, {"r": "1", "a": "9"})[:3] == [("a", "9"), ("d", "v"), ("r", "1")]


# -----------------------------------------------------------------------------
# 許可の一覧・止める条件・二重の了承
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("POST", "/bizhnc/monthlyShiftAssignPopup/doEditPopup/"),
    ("POST", "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"),
    ("POST", "/kaipokebiz/servlet/ajaxservlet"),
    ("GET", "/bizhnc/monthlyShiftsList"),
    ("POST", "/bizhnc/visitingScheduleExport/exportCsv/"),
    ("POST", "/bizhnc/staffSchedule/initIndividualPopup/"),
    ("POST", "/bizhnc/monthlyShiftsList/deleteIndividualMonthlyShiftAssign"),
])
def test_allowlist_accepts(method, path):
    assert hp.check_allowed(method, path).startswith(hp.BASE)


@pytest.mark.parametrize("method,url", [
    ("POST", "/bizhnc/monthlyShiftsList/dellAllMonthlyShiftsFromPopup/"),
    ("POST", "/bizhnc/monthlyShiftsList/doMatchAllAssignPlanToAchievement/"),
    ("POST", "/bizhnc/monthlyShiftsList/doDeployWeeklyShiftAssign/"),
    ("GET", "/bizhnc/monthlyShiftAssignPopup/doEditPopup/"),
    ("POST", "https://example.com/bizhnc/monthlyShiftAssignPopup/doEditPopup/"),
    ("POST", "/bizhnc/monthlyShiftAssignPopup/doEditPopup/../../x"),
])
def test_allowlist_rejects(method, url):
    with pytest.raises(hp.EndpointNotAllowed):
        hp.check_allowed(method, url)


def test_write_url_detection():
    assert hp.is_write_url(hp.BASE + "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/")
    assert hp.is_write_url(hp.BASE + "/bizhnc/careRecordEdit/updateCareRecordForm")
    assert not hp.is_write_url(hp.BASE + "/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/")


def test_stop_condition_helpers():
    hp.check_display_helper({"error": "0", "monthly": {"lsActDateDto": [{}]}})
    hp.check_display_helper({"error": 0, "monthly": {"lsActDateDto": [{}]}})
    for bad in ({"error": "1", "msg": ["x"]}, {"monthly": {"lsActDateDto": [{}]}}, {"error": "0", "monthly": {}}):
        with pytest.raises(hp.StopProbe):
            hp.check_display_helper(bad)
    hp.check_validate({"msg": [], "focus": []})
    for bad in ({"msg": ["入力してください"]}, {}, None):
        with pytest.raises(hp.StopProbe) as e:
            hp.check_validate(bad)
        assert e.value.reason == "validate_rejected"
    with pytest.raises(hp.StopProbe):
        hp.check_list_html("<html>login</html>")
    hp.check_list_html('<form id="monthlyShiftsForm"></form>')
    with pytest.raises(hp.StopProbe):
        hp.check_popup_open({"error": 1, "msg": ["x"]}, "doEditPopup")
    assert hp.is_login_page('<input id="form:corporation_id" name="form:corporation_id">')
    assert hp.is_login_page("", "https://r.kaipoke.biz/biztop/")
    assert not hp.is_login_page(list_html([]))  # #urlLogin の COM020102 だけではログインの画面としない
    assert hp.expect_mismatch({"start": "9:00", "end": "09:35", "staff1_id": "201"},
                              {"start": "09:00", "end": "09:35", "staff1_id": "201"}) == []
    assert hp.expect_mismatch({"start": "09:00", "end": "09:40", "staff1_id": "202"},
                              {"start": "09:00", "end": "09:35", "staff1_id": "201"}) == ["end", "staff1_id"]
    assert hp.rpa_busy_reason({"current_task": {"running": True}}) == "rpa_running"
    assert hp.rpa_busy_reason({"current_task": {"running": False}, "job": {"state": "running"}}) == "rpa_job_running"
    assert hp.rpa_busy_reason({"current_task": {"running": False}, "job": {"state": "idle"}}) is None
    assert hp.rpa_busy_reason("x") == "rpa_status_unreadable"


def test_rpa_preflight_fails_closed():
    def boom():
        raise OSError("down")
    with pytest.raises(hp.StopProbe) as e:
        hp.rpa_preflight(boom)
    assert e.value.reason == "rpa_status_unreachable"
    hp.rpa_preflight(lambda: {"current_task": {"running": False}})


@pytest.mark.parametrize("cli,step_commit,want", [
    (False, True, False), (True, None, False), (True, "true", False), (True, 1, False), (True, True, True),
    (False, False, False)])
def test_double_opt_in(cli, step_commit, want):
    st = {"op": "edit"}
    if step_commit is not None:
        st["commit"] = step_commit
    assert hp.commit_allowed(cli, st) is want


def test_validate_step():
    ok = {"op": "edit", "ym": YM, "user_id": UID, "division": "02", "id_detail": "6001", "day": 5,
          "set": {"start": "09:10"}, "expect": {"start": "09:00", "end": "09:35", "staff1_id": "201"}}
    assert hp.validate_step(ok) == []
    assert hp.validate_step({**ok, "expect": {}}) != []
    assert hp.validate_step({**ok, "set": {"foo": 1}}) != []
    assert hp.validate_step({**ok, "set": "x"}) != []
    assert hp.validate_step({"op": "rm"}) != []
    add = {"op": "add", "ym": YM, "user_id": UID, "day": 6, "start": "10:00", "end": "10:30", "staff1_id": "201",
           "copy_from": {"id_detail": "5001", "day": 5}}
    assert hp.validate_step(add) == []
    assert hp.validate_step({**add, "commit": True}) != []  # commit には expect.day_count が要る
    assert hp.validate_step({**add, "insurance": "01"}) != []
    assert hp.validate_step({"op": "delete", "ym": YM, "user_id": UID, "division": "02", "id_detail": "1", "day": 1,
                             "expect": {"start": "09:00", "end": "09:30", "staff1_id": "1"}}) != []
    assert hp.validate_step({"op": "care_record", "month": "2026-11", "items": [{}, {}], "commit": True}) != []


# -----------------------------------------------------------------------------
# 作り物のカイポケで、送る順と書き込みの門を確かめる
# -----------------------------------------------------------------------------

class FakeResp:
    def __init__(self, text, status=200, url=""):
        self._t, self.status, self.url = text, status, url
        self.headers = {}

    def text(self):
        return self._t

    def body(self):
        return self._t.encode("utf-8")


class FakeKaipoke:
    """パスごとに返りを決める。呼ばれた順を calls に残す"""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def fetch(self, url, method=None, data=None, headers=None, timeout=None):
        path = url.replace(hp.BASE, "").split("?")[0]
        self.calls.append((method, path, data))
        r = self.routes[path]
        r = r(data) if callable(r) else r
        if isinstance(r, list):
            r = r.pop(0)
        return r if isinstance(r, FakeResp) else FakeResp(r if isinstance(r, str) else json.dumps(r))


class FakeContext:
    def __init__(self, kp):
        self.request = kp
        self.routes = []

    def route(self, pattern, handler):
        self.routes.append((pattern, handler))


def _probe(kp, tmp_path, cli_commit=False, rpa=None):
    events = []
    p = hp.Probe(FakeContext(kp), None, {"corp_id": "c", "user_id": "u", "password": "p"},
                 cli_commit=cli_commit, out_dir=tmp_path, scrubber=hp.Scrubber(), emit=events.append,
                 log_stream=io.StringIO(), rpa_check=rpa or (lambda: None), sleep=lambda s: None)
    return p


def _edit_routes(after_html=None, after_json=None):
    before = list_html([plan_row("5001", 5, "09:00 ～ 09:35")])
    j = edit_json()
    dh = {"error": "0", "monthly": j["monthly"]}
    routes = {
        "/bizhnc/monthlyShiftsList": before,
        "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/": before,
        "/bizhnc/monthlyShiftAssignPopup/doEditPopup/": [j] + ([after_json] if after_json else []),
        "/bizhnc/commonShiftAssignPopup/populateEstimationEndTime/": {"result": j["result"]},
        "/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/": dh,
        "/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/": {"msg": [], "focus": []},
    }
    if after_html:
        routes["/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"] = after_html
    return routes


EDIT_STEP = {"op": "edit", "ym": YM, "user_id": UID, "division": "01", "id_detail": "5001", "day": 5,
             "set": {"end": "09:40"}, "expect": {"start": "09:00", "end": "09:35", "staff1_id": "201"}}


def test_edit_check_mode_stops_before_write(tmp_path):
    kp = FakeKaipoke(_edit_routes())
    p = _probe(kp, tmp_path, cli_commit=True)  # --commit だけでは書かない（step に commit が無い）
    res = p.run_step(0, EDIT_STEP)
    assert res["verdict"] == "check_ok_stopped_before_write"
    paths = [c[1] for c in kp.calls]
    assert paths == ["/bizhnc/monthlyShiftsList", "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/",
                     "/bizhnc/monthlyShiftAssignPopup/doEditPopup/", "/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/",
                     "/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/"]
    assert not any("regis" in x for x in paths)
    final = json.loads((tmp_path / "s00_edit_body_final.json").read_text(encoding="utf-8"))
    assert dict(final)["tokenValue"] == "***(40)"
    assert dict(final)["inPopupEndMinute1"] == "4" and dict(final)["inPopupEndMinute2"] == "0"
    assert (tmp_path / "s00_edit_doEditPopup.json").exists()


def test_edit_expect_mismatch_stops(tmp_path):
    kp = FakeKaipoke(_edit_routes())
    p = _probe(kp, tmp_path)
    st = {**EDIT_STEP, "expect": {"start": "09:00", "end": "09:35", "staff1_id": "202"}}
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, st)
    assert e.value.reason == "expect_mismatch"
    assert not any("doDisplayHelper" in c[1] for c in kp.calls)


def test_edit_display_helper_error_stops(tmp_path):
    routes = _edit_routes()
    routes["/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"] = {"error": "1", "msg": ["x"]}
    p = _probe(FakeKaipoke(routes), tmp_path)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, EDIT_STEP)
    assert e.value.reason == "display_helper_error"


def test_edit_commit_writes_once_and_verifies(tmp_path):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:40")], token="b" * 40)
    after_json = edit_json(end=(9, 4, 0))
    kp = FakeKaipoke(_edit_routes(after_html, after_json))
    checks = []
    p = _probe(kp, tmp_path, cli_commit=True, rpa=lambda: checks.append(1))
    res = p.run_step(0, {**EDIT_STEP, "commit": True})
    assert res["verdict"] == "committed_verified"
    writes = [c for c in kp.calls if "regisMonthlyShiftsFromPopup" in c[1]]
    assert len(writes) == 1 and checks == [1]
    assert "X-Requested-With" not in str(writes[0])  # ふつうのフォーム送信
    assert p.token == "b" * 40


def test_edit_commit_detects_staff2_change(tmp_path):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:40")])
    after_json = edit_json(end=(9, 4, 0), two_person=True)
    p = _probe(FakeKaipoke(_edit_routes(after_html, after_json)), tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**EDIT_STEP, "commit": True})
    assert e.value.reason == "staff_fields_changed_after_write" and e.value.sent_write


def test_edit_commit_detects_day_count_change(tmp_path):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:40"), plan_row("5002", 5, "09:00 ～ 09:35")])
    p = _probe(FakeKaipoke(_edit_routes(after_html, edit_json(end=(9, 4, 0)))), tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**EDIT_STEP, "commit": True})
    assert e.value.reason == "day_count_mismatch" and e.value.sent_write


def test_request_gate(tmp_path):
    kp = FakeKaipoke({"/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/": "x"})
    p = _probe(kp, tmp_path)
    with pytest.raises(hp.EndpointNotAllowed):
        p.request("POST", "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/", pairs=[])
    with pytest.raises(hp.StopProbe) as e:
        p.request("POST", "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/", pairs=[], write=True)
    assert e.value.reason == "write_not_allowed"
    with pytest.raises(hp.EndpointNotAllowed):
        p.request("POST", "/bizhnc/monthlyShiftsList/dellAllMonthlyShiftsFromPopup/", pairs=[])
    assert kp.calls == []


def test_request_throttle_and_status(tmp_path):
    slept = []
    clock = iter([0.0, 0.1, 0.3, 0.3, 0.4]).__next__  # 1 本目の後 0.2 秒たってから 2 本目
    kp = FakeKaipoke({"/kaipokebiz/servlet/ajaxservlet": [FakeResp("{}"), FakeResp("err", status=500)]})
    p = hp.Probe(FakeContext(kp), None, {}, cli_commit=False, out_dir=tmp_path, scrubber=hp.Scrubber(),
                 emit=lambda o: None, log_stream=io.StringIO(), rpa_check=lambda: None, sleep=slept.append,
                 clock=clock)
    p.request("POST", hp.HEARTBEAT_URL, pairs=[("function", "session_heart_beat")])
    with pytest.raises(hp.StopProbe) as e:
        p.request("POST", hp.HEARTBEAT_URL, pairs=[("function", "session_heart_beat")])
    assert e.value.reason == "http_status"
    assert len(slept) == 1 and abs(slept[0] - (hp.THROTTLE_SEC - 0.2)) < 1e-9


def test_read_retry_after_relogin_once(tmp_path):
    login_page = FakeResp('<input name="form:corporation_id">')
    kp = FakeKaipoke({"/kaipokebiz/servlet/ajaxservlet": [login_page, FakeResp("{}")]})
    logins = []
    p = _probe(kp, tmp_path)
    p.login_fn = lambda probe: logins.append(1)
    assert p.run_step(0, {"op": "heartbeat"})["ok"]
    assert logins == [1]


def test_write_is_never_retried_on_login_page(tmp_path):
    kp = FakeKaipoke({"/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/":
                      FakeResp('<input name="form:corporation_id">')})
    p = _probe(kp, tmp_path)
    p.write_allowed_now = True
    with pytest.raises(hp.StopProbe) as e:
        p.request("POST", "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/", pairs=[], kind="form", write=True)
    assert e.value.reason == "session_expired_after_send" and e.value.sent_write
    assert len(kp.calls) == 1


# -----------------------------------------------------------------------------
# main: ログイン情報が出力に出ない・環境変数から消える・止まったら 0 以外
# -----------------------------------------------------------------------------

SECRET = {"corp_id": "CORP-XYZ-123", "user_id": "robot-user-77", "password": "S3cret!Pass"}


def _run_main(tmp_path, plan, capsys, routes=None, login=None, argv_extra=()):
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    kp = FakeKaipoke(routes or {"/kaipokebiz/servlet/ajaxservlet": FakeResp("{}")})

    @contextmanager
    def launcher():
        yield FakeContext(kp), None

    code = hp.main(["--plan", str(plan_path), "--out", str(tmp_path / "out"), *argv_extra],
                   stdin=io.StringIO(json.dumps(SECRET)), launcher=launcher, login=login,
                   rpa_check=lambda: None)
    out = capsys.readouterr()
    return code, out, kp


def test_main_credentials_never_printed(tmp_path, capsys):
    seen = {}

    def login(probe):
        with hp._creds_in_env(probe._creds):
            seen["pw"] = os.environ.get("KAIPOKE_PASSWORD")
            print("login with", os.environ["KAIPOKE_PASSWORD"], os.environ["KAIPOKE_CORP_ID"],
                  os.environ["KAIPOKE_USER_ID"])
        raise RuntimeError("failed for " + probe._creds["password"])

    code, out, _ = _run_main(tmp_path, [{"op": "heartbeat"}], capsys, login=login)
    assert seen["pw"] == SECRET["password"]  # ログインの間だけは環境変数にある
    assert code == hp.EXIT_ERROR
    for v in SECRET.values():
        assert v not in out.out and v not in out.err
    assert "***" in out.out
    for env in hp.CRED_ENV:
        assert env not in os.environ


def test_main_heartbeat_ok_json_lines(tmp_path, capsys):
    code, out, kp = _run_main(tmp_path, [{"op": "heartbeat"}], capsys, login=lambda p: None)
    assert code == hp.EXIT_OK
    lines = [json.loads(x) for x in out.out.splitlines()]
    assert lines[0]["event"] == "start" and lines[0]["modes"] == ["check"]
    step = [x for x in lines if x.get("op") == "heartbeat"][0]
    assert step["ok"] is True
    for v in SECRET.values():
        assert v not in out.out and v not in out.err


def test_main_stop_exits_nonzero_and_skips_later_steps(tmp_path, capsys):
    routes = {"/kaipokebiz/servlet/ajaxservlet": FakeResp("x", status=503)}
    code, out, kp = _run_main(tmp_path, [{"op": "heartbeat"}, {"op": "heartbeat"}], capsys, routes=routes,
                              login=lambda p: None)
    assert code == hp.EXIT_STOPPED
    lines = [json.loads(x) for x in out.out.splitlines()]
    assert [x.get("stop") for x in lines if "step" in x] == ["http_status"]
    assert len(kp.calls) == 1


def test_main_plan_errors_and_bad_stdin(tmp_path, capsys):
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps([{"op": "edit"}]), encoding="utf-8")
    code = hp.main(["--plan", str(plan_path)], stdin=io.StringIO(json.dumps(SECRET)),
                   launcher=None, login=None, rpa_check=lambda: None)
    assert code == hp.EXIT_USAGE
    code = hp.main(["--plan", str(plan_path)], stdin=io.StringIO("not json " + SECRET["password"]))
    assert code == hp.EXIT_USAGE
    out = capsys.readouterr()
    assert SECRET["password"] not in out.out


def test_main_rpa_busy_stops_before_login(tmp_path, capsys):
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps([{"op": "heartbeat"}]), encoding="utf-8")

    def busy():
        raise hp.StopProbe("rpa_running")

    def never():
        raise AssertionError("ログインしてはいけない")

    code = hp.main(["--plan", str(plan_path), "--out", str(tmp_path / "o")], stdin=io.StringIO(json.dumps(SECRET)),
                   launcher=never, login=never, rpa_check=busy)
    assert code == hp.EXIT_STOPPED
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["reason"] == "rpa_running"


def test_drop_patient_keys():
    d = hp.drop_patient_keys({"user": "x", "status": "ok", "screen": {"patient": "y", "time": "1"}, "l": [{"user_name": 1}]})
    assert d == {"status": "ok", "screen": {"time": "1"}, "l": [{}]}


# -----------------------------------------------------------------------------
# 追加 → 削除（$last_added）を作り物のカイポケで
# -----------------------------------------------------------------------------

def _qs(data):
    from urllib.parse import parse_qsl
    return dict(parse_qsl(data or "", keep_blank_values=True))


def _add_routes():
    before = list_html([plan_row("5001", 5, "09:00 ～ 09:35")])
    after_add = list_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5100", 6, "10:00 ～ 10:30", staff=("202",))],
                          token="c" * 40)
    after_del = list_html([plan_row("5001", 5, "09:00 ～ 09:35")], token="d" * 40)
    copy = edit_json()
    r0 = {"insuranceDivision": "01", "discount": "01", "oneCompanyPlant": "1", "planAchievementsDivision": None,
          "estimationDtoList": [_est(None, ("-999",)) for _ in range(4)], "servicePlant": "900",
          "servicePlantList": [{"value": "900"}], "insuranceOtherCategoryName": "-999"}
    r1 = dict(copy["result"], estimationDtoList=[_est("-999") for _ in range(3)], selectedStartHour=None,
              selectedStartMinute1=None, selectedStartMinute2=None, selectedEndHour=None, selectedEndMinute1=None,
              selectedEndMinute2=None, planAchievementsDivision=None)

    def change_est(data):
        q = _qs(data)
        assert q["inPopupAmplifierCount"] == ""
        dtos = [_est(q.get(f"inPopupEstimate{i}", "-999")) for i in (1, 2, 3)]
        return {"result": dict(r1, estimationDtoList=dtos)}

    def end_time(data):
        q = _qs(data)
        h = int(q["inPopupStartHour"])
        return {"result": dict(r1, estimationDtoList=[_est(v) for v in ("01", "01", "03")],
                               selectedStartHour=h, selectedStartMinute1=0, selectedStartMinute2=0,
                               selectedEndHour=h, selectedEndMinute1=9, selectedEndMinute2=0)}

    helper_monthly = {"listDay": ["2026/12/06"], "enableJobDivisionDropdown": True,
                      "jobDivisionList": [{"code": "-999"}, {"code": "03"}, {"code": "07"}],
                      "lsActDateDto": [{"chargeStaff1Id": None, "chargeStaff1JobDivision": None, "chargeStaff2Id": None,
                                        "chargeStaff2JobDivision": None, "chargeStaff2AccompanyFlag": False,
                                        "chargeStaff3Id": None, "chargeStaff3JobDivision": None,
                                        "chargeStaff3AccompanyFlag": False, "listCareHelper": _helpers()}]}
    new_row_json = edit_json(start=(10, 0, 0), end=(10, 3, 0), staff1="202")
    new_row_json["monthly"]["listDay"] = ["2026/12/06"]
    new_row_json["monthly"]["lsActDateDto"][0]["chargeStaff1JobDivision"] = "07"
    return {
        "/bizhnc/monthlyShiftsList": before,
        "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/": [before, after_add],
        # 写しの元 → 足した後の開き直し → 削除の前の開き直し
        "/bizhnc/monthlyShiftAssignPopup/doEditPopup/": [copy, new_row_json, json.loads(json.dumps(new_row_json))],
        "/bizhnc/monthlyShiftAssignPopup/doInitPopup/": {"result": r0, "monthly": {"lsActDateDto": []}},
        "/bizhnc/commonShiftAssignPopup/populateInsurance/": {"result": r1},
        "/bizhnc/monthlyShiftAssignPopup/doClearHelper/": {"monthly": {"lsActDateDto": []}},
        "/bizhnc/commonShiftAssignPopup/changeEstimation/": change_est,
        "/bizhnc/commonShiftAssignPopup/populateEstimationEndTime/": end_time,
        "/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/": {"error": "0", "monthly": helper_monthly},
        "/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/": {"msg": [], "focus": []},
        "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/": after_add,
        "/bizhnc/monthlyShiftsList/ajaxCheckHasRelationHelpers/": {"result": 0, "message": ""},
        "/bizhnc/monthlyShiftsList/checkDeleteMonthlyShiftsFromPopup/": {"result": False, "msg": []},
        "/bizhnc/monthlyShiftsList/dellMonthlyShiftsFromPopup/": after_del,
    }


ADD_STEP = {"op": "add", "ym": YM, "user_id": UID, "day": 6, "start": "10:00", "end": "10:30", "staff1_id": "202",
            "copy_from": {"id_detail": "5001", "day": 5}, "expect": {"day_count": 0}, "commit": True}
DEL_STEP = {"op": "delete", "ym": YM, "user_id": UID, "division": "01", "id_detail": "$last_added", "day": 6,
            "expect": {"start": "10:00", "end": "10:30", "staff1_id": "202"}, "commit": True}


def test_add_check_mode_builds_50_fields(tmp_path):
    kp = FakeKaipoke(_add_routes())
    p = _probe(kp, tmp_path, cli_commit=False)
    res = p.run_step(0, ADD_STEP)
    assert res["verdict"] == "check_ok_stopped_before_write"
    assert set(res["names"]) == APPENDIX_48 | {"inPopupDiscount", "inPopupPlanAchievementsDivision"}
    final = dict(json.loads((tmp_path / "s00_add_body_final.json").read_text(encoding="utf-8")))
    assert final["inPopupPopupMode"] == "add" and final["idMonthlyDetails"] == "0"
    assert final["listDayStr"] == "2026/12/06" and final["inPopupSunPlanFlag"] == "false"
    assert (final["inPopupEndHour"], final["inPopupEndMinute1"], final["inPopupEndMinute2"]) == ("10", "3", "0")
    assert final["chargeStaff1Id1"] == "202" and final["chargeStaff1JobDivision1"] == "07"
    assert final["chargeStaff2Id1"] == "-999" and final["inPopupDiscount"] == "01"
    assert (final["inPopupEstimate1"], final["inPopupEstimate2"], final["inPopupEstimate3"]) == ("01", "01", "03")
    paths = [c[1].rsplit("/", 2)[-2] for c in kp.calls]
    assert paths[2:] == ["doEditPopup", "doInitPopup", "populateInsurance", "doClearHelper", "changeEstimation",
                         "changeEstimation", "changeEstimation", "populateEstimationEndTime", "doDisplayHelper",
                         "validateMonthlyService"]
    clear = [c for c in kp.calls if c[1].endswith("doClearHelper/")][0]
    assert clear[2] == ""  # 追加の doClearHelper は本文なし


def test_add_then_delete_last_added(tmp_path):
    kp = FakeKaipoke(_add_routes())
    p = _probe(kp, tmp_path, cli_commit=True)
    res = p.run_step(0, ADD_STEP)
    assert res["verdict"] == "committed_verified" and p.last_added == "5100"
    res2 = p.run_step(1, DEL_STEP)
    assert res2["verdict"] == "committed_verified" and p.last_added is None
    rel = [c for c in kp.calls if "ajaxCheckHasRelationHelpers" in c[1]][0]
    assert rel[2] == "idMonthlyDetails=5100&daySelected=6"
    assert len([c for c in kp.calls if "dellMonthlyShiftsFromPopup" in c[1]]) == 1


def test_add_commit_refused_when_day_count_differs(tmp_path):
    kp = FakeKaipoke(_add_routes())
    p = _probe(kp, tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**ADD_STEP, "expect": {"day_count": 1}})
    assert e.value.reason == "expect_mismatch" and not e.value.sent_write
    assert not any("regis" in c[1] for c in kp.calls)


def test_delete_check_rejected(tmp_path):
    routes = _add_routes()
    routes["/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/"] = routes["/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"]
    routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"] = [routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"][1]]
    routes["/bizhnc/monthlyShiftsList/checkDeleteMonthlyShiftsFromPopup/"] = {"result": True, "msg": ["x"]}
    p = _probe(FakeKaipoke(routes), tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**DEL_STEP, "id_detail": "5100"})
    assert e.value.reason == "delete_check_rejected"


# -----------------------------------------------------------------------------
# レビューの指摘（12/2）への手当ての試験
# -----------------------------------------------------------------------------

def _plan_main(tmp_path, capsys, plan, routes):
    """main を作り物のカイポケで動かし、step の行だけを返す"""
    code, out, kp = _run_main(tmp_path, plan, capsys, routes=routes, login=lambda p: None,
                              argv_extra=("--commit",))
    lines = [json.loads(x) for x in out.out.splitlines()]
    return code, [x for x in lines if "step" in x and x.get("step") is not None], kp, out


def test_write_timeout_is_reported_unknown(tmp_path, capsys):
    routes = _edit_routes()

    def timeout(data):
        raise TimeoutError("Timeout 60000ms exceeded")
    routes["/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"] = timeout
    code, steps, kp, _ = _plan_main(tmp_path, capsys, [{**EDIT_STEP, "commit": True}], routes)
    assert code != hp.EXIT_OK
    assert steps[0]["verdict"] == "UNKNOWN_check_kaipoke" and steps[0]["write_sent"] is True
    assert len([c for c in kp.calls if "regis" in c[1]]) == 1  # 送り直さない


def test_post_write_verify_failure_is_reported_unknown(tmp_path, capsys):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:40")])
    routes = _edit_routes(after_html, {"error": 1, "msg": ["山田 様 は開けません"]})
    code, steps, _, out = _plan_main(tmp_path, capsys, [{**EDIT_STEP, "commit": True}], routes)
    assert code != hp.EXIT_OK
    assert steps[0]["stop"] == "popup_open_failed"
    assert steps[0]["verdict"] == "UNKNOWN_check_kaipoke" and steps[0]["write_sent"] is True
    assert "stopped_nothing_written" not in out.out
    assert "山田" not in out.out  # メッセージの文は標準出力に出さない


def test_post_write_session_lost_is_reported_unknown(tmp_path, capsys):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:40")])
    routes = _edit_routes(after_html)
    j = edit_json()
    routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"] = [j, FakeResp('<input name="form:corporation_id">')]
    code, steps, _, _ = _plan_main(tmp_path, capsys, [{**EDIT_STEP, "commit": True}], routes)
    assert steps[0]["stop"] == "login_page_returned" and steps[0]["verdict"] == "UNKNOWN_check_kaipoke"


def test_check_mode_stop_is_nothing_written(tmp_path, capsys):
    routes = _edit_routes()
    routes["/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/"] = {"msg": ["Error No: E1234 山田 様"]}
    code, steps, _, out = _plan_main(tmp_path, capsys, [EDIT_STEP], routes)
    assert code == hp.EXIT_STOPPED
    assert steps[0]["verdict"] == "stopped_nothing_written" and steps[0]["write_sent"] is False
    assert steps[0]["detail"]["count"] == 1 and steps[0]["detail"]["codes"] == ["E1234"]
    assert "山田" not in out.out
    assert "山田" in (tmp_path / "out" / "s00_edit_validate.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("v,want", [(True, True), ("true", True), (1, True), ("1", True),
                                    (False, False), (None, False), ("false", False), (0, False), ("0", False),
                                    ("", False)])
def test_accompany_flag_parsing(v, want):
    assert hp.parse_accompany(v) is want


@pytest.mark.parametrize("v", ["yes", "TRUE", 2, 1.0, [], "on"])
def test_accompany_flag_unknown_stops(v):
    with pytest.raises(hp.StopProbe) as e:
        hp.parse_accompany(v)
    assert e.value.reason == "accompany_flag_unknown"


def test_accompany_false_string_not_sent():
    j = edit_json(two_person=True)
    j["monthly"]["lsActDateDto"][0]["chargeStaff2AccompanyFlag"] = "false"
    d = dict(body_for(j))
    assert "chargeStaff2AccompanyFlag1" not in d and d["chargeStaff2Id1"] == "202"
    assert hp.raw_staff_snapshot(j["monthly"])["chargeStaff2AccompanyFlag"] == "false"


def test_staff2_not_in_list_stops():
    j = edit_json(two_person=True)
    j["monthly"]["lsActDateDto"][0]["chargeStaff2Id"] = "999"
    with pytest.raises(hp.StopProbe) as e:
        body_for(j)
    assert e.value.reason == "staff_not_in_list"


def test_job_division_not_in_list_stops():
    j = edit_json(two_person=True)
    j["monthly"]["lsActDateDto"][0]["chargeStaff2JobDivision"] = "05"
    with pytest.raises(hp.StopProbe) as e:
        body_for(j)
    assert e.value.reason == "job_division_not_in_list"


def test_unset_staff_values_are_not_stops():
    j = edit_json()
    j["monthly"]["lsActDateDto"][0].update({"chargeStaff2Id": "-999", "chargeStaff3Id": "",
                                            "chargeStaff2JobDivision": "-999"})
    d = dict(body_for(j))
    assert d["chargeStaff2Id1"] == "-999"


def test_edit_m2_without_list_day_keeps_row_day(tmp_path):
    routes = _edit_routes()
    m2 = json.loads(json.dumps(edit_json()["monthly"]))
    del m2["listDay"]
    routes["/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"] = {"error": "0", "monthly": m2}
    p = _probe(FakeKaipoke(routes), tmp_path)
    res = p.run_step(0, EDIT_STEP)
    assert res["verdict"] == "check_ok_stopped_before_write"
    final = dict(json.loads((tmp_path / "s00_edit_body_final.json").read_text(encoding="utf-8")))
    assert final["listDayStr"] == "2026/12/05"


def test_edit_m2_two_rows_stops(tmp_path):
    routes = _edit_routes()
    m2 = json.loads(json.dumps(edit_json()["monthly"]))
    m2["lsActDateDto"] = m2["lsActDateDto"] * 2
    routes["/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"] = {"error": "0", "monthly": m2}
    p = _probe(FakeKaipoke(routes), tmp_path)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, EDIT_STEP)
    assert e.value.reason == "display_helper_rows_not_one"


def test_edit_m2_other_list_day_stops(tmp_path):
    routes = _edit_routes()
    m2 = json.loads(json.dumps(edit_json()["monthly"]))
    m2["listDay"] = ["2026/12/06"]
    routes["/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"] = {"error": "0", "monthly": m2}
    with pytest.raises(hp.StopProbe) as e:
        _probe(FakeKaipoke(routes), tmp_path).run_step(0, EDIT_STEP)
    assert e.value.reason == "display_helper_list_day_unexpected"


def test_populate_end_time_only_end_fields_are_taken(tmp_path):
    """画面は populateEstimationEndTime の返りで終了の欄だけ上書きする（12/4 の実地で、ほかの欄を
    取り込むと事業所・予定/実績が空になり、曜日の印が false に変わった）。区分などは元のまま"""
    routes = _edit_routes()
    changed = edit_json(est=("01", "01", "01"))["result"]  # 返りの区分 3 は違う値
    routes["/bizhnc/commonShiftAssignPopup/populateEstimationEndTime/"] = {"result": changed}
    p = _probe(FakeKaipoke(routes), tmp_path)
    res = p.run_step(0, {**EDIT_STEP, "set": {"start": "09:10", "end": "09:45"}})
    assert res["verdict"] == "check_ok_stopped_before_write"


def test_body_diff_outside_helper():
    base = [("a", "1"), ("inPopupStartHour", "9"), ("tokenValue", "x")]
    assert hp.body_diff_outside(base, [("a", "1"), ("inPopupStartHour", "10"), ("tokenValue", "y")],
                                set(hp._TIME_FIELDS) | {"tokenValue"}) == []
    assert hp.body_diff_outside(base, [("inPopupStartHour", "9"), ("tokenValue", "x"), ("b", "2")], ()) == ["a", "b"]


def test_regis_rejection_marker_stops(tmp_path):
    rejected = list_html([plan_row("5001", 5, "09:00 ～ 09:35")]).replace(
        "</body>", "<script>restorePopupHNC097807({'a': 1});</script></body>")
    p = _probe(FakeKaipoke(_edit_routes(rejected, edit_json())), tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**EDIT_STEP, "commit": True})
    assert e.value.reason == "write_rejected_by_server" and e.value.sent_write
    assert "restore_popup_call" in e.value.detail["markers"]


def test_response_markers():
    assert hp._restore_popup_called("<script>function restorePopupHNC097807(c){}</script>") is False
    assert hp._restore_popup_called("<script>restorePopupHNC097807(x);</script>") is True
    s = hp.response_messages('<input type="hidden" id="isErrorPopup" value="true">')
    assert hp.rejection_markers(s) == ["is_error_popup"]
    s = hp.response_messages('<div id="zoneMessagePopup"><p>山田様の入力エラー</p></div>')
    assert hp.rejection_markers(s) == ["zoneMessagePopup"] and "山田" not in json.dumps(s, ensure_ascii=False)
    ok = hp.response_messages('<div id="messageZoneHNC097802"><p class="info">登録しました</p></div>')
    assert hp.rejection_markers(ok) == []
    ng = hp.response_messages('<div id="messageZoneHNC097802"><p class="text-error">x</p></div>')
    assert hp.rejection_markers(ng) == ["messageZoneHNC097802"]


def test_no_change_edit_verdict(tmp_path):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:35")])
    p = _probe(FakeKaipoke(_edit_routes(after_html, edit_json())), tmp_path, cli_commit=True)
    res = p.run_step(0, {**EDIT_STEP, "set": {"end": "09:35"}, "commit": True})
    assert res["verdict"] == "committed_unverifiable_no_change" and "CSV" in res["advice"]


def test_after_write_raw_accompany_change_detected(tmp_path):
    after_html = list_html([plan_row("5001", 5, "09:00 ～ 09:40")])
    before = edit_json(two_person=True)
    after = edit_json(end=(9, 4, 0), two_person=True)
    after["monthly"]["lsActDateDto"][0]["chargeStaff2AccompanyFlag"] = "false"
    routes = _edit_routes(after_html)
    routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"] = [before, after]
    routes["/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"] = {"error": "0", "monthly": before["monthly"]}
    p = _probe(FakeKaipoke(routes), tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**EDIT_STEP, "commit": True})
    assert e.value.reason == "staff_fields_changed_after_write"
    assert e.value.detail["detail"] == ["chargeStaff2AccompanyFlag"]


class _Req:
    def __init__(self, url, method="POST", post_data=None):
        self.url, self.method, self.post_data = url, method, post_data


class _Route:
    def __init__(self, req):
        self.request, self.done = req, None

    def abort(self):
        self.done = "abort"

    def continue_(self):
        self.done = "continue"


@pytest.mark.parametrize("path", [
    "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/", "/bizhnc/monthlyShiftsList/dellMonthlyShiftsFromPopup/",
    "/bizhnc/monthlyShiftsList/dellAllMonthlyShiftsFromPopup/", "/bizhnc/careRecordEdit/updateCareRecordForm",
    "/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/", "/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssign",
    "/bizhnc/monthlyShiftsList/doDeployWeeklyShiftAssign/", "/bizhnc/monthlyShiftsList/doMatchAllAssignPlanToAchievement/",
    "/bizhnc/monthlyShiftsList/doReflectX/", "/bizhnc/monthlyShiftsList/doCopyPrevMonth/"])
def test_route_guard_blocks_write_paths(tmp_path, path):
    kp = FakeKaipoke({})
    p = _probe(kp, tmp_path)
    ctx = p.context
    p.install_route_guard()
    assert ctx.routes and ctx.routes[0][0] == "**/*"
    handler = ctx.routes[0][1]
    r = _Route(_Req(hp.BASE + path + "?x=1"))
    handler(r)
    assert r.done == "abort" and p.blocked == [path]


def test_route_guard_allows_reads_and_allowed_write(tmp_path):
    p = _probe(FakeKaipoke({}), tmp_path)
    r = _Route(_Req(hp.BASE + "/bizhnc/careRecordEdit/careRecordViewEdit", "GET"))
    p.route_handler(r)
    assert r.done == "continue"
    # 記録書Ⅱの保存は、許された間だけ通す。一括の操作は許された間でも止める
    p.write_allowed_now, p.write_allowed_paths = True, {"updateCareRecordForm"}
    r = _Route(_Req(hp.BASE + "/bizhnc/careRecordEdit/updateCareRecordForm"))
    p.route_handler(r)
    assert r.done == "continue"
    r = _Route(_Req(hp.BASE + "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"))
    p.route_handler(r)
    assert r.done == "abort"
    r = _Route(_Req(hp.BASE + "/bizhnc/monthlyShiftsList/dellAllMonthlyShiftsFromPopup/"))
    p.route_handler(r)
    assert r.done == "abort"
    p.write_allowed_now = False
    r = _Route(_Req(hp.BASE + "/bizhnc/careRecordEdit/updateCareRecordForm"))
    p.route_handler(r)
    assert r.done == "abort"


def test_route_guard_blocked_write_stops_step(tmp_path):
    p = _probe(FakeKaipoke({"/kaipokebiz/servlet/ajaxservlet": FakeResp("{}")}), tmp_path)
    orig = p.step_heartbeat

    def hb(st):
        p.route_handler(_Route(_Req(hp.BASE + "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/")))
        return orig(st)
    p.step_heartbeat = hb
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {"op": "heartbeat"})
    assert e.value.reason == "route_blocked_write"


@pytest.mark.parametrize("post,method,want", [
    ("isDelete=0&userId=1", "POST", None), ("isDelete=1&userId=1", "POST", "search_is_delete_not_zero"),
    ("userId=1", "POST", "search_is_delete_not_zero"), (None, "GET", None),
    ("isDelete=0&isDelete=1", "POST", "search_is_delete_not_zero")])
def test_route_isdelete_guard(post, method, want):
    assert hp.route_block_reason(hp.BASE + hp.LIST_SEARCH_PATH, method, post) == want


def test_request_isdelete_guard(tmp_path):
    kp = FakeKaipoke({hp.LIST_SEARCH_PATH: "x"})
    p = _probe(kp, tmp_path)
    for body in ([("isDelete", "1")], [("userId", "1")]):
        with pytest.raises(hp.StopProbe) as e:
            p.request("POST", hp.LIST_SEARCH_PATH, pairs=body, kind="page")
        assert e.value.reason == "search_is_delete_not_zero"
    assert kp.calls == []
    with pytest.raises(hp.StopProbe):
        p.request("POST", hp.LIST_SEARCH_PATH, raw="isDelete=2", kind="page")
    p.request("POST", hp.LIST_SEARCH_PATH, pairs=[("isDelete", "0")], kind="page")
    assert len(kp.calls) == 1


def test_event_delete_path_exact():
    assert hp._EVENT_DELETE_PATH.fullmatch("/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssign")
    assert not hp._EVENT_DELETE_PATH.fullmatch("/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssignAll")
    assert not hp._EVENT_DELETE_PATH.fullmatch("/bizhnc/x/deleteIndividualMonthlyShiftAssign")


def test_add_service_type_check_mode(tmp_path):
    kp = FakeKaipoke(_add_routes())
    p = _probe(kp, tmp_path)
    st = {k: v for k, v in ADD_STEP.items() if k not in ("copy_from", "commit")}
    st["service_type"] = "精神基本療養費Ⅰ・准看"
    assert hp.validate_step(st) == []
    res = p.run_step(0, st)
    assert res["verdict"] == "check_ok_stopped_before_write"
    assert res["estimates_from"] == "service_type" and res["estimates"] == ["02", "01", "03"]
    assert not any(c[1].endswith("doEditPopup/") for c in kp.calls)  # 写しの元を開かない


def test_add_service_type_commit_and_reopen_verify(tmp_path):
    routes = _add_routes()
    routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"].pop(0)  # 写しの元は開かない
    kp = FakeKaipoke(routes)
    p = _probe(kp, tmp_path, cli_commit=True)
    st = {k: v for k, v in ADD_STEP.items() if k != "copy_from"}
    st["service_type"] = "基本療養費Ⅰ・准看"
    res = p.run_step(0, st)
    assert res["verdict"] == "committed_verified" and res["estimates"] == ["01", "01", "03"]
    assert len([c for c in kp.calls if c[1].endswith("doEditPopup/")]) == 1  # 足した後の開き直しだけ


def test_add_after_reopen_mismatch_is_unknown(tmp_path):
    routes = _add_routes()
    bad = json.loads(json.dumps(routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"][1]))
    bad["monthly"]["lsActDateDto"][0]["chargeStaff2Id"] = "201"
    routes["/bizhnc/monthlyShiftAssignPopup/doEditPopup/"][1] = bad
    p = _probe(FakeKaipoke(routes), tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, ADD_STEP)
    assert e.value.reason == "after_add_mismatch" and e.value.sent_write
    assert "staff23_not_empty" in e.value.detail["fields"]


def test_add_copy_from_job_division_mismatch_stops(tmp_path):
    kp = FakeKaipoke(_add_routes())
    p = _probe(kp, tmp_path, cli_commit=True)
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**ADD_STEP, "staff1_id": "201"})  # 201 は看護師（03）→ 区分 3 は 01 のはず。写しは 03
    assert e.value.reason == "copy_from_grade_mismatch" and not e.value.sent_write
    assert not any("regis" in c[1] for c in kp.calls)


def test_add_copy_from_unknown_job_mapping_stops(tmp_path):
    routes = _add_routes()
    hm = routes["/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"]["monthly"]
    hm["lsActDateDto"][0]["listCareHelper"][2]["defaultJobDivision"] = "05"
    hm["jobDivisionList"].append({"code": "05"})
    with pytest.raises(hp.StopProbe) as e:
        _probe(FakeKaipoke(routes), tmp_path).run_step(0, ADD_STEP)
    assert e.value.reason == "job_division_mapping_unknown"


def _week_html_fake():
    return ('<html><body><table id="weeklyShifts"><tr><th><a href="?day=20261208">8</a></th></tr></table>'
            '<table id="scheduleShifts"><tr staff-id="301"><th><span>A</span></th><td></td></tr></table>'
            '<form id="initPopupIndividualAdd"><input type="hidden" name="tokenValue" value="' + "t" * 40 + '">'
            '<input type="hidden" name="type" value=""><input type="hidden" name="serviceDate" value="2026/12/08">'
            '<input type="hidden" name="showPopupIndividual" value=""><input type="hidden" name="enforcementDay" value="">'
            '<input type="hidden" name="serviceOfferYm" value=""><input type="hidden" name="staffMemberInternalId" value="">'
            '<input type="hidden" name="currentDate" value="2026/12/08"><input type="hidden" name="isShowPopup" value="0">'
            '</form></body></html>')


def _event_popup(act_date):
    def sel(name, n):
        return f'<select name="{name}">' + "".join(f'<option value="{i}">{i}</option>' for i in range(n)) + "</select>"
    return ('<form id="formIndividualMonthlyShiftAssignPopup">'
            f'<input type="hidden" name="actDate" value="{act_date}">'
            '<input type="hidden" name="staffMemberInternalId" value="301">'
            '<input type="hidden" name="popupIndividualPlanActDivision" value="01">'
            '<input type="radio" name="popupSelectedIndividual" value="1"><input type="radio" name="popupSelectedIndividual" value="2">'
            '<select name="popupIndividualInternalId"><option value="0">-</option></select>'
            '<input type="text" name="popupIndividualName" value="" disabled>'
            + sel("popupIndividualStartHour", 24) + sel("popupIndividualStartMinLeft", 6)
            + sel("popupIndividualStartMinRight", 10) + sel("popupIndividualEndHour", 24)
            + sel("popupIndividualEndMinLeft", 6) + sel("popupIndividualEndMinRight", 10) + "</form>")


EVENT_STEP = {"op": "event_add", "date": "2026-12-08", "staff_id": "301", "start": "13:00", "end": "13:30",
              "title": "会議"}


@pytest.mark.parametrize("act,reason", [("2026/12/07", "act_date_mismatch"), ("xx", "act_date_unrecognized"),
                                        ("2026/12/08,2026/12/09,", "act_date_mismatch")])
def test_event_add_act_date_mismatch_stops(tmp_path, act, reason):
    kp = FakeKaipoke({"/bizhnc/staffSchedule/initIndividualPopup/": _event_popup(act)})
    p = _probe(kp, tmp_path)
    p._week_html = lambda d, t: _week_html_fake()
    assert hp.validate_step(EVENT_STEP) == []
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, EVENT_STEP)
    assert e.value.reason == reason


@pytest.mark.parametrize("act", ["2026/12/08", "2026-12-08", "20261208", "2026/12/08,"])
def test_event_add_act_date_ok(tmp_path, act):
    kp = FakeKaipoke({"/bizhnc/staffSchedule/initIndividualPopup/": _event_popup(act)})
    p = _probe(kp, tmp_path)
    p._week_html = lambda d, t: _week_html_fake()
    res = p.run_step(0, EVENT_STEP)
    assert res["verdict"] == "check_ok_stopped_before_write"
    body = dict(json.loads((tmp_path / "s00_event_add_body_final.json").read_text(encoding="utf-8")))
    assert body["popupIndividualStartHour"] == "13" and body["popupIndividualName"] == "会議"
    from urllib.parse import parse_qsl
    (init,) = [dict(parse_qsl(c[2])) for c in kp.calls if c[1] == "/bizhnc/staffSchedule/initIndividualPopup/"]
    # 12/5 の観察の本文：画面が入れる欄だけ替え、serviceDate・currentDate は週の画面の値のまま
    assert {k: init[k] for k in ("showPopupIndividual", "type", "enforcementDay", "serviceOfferYm",
                                 "staffMemberInternalId", "isShowPopup", "serviceDate", "currentDate")} == {
        "showPopupIndividual": "1", "type": "0", "enforcementDay": "8", "serviceOfferYm": "202612",
        "staffMemberInternalId": "301", "isShowPopup": "1", "serviceDate": "2026/12/08", "currentDate": "2026/12/08"}


def test_event_add_post_write_week_failure_is_unknown(tmp_path, capsys):
    calls = []

    def week(d, t):
        calls.append(1)
        if len(calls) > 1:
            raise hp.StopProbe("week_not_target", [])
        return _week_html_fake()
    routes = {"/bizhnc/staffSchedule/initIndividualPopup/": _event_popup("2026/12/08"),
              "/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/":
                  '<input type="hidden" id="isErrorPopup" value="false">'}
    p = _probe(FakeKaipoke(routes), tmp_path, cli_commit=True)
    p._week_html = week
    with pytest.raises(hp.StopProbe) as e:
        p.run_step(0, {**EVENT_STEP, "commit": True})
    assert e.value.reason == "week_not_target" and not e.value.sent_write
    ev, code = hp.step_failure_event(e.value, p.write_attempted)
    assert ev["verdict"] == "UNKNOWN_check_kaipoke" and ev["write_sent"] is True and code != hp.EXIT_OK


@pytest.mark.parametrize("pw", ['pa"ss\\word', "<p&ss>'x", "日本語パス"])
def test_masking_with_quotes_and_backslashes(tmp_path, capsys, pw):
    sc = hp.Scrubber([pw])
    obj = {"msg": f"failed for {pw}", pw: [pw, 1, None]}
    dumped = json.dumps(sc.obj(obj), ensure_ascii=False)
    assert pw not in dumped and json.dumps(pw)[1:-1] not in dumped
    raw = json.dumps(obj)  # 伏せる前に JSON にしてしまった文字（逃がした形）も伏せる
    assert json.dumps(pw)[1:-1] not in sc.text(raw)
    # main でも、引用符・\ を含むパスワードが出ない
    secret = {"corp_id": "CORP-XYZ-123", "user_id": "robot-user-77", "password": pw}
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps([{"op": "heartbeat"}]), encoding="utf-8")

    @contextmanager
    def launcher():
        yield FakeContext(FakeKaipoke({})), None

    def login(probe):
        raise RuntimeError("failed for " + probe._creds["password"])
    code = hp.main(["--plan", str(plan_path), "--out", str(tmp_path / "o")], stdin=io.StringIO(json.dumps(secret)),
                   launcher=launcher, login=login, rpa_check=lambda: None)
    out = capsys.readouterr()
    assert code == hp.EXIT_ERROR
    for form in (pw, json.dumps(pw)[1:-1], json.dumps(pw, ensure_ascii=False)[1:-1]):
        assert form not in out.out and form not in out.err


def test_saved_artifacts_mask_token(tmp_path):
    p = _probe(FakeKaipoke({}), tmp_path)
    tok = "Z" * 40
    p.remember_token(tok)
    p.save("a.html", f'<input type="hidden" name="tokenValue" value="{tok}"><input value="q9q9q9q9q9" name="tokenValue">')
    text = (tmp_path / "a.html").read_text(encoding="utf-8")
    assert tok not in text and "q9q9q9q9q9" not in text and "***(40)" in text
    p.save("b.json", {"tokenValue": "secret-token-1", "x": [{"tokenValue": "secret-token-2"}], "y": f"t={tok}"})
    text = (tmp_path / "b.json").read_text(encoding="utf-8")
    assert "secret-token" not in text and tok not in text


def test_main_sets_umask_and_restores(tmp_path, capsys, monkeypatch):
    calls = []
    real = os.umask

    def fake(mask):
        calls.append(mask)
        return real(mask)
    monkeypatch.setattr(hp.os, "umask", fake)
    _run_main(tmp_path, [{"op": "heartbeat"}], capsys, login=lambda p: None)
    assert calls[0] == 0o077 and len(calls) == 2  # 077 にして、終わったら元に戻す


def test_list_day_day_only_uses_ym():
    """12/4 の実地：doEditPopup の listDay は日だけ（["14"]）で返った"""
    assert hp.format_list_day("14", "202612") == "2026/12/14"
    assert hp.format_list_day("14") == ""
    assert hp.check_list_day({"listDay": ["14"]}, "202612", 14) == "2026/12/14"
    with pytest.raises(hp.StopProbe):
        hp.check_list_day({"listDay": ["15"]}, "202612", 14)


def test_merge_popup_result_keeps_fields_missing_in_update():
    """12/4 の実地：populateEstimationEndTime の返りに無い欄を消さない"""
    base = {"oneCompanyPlant": 195224, "planAchievementsDivision": "01", "selectedEndHour": 12}
    got = hp.merge_popup_result(base, {"selectedEndHour": 13, "planAchievementsDivision": None})
    assert got == {"oneCompanyPlant": 195224, "planAchievementsDivision": "01", "selectedEndHour": 13}


def test_staff_fields_explicit_job_overrides_unset_default():
    """12/4 の実地：既定の職種が -999 の職員がいる。明示した職種で送る"""
    M = {"enableJobDivisionDropdown": True,
         "jobDivisionList": [{"value": "-999"}, {"value": "03"}, {"value": "07"}],
         "lsActDateDto": [{"chargeStaff1Id": "-999", "chargeStaff1JobDivision": "-999",
                           "chargeStaff2Id": "-999", "chargeStaff2JobDivision": "-999",
                           "chargeStaff3Id": "-999", "chargeStaff3JobDivision": "-999",
                           "listCareHelper": [{"value": "-999", "defaultJobDivision": "-999"},
                                              {"value": "4601519", "defaultJobDivision": "-999"}]}]}
    got = dict(hp.staff_fields(M, "88", {(1, 1): ("4601519", "03")}))
    assert got["chargeStaff1Id1"] == "4601519" and got["chargeStaff1JobDivision1"] == "03"
    got = dict(hp.staff_fields(M, "88", {(1, 1): "4601519"}))
    assert got["chargeStaff1JobDivision1"] == "-999"
    assert hp.validate_step({"op": "add", "ym": "202612", "user_id": "1", "day": 1, "start": "10:00",
                             "end": "10:35", "staff1_id": "2", "service_type": "x", "job_division": "05"})
