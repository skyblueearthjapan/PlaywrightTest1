# -*- coding: utf-8 -*-
"""lib/kaipoke_actual.py・lib/kaipoke_popup.py（段階 3：月の実績）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_kaipoke_actual.py -q
"""

import json
import sys
import types
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_actual as ka  # noqa: E402
import lib.kaipoke_popup as kp  # noqa: E402
import lib.kaipoke_session as ks  # noqa: E402
from commands import actual_time_edit as ate  # noqa: E402
from tests.test_http_probe import (  # noqa: E402
    APPENDIX_48,
    FakeKaipoke,
    FakeResp,
    POPUP_FORM,
    STATIC,
    TOKEN,
    UID,
    YM,
    edit_json,
)
from tools import http_probe as hp  # noqa: E402

MONTH = "2026-12"
LOGIN_HTML = '<html><input id="form:corporation_id" name="form:corporation_id"></html>'
REGIS = "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"
SEARCH = "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/"
ENTRY = "/bizhnc/monthlyShiftsList"
EDIT = "/bizhnc/monthlyShiftAssignPopup/doEditPopup/"
DH = "/bizhnc/monthlyShiftAssignPopup/doDisplayHelper/"
VALIDATE = "/bizhnc/monthlyShiftAssignPopup/validateMonthlyService/"
POPULATE = "/bizhnc/commonShiftAssignPopup/populateEstimationEndTime/"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(ks, "ENGINE_CONFIG_PATH", tmp_path / "engine.json")
    monkeypatch.setattr(ka, "is_stop_requested", lambda: False)


# -----------------------------------------------------------------------------
# 作り物のデータ（一覧の行は職員の名前つき）
# -----------------------------------------------------------------------------

def actual_row(id_detail, day, time, staff=(("201", "熊澤 妙子"),), ins="88", record=True, uid=UID):
    staff_html = "".join(
        f'<tr><td class="job-type"><i class="job-type-icon job-type-03"></i></td>'
        f'<td><a onclick="submitLinkTabHelper({sid});" href="#">{name}</a></td></tr>' for sid, name in staff)
    rec = (f'<div class="record-time"><a onclick="submitForm123({uid}, 7001)">'
           f'<span class="time-difference-care-record-document2">08:00 ～ 08:30</span></a></div>') if record else ""
    cell = (f'<div class="service-detail-area"><div class="service-name">'
            f'<a onclick="showHNC097807Edit(\'{YM}\', \'{uid}\', \'02\', \'{id_detail}\', \'{day}\', \'{ins}\', '
            f'\'HNC097802\')">S</a></div><div class="service-time-flex-container">'
            f'<div class="achievement-service">{time}</div>{rec}</div></div>')
    return (f'<tr><td class="tac nowrap"> {day} </td><td class="tac">x</td>'
            f'<td><div class="service-detail-flex-container">{cell}</div></td>'
            f'<td class="staff-list"><table><tbody>{staff_html}</tbody></table></td><td></td></tr>')


def page_html(rows, token=TOKEN, users=True):
    """一覧の画面（利用者の選びつき）"""
    sel = ('<div id="user_search"><select><option value="">選択</option>'
           '<option value="1001">青栁 あい</option><option value="1002">山田 太郎（ヤマダ）</option>'
           '<option value="1003">佐藤 花子</option><option value="1004">佐藤　花子</option></select></div>'
           if users else "")
    return (f'<html><body>{sel}'
            f'<form action="/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/" method="POST" id="monthlyShiftsForm">'
            f'<input type="hidden" name="tokenValue" value="{token}">'
            f'<input type="hidden" name="serviceOfferYm" value="{YM}">'
            f'<input type="hidden" name="serviceStringOfferYmd" value="{YM}">'
            f'<input type="hidden" name="userId" class="userId" value="{UID}">'
            f'<input type="hidden" name="isDelete" value="0">'
            f'<table><tbody>{"".join(rows)}</tbody></table></form>'
            + POPUP_FORM % {"token": token, "uid": UID} + "</body></html>")


def actual_json(start=(9, 0, 0), end=(9, 3, 5), **kw):
    j = edit_json(start=start, end=end, division="02", **kw)
    j["monthly"]["listDay"] = ["5"]  # 12/4 の実地：doEditPopup の listDay は日だけ
    return j


def item(**kw):
    it = {"item_id": "i1", "user_name": "青栁あい", "day": 5, "old_start": "09:00", "old_end": "09:35",
          "staff1": "熊澤妙子", "new_start": "09:10", "new_end": "09:45", "care_record": None}
    it.update(kw)
    return it


BEFORE = page_html([actual_row("5001", 5, "09:00 ～ 09:35")])
AFTER = page_html([actual_row("5002", 5, "09:10 ～ 09:45")], token="b" * 40)  # 編集で行の番号が新しくなる


def routes(before=BEFORE, after=AFTER, first=None, after_json=None, dh=None):
    j = first or actual_json()
    r = {
        ENTRY: before,
        SEARCH: before,
        EDIT: [j, after_json or actual_json(start=(9, 1, 0), end=(9, 4, 5),
                                            two_person=bool(j["monthly"]["lsActDateDto"][0].get("chargeStaff2Id")))],
        POPULATE: {"result": {**j["result"], "selectedEndHour": 9, "selectedEndMinute1": 4,
                              "selectedEndMinute2": 5, "oneCompanyPlant": None, "monPlanFlag": True}},
        DH: dh or {"error": "0", "monthly": j["monthly"]},
        VALIDATE: {"msg": [], "focus": []},
        REGIS: after,
    }
    return r


class FakeConn:
    def __init__(self, kpk, page=None):
        self.context = types.SimpleNamespace(request=kpk)
        self.page = page
        self.relogins = 0

    def read(self, fn):
        try:
            return fn(self)
        except ks.SessionLost:
            self.relogins += 1
            try:
                return fn(self)
            except ks.SessionLost:
                raise ks.ConnectorError("login_page_returned") from None


class FakeSession:
    def __init__(self, conn):
        self.conn = conn
        self.calls = 0

    def call(self, fn, timeout=None):
        self.calls += 1
        return fn(self.conn)


def run(kpk, items, dry_run=False, **kw):
    sess = FakeSession(FakeConn(kpk, kw.pop("page", None)))
    res = ka.run_actual_time_http(items, MONTH, dry_run=dry_run, session=sess, log=lambda *_: None,
                                  sleep=lambda s: None, **kw)
    return res, sess


def sent(kpk, path):
    return [dict(parse_qsl(c[2] or "", keep_blank_values=True)) for c in kpk.calls if c[1] == path]


def sent_pairs(kpk, path):
    return [parse_qsl(c[2] or "", keep_blank_values=True) for c in kpk.calls if c[1] == path]


# -----------------------------------------------------------------------------
# 旗：既定は今のまま
# -----------------------------------------------------------------------------

class Boom:
    def call(self, *a, **k):
        raise AssertionError("rpa のときは接続を使わない")


def test_flag_default_is_rpa_and_calls_rpa_unchanged():
    assert ks.get_engine("actual") == "rpa" and ks.get_engine("care_record") == "rpa"
    got = []

    def rpa(items, month, dry_run, headless, progress_callback):
        got.append((items, month, dry_run, headless, progress_callback))
        return {"from": "rpa"}
    cb = object()
    assert ka.actual_time_with_engine(rpa, ["x"], MONTH, dry_run=True, headless=False, progress_callback=cb,
                                      session=Boom()) == {"from": "rpa"}
    assert ka.care_record_with_engine(rpa, ["y"], MONTH, dry_run=False, headless=True, progress_callback=None,
                                      session=Boom()) == {"from": "rpa"}
    assert got == [(["x"], MONTH, True, False, cb), (["y"], MONTH, False, True, None)]


def test_flags_are_saved_and_read(tmp_path):
    ks.save_engine_config({"actual": "http"})
    assert ks.get_engine("actual") == "http" and ks.get_engine("care_record") == "rpa"
    with pytest.raises(ValueError):
        ks.save_engine_config({"care_record": "fast"})


def test_http_flag_dispatches_to_http(monkeypatch):
    seen = {}
    monkeypatch.setattr(ka, "run_actual_time_http", lambda *a, **k: seen.setdefault("k", k) and {"from": "http"})
    ks.save_engine_config({"actual": "http", "care_record": "http"})
    ka.actual_time_with_engine(lambda *a, **k: 1 / 0, [], MONTH, dry_run=True, headless=True)
    assert seen["k"]["care_engine"] == "http"


# -----------------------------------------------------------------------------
# 純粋な関数：http_probe から写したものが同じ結果になる（片方だけ直すと落ちる）
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("kw", [{}, {"two_person": True}, {"division": "02"}, {"est": ("02", "01", "03")}])
def test_popup_body_same_as_probe(kw):
    j = edit_json(**kw)
    args = dict(mode="edit", ym=YM, user_id=UID, radio_insurance="88", token=TOKEN, name_screen="HNC097802",
                id_detail="5001", day_selected="5", times={"start": "09:10", "end": "09:45"})
    assert kp.build_popup_body(STATIC, j["result"], j["monthly"], **args) == \
        hp.build_popup_body(STATIC, j["result"], j["monthly"], **args)
    assert kp.raw_staff_snapshot(j["monthly"]) == hp.raw_staff_snapshot(j["monthly"])


def test_list_rows_and_helpers_same_as_probe():
    html = page_html([actual_row("5001", 5, "09:00 ～ 09:35", staff=(("201", "A"), ("202", "B")))])
    assert kp.parse_list_rows(html) == hp.parse_list_rows(html)
    assert kp.list_day_str({"listDay": ["14"]}, "202612") == hp.list_day_str({"listDay": ["14"]}, "202612") \
        == "2026/12/14"
    assert kp.response_messages(BEFORE) == hp.response_messages(BEFORE)
    assert kp.merge_popup_result({"a": 1}, {"a": None, "b": 2}) == hp.merge_popup_result({"a": 1}, {"a": None, "b": 2})


def test_entries_have_rpa_shape():
    html = page_html([actual_row("5001", 5, "09:00 ～ 09:35", staff=(("201", "熊澤 妙子"), ("202", "小西 花")))])
    (e,) = kp.collect_actual_entries_html(html)
    assert e["day"] == "5" and e["onclick_day"] == "5"
    assert e["staff1"] == "熊澤 妙子" and e["staff_all"] == ["熊澤 妙子", "小西 花"]
    assert e["staff_ids"] == ["201", "202"]
    assert e["achievement"] == "09:00 ～ 09:35" and e["record_time"] == "08:00 ～ 08:30"
    assert e["record_onclick"].startswith("submitForm123") and e["row"]["id_detail"] == "5001"
    # RPA の行の特定がそのまま使える
    target, why = ate.find_target([e], 5, "09:00", "熊澤妙子", "09:35")
    assert why is None and target is e
    # 予定の行（01）は読まない
    assert kp.collect_actual_entries_html(page_html([actual_row("5001", 5, "09:00 ～ 09:35").replace(
        "'02'", "'01'")])) == []


def test_resolve_user():
    users = kp.parse_user_options(BEFORE)
    assert [u["id"] for u in users] == ["1001", "1002", "1003", "1004"]
    assert ka.resolve_user(users, "青柳 あい") == ("1001", None)     # 異体字（栁/柳）は今の RPA の表でそろえる
    assert ka.resolve_user(users, "青栁") == (None, None)            # 姓だけは当てない（完全一致）
    assert ka.resolve_user(users, "青栁あい") == ("1001", None)
    assert ka.resolve_user(users, "山田太郎") == ("1002", None)       # 括弧の注記を除く
    uid, note = ka.resolve_user(users, "佐藤花子")                     # 2 人に当たる → 決めない
    assert uid is None and "2 人" in note


# -----------------------------------------------------------------------------
# 実績の時刻：送る本文
# -----------------------------------------------------------------------------

def test_time_only_edit_body_is_proven_48_fields_and_only_times_change():
    kpk = FakeKaipoke(routes())
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d.get("reason")) == ("success", None), d
    (body,) = sent_pairs(kpk, REGIS)
    names = [k for k, _ in body]
    assert len(names) == 48 and set(names) == APPENDIX_48
    b = dict(body)
    assert (b["inPopupStartHour"], b["inPopupStartMinute1"], b["inPopupStartMinute2"]) == ("9", "1", "0")
    assert (b["inPopupEndHour"], b["inPopupEndMinute1"], b["inPopupEndMinute2"]) == ("9", "4", "5")
    assert b["planAchievementDivision"] == "02" and b["listDayStr"] == "2026/12/05"
    assert b["idMonthlyDetails"] == "5001" and b["chargeStaff1Id1"] == "201"
    # populateEstimationEndTime の返りは終了の 3 欄だけ取り込む（会社・曜日の印は元のまま）
    assert b["inPopupOneCompany"] == "1" and b["inPopupMonPlanFlag"] == "false"
    # 確認の段に送った本文と、登録に送った本文は同じ
    assert sent_pairs(kpk, VALIDATE)[0] == body
    # 時刻のほかは doEditPopup から組んだ本文と同じ
    j = actual_json()
    base = hp.build_popup_body(STATIC, j["result"], j["monthly"], mode="edit", ym=YM, user_id=UID,
                               radio_insurance="88", token=TOKEN, name_screen="HNC097802", id_detail="5001",
                               day_selected="5", list_day="2026/12/05")
    assert kp.body_diff_outside(base, body, kp._TIME_FIELDS) == []


def test_end_only_change_does_not_call_populate():
    kpk = FakeKaipoke(routes(after=page_html([actual_row("5002", 5, "09:00 ～ 09:45")]),
                             after_json=actual_json(end=(9, 4, 5))))
    res, _ = run(kpk, [item(new_start="09:00")])
    assert res["details"][0]["status"] == "success"
    assert not sent(kpk, POPULATE)


def test_new_id_after_write_is_found_by_times_and_reopened():
    kpk = FakeKaipoke(routes())
    res, _ = run(kpk, [item()])
    assert res["success"] == 1
    opened = sent(kpk, EDIT)
    assert [o["idMonthlyDetails"] for o in opened] == ["5001", "5002"]  # 書いた後は新しい番号で開き直す
    assert len(sent(kpk, REGIS)) == 1


def test_each_item_rereads_list_after_write():
    after2 = page_html([actual_row("5002", 5, "09:10 ～ 09:45"), actual_row("5003", 6, "10:10 ～ 10:45")],
                       token="c" * 40)
    before2 = page_html([actual_row("5002", 5, "09:10 ～ 09:45"), actual_row("5003", 6, "10:00 ～ 10:35")],
                        token="b" * 40)
    j2 = actual_json(start=(10, 0, 0), end=(10, 3, 5))
    j2["monthly"]["listDay"] = ["6"]
    r = routes(before=page_html([actual_row("5001", 5, "09:00 ～ 09:35"), actual_row("5003", 6, "10:00 ～ 10:35")]))
    r[SEARCH] = [r[SEARCH], before2]
    r[EDIT] = [actual_json(), actual_json(start=(9, 1, 0), end=(9, 4, 5)), j2,
               actual_json(start=(10, 1, 0), end=(10, 4, 5))]
    r[DH] = [{"error": "0", "monthly": actual_json()["monthly"]}, {"error": "0", "monthly": j2["monthly"]}]
    r[REGIS] = [AFTER, after2]
    kpk = FakeKaipoke(r)
    res, _ = run(kpk, [item(), item(item_id="i2", day=6, old_start="10:00", old_end="10:35", new_start="10:10",
                                    new_end="10:45")])
    assert [d["status"] for d in res["details"]] == ["success", "success"], res["details"]
    searches = sent(kpk, SEARCH)
    assert len(searches) == 2 and searches[1]["tokenValue"] == "b" * 40  # 登録の返りの token で読み直す
    assert sent(kpk, REGIS)[1]["tokenValue"] == "b" * 40


def test_two_staff_row_keeps_staff2_and_accompany():
    two = actual_json(two_person=True)
    before = page_html([actual_row("5001", 5, "09:00 ～ 09:35", staff=(("201", "熊澤 妙子"), ("202", "小西 花")))])
    after = page_html([actual_row("5002", 5, "09:10 ～ 09:45", staff=(("201", "熊澤 妙子"), ("202", "小西 花")))])
    kpk = FakeKaipoke(routes(before=before, after=after, first=two))
    res, _ = run(kpk, [item()])
    assert res["details"][0]["status"] == "success", res["details"]
    (b,) = sent(kpk, REGIS)
    assert b["chargeStaff2Id1"] == "202" and b["chargeStaff2AccompanyFlag1"] == "true"
    assert b["chargeStaff2JobDivision1"] == "07" and len(sent_pairs(kpk, REGIS)[0]) == 49


def test_two_staff_lost_after_write_is_unknown():
    two = actual_json(two_person=True)
    before = page_html([actual_row("5001", 5, "09:00 ～ 09:35", staff=(("201", "熊澤 妙子"), ("202", "小西 花")))])
    after = page_html([actual_row("5002", 5, "09:10 ～ 09:45", staff=(("201", "熊澤 妙子"), ("202", "小西 花")))])
    kpk = FakeKaipoke(routes(before=before, after=after, first=two,
                             after_json=actual_json(start=(9, 1, 0), end=(9, 4, 5))))  # 2 人目が消えた
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "verify_failed")
    assert "staff_fields_changed_after_write" in d["message"]


def test_job_minus_999_is_kept_as_is():
    j = actual_json()
    j["monthly"]["lsActDateDto"][0]["chargeStaff1JobDivision"] = "-999"
    after_j = actual_json(start=(9, 1, 0), end=(9, 4, 5))
    after_j["monthly"]["lsActDateDto"][0]["chargeStaff1JobDivision"] = "-999"
    kpk = FakeKaipoke(routes(first=j, after_json=after_j))
    res, _ = run(kpk, [item()])
    assert res["details"][0]["status"] == "success", res["details"]
    assert sent(kpk, REGIS)[0]["chargeStaff1JobDivision1"] == "-999"
    assert sent(kpk, VALIDATE)[0]["chargeStaff1JobDivision1"] == "-999"


# -----------------------------------------------------------------------------
# 実績の時刻：書く前に止める（書いていない＝流し直してよい）
# -----------------------------------------------------------------------------

def test_dry_run_stops_after_validate():
    kpk = FakeKaipoke(routes())
    res, _ = run(kpk, [item()], dry_run=True)
    assert res["details"][0]["status"] == "dry_run_ok" and res["dry_run_ok"] == 1
    assert sent(kpk, VALIDATE) and not sent(kpk, REGIS)


def test_validate_rejected_is_register_failed_without_write():
    r = routes()
    r[VALIDATE] = {"msg": ["時間が重なっています"], "focus": ["x"]}
    kpk = FakeKaipoke(r)
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "register_failed") and d["messages"] == ["時間が重なっています"]
    assert not sent(kpk, REGIS)


@pytest.mark.parametrize("mutate,reason", [
    (lambda j: j["result"].update(planAchievementsDivision="01"), "not_actual"),
    (lambda j: j["result"].update(selectedEndMinute1=4), "dialog_mismatch"),
    (lambda j: j["monthly"]["lsActDateDto"][0].update(chargeStaff1Id="203"), "dialog_mismatch"),
    (lambda j: j["result"].update(fixedFormMedical=1), "locked"),
    (lambda j: j["monthly"].update(listDay=["6"]), "dialog_mismatch"),
    (lambda j: j["monthly"]["lsActDateDto"][0].update(chargeStaff2AccompanyFlag="maybe"), "staff_changed"),
])
def test_popup_checks_stop_before_write(mutate, reason):
    j = actual_json()
    mutate(j)
    kpk = FakeKaipoke(routes(first=j))
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", reason), d
    assert not sent(kpk, REGIS)


def test_display_helper_changing_staff_is_staff_changed():
    j = actual_json()
    m2 = json.loads(json.dumps(j["monthly"]))
    m2["lsActDateDto"][0]["chargeStaff1JobDivision"] = "07"
    kpk = FakeKaipoke(routes(first=j, dh={"error": "0", "monthly": m2}))
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "staff_changed") and d["fields"] == ["chargeStaff1JobDivision1"]
    assert not sent(kpk, REGIS)


def test_list_level_results_match_rpa():
    kpk = FakeKaipoke(routes(before=page_html([actual_row("5002", 5, "09:10 ～ 09:45")])))
    res, _ = run(kpk, [item(), item(item_id="i2", old_start="08:00", old_end="08:30", new_start="08:05",
                                    new_end="08:30"), item(item_id="i3", new_start="09:00", new_end="09:35")])
    got = {d["item_id"]: (d["status"], d.get("reason")) for d in res["details"]}
    assert got == {"i1": ("skipped", "already_applied"), "i2": ("failed", "entry_not_found"),
                   "i3": ("skipped", "no_change")}
    assert not sent(kpk, EDIT)


def test_care_insurance_row_is_not_sent():
    kpk = FakeKaipoke(routes(before=page_html([actual_row("5001", 5, "09:00 ～ 09:35", ins="01")])))
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "open_failed") and "insurance_not_supported" in d["message"]
    assert not sent(kpk, EDIT)


def test_unknown_user_is_skipped():
    kpk = FakeKaipoke(routes())
    res, _ = run(kpk, [item(user_name="知らない人", care_record={"old_start": "08:00", "old_end": "08:30"})])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("skipped", "user_not_found")
    assert d["care_record_status"] == "skipped" and d["care_record_reason"] == "actual_skipped:user_not_found"


def test_session_lost_before_write_relogins_once_and_redoes_item():
    r = routes()
    r[SEARCH] = [FakeResp(LOGIN_HTML, url="https://r.kaipoke.biz/biztop/"), BEFORE]
    kpk = FakeKaipoke(r)
    res, sess = run(kpk, [item()])
    assert res["details"][0]["status"] == "success"
    assert sess.conn.relogins == 1 and len(sent(kpk, REGIS)) == 1


def test_transport_failures_twice_stop_the_rest():
    r = routes()
    r[EDIT] = FakeResp("x", status=500)
    kpk = FakeKaipoke(r)
    items = [item(item_id=f"i{n}", day=5) for n in range(3)]
    res, _ = run(kpk, items)
    got = [(d["status"], d["reason"]) for d in res["details"]]
    assert got == [("failed", "exception"), ("failed", "exception"), ("skipped", "stopped")]
    assert res["stopped"] is True and not sent(kpk, REGIS)


def test_users_unreadable_fails_whole_job_before_anything():
    kpk = FakeKaipoke(routes(before=page_html([], users=False)))
    with pytest.raises(kp.PopupStop):
        run(kpk, [item()])


# -----------------------------------------------------------------------------
# 実績の時刻：書いた後に止まった＝書いたか分からない（流し直さない）
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("regis", [
    FakeResp(LOGIN_HTML, url="https://r.kaipoke.biz/biztop/"),       # 送った後にセッション切れ
    FakeResp("x", status=502),                                       # 返りが 5xx
    page_html([actual_row("5001", 5, "09:00 ～ 09:35")]),            # 一覧で新しい時刻が見えない
    page_html([actual_row("5002", 5, "09:10 ～ 09:45")]).replace(
        "</body>", '<input type="hidden" id="isErrorPopup" value="true"></body>'),  # 失敗の印
], ids=["session_expired_after_send", "http_502", "not_visible_in_list", "error_marker"])
def test_write_then_failure_is_unknown_and_not_retried(regis):
    kpk = FakeKaipoke(routes(after=regis))
    res, sess = run(kpk, [item(care_record={"old_start": "08:00", "old_end": "08:30"}), item(item_id="i2", day=5)])
    d1, d2 = res["details"]
    assert (d1["status"], d1["reason"]) == ("error", "verify_failed"), d1
    assert "カイポケで確かめて" in d1["message"]
    assert d1["care_record_status"] == "skipped" and d1["care_record_reason"] == "actual_not_applied"
    assert (d2["status"], d2["reason"]) == ("skipped", "stopped")   # 残りは止める
    assert len(sent(kpk, REGIS)) == 1 and sess.conn.relogins == 0  # 送り直さない
    assert res["stopped"] is True


def test_write_exception_is_unknown():
    r = routes()

    def boom(data):
        raise TimeoutError("timeout")
    r[REGIS] = boom
    kpk = FakeKaipoke(r)
    res, _ = run(kpk, [item()])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "verify_failed") and "TimeoutError" in d["message"]
    assert len([c for c in kpk.calls if c[1] == REGIS]) == 1


def test_session_lost_on_reopen_after_write_is_unknown_without_relogin():
    r = routes()
    r[EDIT] = [actual_json(), FakeResp(LOGIN_HTML)]
    kpk = FakeKaipoke(r)
    res, sess = run(kpk, [item()])
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("error", "verify_failed")
    assert sess.conn.relogins == 0 and len(sent(kpk, REGIS)) == 1


def test_call_timeout_is_unknown_and_stops():
    class TimeoutSession:
        conn = None

        def __init__(self):
            self.n = 0

        def call(self, fn, timeout=None):
            self.n += 1
            if self.n == 1:
                return [{"id": "1001", "name": "青栁 あい"}]
            raise ks.ConnectorError("call_timeout", "300s")
    res = ka.run_actual_time_http([item(), item(item_id="i2")], MONTH, dry_run=False, session=TimeoutSession(),
                                  log=lambda *_: None)
    assert [(d["status"], d["reason"]) for d in res["details"]] == [("error", "verify_failed"),
                                                                     ("skipped", "stopped")]


# -----------------------------------------------------------------------------
# 記録書Ⅱ（接続の page で今の手順をそのまま）と 11/5 の見張り
# -----------------------------------------------------------------------------

class FakeCrt:
    def __init__(self, monkeypatch, result=None, left_open=False):
        from commands import care_record_time_edit as crt
        self.crt = crt
        self.calls = []
        self.result = result
        self.left_open = left_open
        monkeypatch.setattr(crt, "edit_care_record_time", self.edit)
        monkeypatch.setattr(crt, "_on_edit_screen", lambda page: self.left_open if self.calls else False)

    def edit(self, page, user, cr_item, month, dry_run=True):
        self.calls.append((user, dict(cr_item), month, dry_run))
        st = self.result or ("dry_run_ok" if dry_run else "success")
        return self.crt._detail(user, cr_item, st)


def _no_page(page, month, user):
    return None


def test_actual_then_care_record_on_connector_page(monkeypatch):
    fc = FakeCrt(monkeypatch)
    monkeypatch.setattr(ka, "_open_schedule_page", _no_page)
    r = routes()
    r[SEARCH] = [BEFORE, AFTER, AFTER]  # 実績の前・記録書Ⅱの前・保存の後
    kpk = FakeKaipoke(r)
    res, _ = run(kpk, [item(care_record={"old_start": "08:00", "old_end": "08:30"})], page=object())
    d = res["details"][0]
    assert d["status"] == "success" and d["care_record_status"] == "success", d
    (user, cr, month, dry) = fc.calls[0]
    assert (cr["actual_start"], cr["actual_end"]) == ("09:10", "09:45") and not dry  # 書いた後の時刻で探す
    assert res["care_record"]["success"] == 1


def test_care_record_save_changing_actual_staff_is_flagged(monkeypatch):
    FakeCrt(monkeypatch)
    monkeypatch.setattr(ka, "_open_schedule_page", _no_page)
    changed = page_html([actual_row("5002", 5, "09:10 ～ 09:45", staff=(("202", "小西 花"),))])
    r = routes()
    r[SEARCH] = [BEFORE, AFTER, changed]
    kpk = FakeKaipoke(r)
    res, _ = run(kpk, [item(care_record={"old_start": "08:00", "old_end": "08:30"})], page=object())
    d = res["details"][0]
    assert d["status"] == "success"
    assert (d["care_record_status"], d["care_record_reason"]) == ("failed", "verify_other_field_changed")
    assert "実績の担当が変わった" in d["care_record_detail"]["message"]
    assert "actual_staff" in d["care_record_detail"]["fields"]


def test_care_record_dry_run_uses_old_actual_times_and_no_staff_recheck(monkeypatch):
    fc = FakeCrt(monkeypatch)
    monkeypatch.setattr(ka, "_open_schedule_page", _no_page)
    kpk = FakeKaipoke(routes())
    res, _ = run(kpk, [item(care_record={"old_start": "08:00", "old_end": "08:30"})], dry_run=True, page=object())
    d = res["details"][0]
    assert d["status"] == "dry_run_ok" and d["care_record_status"] == "dry_run_ok"
    assert (fc.calls[0][1]["actual_start"], fc.calls[0][3]) == ("09:00", True)
    assert len(sent(kpk, SEARCH)) == 2  # 実績・記録書Ⅱの前だけ（保存していないので読み直さない）


def test_care_record_left_open_stops_rest(monkeypatch):
    FakeCrt(monkeypatch, result="save_maybe_saved", left_open=True)
    monkeypatch.setattr(ka, "_open_schedule_page", _no_page)
    r = routes()
    r[SEARCH] = [BEFORE, AFTER]
    kpk = FakeKaipoke(r)
    res, _ = run(kpk, [item(care_record={"old_start": "08:00", "old_end": "08:30"}), item(item_id="i2")],
                 page=object())
    assert res["details"][1]["reason"] == "edit_screen_left_open" and res["stopped"] is True


def test_care_record_engine_rpa_runs_after_actuals(monkeypatch):
    seen = {}

    def rpa_care(items, month, dry_run, headless):
        seen["items"] = items
        return {"details": [{"item_id": items[0]["item_id"], "status": "success"}]}
    kpk = FakeKaipoke(routes())
    res, _ = run(kpk, [item(care_record={"old_start": "08:00", "old_end": "08:30"})], care_engine="rpa",
                 rpa_care_run=rpa_care)
    d = res["details"][0]
    assert d["status"] == "success" and d["care_record_status"] == "success"
    (cr,) = seen["items"]
    assert cr["user_name"] == "青栁あい" and (cr["actual_start"], cr["new_start"]) == ("09:10", "09:10")


def test_care_record_only_http(monkeypatch):
    FakeCrt(monkeypatch)
    monkeypatch.setattr(ka, "_open_schedule_page", _no_page)
    from commands import care_record_time_edit as crt
    items, errs = crt.validate_request(MONTH, [{
        "item_id": "k1", "date": "2026-12-05", "patient": "青栁あい", "staff1": "熊澤妙子",
        "actual_start": "09:00", "actual_end": "09:35", "old_start": "08:00", "old_end": "08:30",
        "new_start": "09:00", "new_end": "09:35"}])
    assert not errs
    r = routes()
    r[SEARCH] = [BEFORE, BEFORE]
    kpk = FakeKaipoke(r)
    res = ka.run_care_record_http(items, MONTH, dry_run=False, session=FakeSession(FakeConn(kpk, object())),
                                  log=lambda *_: None, sleep=lambda s: None)
    d = res["details"][0]
    assert (d["status"], d["item_id"]) == ("success", "k1") and res["success"] == 1 and res["engine"] == "http"
    assert not sent(kpk, REGIS)  # 記録書Ⅱは画面の操作。HTTP の書き込みは送らない


def test_transport_rejects_write_without_flag_and_unknown_paths():
    t = ka.Transport(sleep=lambda s: None)
    t.conn = FakeConn(FakeKaipoke({}))
    with pytest.raises(kp.PopupStop) as e:
        t.request("POST", REGIS, pairs=[])
    assert e.value.reason == "endpoint_not_allowed"
    for path in ("/bizhnc/monthlyShiftsList/dellMonthlyShiftsFromPopup/", "/bizhnc/careRecordEdit/updateCareRecordForm",
                 "/bizhnc/monthlyShiftsList/dellAllMonthlyShiftsFromPopup/"):
        with pytest.raises(kp.PopupStop):
            t.request("POST", path, pairs=[], write=True)
    with pytest.raises(kp.PopupStop) as e:
        t.request("POST", SEARCH, pairs=[("isDelete", "1")])
    assert e.value.reason == "search_is_delete_not_zero"


def test_runners_hold_the_session_open_for_the_whole_job():
    events = []

    class ScopedSession(FakeSession):
        def job_scope(self):
            import contextlib

            @contextlib.contextmanager
            def cm():
                events.append("open")
                yield self
                events.append("close")
            return cm()

        def call(self, fn, timeout=None):
            events.append("call")
            return super().call(fn, timeout)
    kpk = FakeKaipoke(routes())
    ka.run_actual_time_http([item()], MONTH, dry_run=True, session=ScopedSession(FakeConn(kpk)),
                            log=lambda *_: None, sleep=lambda s: None)
    assert events[0] == "open" and events[-1] == "close" and events.count("call") == 2


def test_job_forgets_list_and_token_when_session_logged_in_again():
    """レビューの指摘（12/5）：仕事と仕事の間に接続がログインし直したら、前の一覧と token を使わない"""
    class Conn:
        def read(self, op):
            return op(self)

    class Sess:
        logins = 1

        def status(self):
            return {"logins": self.logins}

        def call(self, fn, timeout=None):
            return fn(Conn())

    sess = Sess()
    job = ka._Job(sess, sleep=lambda s: None, clock=lambda: 0.0)
    job.t._list_html, job.t.popup_ctrls = "old-list", ["old"]
    job.call(lambda conn: None)                       # 最初の 1 回は捨てない
    assert job.t._list_html == "old-list"
    job.call(lambda conn: None)                       # ログイン回数が同じなら捨てない
    assert job.t._list_html == "old-list"
    sess.logins = 2                                   # 合図の失敗などでログインし直した
    job.call(lambda conn: None)
    assert job.t._list_html is None and job.t.popup_ctrls is None
