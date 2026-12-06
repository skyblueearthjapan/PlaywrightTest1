# -*- coding: utf-8 -*-
"""イベント（個別業務）の書き込み（段階 5）：職員スケジュール（週）の窓の送り先へ直接送る。

設計: CareFlow02 docs/plans/kaipoke-rpa-full-replacement-design-2026-12-02.md（§4・§6-2・§9 の段階 5・§12）
      CareFlow02 docs/plans/kaipoke-http-connector-design-2026-12-02.md（§3-7）
今の RPA: commands/individual_tasks_apply.py（/api/individual-tasks-apply）と、/api/apply のイベントの行
      （commands/auto_apply.add_event_entry）。返りの形と重なりの扱いはそのまま。

旗 engine.events_write（config/engine.json・既定 "rpa"＝今のまま）。

流れ（1 件ずつ。画面の showIndividualAdd → ajaxDoRegisterDone と同じ送り先）
  1. 週を読む：接続のブラウザで職員スケジュールを開き直し、全職員・対象の週へ切り替える
     （commands/individual_tasks の手順。直接送った後は画面の form の token が古いかもしれないので、毎回開き直す。
     読んだ後に何も送っていなければ、同じ週の次の 1 件で使い回す）。
  2. 同じ職員・日・開始・終了・名前があれば送らない（skipped_duplicate・その行の external_key を返す）。
  3. 窓を開く：週の画面の form initPopupIndividualAdd を写し、画面（showIndividualAdd）が入れる欄だけ替えて
     POST /bizhnc/staffSchedule/initIndividualPopup/（12/5 の観察：staffScheduleDaily は 12/4 に 500）。
     serviceDate・currentDate・tokenValue などは週の画面の値のまま。
  4. 窓の form formIndividualMonthlyShiftAssignPopup を写し、名前（既存の名前に同じものがあれば 1＝選ぶ、無ければ
     2＝新しく。今の individual_tasks_apply._find_master_option と同じ）・時刻 6 つ・予定（01）を入れる。
     窓の actDate（日をカンマでつなぐ。12/5 の観察 "2026/12/27,"）が頼んだ日 1 日だけか、職員が同じかを確かめる。
  5. 登録：POST /bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/（ajax・返りは HTML）。返りの #isErrorPopup が
     "true" なら断られた。無い・"true"・週を読み直して 1 件に当たらない、はどれも「書いたか分からない」。
  6. 週を読み直し、同じ職員・日・時刻・名前の行が 1 件あれば、その external_key を返す（今と同じ）。

止める決まり（段階 4 と同じ。書き込みは流し直さない）
  - 送る前の失敗は failed。登録を送った後に確かめられないものは「書いたか分からない」：
    /api/individual-tasks-apply は outcome failed・reason add_may_have_registered（error に要目視）、
    /api/apply のイベントの行は status error・reason add_may_have_registered。どちらも残りは送らない
    （not_attempted_page_broken）。らく助が後で送り直しても、2. の重なりの確かめで二重にならない。
  - 通信の失敗（送る前）が 2 件続いたら止める。止める合図（/api/stop）は 1 件の区切りで見る。

削除（delete_event_op）は、今の RPA は送らない（設計 §6-2）。立ち会いの試しで足したイベントを消すために作り、
12/5 の立ち会いで動いた（削除 33 秒・残りなし）。編集の窓（showIndividualEdit → 同じ initIndividualPopup、
form initPopupIndividual・showPopupIndividual=3）の要る欄が 1 つでも無い・値が合わなければ、何も送らずに止める。
12/5（設計 kaipoke-rpa-remaining-http-design-2026-12-05.md の I）：/api/apply のイベントの削除の行を、旗
engine.events_delete が http のときだけ delete_event_row_op で送る（職員は週の画面の名前から、イベントは職員・日・
開始・終了・名前で 1 件に絞る）。旗が rpa（既定）なら今と同じく送らない。
12/6（設計 kaipoke-event-delete-design-2026-12-06.md §3-4）：/api/individual-tasks-apply の deletes（items とは
別の欄）を、旗 engine.events_delete が http のときだけ delete_by_key_op で送る。external_key の業務 ID・職員の
内部 ID・日付で 1 件に絞る（名前で職員を引かない）。1 回 EVENT_DELETE_MAX_PER_RUN 件まで・同じ業務 ID がほかの
日にあれば送らない（shared_detail）・削除が先で追加が後。旗が rpa なら、どれも delete_not_enabled で何も送らない。

記録（log）に職員のお名前・イベントの名前は書かない。
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

from commands import auto_apply as aa
from lib import kaipoke_actual as ka
from lib import kaipoke_apply as kap
from lib import kaipoke_popup as kp
from lib.individual_tasks_parser import parse_header_dates, parse_individual_tasks, parse_staff_rows
from lib.kaipoke_session import REQUEST_TIMEOUT_MS, STAFF_SCHEDULE_URL, SessionLost, get_engine, get_session, \
    is_login_page
from lib.stop_signal import is_stop_requested

INIT_PATH = "/bizhnc/staffSchedule/initIndividualPopup/"
ADD_PATH = "/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/"
DELETE_PATH_RE = re.compile(r"/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssign/?")
INIT_ADD_FORM = "initPopupIndividualAdd"
INIT_EDIT_FORM = "initPopupIndividual"
POPUP_FORM = "formIndividualMonthlyShiftAssignPopup"

STOP_AFTER_TRANSPORT_FAILURES = kap.STOP_AFTER_TRANSPORT_FAILURES
NOT_ATTEMPTED = kap.NOT_ATTEMPTED
UNKNOWN_REASON = "add_may_have_registered"  # 今の「書いたか分からない」のコード（追加）

# 窓を開く本文で、画面（showIndividualAdd・showIndividualEdit）が値を入れる欄と、週の画面の値のまま送る欄。
# 12/5 の観察の本文：tokenValue・sortType・sortFlag・indexKana・type=0・serviceDate・isSearch・
# bizhncMonthlyServiceDetailsInternalId・showPopupIndividual=1・enforcementDay・serviceOfferYm・
# staffMemberInternalId・currentDate・isShowPopup=1
_INIT_FIELDS = ("tokenValue", "type", "serviceDate", "bizhncMonthlyServiceDetailsInternalId", "showPopupIndividual",
                "enforcementDay", "serviceOfferYm", "staffMemberInternalId", "currentDate", "isShowPopup")
# 窓の form に要る欄（12/5 の観察）
_POPUP_FIELDS = ("isErrorPopup", "popupSelectedIndividual", "popupIndividualInternalId", "popupIndividualName",
                 "popupIndividualStartHour", "popupIndividualEndHour", "popupIndividualPlanActDivision",
                 "tokenValue", "actDate", "staffMemberInternalId")
# 削除の窓で、サーバーが入れているはずの欄（無い・空なら送らない）
_DELETE_FIELDS = ("bizhncMonthlyServiceDetailsInternalId", "bizhncMonthlyServiceActDateInternalId",
                  "individualPlanAchievementDivisionUpdate", "updateDateAndTimeDb", "actDate", "staffMemberInternalId",
                  "tokenValue")
_JSESSION_RE = re.compile(r";jsessionid=[^/?#]*", re.I)


class EventTransport(ka.Transport):
    """段階 5 の送り先（職員スケジュールの窓・登録・削除）だけを許す。週の画面の HTML を持ち回す"""
    allowed = kp._ALLOWED_EVENTS
    referer = STAFF_SCHEDULE_URL

    def __init__(self, **kw):
        super().__init__(**kw)
        self.week_html = None
        self.week_dates = []

    def forget(self):
        super().forget()
        self.week_html = None

    def request(self, method, url, **kw):
        # 直接送ると、画面の form の token が古くなりうる。次の 1 件では週を開き直す
        self.week_html = None
        return super().request(method, url, **kw)


# =============================================================================
# 週の画面（接続のブラウザ）
# =============================================================================

def read_week_html(conn, date_str: str) -> str:
    """職員スケジュールを開き直し、全職員・date_str の週にして HTML を返す（読み取りだけ）"""
    from commands.individual_tasks import _select_all_staff, _set_week
    page = conn.page
    page.goto(getattr(conn, "staff_schedule_url", "") or STAFF_SCHEDULE_URL, timeout=REQUEST_TIMEOUT_MS)
    page.wait_for_load_state("domcontentloaded")
    if is_login_page(page.content(), page.url or ""):
        raise SessionLost("events_write")
    _select_all_staff(page)
    _set_week(page, date_str)
    _select_all_staff(page)
    html = page.content()
    if is_login_page(html, page.url or ""):
        raise SessionLost("events_write")
    return html


def _week(t, read_week, date_str, fresh=False):
    if not fresh and t.week_html and date_str in t.week_dates:
        return t.week_html
    t.week_html = None
    html = read_week(t.conn, date_str)
    try:
        dates = [d.isoformat() for d in parse_header_dates(html)]
    except ValueError as e:
        raise kap._Fail(None, f"week_unreadable:{e}") from None
    if date_str not in dates:
        raise kap._Fail(None, f"week_not_target:{dates[0]}..{dates[-1]}")
    t.week_html, t.week_dates = html, dates
    return html


def _tasks(html):
    try:
        return parse_individual_tasks(html)
    except ValueError as e:
        raise kap._Fail(None, f"week_unreadable:{e}") from None


def _same(tasks, staff_id, date_str, start, end, title):
    """今の individual_tasks_apply._existing_key と同じ照らし方（職員・日・開始・終了・名前）"""
    return [x for x in tasks if x["staff_kaipoke_id"] == staff_id and x["date"] == date_str
            and x["start"] == start and x["end"] == end and (x["title"] or "").strip() == title]


def _staff_by_name(html, name):
    """週の画面の職員の行から名前で 1 人（今の RPA の職員名のそろえ方）。当たらなければ staff_not_found"""
    try:
        rows = parse_staff_rows(html)
    except ValueError as e:
        raise kap._Fail(None, f"week_unreadable:{e}") from None
    hits = {r["staff_kaipoke_id"] for r in rows if aa._staff_text_matches(name, r["staff_name"])}
    if len(hits) != 1:
        raise kap._Fail("staff_not_found", "staff_ambiguous" if hits else "staff_not_on_board")
    return hits.pop()


# =============================================================================
# 窓の本文（純粋関数）
# =============================================================================

def act_dates(v) -> list:
    """窓の actDate（"2026/12/27," のように日をカンマでつなぐ）を 'YYYY/MM/DD' の並びに。読めない日があれば None"""
    parts = [p.strip() for p in str(v or "").split(",") if p.strip()]
    out = [kp.format_list_day(p) for p in parts]
    return None if any(not x for x in out) else out


def _with_values(ctrls, ov):
    """欄に値を入れた form（画面の JS が値を入れてから $(form).serialize() するのと同じ）。同じ名前の欄が 2 つある
    （tokenValue。12/5 の観察）ときも、ブラウザと同じく両方送る。select に無い値は入れない"""
    out = []
    for c in ctrls:
        n = c.get("name")
        if n not in ov:
            out.append(c)
            continue
        v, c = str(ov[n]), dict(c)
        if c["type"] in ("radio", "checkbox"):
            c["checked"] = c["value"] == v
        elif c["tag"] == "select":
            if v not in [o["value"] for o in c.get("options") or []]:
                raise kap._Fail(None, f"value_not_offered:{n}")
            c["options"] = [dict(o, selected=o["value"] == v) for o in c["options"]]
        else:
            c["value"] = v
        out.append(c)
    return out


def _ctrl(ctrls, name, tag=None):
    return next((c for c in ctrls if c.get("name") == name and (tag is None or c["tag"] == tag)), None)


def _select_value(ctrls, name, number: int):
    c = _ctrl(ctrls, name, "select")
    for o in (c or {}).get("options") or []:
        if re.fullmatch(r"\d+", o["value"] or "") and int(o["value"]) == number:
            return o["value"]
    return None


def _minute_names(ctrls, prefix):
    """分の 2 つの select（MinLeft・MinRight）のどちらが 10 分の位か（選択肢が 0〜5 だけの方。今の RPA の
    _set_minute と同じ見分け）。返り (10 分の位, 1 分の位) か None"""
    def maxv(n):
        c = _ctrl(ctrls, n, "select")
        vals = [int(o["value"]) for o in (c or {}).get("options") or [] if re.fullmatch(r"\d+", o["value"] or "")]
        return max(vals) if vals else None
    left, right = f"{prefix}MinLeft", f"{prefix}MinRight"
    lm, rm = maxv(left), maxv(right)
    if lm is None or rm is None:
        return None
    if lm <= 5 < rm:
        return left, right
    if rm <= 5 < lm:
        return right, left
    return None


def _time_overrides(ctrls, start, end):
    ov = {}
    for prefix, hhmm in (("popupIndividualStart", start), ("popupIndividualEnd", end)):
        h, m = int(hhmm[:2]), int(hhmm[3:])
        hv = _select_value(ctrls, f"{prefix}Hour", h)
        mn = _minute_names(ctrls, prefix)
        if hv is None or mn is None:
            raise kap._Fail(None, f"event_time_select_unknown:{prefix}")
        tv, ovv = _select_value(ctrls, mn[0], m // 10), _select_value(ctrls, mn[1], m % 10)
        if tv is None or ovv is None:
            raise kap._Fail(None, f"event_time_select_unknown:{prefix}")
        ov.update({f"{prefix}Hour": hv, mn[0]: tv, mn[1]: ovv})
    return ov


def _shown_time(ctrls, vals, prefix):
    mn = _minute_names(ctrls, prefix)
    if mn is None:
        return ""
    return kp.join_hhmm(vals.get(f"{prefix}Hour"), vals.get(mn[0]), vals.get(mn[1]))


def event_add_body(ctrls, *, ym, date_str, staff_id, start, end, title) -> list:
    """登録の本文（窓の form の値を写し、名前・時刻・予定だけ替える）。合わなければ _Fail（送らない）"""
    names = {c.get("name") for c in ctrls}
    missing = [n for n in _POPUP_FIELDS if n not in names]
    if missing:
        raise kap._Fail(None, f"popup_fields_missing:{','.join(missing)}")
    vals = dict(kp.serialize_controls(ctrls))
    if vals.get("isErrorPopup") == "true":
        raise kap._Fail(None, "popup_error_on_open")
    want_day = date_str.replace("-", "/")
    days = act_dates(vals.get("actDate"))
    if days != [want_day]:
        raise kap._Fail(None, f"act_date_mismatch:{len(days) if days is not None else 'unreadable'}")
    if vals.get("staffMemberInternalId") != staff_id:
        raise kap._Fail(None, "popup_staff_mismatch")
    yv = vals.get("serviceOfferYm") or ""
    if re.fullmatch(r"\d{6}", yv) and yv != ym:
        raise kap._Fail(None, "popup_ym_mismatch")
    radios = {c["value"] for c in ctrls if c.get("name") == "popupSelectedIndividual" and c["type"] == "radio"}
    plans = {c["value"] for c in ctrls if c.get("name") == "popupIndividualPlanActDivision"}
    sel = _ctrl(ctrls, "popupIndividualInternalId", "select")
    if radios != {"1", "2"} or "01" not in plans or sel is None:
        raise kap._Fail(None, "popup_name_fields_unknown")
    # 既存の名前（蓄積マスタ）に同じものがあれば選ぶ。無ければ新しく（今の individual_tasks_apply と同じ）
    masters = [o for o in sel.get("options") or [] if (o["text"] or "").strip() == title and o["value"] not in ("", "0")]
    ov = {"popupIndividualPlanActDivision": "01", **_time_overrides(ctrls, start, end)}
    if masters:
        ov.update({"popupSelectedIndividual": "1", "popupIndividualInternalId": masters[0]["value"]})
        enable = "popupIndividualInternalId"
    else:
        ov.update({"popupSelectedIndividual": "2", "popupIndividualName": title})
        enable = "popupIndividualName"  # 画面は selectNewIndividual() で使えるようにする（HTML では disabled）
    # 画面の selectNewIndividual() は名前の欄を使えるようにし、マスタの選択を disabled にする（12/5 の実地：
    # 新しい名前のときは popupIndividualInternalId を送らない）。マスタから選ぶときは名前の欄が disabled のまま
    off = "popupIndividualInternalId" if enable == "popupIndividualName" else None
    ctrls2 = _with_values([dict(c, disabled=False) if c.get("name") == enable
                           else dict(c, disabled=True) if c.get("name") == off else c for c in ctrls], ov)
    body = kp.serialize_controls(ctrls2)
    got = dict(body)
    if off and off in got:
        raise kap._Fail(None, "popup_values_not_set")
    if got.get("popupSelectedIndividual") != ov["popupSelectedIndividual"] or got.get(enable) != ov[enable] \
            or got.get("popupIndividualPlanActDivision") != "01":
        raise kap._Fail(None, "popup_values_not_set")
    if _shown_time(ctrls2, got, "popupIndividualStart") != start or _shown_time(ctrls2, got, "popupIndividualEnd") != end:
        raise kap._Fail(None, "time_set_failed")
    return body


# =============================================================================
# 段（1 回の job.call に 1 つ。書き込みは多くて 1 本）
# =============================================================================

def add_event_op(t, read_week, *, date_str, start, end, title, dry_run, staff_id=None, staff_name=None):
    """イベントを 1 件足す。staff_id（内部 ID）か staff_name（名前・/api/apply のイベントの行）で職員を決める"""
    ym, day = date_str[:7].replace("-", ""), int(date_str[8:10])
    html = _week(t, read_week, date_str)
    if staff_id is None:
        staff_id = _staff_by_name(html, staff_name)
    dup = _same(_tasks(html), staff_id, date_str, start, end, title)
    if dup:
        return kap._out("already", message="already_applied", key=dup[0]["external_key"])
    try:
        on_board = {r["staff_kaipoke_id"] for r in parse_staff_rows(html)}
    except ValueError as e:
        raise kap._Fail(None, f"week_unreadable:{e}") from None
    if staff_id not in on_board:
        raise kap._Fail("staff_not_found", "staff_not_on_board")
    ctrls = kp.form_controls(kp.parse_html(html), INIT_ADD_FORM)
    if ctrls is None:
        raise kap._Fail(None, "init_form_not_found")
    names = {c.get("name") for c in ctrls}
    missing = [n for n in _INIT_FIELDS if n not in names]
    if missing:
        raise kap._Fail(None, f"init_form_fields_missing:{','.join(missing)}")
    # 画面の showIndividualAdd が入れる値（12/5 の観察の本文と同じ）。ほかは週の画面の値のまま
    init_body = kp.compose_static(ctrls, {"showPopupIndividual": "1", "type": "0", "serviceOfferYm": ym,
                                          "enforcementDay": str(day), "staffMemberInternalId": staff_id,
                                          "isShowPopup": "1"})
    popup = t.request("POST", INIT_PATH, pairs=init_body, kind="ajax", what="initIndividualPopup")
    pctrls = kp.form_controls(kp.parse_html(popup), POPUP_FORM)
    if pctrls is None:
        raise kap._Fail(None, "popup_form_not_found")
    body = event_add_body(pctrls, ym=ym, date_str=date_str, staff_id=staff_id, start=start, end=end, title=title)
    if dry_run:
        return kap._out("done", message="dry_run_validated")
    found = {}

    def write():
        resp = t.request("POST", ADD_PATH, pairs=body, kind="ajax", write=True, what="addIndividualMonthlyShiftAssign")
        flag = kp.parse_html(resp).find(id="isErrorPopup")
        if flag is None:
            return "event_add_response_unknown"
        if (flag.attrs.get("value") or flag.text() or "").strip() == "true":
            return "event_add_error_popup"
        after = _same(_tasks(_week(t, read_week, date_str, fresh=True)), staff_id, date_str, start, end, title)
        if len(after) != 1:
            return f"event_not_found_after_add:{len(after)}"
        found["key"] = after[0]["external_key"]
        return None
    why = kap._post_write(t, write)
    return kap._out("unknown", message=why) if why else kap._out("done", key=found.get("key"))


def delete_event_op(t, read_week, *, date_str, staff_id, task_id, start, end, title, dry_run):
    """イベントを 1 件消す。立ち会いの試しと、/api/apply のイベントの削除の行（delete_event_row_op・旗
    events_delete が http のときだけ）から呼ぶ。編集の窓の要る欄が 1 つでも無い・合わなければ送らない"""
    ym, day = date_str[:7].replace("-", ""), int(date_str[8:10])
    html = _week(t, read_week, date_str)
    hits = [x for x in _tasks(html) if x["kaipoke_task_id"] == task_id and x["staff_kaipoke_id"] == staff_id
            and x["date"] == date_str]
    if len(hits) != 1:
        raise kap._Fail("entry_not_found", f"event_not_unique:{len(hits)}")
    ev = hits[0]
    if (ev["start"], ev["end"], (ev["title"] or "").strip()) != (start, end, title):
        raise kap._Fail("entry_not_found", "event_expect_mismatch")
    ctrls = kp.form_controls(kp.parse_html(html), INIT_EDIT_FORM)
    if ctrls is None:
        raise kap._Fail(None, "init_form_not_found")
    names = {c.get("name") for c in ctrls}
    missing = [n for n in _INIT_FIELDS if n not in names]
    if missing:
        raise kap._Fail(None, f"init_form_fields_missing:{','.join(missing)}")
    # 画面の showIndividualEdit が入れる値（週の画面の JS：showPopupIndividual=3・isShowPopupEdit=1）
    init_body = kp.compose_static(ctrls, {"showPopupIndividual": "3", "type": "0", "serviceOfferYm": ym,
                                          "bizhncMonthlyServiceDetailsInternalId": task_id,
                                          "enforcementDay": str(day), "staffMemberInternalId": staff_id,
                                          "isShowPopup": "1"})
    popup = t.request("POST", INIT_PATH, pairs=init_body, kind="ajax", what="initIndividualPopup(edit)")
    proot = kp.parse_html(popup)
    pctrls = kp.form_controls(proot, POPUP_FORM)
    if pctrls is None:
        raise kap._Fail(None, "popup_form_not_found")
    link = proot.find(id="linkDeleteIndividual")
    path = urlsplit(_JSESSION_RE.sub("", (link.attrs.get("value") or "") if link is not None else "")).path
    if not DELETE_PATH_RE.fullmatch(path):
        raise kap._Fail(None, "delete_link_unexpected")
    vals = dict(kp.serialize_controls(pctrls))
    empty = [n for n in _DELETE_FIELDS if not (vals.get(n) or "").strip()]
    if empty:
        raise kap._Fail(None, f"delete_popup_field_missing:{','.join(empty)}")
    if vals.get("isErrorPopup") == "true":
        raise kap._Fail(None, "popup_error_on_open")
    if vals["bizhncMonthlyServiceDetailsInternalId"] != task_id or vals["staffMemberInternalId"] != staff_id:
        raise kap._Fail(None, "delete_popup_mismatch")
    if act_dates(vals.get("actDate")) != [date_str.replace("-", "/")]:
        raise kap._Fail(None, "act_date_mismatch")
    if (_shown_time(pctrls, vals, "popupIndividualStart"), _shown_time(pctrls, vals, "popupIndividualEnd")) != \
            (start, end):
        raise kap._Fail(None, "popup_time_mismatch")
    sel = _ctrl(pctrls, "popupIndividualInternalId", "select")
    shown = {(o["text"] or "").strip() for o in (sel or {}).get("options") or []
             if o["selected"] and o["value"] not in ("", "0")}
    if title not in shown and (vals.get("popupIndividualName") or "").strip() != title:
        raise kap._Fail(None, "popup_title_mismatch")
    body = kp.serialize_controls(pctrls)
    if dry_run:
        return kap._out("done", message="dry_run_validated")

    def write():
        resp = t.request("POST", path, pairs=body, kind="form", write=True, what="deleteIndividualMonthlyShiftAssign")
        flag = kp.parse_html(resp).find(id="isErrorPopup")
        if flag is not None and (flag.attrs.get("value") or "").strip() == "true":
            return "event_delete_error_popup"
        left = [x for x in _tasks(_week(t, read_week, date_str, fresh=True)) if x["external_key"] == ev["external_key"]]
        return "event_still_present" if left else None
    why = kap._post_write(t, write)
    return kap._out("unknown", message=why) if why else kap._out("done")


# =============================================================================
# /api/individual-tasks-apply
# =============================================================================

def _item_args(item: dict) -> dict:
    """items の 1 件（今の RPA と同じ鍵）を確かめて、送る値にする。合わなければ ValueError"""
    date_str = str(item.get("date") or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        raise ValueError("date")
    staff = str(item.get("staff_internal_id") or "").strip()
    if not staff.isdigit():
        raise ValueError("staff_internal_id")
    start, end = kp.normalize_hhmm(item.get("start")), kp.normalize_hhmm(item.get("end"))
    if not start or not end:
        raise ValueError("start/end")
    title = str(item.get("title") or "").strip()
    if not title:
        raise ValueError("title")
    return {"date_str": date_str, "staff_id": staff, "start": start, "end": end, "title": title}


_KEY_RE = re.compile(r"(\d+):(\d+):(\d{4}-\d{2}-\d{2})")
DELETE_UNKNOWN_REASON = "delete_not_verified"  # 消した後に確かめられない（/api/apply の削除の行と同じコード）


def _delete_args(d: dict) -> dict:
    """deletes の 1 件（12/6 設計 kaipoke-event-delete-design-2026-12-06.md §3-4）を確かめて、delete_event_op へ
    渡す値にする。external_key（{業務ID}:{職員の内部ID}:{日付}）を分けて使い、職員を名前で引かない。
    date は external_key の日と同じでなければならない。合わなければ ValueError"""
    m = _KEY_RE.fullmatch(str(d.get("external_key") or "").strip())
    if not m:
        raise ValueError("external_key")
    task_id, staff, date_str = m.groups()
    if str(d.get("date") or "") != date_str:
        raise ValueError("date")
    start, end = kp.normalize_hhmm(d.get("start")), kp.normalize_hhmm(d.get("end"))
    if not start or not end:
        raise ValueError("start/end")
    title = str(d.get("title") or "").strip()
    if not title:
        raise ValueError("title")
    return {"date_str": date_str, "staff_id": staff, "task_id": task_id, "start": start, "end": end, "title": title}


def delete_by_key_op(t, read_week, *, date_str, staff_id, task_id, start, end, title, dry_run):
    """/api/individual-tasks-apply の deletes の 1 件。週の画面で、同じ業務 ID がほかの日か同じ日のほかの職員にも
    あれば送らない（shared_detail：続いた日・複数の職員のイベントは、その行だけ消えるかまだ試していない）。
    番号の行が無ければ already。
    開始・終了・名前がカイポケと違えば送らない（event_expect_mismatch）。合えば delete_event_op で消す"""
    tasks = _tasks(_week(t, read_week, date_str))
    if any(x["kaipoke_task_id"] == task_id and (x["date"] != date_str or x["staff_kaipoke_id"] != staff_id)
           for x in tasks):
        raise kap._Fail("shared_detail", "shared_detail")
    hits = [x for x in tasks if x["kaipoke_task_id"] == task_id and x["staff_kaipoke_id"] == staff_id
            and x["date"] == date_str]
    if not hits:
        return kap._out("already", message="already_gone")
    if len(hits) == 1 and (hits[0]["start"], hits[0]["end"], (hits[0]["title"] or "").strip()) != (start, end, title):
        raise kap._Fail("event_expect_mismatch", "event_expect_mismatch")
    return delete_event_op(t, read_week, date_str=date_str, staff_id=staff_id, task_id=task_id, start=start, end=end,
                           title=title, dry_run=dry_run)


def _refuse_deletes(deletes: list, log=print):
    """送る前に deletes を丸ごと断るとき、その返り (results, warnings)。送ってよければ (None, [])。
    旗 events_delete が http でなければ delete_not_enabled。EVENT_DELETE_MAX_PER_RUN を超えたら
    event_delete_guard（どれも送らない。/api/apply の削除の行と同じ守り）"""
    refs = [d.get("external_ref") if isinstance(d, dict) else None for d in deletes]
    if get_engine("events_delete") != "http":
        return [{"external_ref": r, "outcome": "failed", "reason": "delete_not_enabled",
                 "error": "イベントの削除はまだ送らない設定です"} for r in refs], []
    if len(deletes) > kap.EVENT_DELETE_MAX_PER_RUN:
        msg = (f"イベントの削除が {len(deletes)} 件あり、1 回の上限（{kap.EVENT_DELETE_MAX_PER_RUN} 件）を超えたので、"
               "どれも送っていません")
        log(f"individual-tasks-apply(http): {msg}")
        return [{"external_ref": r, "outcome": "failed", "reason": "event_delete_guard", "error": msg}
                for r in refs], [{"type": "event_delete_guard", "message": msg}]
    return None, []


def _delete_loop(job, deletes, read_week, log):
    """deletes を 1 件ずつ消す。返り (results, stop, 続いた通信の失敗の数)。止める決まりは追加と同じ"""
    results, stop, failures = [], None, 0
    for d in deletes:
        ref = d.get("external_ref") if isinstance(d, dict) else None
        if stop is None and is_stop_requested():
            stop = "stopped"
        if stop:
            results.append({"external_ref": ref, "outcome": "failed", "reason": NOT_ATTEMPTED,
                            "error": _stop_note(stop)})
            continue
        try:
            args = _delete_args(d if isinstance(d, dict) else {})
        except ValueError as e:
            results.append({"external_ref": ref, "outcome": "failed", "reason": "invalid_delete",
                            "error": f"invalid_delete:{e}"})
            continue
        out, sig = kap._step(job, lambda t: delete_by_key_op(t, read_week, dry_run=False, **args))
        o = out["o"]
        if o == "done":
            results.append({"external_ref": ref, "outcome": "deleted", "reason": None})
        elif o == "already":
            results.append({"external_ref": ref, "outcome": "already_gone", "reason": None})
        elif o == "unknown":
            results.append({"external_ref": ref, "outcome": "failed", "reason": DELETE_UNKNOWN_REASON,
                            "error": f"{out['message']}（{ka.UNKNOWN_ADVICE}）"})
        else:
            results.append({"external_ref": ref, "outcome": "failed", "reason": out["reason"] or "delete_error",
                            "error": out["message"] or out["reason"] or "failed"})
        log(f"individual-tasks-apply(http): delete {results[-1]['outcome']} {results[-1].get('reason') or ''}")
        if sig in ("unknown", "timeout"):
            stop = "write_unverified"
            log("individual-tasks-apply(http): 消したか分からない行があるので、残りは送りません")
        elif sig == "transport":
            failures += 1
            if failures >= STOP_AFTER_TRANSPORT_FAILURES:
                stop = "page_broken"
                log(f"individual-tasks-apply(http): 通信の失敗が {failures} 回続いたので止めます")
        else:
            failures = 0
    return results, stop, failures


def _stop_note(stop):
    return {"write_unverified": "前の行が書いたか分からないため送っていません",
            "page_broken": "通信の失敗が続いたため送っていません",
            "stopped": "止める合図で送っていません"}.get(stop, "")


def _new_job(sess, sleep, clock):
    job = ka._Job(sess, sleep, clock)
    job.t = EventTransport(sleep=sleep, clock=clock)
    return job


def run_individual_tasks_apply_http(items: list, *, deletes=None, session=None, log=print, sleep=time.sleep,
                                    clock=time.monotonic, read_week=read_week_html) -> dict:
    """返りは今の run_individual_tasks_apply と同じ形（results[]{external_ref, outcome, external_key?, error?}）。
    reason（今の理由のコード）と engine を足す。
    deletes（12/6・設計 kaipoke-event-delete-design-2026-12-06.md §3-4）があれば追加より先に消し、results の頭に
    {external_ref, outcome: deleted|already_gone|failed, reason} を置く（total・ok にも数える）。消した後に
    確かめられなければ、残りの削除も追加も送らない"""
    start_ts = time.time()
    deletes = deletes or []
    refused, warnings = _refuse_deletes(deletes, log) if deletes else (None, [])
    results = list(refused or [])
    stop = None
    log(f"individual-tasks-apply(http): 開始 {len(items)}件" + (f"・削除 {len(deletes)}件" if deletes else ""))
    send_deletes = bool(deletes) and refused is None
    if items or send_deletes or not deletes:
        sess = session or get_session()
        with ka._job_scope(sess):
            job = _new_job(sess, sleep, clock)
            failures = 0
            if send_deletes:
                results, stop, failures = _delete_loop(job, deletes, read_week, log)
            for item in items:
                ref = item.get("external_ref") if isinstance(item, dict) else None
                if stop is None and is_stop_requested():
                    stop = "stopped"
                if stop:
                    results.append({"external_ref": ref, "outcome": "failed", "reason": NOT_ATTEMPTED,
                                    "error": _stop_note(stop)})
                    continue
                try:
                    args = _item_args(item if isinstance(item, dict) else {})
                except ValueError as e:
                    results.append({"external_ref": ref, "outcome": "failed", "reason": "register_failed",
                                    "error": f"invalid_item:{e}"})
                    continue
                out, sig = kap._step(job, lambda t: add_event_op(t, read_week, dry_run=False, **args))
                o = out["o"]
                if o == "done":
                    results.append({"external_ref": ref, "outcome": "added", "external_key": out.get("key")})
                elif o == "already":
                    results.append({"external_ref": ref, "outcome": "skipped_duplicate", "external_key": out["key"]})
                elif o == "unknown":
                    results.append({"external_ref": ref, "outcome": "failed", "reason": UNKNOWN_REASON,
                                    "error": f"{out['message']}（{ka.UNKNOWN_ADVICE}）"})
                else:
                    results.append({"external_ref": ref, "outcome": "failed",
                                    "reason": out["reason"] or "register_failed",
                                    "error": out["message"] or out["reason"] or "failed"})
                log(f"individual-tasks-apply(http): {results[-1]['outcome']} {results[-1].get('reason') or ''}")
                if sig in ("unknown", "timeout"):
                    stop = "write_unverified"
                    log("individual-tasks-apply(http): 書いたか分からない行があるので、残りは送りません")
                elif sig == "transport":
                    failures += 1
                    if failures >= STOP_AFTER_TRANSPORT_FAILURES:
                        stop = "page_broken"
                        log(f"individual-tasks-apply(http): 通信の失敗が {failures} 回続いたので止めます")
                else:
                    failures = 0
    total = len(items) + len(deletes)
    ok = sum(1 for r in results if r["outcome"] in ("added", "skipped_duplicate", "deleted", "already_gone"))
    res = {"success": True, "total": total, "ok": ok, "results": results, "engine": "http",
           "execution_time_sec": round(time.time() - start_ts, 1)}
    if warnings:
        res["warnings"] = warnings
    if stop:
        res["stopped"] = True
        if stop != "stopped":
            res["stop_reason"] = stop
    log(f"individual-tasks-apply(http): 完了 ok={ok}/{total}")
    return res


def individual_tasks_apply_with_engine(rpa_run, items: list, *, headless: bool, log=print, engine: str | None = None,
                                       session=None, deletes=None, **kw) -> dict:
    """/api/individual-tasks-apply の入口。旗 engine.events_write が "http" でなければ rpa_run を今のまま呼ぶ。
    deletes（12/6）は旗 events_write に関わらず直接送る（今の RPA は削除を送れない。送るかは旗 events_delete）。
    events_write が rpa のときは、削除を先に直接送り、止まらなければ items を今のまま rpa_run へ渡して返りを合わせる。
    rpa_run が例外で終わっても、削除の返りは捨てず、items を rpa_error の失敗として足して返す"""
    engine = engine or get_engine("events_write")
    if engine == "http":
        return run_individual_tasks_apply_http(items, deletes=deletes, session=session, log=log, **kw)
    if not deletes:
        return rpa_run(items, headless=headless)
    res = run_individual_tasks_apply_http([], deletes=deletes, session=session, log=log, **kw)
    if res.get("stopped"):
        stop = res.get("stop_reason") or "stopped"
        res["results"] += [{"external_ref": it.get("external_ref") if isinstance(it, dict) else None,
                            "outcome": "failed", "reason": NOT_ATTEMPTED, "error": _stop_note(stop)} for it in items]
        res["total"] += len(items)
        return res
    if not items:
        return res
    try:
        added = rpa_run(items, headless=headless)
    except Exception as e:
        log(f"individual-tasks-apply: 削除の後の RPA が失敗しました: {e}")
        res["results"] += [{"external_ref": it.get("external_ref") if isinstance(it, dict) else None,
                            "outcome": "failed", "reason": "rpa_error", "error": f"rpa_error:{e}"} for it in items]
        res["total"] += len(items)
        return res
    out = dict(added)
    out["results"] = res["results"] + list(added.get("results") or [])
    out["total"] = res["total"] + (added.get("total") or 0)
    out["ok"] = res["ok"] + (added.get("ok") or 0)
    if res.get("warnings"):
        out["warnings"] = res["warnings"] + list(added.get("warnings") or [])
    return out


# =============================================================================
# /api/apply のイベントの行（lib/kaipoke_apply.run_apply_mixed から呼ぶ）
# =============================================================================

def event_title(c) -> str:
    """今の add_event_entry と同じ（備考、無ければ業務種別）"""
    return str(c.remarks or c.business_type or "").strip()


def is_http_event(c) -> bool:
    """/api/apply のイベントの行で、直接送れるもの（追加・日・時刻・職員・名前がそろう）"""
    return bool(c.is_event() and c.action == "add" and kap._day_ok(c.date_to) and kap._staff_ok(c.staff1_to)
                and kap._hhmm(c.start_time_to) and kap._hhmm(c.end_time_to) and event_title(c))


def is_http_event_delete(c) -> bool:
    """/api/apply のイベントの削除の行で、直接送れるもの（消す前の日・時刻・職員・名前がそろう）"""
    return bool(c.is_event() and c.action == "delete" and kap._day_ok(c.date_from) and kap._staff_ok(c.staff1_from)
                and kap._hhmm(c.start_time_from) and kap._hhmm(c.end_time_from) and event_title(c))


def event_detail(c, status, reason=None, message=""):
    """今の run_auto_apply の Phase 2 の details と同じ鍵（engine を足す）。削除の行は action が event_delete で、
    職員・日は消す前の値"""
    if c.action == "delete":
        d = {"staff": c.staff1_from, "date": c.date_from, "action": "event_delete", "business_type": c.business_type,
             "event_name": c.remarks, "status": status, "engine": "http"}
        if reason is not None:
            d["reason"] = reason
        if message:
            d["message"] = message
        return d
    d = {"staff": c.staff1_to, "date": c.date_to, "action": "event_add", "business_type": c.business_type,
         "event_name": c.remarks, "status": status, "engine": "http"}
    if reason is not None:
        d["reason"] = reason
    if message:
        d["message"] = message
    return d


def apply_event_row(job, month: str, c, dry_run: bool, read_week=read_week_html):
    """1 行を送る。返り (details の 1 件, 合図)。合図は kaipoke_apply._step と同じ"""
    if c.action == "delete":
        return _apply_event_delete_row(job, month, c, dry_run, read_week)
    date_str = f"{month}-{int(c.date_to):02d}"
    out, sig = kap._step(job, lambda t: add_event_op(
        t, read_week, date_str=date_str, start=kap._hhmm(c.start_time_to), end=kap._hhmm(c.end_time_to),
        title=event_title(c), dry_run=dry_run, staff_name=c.staff1_to))
    o = out["o"]
    if o == "done":
        return event_detail(c, "success"), sig
    if o == "already":
        return event_detail(c, "skipped", "", "already_applied"), sig
    if o == "unknown":
        return event_detail(c, "error", UNKNOWN_REASON, f"{out['message']}（{ka.UNKNOWN_ADVICE}）"), sig
    if out["reason"] == "staff_not_found":
        return event_detail(c, "skipped", "staff_not_found", out["message"]), sig  # 今の RPA と同じ skipped
    return event_detail(c, "failed", out["reason"] or "register_failed", out["message"]), sig


def delete_event_row_op(t, read_week, *, date_str, start, end, title, staff_name, dry_run):
    """/api/apply のイベントの削除の行（12/5・I）。職員を名前で引き、職員・日・開始・終了・名前で 1 件に絞って
    delete_event_op で消す。2 件以上は送らない（entry_not_found）。当たらないとき、同じ職員・日・名前の行が
    もう無ければ済み（already_applied。消した後の送り直し）、時刻だけ違う行があれば送らない（entry_not_found）"""
    html = _week(t, read_week, date_str)
    staff_id = _staff_by_name(html, staff_name)
    tasks = _tasks(html)
    hits = _same(tasks, staff_id, date_str, start, end, title)
    if not hits and not [x for x in tasks if x["staff_kaipoke_id"] == staff_id and x["date"] == date_str
                         and (x["title"] or "").strip() == title]:
        return kap._out("already", message="already_applied")
    if len(hits) != 1:
        raise kap._Fail("entry_not_found", f"event_not_unique:{len(hits)}" if hits else "event_not_found")
    return delete_event_op(t, read_week, date_str=date_str, staff_id=staff_id, task_id=hits[0]["kaipoke_task_id"],
                           start=start, end=end, title=title, dry_run=dry_run)


def _apply_event_delete_row(job, month, c, dry_run, read_week):
    date_str = f"{month}-{int(c.date_from):02d}"
    out, sig = kap._step(job, lambda t: delete_event_row_op(
        t, read_week, date_str=date_str, start=kap._hhmm(c.start_time_from), end=kap._hhmm(c.end_time_from),
        title=event_title(c), staff_name=c.staff1_from, dry_run=dry_run))
    o = out["o"]
    if o == "done":
        return event_detail(c, "success"), sig
    if o == "already":
        return event_detail(c, "skipped", "", "already_applied"), sig
    if o == "unknown":
        return event_detail(c, "error", "delete_not_verified", f"{out['message']}（{ka.UNKNOWN_ADVICE}）"), sig
    if out["reason"] == "staff_not_found":
        return event_detail(c, "skipped", "staff_not_found", out["message"]), sig  # 追加の行と同じ skipped
    return event_detail(c, "failed", out["reason"] or "delete_error", out["message"]), sig
