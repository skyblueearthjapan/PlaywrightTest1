# -*- coding: utf-8 -*-
"""lib/kaipoke_events.py（段階 5：イベント（個別業務）の書き込み）の単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_kaipoke_events.py -q
"""

import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
import lib.kaipoke_events as kev  # noqa: E402
import lib.kaipoke_session as ks  # noqa: E402
from lib.diff_engine import Correction  # noqa: E402
from lib.individual_tasks_parser import parse_staff_rows  # noqa: E402
from tests.test_http_probe import FakeKaipoke, FakeResp  # noqa: E402
from tests.test_kaipoke_actual import FakeConn, FakeSession  # noqa: E402

INIT = "/bizhnc/staffSchedule/initIndividualPopup/"
ADD = "/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/"
DEL = "/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssign"
WEEK = [f"2026-12-{d:02d}" for d in range(7, 14)]
STAFF = (("301", "熊澤", "妙子"), ("302", "高岡", "真由美"))


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(ks, "ENGINE_CONFIG_PATH", tmp_path / "engine.json")
    monkeypatch.setattr(kev, "is_stop_requested", lambda: False)
    monkeypatch.setattr(kap, "is_stop_requested", lambda: False)


# -----------------------------------------------------------------------------
# 作り物の画面
# -----------------------------------------------------------------------------

def overlap_anchor(ym, tid, day, sid, s, e, title):
    """患者様の訪問と時間が重なるイベント（12/7 本番の形：btnIndividual が無く、時刻と名前が color05）"""
    return (f'<a href="javascript:void(0)" onclick="\n    beforeShowPopup();\n    showIndividualEdit(\n'
            f"      {ym},\n      '01',\n      {tid},\n      {day},\n      {sid}\n    );\n  \" "
            f'class="tw-leading-relaxed ">\n  <span class="targetTime color05">\n    {s}～{e}\n  </span>\n  <br>\n'
            f'  <span class="targetPerson color05 tw-ml-2.5">{title}</span>\n</a>')


def week_html(events=(), token="w" * 40, dates=WEEK, staff=STAFF, overlap=()):
    """職員スケジュール（週・全職員）。events = [(職員ID, 日付, 個別業務ID, 開始, 終了, 名前)]。
    overlap に入れた個別業務 ID は、患者様の訪問と重なるイベントの形（btnIndividual なし）で描く"""
    head = ('<table id="weeklyShifts"><thead><tr><th></th>'
            + "".join(f'<th><a href="?day={d.replace("-", "")}">x</a></th>' for d in dates) + "</tr></thead></table>")
    rows = ""
    for sid, sei, mei in staff:
        cells = ""
        for d in dates:
            cells += "<td>" + "".join(
                overlap_anchor(d[:7].replace("-", ""), tid, int(d[8:]), sid, s, e, title) if tid in overlap else
                f'<a class="btn btnIndividual" onclick="showIndividualEdit({d[:7].replace("-", "")}, \'01\', {tid}, '
                f'{int(d[8:])}, {sid})"><span class="targetTime">{s}～{e}</span>'
                f'<span class="targetPerson">{title}</span></a>'
                for (esid, ed, tid, s, e, title) in events if esid == sid and ed == d) + "</td>"
        rows += f'<tr staff-id="{sid}"><th><span>{sei}</span><span>{mei}</span></th>{cells}</tr>'
    init = "".join(
        f'<form action="/bizhnc/staffSchedule/initIndividualPopup/;jsessionid=X" method="POST" id="{fid}">'
        f'<input type="hidden" name="tokenValue" value="{token}">'
        '<input type="hidden" name="sortType" value="$staffScheduleForm.sortType">'
        '<input type="hidden" name="sortFlag" value=""><input type="hidden" name="indexKana" value="0">'
        '<input type="hidden" name="type" value=""><input type="hidden" name="serviceDate" value="2026/12/08">'
        '<input type="hidden" name="isSearch" value="0">'
        '<input type="hidden" name="bizhncMonthlyServiceDetailsInternalId">'
        '<input type="hidden" name="showPopupIndividual"><input type="hidden" name="enforcementDay">'
        '<input type="hidden" name="serviceOfferYm" value=""><input type="hidden" name="staffMemberInternalId">'
        '<input type="hidden" name="currentDate" value="2026/12/08"><input type="hidden" name="isShowPopup" value="0">'
        "</form>" for fid in ("initPopupIndividual", "initPopupIndividualAdd"))
    return (f'<html><body>{head}<table id="scheduleShifts"><tbody>{rows}</tbody></table>{init}</body></html>')


def _sel(name, values, chosen=None):
    opts = "<option>-</option>" + "".join(
        f'<option value="{v}"{" selected" if chosen is not None and str(chosen) == str(v) else ""}>{v}</option>'
        for v in values)
    return f'<select name="{name}">{opts}</select>'


def popup_html(act="2026/12/08,", staff="301", masters=(("0", "-"), ("11", "朝会"), ("12", "会議")), err="false",
               edit=None, token="p" * 40, link="/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssign;jsessionid=X"):
    """窓の form（12/5 の観察の欄）。edit = {start, end, master, filled} なら編集の窓（値が入っている）"""
    edit = edit or {}
    st, en = edit.get("start"), edit.get("end")
    sh, sl, sr = (int(st[:2]), int(st[3]), int(st[4])) if st else (None, None, None)
    eh, el, er = (int(en[:2]), int(en[3]), int(en[4])) if en else (None, None, None)
    opts = "".join(f'<option value="{v}"{" selected" if edit.get("master") == v else ""}>{t}</option>'
                   for v, t in masters)
    filled = edit.get("filled", {})
    hidden = {"sortType": "x", "sortFlag": "", "indexKana": "0", "type": "", "actDate": act,
              "staffMemberInternalId": staff, "serviceOfferYm": "202612", "resignationYmd": "",
              "showPopupIndividual": "1", "bizhncMonthlyServiceDetailsInternalId": "",
              "bizhncMonthlyServiceActDateInternalId": "", "individualPlanAchievementDivisionUpdate": "",
              "updateDateAndTimeDb": "", "messageComfirmDeleteIndividual": "", "currentDate": "2026/12/08",
              "isShowPopup": "true", **filled}
    return ('<div><form method="post" id="formIndividualMonthlyShiftAssignPopup" '
            'action="/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/;jsessionid=X">'
            f'<input type="hidden" id="isErrorPopup" name="isErrorPopup" value="{err}">'
            '<input onclick="selectExistIndividual()" type="radio" value="1" name="popupSelectedIndividual" checked="">'
            f'<select id="popupIndividualInternalId" name="popupIndividualInternalId">{opts}</select>'
            '<input onclick="selectNewIndividual()" type="radio" value="2" name="popupSelectedIndividual">'
            '<input id="popupIndividualName" name="popupIndividualName" value="" type="text" disabled="disabled">'
            + _sel("popupIndividualStartHour", range(24), sh) + _sel("popupIndividualStartMinRight", range(10), sr)
            + _sel("popupIndividualStartMinLeft", range(6), sl) + _sel("popupIndividualEndHour", range(24), eh)
            + _sel("popupIndividualEndMinRight", range(10), er) + _sel("popupIndividualEndMinLeft", range(6), el)
            + '<input value="01" type="radio" checked="" name="popupIndividualPlanActDivision">'
            '<input value="02" type="radio" name="popupIndividualPlanActDivision">'
            f'<input type="hidden" name="tokenValue" value="{token}">'
            f'<input type="hidden" value="{link}" id="linkDeleteIndividual">'
            + "".join(f'<input type="hidden" name="{k}" value="{v}">' for k, v in hidden.items())
            + f'<input type="hidden" name="tokenValue" value="{token}">'
            '<button type="button" id="popupIndividualButtonAdd" onclick="ajaxDoRegisterDone()">登録</button>'
            "</form></div>")


ADDED = '<div><input type="hidden" id="isErrorPopup" name="isErrorPopup" value="false"></div>'


class Weeks:
    """read_week の作り物（呼ばれた日を残し、用意した HTML を順に返す。最後の 1 つは何度でも）"""

    def __init__(self, *htmls):
        self.htmls, self.calls = list(htmls), []

    def __call__(self, conn, date_str):
        self.calls.append(date_str)
        return self.htmls.pop(0) if len(self.htmls) > 1 else self.htmls[0]


def item(**kw):
    it = {"external_ref": "ev-1", "staff_internal_id": "301", "date": "2026-12-08", "start": "13:00",
          "end": "13:30", "title": "勉強会"}
    it.update(kw)
    return it


def run(kpk, items, weeks, **kw):
    sess = FakeSession(FakeConn(kpk))
    return kev.run_individual_tasks_apply_http(items, session=sess, log=lambda *_: None, sleep=lambda s: None,
                                               read_week=weeks, **kw)


def sent(kpk, path):
    return [dict(parse_qsl(c[2] or "", keep_blank_values=True)) for c in kpk.calls if c[1] == path]


def sent_pairs(kpk, path):
    return [parse_qsl(c[2] or "", keep_blank_values=True) for c in kpk.calls if c[1] == path]


NEW = ("301", "2026-12-08", "9001", "13:00", "13:30", "勉強会")


# -----------------------------------------------------------------------------
# 旗：既定は今のまま
# -----------------------------------------------------------------------------

class Boom:
    def call(self, *a, **k):
        raise AssertionError("rpa のときは接続を使わない")


def test_default_flag_calls_rpa_unchanged():
    got = []

    def rpa(items, headless):
        got.append((items, headless))
        return {"from": "rpa"}
    assert ks.get_engine("events_write") == "rpa"
    assert kev.individual_tasks_apply_with_engine(rpa, [item()], headless=False, session=Boom()) == {"from": "rpa"}
    assert got == [([item()], False)]


def test_events_write_flag_is_saved():
    ks.save_engine_config({"events_write": "http"})
    assert ks.get_engine("events_write") == "http" and ks.get_engine("events_read") == "rpa"


def test_http_flag_dispatches_to_http(monkeypatch):
    called = []
    monkeypatch.setattr(kev, "run_individual_tasks_apply_http", lambda items, **kw: called.append(items) or {"x": 1})
    assert kev.individual_tasks_apply_with_engine(None, [item()], headless=True, engine="http") == {"x": 1}
    assert called == [[item()]]


# -----------------------------------------------------------------------------
# 足す
# -----------------------------------------------------------------------------

def test_add_new_name_sends_observed_bodies_and_returns_key():
    weeks = Weeks(week_html(), week_html([NEW]))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res = run(kpk, [item()], weeks)
    assert res["results"] == [{"external_ref": "ev-1", "outcome": "added", "external_key": "9001:301:2026-12-08"}]
    assert (res["ok"], res["total"], res["engine"], res["success"]) == (1, 1, "http", True)
    assert [c[1] for c in kpk.calls] == [INIT, ADD]
    (init,) = sent(kpk, INIT)
    # 12/5 の観察の本文（画面の showIndividualAdd が入れる欄だけ替え、serviceDate・currentDate は週の画面の値）
    assert init == {"tokenValue": "w" * 40, "sortType": "$staffScheduleForm.sortType", "sortFlag": "", "indexKana": "0",
                    "type": "0", "serviceDate": "2026/12/08", "isSearch": "0",
                    "bizhncMonthlyServiceDetailsInternalId": "", "showPopupIndividual": "1", "enforcementDay": "8",
                    "serviceOfferYm": "202612", "staffMemberInternalId": "301", "currentDate": "2026/12/08",
                    "isShowPopup": "1"}
    (body,) = sent(kpk, ADD)
    assert body["popupSelectedIndividual"] == "2" and body["popupIndividualName"] == "勉強会"
    # 12/5 の実地：新しい名前のときは、画面がマスタの選択を disabled にするので送らない
    assert "popupIndividualInternalId" not in body and body["popupIndividualPlanActDivision"] == "01"
    # 分は MinLeft（0〜5）が 10 分の位、MinRight（0〜9）が 1 分の位
    assert [body[k] for k in ("popupIndividualStartHour", "popupIndividualStartMinLeft",
                              "popupIndividualStartMinRight", "popupIndividualEndHour", "popupIndividualEndMinLeft",
                              "popupIndividualEndMinRight")] == ["13", "0", "0", "13", "3", "0"]
    assert body["actDate"] == "2026/12/08," and body["staffMemberInternalId"] == "301"
    assert [v for k, v in sent_pairs(kpk, ADD)[0] if k == "tokenValue"] == ["p" * 40, "p" * 40]
    assert weeks.calls == ["2026-12-08", "2026-12-08"]  # 送る前と、送った後の確かめ


def test_add_existing_master_name_selects_it():
    weeks = Weeks(week_html(), week_html([("301", "2026-12-08", "9002", "09:00", "09:15", "朝会")]))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res = run(kpk, [item(title="朝会", start="9:00", end="09:15")], weeks)
    assert res["results"][0]["outcome"] == "added"
    (body,) = sent(kpk, ADD)
    assert body["popupSelectedIndividual"] == "1" and body["popupIndividualInternalId"] == "11"
    assert "popupIndividualName" not in body  # 画面と同じく disabled の欄は送らない
    assert (body["popupIndividualStartHour"], body["popupIndividualEndMinLeft"], body["popupIndividualEndMinRight"]) \
        == ("9", "1", "5")


def test_duplicate_is_skipped_with_key_and_nothing_sent():
    kpk = FakeKaipoke({})
    res = run(kpk, [item()], Weeks(week_html([NEW])))
    assert res["results"] == [{"external_ref": "ev-1", "outcome": "skipped_duplicate",
                               "external_key": "9001:301:2026-12-08"}]
    assert res["ok"] == 1 and kpk.calls == []


def test_same_week_is_read_once_between_items():
    two = ("301", "2026-12-09", "9003", "10:00", "10:30", "勉強会")
    weeks = Weeks(week_html(), week_html([NEW]), week_html([NEW, two]))
    kpk = FakeKaipoke({INIT: [popup_html(), popup_html(act="2026/12/09,")], ADD: ADDED})
    res = run(kpk, [item(), item(external_ref="ev-2", date="2026-12-09", start="10:00", end="10:30")], weeks)
    assert [r["outcome"] for r in res["results"]] == ["added", "added"]
    assert res["results"][1]["external_key"] == "9003:301:2026-12-09"
    # 1 件目の確かめで読んだ週（その後は何も送っていない）を 2 件目の送る前に使い回す
    assert weeks.calls == ["2026-12-08", "2026-12-08", "2026-12-09"]


def test_dry_run_is_not_offered_but_pre_write_checks_stop():
    """窓の actDate が頼んだ日 1 日でなければ送らない（failed・次の 1 件へ進む）"""
    weeks = Weeks(week_html(), week_html(), week_html([NEW]))
    kpk = FakeKaipoke({INIT: [popup_html(act="2026/12/08,2026/12/09,"), popup_html()], ADD: ADDED})
    res = run(kpk, [item(), item(external_ref="ev-2")], weeks)
    r0, r1 = res["results"]
    assert (r0["outcome"], r0["reason"]) == ("failed", "register_failed") and r0["error"].startswith(
        "act_date_mismatch")
    assert r1["outcome"] == "added" and len(sent(kpk, ADD)) == 1


@pytest.mark.parametrize("popup, why", [
    (popup_html(staff="302"), "popup_staff_mismatch"),
    (popup_html(err="true"), "popup_error_on_open"),
    (popup_html(act=""), "act_date_mismatch"),
    (popup_html().replace('name="popupIndividualPlanActDivision"', 'name="x"'), "popup_fields_missing"),
    ("<div>no form</div>", "popup_form_not_found"),
])
def test_popup_checks_stop_before_write(popup, why):
    kpk = FakeKaipoke({INIT: popup, ADD: ADDED})
    res = run(kpk, [item()], Weeks(week_html()))
    r = res["results"][0]
    assert r["outcome"] == "failed" and r["error"].startswith(why) and ADD not in [c[1] for c in kpk.calls]


def test_init_form_missing_field_stops_before_any_post():
    html = week_html().replace('name="enforcementDay"', 'name="enforcementDayX"')
    kpk = FakeKaipoke({})
    res = run(kpk, [item()], Weeks(html))
    assert res["results"][0]["error"].startswith("init_form_fields_missing:enforcementDay") and kpk.calls == []


def test_staff_not_on_board_and_invalid_item_and_week_not_target():
    kpk = FakeKaipoke({})
    res = run(kpk, [item(staff_internal_id="999"), item(date="2026/12/08"), item(date="2026-12-20")],
              Weeks(week_html()))
    r = res["results"]
    assert (r[0]["outcome"], r[0]["reason"]) == ("failed", "staff_not_found")
    assert r[1]["error"] == "invalid_item:date"
    assert r[2]["error"].startswith("week_not_target") and kpk.calls == []


# -----------------------------------------------------------------------------
# 送った後：書いたか分からない・流し直さない・残りを送らない
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("resp, after, why", [
    ('<input type="hidden" id="isErrorPopup" value="true">', None, "event_add_error_popup"),
    ("<div>?</div>", None, "event_add_response_unknown"),
    (ADDED, week_html(), "event_not_found_after_add:0"),
    (FakeResp("x", status=500), None, "http_status"),
])
def test_after_send_unknown_stops_the_rest(resp, after, why):
    weeks = Weeks(week_html(), after or week_html())
    kpk = FakeKaipoke({INIT: popup_html(), ADD: resp})
    res = run(kpk, [item(), item(external_ref="ev-2", start="15:00", end="15:30")], weeks)
    r0, r1 = res["results"]
    assert (r0["outcome"], r0["reason"]) == ("failed", "add_may_have_registered")
    assert why in r0["error"] and "カイポケで確かめてください" in r0["error"]
    assert (r1["outcome"], r1["reason"]) == ("failed", "not_attempted_page_broken")
    assert len(sent(kpk, ADD)) == 1 and res["stopped"] and res["stop_reason"] == "write_unverified"


def test_session_lost_after_send_is_unknown_not_resent():
    calls = []

    def weeks(conn, d):
        calls.append(d)
        if len(calls) > 1:
            raise ks.SessionLost("week")
        return week_html()
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res = run(kpk, [item()], weeks)
    assert res["results"][0]["reason"] == "add_may_have_registered" and len(sent(kpk, ADD)) == 1


def test_transport_failures_twice_stop():
    kpk = FakeKaipoke({INIT: FakeResp("x", status=503)})
    res = run(kpk, [item(), item(external_ref="2"), item(external_ref="3")], Weeks(week_html()))
    assert [r.get("reason") for r in res["results"]] == ["register_failed", "register_failed",
                                                          "not_attempted_page_broken"]
    assert res["stop_reason"] == "page_broken" and len(sent(kpk, INIT)) == 2


def test_stop_request_marks_the_rest(monkeypatch):
    monkeypatch.setattr(kev, "is_stop_requested", lambda: True)
    res = run(FakeKaipoke({}), [item()], Weeks(week_html()))
    assert res["results"][0]["reason"] == "not_attempted_page_broken" and res["stopped"] and "stop_reason" not in res


def test_transport_only_allows_event_paths():
    t = kev.EventTransport()
    t.conn = FakeConn(FakeKaipoke({}))
    with pytest.raises(Exception) as e:
        t.request("POST", "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/", pairs=[], write=True)
    assert getattr(e.value, "reason", "") == "endpoint_not_allowed"
    with pytest.raises(Exception) as e:
        t.request("POST", "/bizhnc/staffScheduleDaily/initIndividualPopup/", pairs=[])
    assert getattr(e.value, "reason", "") == "endpoint_not_allowed"
    with pytest.raises(Exception) as e:  # 書き込みの送り先は write=True でなければ送らない
        t.request("POST", ADD, pairs=[])
    assert getattr(e.value, "reason", "") == "endpoint_not_allowed"


# -----------------------------------------------------------------------------
# 削除（立ち会いの試し専用）
# -----------------------------------------------------------------------------

EDIT_FILLED = {"bizhncMonthlyServiceDetailsInternalId": "9001", "bizhncMonthlyServiceActDateInternalId": "77",
               "individualPlanAchievementDivisionUpdate": "01", "updateDateAndTimeDb": "2026-12-05 10:00:00",
               "showPopupIndividual": "3"}


def _delete(kpk, weeks, dry_run, **kw):
    sess = FakeSession(FakeConn(kpk))
    job = kev._new_job(sess, lambda s: None, time.monotonic)
    args = dict(date_str="2026-12-08", staff_id="301", task_id="9001", start="13:00", end="13:30", title="勉強会")
    args.update(kw)
    return kap._step(job, lambda t: kev.delete_event_op(t, weeks, dry_run=dry_run, **args))


def edit_popup(**kw):
    filled = dict(EDIT_FILLED, **kw.pop("filled", {}))
    return popup_html(edit={"start": "13:00", "end": "13:30", "master": "13", "filled": filled},
                      masters=(("0", "-"), ("13", "勉強会")), **kw)


def test_delete_dry_run_opens_edit_popup_and_stops():
    kpk = FakeKaipoke({INIT: edit_popup()})
    out, sig = _delete(kpk, Weeks(week_html([NEW])), True)
    assert (out["o"], sig) == ("done", None) and [c[1] for c in kpk.calls] == [INIT]
    (init,) = sent(kpk, INIT)
    assert (init["showPopupIndividual"], init["bizhncMonthlyServiceDetailsInternalId"], init["enforcementDay"],
            init["staffMemberInternalId"], init["isShowPopup"], init["type"]) == ("3", "9001", "8", "301", "1", "0")


def test_delete_commit_posts_popup_form_to_link_and_verifies():
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "<html>week</html>"})
    out, sig = _delete(kpk, Weeks(week_html([NEW]), week_html()), False)
    assert (out["o"], sig) == ("done", None)
    (body,) = sent(kpk, DEL)
    assert body["bizhncMonthlyServiceDetailsInternalId"] == "9001" and body["updateDateAndTimeDb"]


@pytest.mark.parametrize("kw, why", [
    ({"filled": {"updateDateAndTimeDb": ""}}, "delete_popup_field_missing:updateDateAndTimeDb"),
    ({"filled": {"bizhncMonthlyServiceActDateInternalId": ""}}, "delete_popup_field_missing"),
    ({"filled": {"bizhncMonthlyServiceDetailsInternalId": "9999"}}, "delete_popup_mismatch"),
    ({"link": "/bizhnc/staffSchedule/deleteAll"}, "delete_link_unexpected"),
    ({"act": "2026/12/09,"}, "act_date_mismatch"),
])
def test_delete_stops_without_write_when_popup_is_not_as_expected(kw, why):
    kpk = FakeKaipoke({INIT: edit_popup(**kw), DEL: "x"})
    out, _ = _delete(kpk, Weeks(week_html([NEW])), False)
    assert out["o"] == "fail" and out["message"].startswith(why) and DEL not in [c[1] for c in kpk.calls]


def test_delete_still_present_after_write_is_unknown():
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    out, sig = _delete(kpk, Weeks(week_html([NEW])), False)
    assert (out["o"], out["message"], sig) == ("unknown", "event_still_present", "unknown")


# -----------------------------------------------------------------------------
# /api/apply のイベントの行
# -----------------------------------------------------------------------------

def ev_corr(**kw):
    c = dict(user_name="", date_from="", date_to="8", start_time_from="", start_time_to="13:00",
             end_time_from="", end_time_to="13:30", staff1_from="", staff1_to="熊澤妙子", staff2_from="",
             staff2_to="", service_type="", action="add", business_type="会議", remarks="勉強会")
    c.update(kw)
    return Correction(**c)


def sched(**kw):
    c = dict(user_name="山田太郎", date_from="5", date_to="5", start_time_from="09:00", start_time_to="09:00",
             end_time_from="09:35", end_time_to="09:35", staff1_from="熊澤妙子", staff1_to="宇田川優莉",
             staff2_from="", staff2_to="", service_type="基本療養費Ⅰ・正看", action="edit", business_type="介護保険")
    c.update(kw)
    return Correction(**c)


def write_sheet(tmp_path, cs):
    p = tmp_path / "correction_sheet.json"
    p.write_text(json.dumps({"corrections": [c.__dict__ for c in cs]}, ensure_ascii=False), encoding="utf-8")
    return str(p)


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, **kw):
        sheet = json.loads(Path(kw["correction_sheet"]).read_text(encoding="utf-8"))
        self.calls.append({**kw, "sheet": sheet})
        return {"success": len(sheet["corrections"]), "failed": 0, "skipped": 0, "warnings": [],
                "details": [{"user": c["user_name"], "date": c["date_from"] or c["date_to"], "action": c["action"],
                             "business_type": c["business_type"], "status": "success"}
                            for c in sheet["corrections"]]}


def apply(tmp_path, kpk, cs, weeks, engines=None, dry_run=False, rpa=None):
    rpa = rpa or Recorder()
    res = kap.apply_with_engine(rpa, correction_sheet=write_sheet(tmp_path, cs), month="2026-12", headless=True,
                                dry_run=dry_run, log=lambda *_: None, engines=engines or {"events_write": "http"},
                                session=FakeSession(FakeConn(kpk)), sleep=lambda s: None, read_week=weeks)
    return res, rpa


def test_is_http_event_and_routes():
    ok = ev_corr()
    assert kev.is_http_event(ok)
    for bad in (ev_corr(start_time_to=""), ev_corr(date_to="x"), ev_corr(staff1_to="未割当"),
                ev_corr(action="delete"), ev_corr(remarks="", business_type=""), sched()):
        assert not kev.is_http_event(bad)
    http, rpa = kap.plan_event_routes([sched(), ok, ev_corr(start_time_to="")], {"events_write": "http"})
    assert http == [ok] and len(rpa) == 2
    assert kap.plan_event_routes([ok], {"events_write": "rpa"}) == ([], [ok])


def test_apply_event_rows_go_http_and_schedule_rows_rpa(tmp_path):
    weeks = Weeks(week_html(), week_html([NEW]))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    s = sched()
    res, rpa = apply(tmp_path, kpk, [s, ev_corr()], weeks)
    (call,) = rpa.calls
    assert [c["user_name"] for c in call["sheet"]["corrections"]] == ["山田太郎"]
    d = res["details"]
    assert d[0] == {"staff": "熊澤妙子", "date": "8", "action": "event_add", "business_type": "会議",
                    "event_name": "勉強会", "status": "success", "engine": "http"}
    assert d[1]["engine"] == "rpa" and (res["success"], res["engine"], res["event_total"]) == (2, "http+rpa", 1)
    (body,) = sent(kpk, ADD)
    assert body["staffMemberInternalId"] == "301" and body["popupIndividualName"] == "勉強会"


def test_apply_event_dry_run_stops_before_add_and_duplicate_is_skipped(tmp_path):
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res, rpa = apply(tmp_path, kpk, [ev_corr()], Weeks(week_html()), dry_run=True)
    assert res["details"][0]["status"] == "success" and ADD not in [c[1] for c in kpk.calls] and not rpa.calls
    kpk = FakeKaipoke({})
    res, _ = apply(tmp_path, kpk, [ev_corr()], Weeks(week_html([NEW])))
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("skipped", "", "already_applied") and kpk.calls == []


def test_apply_event_staff_not_found_is_skipped_like_rpa(tmp_path):
    res, _ = apply(tmp_path, FakeKaipoke({}), [ev_corr(staff1_to="居ない人")], Weeks(week_html()))
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("skipped", "staff_not_found") and res["skipped"] == 1


def test_apply_event_unknown_is_error_and_the_rest_continue(tmp_path):
    """12/5：書いたか分からないイベントの行は error（流し直さない）。イベントは 1 件ずつ独立なので、ほかの行は続ける
    （「1 件の失敗で残りが飛ぶ」の手当て）。RPA の分も送る"""
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ['<input id="isErrorPopup" value="true">', ADDED]})
    weeks = Weeks(week_html(), week_html(), week_html([("301", "2026-12-08", "9002", "15:00", "15:30", "勉強会")]))
    res, rpa = apply(tmp_path, kpk, [ev_corr(), ev_corr(start_time_to="15:00", end_time_to="15:30"), sched()], weeks)
    d = res["details"]
    assert [(x["status"], x.get("reason"), x["engine"]) for x in d] == [
        ("error", "add_may_have_registered", "http"), ("success", None, "http"), ("success", None, "rpa")]
    assert len(rpa.calls) == 1 and len(sent(kpk, ADD)) == 2 and "stop_reason" not in res


def test_apply_flags_all_rpa_keeps_events_on_rpa(tmp_path):
    rpa = Recorder()
    res, _ = apply(tmp_path, FakeKaipoke({}), [ev_corr()], Weeks(week_html()), engines={"events_write": "rpa"},
                   rpa=rpa)
    assert len(rpa.calls) == 1 and rpa.calls[0]["limit"] is None


# -----------------------------------------------------------------------------
# /api/apply のイベントの削除の行（12/5・I・旗 events_delete）
# -----------------------------------------------------------------------------

def ev_del(**kw):
    c = dict(action="delete", date_from="8", date_to="", start_time_from="13:00", start_time_to="",
             end_time_from="13:30", end_time_to="", staff1_from="熊澤妙子", staff1_to="")
    c.update(kw)
    return ev_corr(**c)


def test_is_http_event_delete_and_routes():
    ok = ev_del()
    assert kev.is_http_event_delete(ok) and not kev.is_http_event(ok)
    for bad in (ev_del(start_time_from=""), ev_del(date_from="x"), ev_del(staff1_from="未割当"),
                ev_del(remarks="", business_type=""), ev_corr(), sched(action="delete")):
        assert not kev.is_http_event_delete(bad)
    add = ev_corr()
    # 旗 events_delete が rpa（既定）なら今と同じく RPA へ渡す（RPA は削除を送らない）
    assert kap.plan_event_routes([add, ok], {"events_write": "http"}) == ([add], [ok])
    assert kap.plan_event_routes([add, ok], {"events_delete": "http"}) == ([ok], [add])
    assert kap.plan_event_routes([add, ok], {"events_write": "http", "events_delete": "http"}) == ([add, ok], [])


def test_apply_event_delete_flag_rpa_is_unchanged(tmp_path):
    """旗が rpa：削除の行は今と同じく run_auto_apply にそのまま渡す（接続は使わない）"""
    rpa = Recorder()
    kpk = FakeKaipoke({})
    res, _ = apply(tmp_path, kpk, [ev_del()], Weeks(week_html([NEW])), engines={"events_write": "http"}, rpa=rpa)
    assert len(rpa.calls) == 1 and rpa.calls[0]["limit"] is None and kpk.calls == []


def test_apply_event_delete_row_goes_http(tmp_path):
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "<html>week</html>"})
    weeks = Weeks(week_html([NEW]), week_html())
    res, rpa = apply(tmp_path, kpk, [ev_del(), sched()], weeks, engines={"events_delete": "http"})
    d = res["details"]
    assert [(x["action"], x["status"], x["engine"]) for x in d] == [
        ("event_delete", "success", "http"), ("edit", "success", "rpa")]
    assert (d[0]["staff"], d[0]["date"]) == ("熊澤妙子", "8")
    (body,) = sent(kpk, DEL)
    assert body["bizhncMonthlyServiceDetailsInternalId"] == "9001"
    (init,) = sent(kpk, INIT)
    assert (init["showPopupIndividual"], init["staffMemberInternalId"]) == ("3", "301")
    assert [c["action"] for c in rpa.calls[0]["sheet"]["corrections"]] == ["edit"]
    assert res["event_total"] == 1


def test_apply_event_delete_dry_run_stops_before_delete(tmp_path):
    kpk = FakeKaipoke({INIT: edit_popup()})
    res, _ = apply(tmp_path, kpk, [ev_del()], Weeks(week_html([NEW])), engines={"events_delete": "http"},
                   dry_run=True)
    assert res["details"][0]["status"] == "success" and DEL not in [c[1] for c in kpk.calls]


@pytest.mark.parametrize("week, reason, why", [
    (week_html([NEW, ("301", "2026-12-08", "9002", "13:00", "13:30", "勉強会")]), "entry_not_found",
     "event_not_unique:2"),
    (week_html([("301", "2026-12-08", "9001", "13:00", "13:45", "勉強会")]), "entry_not_found", "event_not_found"),
])
def test_apply_event_delete_not_found_or_ambiguous_is_not_sent(tmp_path, week, reason, why):
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res, _ = apply(tmp_path, kpk, [ev_del()], Weeks(week), engines={"events_delete": "http"})
    d = res["details"][0]
    assert (d["status"], d["reason"], d["message"]) == ("failed", reason, why) and kpk.calls == []


def test_apply_event_delete_already_gone_is_already_applied(tmp_path):
    """送り直し：同じ職員・日・名前の行がもう無い＝消してある。済み（skipped・already_applied）で何も送らない"""
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res, _ = apply(tmp_path, kpk, [ev_del()], Weeks(week_html()), engines={"events_delete": "http"})
    d = res["details"][0]
    assert (d["action"], d["status"], d["reason"], d["message"]) == ("event_delete", "skipped", "", "already_applied")
    assert kpk.calls == [] and res["skipped"] == 1


def test_apply_event_delete_more_than_three_rows_are_not_sent(tmp_path):
    """守り（12/5 レビュー M2）：削除の行が 1 回に 3 件を超えたら、どれも直接送らない（RPA も削除を送らない）。
    warnings に理由を書く。3 件までは今までどおり送る"""
    rows = [ev_del(date_from=str(d)) for d in (8, 9, 10, 11)]
    assert kap.event_delete_overflow(rows, {"events_delete": "http"}) == 4
    assert kap.event_delete_overflow(rows[:3], {"events_delete": "http"}) == 0
    assert kap.event_delete_overflow(rows, {"events_delete": "rpa"}) == 0
    add = ev_corr()
    http, rpa_rows = kap.plan_event_routes(rows + [add], {"events_write": "http", "events_delete": "http"})
    assert http == [add] and rpa_rows == rows  # 追加は今までどおり送り、削除はどれも RPA へ（送らない）
    kpk = FakeKaipoke({})
    rpa = Recorder()
    res, _ = apply(tmp_path, kpk, rows + [sched()], Weeks(week_html([NEW])), engines={"events_delete": "http"},
                   rpa=rpa)
    assert kpk.calls == [] and len(rpa.calls) == 1
    (w,) = [x for x in res["warnings"] if x["type"] == "event_delete_guard"]
    assert "4 件" in w["message"] and "送っていません" in w["message"]


def test_apply_event_delete_staff_not_on_board_is_skipped(tmp_path):
    kpk = FakeKaipoke({})
    res, _ = apply(tmp_path, kpk, [ev_del(staff1_from="知らない人")], Weeks(week_html([NEW])),
                   engines={"events_delete": "http"})
    assert (res["details"][0]["status"], res["details"][0]["reason"]) == ("skipped", "staff_not_found")


def test_apply_event_delete_still_present_is_error_and_the_rest_continue(tmp_path):
    """消した後も残っている＝書いたか分からない（error・流し直さない）。ほかの行は続ける（12/5）"""
    other = ("302", "2026-12-08", "9003", "15:00", "15:30", "勉強会")
    second = popup_html(staff="302", edit={"start": "15:00", "end": "15:30", "master": "13", "filled": dict(
        EDIT_FILLED, bizhncMonthlyServiceDetailsInternalId="9003")}, masters=(("0", "-"), ("13", "勉強会")))
    kpk = FakeKaipoke({INIT: [edit_popup(), second], DEL: "x"})
    weeks = Weeks(week_html([NEW, other]), week_html([NEW, other]), week_html([NEW]))
    res, _ = apply(tmp_path, kpk, [ev_del(), ev_del(staff1_from="高岡真由美", start_time_from="15:00",
                                                    end_time_from="15:30")], weeks, engines={"events_delete": "http"})
    d = res["details"]
    assert [(x["status"], x.get("reason")) for x in d] == [("error", "delete_not_verified"), ("success", None)]
    assert "event_still_present" in d[0]["message"] and len(sent(kpk, DEL)) == 2 and "stop_reason" not in res


# -----------------------------------------------------------------------------
# 部品
# -----------------------------------------------------------------------------

def test_parse_staff_rows_and_act_dates():
    assert parse_staff_rows(week_html()) == [{"staff_kaipoke_id": "301", "staff_name": "熊澤　妙子"},
                                             {"staff_kaipoke_id": "302", "staff_name": "高岡　真由美"}]
    assert kev.act_dates("2026/12/27,") == ["2026/12/27"]
    assert kev.act_dates("2026/12/27,2026/12/28") == ["2026/12/27", "2026/12/28"]
    assert kev.act_dates("") == [] and kev.act_dates("x,") is None


def test_api_individual_tasks_apply_dispatches_through_engine(tmp_path, monkeypatch):
    import api_server
    import commands.individual_tasks_apply as ita
    got = []
    monkeypatch.setattr(ita, "run_individual_tasks_apply",
                        lambda items, headless: got.append((items, headless)) or {"ok": 1, "total": 1, "results": []})
    monkeypatch.setattr(api_server, "apply_request_credentials", lambda data: None)
    api_server.app.config["TESTING"] = True
    with api_server.app.test_client() as c:
        r = c.post("/api/individual-tasks-apply", json={"items": [item()], "headless": True},
                   headers={"Authorization": f"Bearer {api_server.API_TOKEN}"})
    assert r.status_code == 200 and r.get_json()["result"]["ok"] == 1
    assert got == [([item()], True)] and not api_server.current_task["running"]


# -----------------------------------------------------------------------------
# /api/individual-tasks-apply の deletes（12/6・設計 kaipoke-event-delete-design-2026-12-06.md §3-4）
# -----------------------------------------------------------------------------

def dele(**kw):
    d = {"external_ref": "del-1", "external_key": "9001:301:2026-12-08", "date": "2026-12-08", "start": "13:00",
         "end": "13:30", "title": "勉強会"}
    d.update(kw)
    return d


OTHER = ("302", "2026-12-09", "9100", "09:00", "09:30", "朝会")


def test_deletes_flag_rpa_sends_nothing_and_items_are_unchanged():
    # 旗 events_delete が rpa（既定）：削除はどれも delete_not_enabled、接続も使わない
    res = kev.run_individual_tasks_apply_http([], deletes=[dele(), dele(external_ref="del-2")], session=Boom(),
                                              log=lambda *_: None)
    assert [(r["external_ref"], r["outcome"], r["reason"]) for r in res["results"]] == [
        ("del-1", "failed", "delete_not_enabled"), ("del-2", "failed", "delete_not_enabled")]
    assert (res["ok"], res["total"]) == (0, 2) and "warnings" not in res
    # items は今のまま足す（削除の行を追加として送らない）
    weeks = Weeks(week_html(), week_html([NEW]))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res = run(kpk, [item()], weeks, deletes=[dele(external_ref="del-1")])
    assert [r["outcome"] for r in res["results"]] == ["failed", "added"]
    assert [c[1] for c in kpk.calls] == [INIT, ADD] and DEL not in [c[1] for c in kpk.calls]


def test_deletes_more_than_max_are_not_sent_but_items_go():
    ks.save_engine_config({"events_delete": "http"})
    ds = [dele(external_ref=f"del-{i}") for i in range(kap.EVENT_DELETE_MAX_PER_RUN + 1)]
    weeks = Weeks(week_html([NEW]), week_html([NEW, ("301", "2026-12-08", "9002", "14:00", "14:30", "会議")]))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED, DEL: "x"})
    res = run(kpk, [item(start="14:00", end="14:30", title="会議")], weeks, deletes=ds)
    assert [r["reason"] for r in res["results"][:-1]] == ["event_delete_guard"] * 4
    assert res["results"][-1]["outcome"] == "added"
    assert DEL not in [c[1] for c in kpk.calls]
    (w,) = res["warnings"]
    assert w["type"] == "event_delete_guard" and "4 件" in w["message"]


def test_deletes_go_first_by_key_then_items():
    ks.save_engine_config({"events_delete": "http"})
    # 週：消す前 → 消した後（確かめ。足す前の週としても使う）→ 足した後
    after_add = ("301", "2026-12-08", "9002", "14:00", "14:30", "会議")
    weeks = Weeks(week_html([NEW]), week_html(), week_html([after_add]))
    kpk = FakeKaipoke({INIT: [edit_popup(), popup_html()], ADD: ADDED, DEL: "<html>week</html>"})
    res = run(kpk, [item(start="14:00", end="14:30", title="会議")], weeks, deletes=[dele()])
    assert res["results"] == [
        {"external_ref": "del-1", "outcome": "deleted", "reason": None},
        {"external_ref": "ev-1", "outcome": "added", "external_key": "9002:301:2026-12-08"}]
    assert (res["ok"], res["total"]) == (2, 2)
    assert [c[1] for c in kpk.calls] == [INIT, DEL, INIT, ADD]
    init_edit = sent(kpk, INIT)[0]
    assert (init_edit["showPopupIndividual"], init_edit["bizhncMonthlyServiceDetailsInternalId"],
            init_edit["staffMemberInternalId"]) == ("3", "9001", "301")


def test_delete_uses_key_not_staff_name():
    # 職員の名前の欄は見ない：番号の職員 ID（301）で絞る。同じ日・時刻・名前の 302 の行は消さない
    ks.save_engine_config({"events_delete": "http"})
    twin = ("302", "2026-12-08", "9003", "13:00", "13:30", "勉強会")
    weeks = Weeks(week_html([NEW, twin]), week_html([twin]))
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = run(kpk, [], weeks, deletes=[dele(staff_name="高岡　真由美")])
    assert res["results"][0]["outcome"] == "deleted"
    assert sent(kpk, DEL)[0]["staffMemberInternalId"] == "301"


@pytest.mark.parametrize("week, reason", [
    # 同じ業務 ID がほかの日にもある（続いた日のイベント）
    ([NEW, ("301", "2026-12-09", "9001", "13:00", "13:30", "勉強会")], "shared_detail"),
    ([NEW, ("302", "2026-12-10", "9001", "13:00", "13:30", "勉強会")], "shared_detail"),
    # 同じ日に同じ業務 ID がほかの職員にもある（複数の職員のイベント）
    ([NEW, ("302", "2026-12-08", "9001", "13:00", "13:30", "勉強会")], "shared_detail"),
    # カイポケ側の時刻・名前が控えと違う
    ([("301", "2026-12-08", "9001", "13:00", "14:00", "勉強会")], "event_expect_mismatch"),
    ([("301", "2026-12-08", "9001", "13:00", "13:30", "研修")], "event_expect_mismatch"),
])
def test_delete_refused_without_sending(week, reason):
    ks.save_engine_config({"events_delete": "http"})
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = run(kpk, [], Weeks(week_html(week)), deletes=[dele()])
    (r,) = res["results"]
    assert (r["outcome"], r["reason"]) == ("failed", reason) and kpk.calls == []
    assert res["ok"] == 0 and not res.get("stopped")


def test_delete_already_gone_counts_as_done():
    ks.save_engine_config({"events_delete": "http"})
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = run(kpk, [], Weeks(week_html([OTHER])), deletes=[dele()])
    assert res["results"] == [{"external_ref": "del-1", "outcome": "already_gone", "reason": None}]
    assert (res["ok"], res["total"]) == (1, 1) and kpk.calls == []


@pytest.mark.parametrize("kw, why", [
    ({"external_key": "9001:301"}, "external_key"),
    ({"external_key": "9001:田中:2026-12-08"}, "external_key"),
    ({"date": "2026-12-09"}, "date"),
    ({"start": ""}, "start/end"),
    ({"title": " "}, "title"),
])
def test_invalid_delete_is_failed_and_not_sent(kw, why):
    ks.save_engine_config({"events_delete": "http"})
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = run(kpk, [], Weeks(week_html([NEW])), deletes=[dele(**kw)])
    (r,) = res["results"]
    assert (r["outcome"], r["reason"], r["error"]) == ("failed", "invalid_delete", f"invalid_delete:{why}")
    assert kpk.calls == []


def test_delete_not_verified_stops_remaining_deletes_and_items():
    ks.save_engine_config({"events_delete": "http"})
    second = ("301", "2026-12-08", "9002", "15:00", "15:30", "会議")
    kpk = FakeKaipoke({INIT: [edit_popup(), popup_html()], ADD: ADDED, DEL: "x"})
    res = run(kpk, [item(start="16:00", end="16:30")], Weeks(week_html([NEW, second])),
              deletes=[dele(), dele(external_ref="del-2", external_key="9002:301:2026-12-08", start="15:00",
                                    end="15:30", title="会議")])
    assert [(r["external_ref"], r["outcome"], r["reason"]) for r in res["results"]] == [
        ("del-1", "failed", "delete_not_verified"), ("del-2", "failed", kap.NOT_ATTEMPTED),
        ("ev-1", "failed", kap.NOT_ATTEMPTED)]
    assert "event_still_present" in res["results"][0]["error"]
    assert (res["stopped"], res["stop_reason"]) == (True, "write_unverified")
    assert [c[1] for c in kpk.calls] == [INIT, DEL]


def test_engine_rpa_with_deletes_sends_deletes_directly_then_items_to_rpa():
    ks.save_engine_config({"events_delete": "http"})
    got = []

    def rpa(items, headless):
        got.append(items)
        return {"success": True, "total": 1, "ok": 1, "results": [{"external_ref": "ev-1", "outcome": "added"}]}
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    sess = FakeSession(FakeConn(kpk))
    res = kev.individual_tasks_apply_with_engine(rpa, [item()], headless=True, session=sess, deletes=[dele()],
                                                 log=lambda *_: None, sleep=lambda s: None,
                                                 read_week=Weeks(week_html([NEW]), week_html()))
    assert got == [[item()]]
    assert [r["outcome"] for r in res["results"]] == ["deleted", "added"]
    assert (res["ok"], res["total"]) == (2, 2)


def test_engine_rpa_with_deletes_stopped_does_not_call_rpa():
    ks.save_engine_config({"events_delete": "http"})

    def rpa(items, headless):
        raise AssertionError("削除が止まったら items を送らない")
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = kev.individual_tasks_apply_with_engine(rpa, [item()], headless=True, session=FakeSession(FakeConn(kpk)),
                                                 deletes=[dele()], log=lambda *_: None, sleep=lambda s: None,
                                                 read_week=Weeks(week_html([NEW])))
    assert [(r["outcome"], r["reason"]) for r in res["results"]] == [
        ("failed", "delete_not_verified"), ("failed", kap.NOT_ATTEMPTED)]
    assert res["stopped"] and res["total"] == 2


def test_engine_rpa_with_deletes_rpa_error_keeps_delete_results():
    ks.save_engine_config({"events_delete": "http"})

    def rpa(items, headless):
        raise RuntimeError("browser crashed")
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = kev.individual_tasks_apply_with_engine(rpa, [item()], headless=True, session=FakeSession(FakeConn(kpk)),
                                                 deletes=[dele()], log=lambda *_: None, sleep=lambda s: None,
                                                 read_week=Weeks(week_html([NEW]), week_html()))
    assert [(r["external_ref"], r["outcome"], r["reason"]) for r in res["results"]] == [
        ("del-1", "deleted", None), ("ev-1", "failed", "rpa_error")]
    assert "browser crashed" in res["results"][1]["error"]
    assert (res["ok"], res["total"]) == (1, 2)
    assert [c[1] for c in kpk.calls] == [INIT, DEL]


def test_engine_rpa_with_deletes_flag_off_still_calls_rpa_for_items():
    got = []

    def rpa(items, headless):
        got.append(items)
        return {"success": True, "total": 1, "ok": 1, "results": [{"external_ref": "ev-1", "outcome": "added"}]}
    res = kev.individual_tasks_apply_with_engine(rpa, [item()], headless=True, session=Boom(), deletes=[dele()],
                                                 log=lambda *_: None)
    assert got == [[item()]]
    assert [(r["outcome"], r.get("reason")) for r in res["results"]] == [("failed", "delete_not_enabled"),
                                                                       ("added", None)]


def test_without_deletes_http_result_is_unchanged():
    # deletes が無い（今の頼み方）とき、返りの鍵は今のまま（warnings も足さない）
    weeks = Weeks(week_html(), week_html([NEW]))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res = run(kpk, [item()], weeks)
    assert set(res) == {"success", "total", "ok", "results", "engine", "execution_time_sec"}
    assert (res["total"], res["ok"]) == (1, 1)


def _post_tasks_apply(monkeypatch, body):
    import api_server
    import commands.individual_tasks_apply as ita
    got = []
    monkeypatch.setattr(ita, "run_individual_tasks_apply",
                        lambda items, headless: got.append(items) or {"ok": len(items), "total": len(items),
                                                                      "results": []})
    monkeypatch.setattr(api_server, "apply_request_credentials", lambda data: None)
    api_server.app.config["TESTING"] = True
    with api_server.app.test_client() as c:
        r = c.post("/api/individual-tasks-apply", json=body,
                   headers={"Authorization": f"Bearer {api_server.API_TOKEN}"})
    assert not api_server.current_task["running"]
    return r, got


def test_api_deletes_only_is_accepted_and_reaches_engine(monkeypatch):
    # 旗が rpa（既定）：削除は送らず delete_not_enabled、items が無いので RPA も呼ばない
    r, got = _post_tasks_apply(monkeypatch, {"deletes": [dele()], "headless": True})
    assert r.status_code == 200 and got == []
    assert [x["reason"] for x in r.get_json()["result"]["results"]] == ["delete_not_enabled"]


@pytest.mark.parametrize("body", [{"items": []}, {}, {"deletes": []}, {"items": [], "deletes": "x"}])
def test_api_rejects_empty_or_bad_payload(monkeypatch, body):
    r, got = _post_tasks_apply(monkeypatch, body)
    assert r.status_code == 400 and got == []


# -----------------------------------------------------------------------------
# 患者様の訪問と時間が重なるイベント（12/7 本番：btnIndividual が無く color05）
# -----------------------------------------------------------------------------

def test_add_post_check_finds_overlapping_event():
    weeks = Weeks(week_html(), week_html([NEW], overlap={"9001"}))
    kpk = FakeKaipoke({INIT: popup_html(), ADD: ADDED})
    res = run(kpk, [item()], weeks)
    assert res["results"] == [{"external_ref": "ev-1", "outcome": "added", "external_key": "9001:301:2026-12-08"}]


def test_add_duplicate_check_sees_overlapping_event():
    kpk = FakeKaipoke({})
    res = run(kpk, [item()], Weeks(week_html([NEW], overlap={"9001"})))
    assert res["results"] == [{"external_ref": "ev-1", "outcome": "skipped_duplicate",
                               "external_key": "9001:301:2026-12-08"}]
    assert kpk.calls == []


def test_delete_by_key_deletes_overlapping_event_not_already_gone():
    ks.save_engine_config({"events_delete": "http"})
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    res = run(kpk, [], Weeks(week_html([NEW], overlap={"9001"}), week_html()), deletes=[dele()])
    assert res["results"] == [{"external_ref": "del-1", "outcome": "deleted", "reason": None}]
    assert sent(kpk, DEL)[0]["bizhncMonthlyServiceDetailsInternalId"] == "9001"


def test_delete_overlapping_event_still_present_after_write_is_unknown():
    kpk = FakeKaipoke({INIT: edit_popup(), DEL: "x"})
    out, sig = _delete(kpk, Weeks(week_html([NEW], overlap={"9001"})), False)
    assert (out["o"], out["message"], sig) == ("unknown", "event_still_present", "unknown")
