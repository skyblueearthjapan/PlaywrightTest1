# -*- coding: utf-8 -*-
"""月の実績（段階 3）：実績の時刻を接続のセッションで直接送り、記録書Ⅱは接続のブラウザの画面で書く。

設計: CareFlow02 docs/plans/kaipoke-rpa-full-replacement-design-2026-12-02.md（§3・§5-1・§5-2・§9 の段階 3・
      §12・§13-1・§13-2）
試しの道具: tools/http_probe.py（feat/http-probe 356abe3）の step_edit・_verify_edit。12/4 夜の T4（実績 1 件の
      編集を本当に送った）で通った手順と止める条件を、そのまま本番の作りに写した。

- 旗 engine.actual（/api/actual-time/apply）・engine.care_record（/api/care-record-time/apply と、実績の口の続き）。
  既定は "rpa"（今のまま）。"rpa" のときは、この部品は何もしない（今の commands/ をそのまま呼ぶ）。
- 入力・返りの形は今の RPA と同じ（ACTUAL_TIME_EDIT_SPEC.md）。1 件の返りは commands/actual_time_edit._detail・
  commands/care_record_time_edit._detail で作り、鍵をそろえる。理由のコードは今の一覧から選び、新しく作らない。
- 書き込みは流し直さない。登録を送った後に何かあれば status=error・reason=verify_failed（書いたか分からない。
  らく助の CHECK_REASONS）にし、message に事情（session_expired_after_send など）を書き、その回の残りは止める。
- 送る前（読み取りと確認の段まで）の失敗は、書いていないので流し直してよい理由（failed）にする。RPA には戻さない
  （書き込みの口で RPA に戻すことは設計に書いていないため）。
- 1 件ずつ接続の専用のスレッドに頼む（KaipokeSession.call）。1 件の間に合図が入ることはない。
- 記録書Ⅱは、今の commands/care_record_time_edit.edit_care_record_time を、接続のブラウザの page でそのまま動かす
  （照らし合わせ・時刻の 4 つだけ・保存の confirm・開き直しての確かめは、今の守りのまま）。保存の後は、実績の行の
  担当を読み直して比べる（11/5 の事故の見張り。変わっていたら verify_other_field_changed）。
- 記録に患者様のお名前は書かない（add_log には件数と理由だけ）。
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import json
import re
import time
from urllib.parse import urlencode, urlsplit

from commands import actual_time_edit as ate
from commands.auto_apply import _normalize_staff_text, _staff_text_matches
from lib import kaipoke_popup as kp
from lib.kaipoke_session import (
    BASE,
    REQUEST_TIMEOUT_MS,
    SessionLost,
    _reason,
    get_engine,
    get_session,
    is_login_page,
)
from lib.stop_signal import is_stop_requested

LIST_ENTRY_URL = BASE + "/bizhnc/monthlyShiftsList?isFromMenuBizhnc=true"
LIST_SEARCH_PATH = "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/"
POPUP = "/bizhnc/monthlyShiftAssignPopup/"
COMMON = "/bizhnc/commonShiftAssignPopup/"
LISTP = "/bizhnc/monthlyShiftsList/"
REGIS_PATH = LISTP + "regisMonthlyShiftsFromPopup/"

THROTTLE_SEC = 0.4               # 送る間隔（http_probe と同じ）
ITEM_CALL_TIMEOUT_SEC = 300      # 1 件を待つ上限（ログインし直し＋読み取り＋書き込み＋確かめ）
STOP_AFTER_TRANSPORT_FAILURES = 2  # 通信の失敗（送る前）が続いたら止める（設計 §4 の止める条件）

ST_SUCCESS, ST_DRY_RUN_OK, ST_SKIPPED, ST_FAILED, ST_ERROR = (
    ate.ST_SUCCESS, ate.ST_DRY_RUN_OK, ate.ST_SKIPPED, ate.ST_FAILED, ate.ST_ERROR)

# 時刻だけを変える編集で、本文のうち変わってよい欄
_TIME_EDIT_ALLOWED = set(kp._TIME_FIELDS) | {"tokenValue"}

# 送る前に止めたときの、止める理由 → 今の理由のコード（どれも書いていないので failed）
_PRE_WRITE_REASON = {
    "popup_open_failed": "open_failed",
    "list_day_unexpected": "dialog_mismatch",
    "populate_end_time_failed": "time_set_failed",
    "display_helper_error": "time_set_failed",
    "display_helper_no_rows": "time_set_failed",
    "display_helper_rows_not_one": "time_set_failed",
    "display_helper_list_day_unexpected": "time_set_failed",
    "staff_not_in_list": "staff_changed",
    "job_division_not_in_list": "staff_changed",
    "accompany_flag_unknown": "staff_changed",
    "validate_rejected": "register_failed",
}

UNKNOWN_ADVICE = "書き込みを送った後に止まりました。カイポケで確かめてください"


# =============================================================================
# 送る（接続の context.request・許可の一覧・間隔・ログインの画面の見分け）
# =============================================================================

class Transport:
    """1 つのジョブの中で、token・一覧の HTML・利用者の一覧を持ち回す。接続の専用のスレッドからだけ使う。"""

    allowed = None  # 送り先の許可の一覧（None＝段階 3 の kp._ALLOWED。段階 4 は kp._ALLOWED_APPLY）
    referer = BASE + LISTP  # POST の Referer（段階 5 のイベントは職員スケジュールの画面）

    def __init__(self, *, sleep=time.sleep, clock=time.monotonic):
        self.conn = None
        self.sleep, self.clock = sleep, clock
        self._last = None
        self.token = ""
        self.popup_ctrls = None
        self.popup_static = {}
        self._list_html = None
        self.users = None
        self.write_sent = False   # この 1 件で書き込みを送りかけたか（1 件のはじめに戻す）

    def forget(self):
        """ログインし直した後・画面で操作した後は、一覧と token を読み直させる"""
        self._list_html = None
        self.popup_ctrls = None

    def _throttle(self):
        if self._last is not None:
            wait = THROTTLE_SEC - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)

    def request(self, method: str, url: str, *, pairs=None, kind: str = "ajax", write: bool = False,
                what: str = "") -> str:
        full = kp.check_allowed(method, url, self.allowed)
        path = urlsplit(full).path
        if kp.is_write_url(full) != bool(write):
            raise kp.PopupStop("endpoint_not_allowed", path)
        body = urlencode(pairs or []) if method.upper() == "POST" else None
        if re.fullmatch(LIST_SEARCH_PATH.rstrip("/") + "/?", path):
            if not kp.is_delete_ok(kp._form_values(urlsplit(full).query) + kp._form_values(body)):
                raise kp.PopupStop("search_is_delete_not_zero")
        headers = {}
        if method.upper() == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            headers["Referer"] = self.referer
            if kind == "ajax":
                headers["X-Requested-With"] = "XMLHttpRequest"
        self._throttle()
        if write:
            # ここから先で何が起きても（時間切れ・例外・確かめの失敗）、結果は「書いたか分からない」
            self.write_sent = True
        try:
            resp = self.conn.context.request.fetch(full, method=method.upper(), data=body, headers=headers,
                                                   timeout=REQUEST_TIMEOUT_MS)
        finally:
            self._last = self.clock()
        if resp.status != 200:
            raise kp.PopupStop("http_status", {"what": what or path, "status": resp.status}, sent_write=write)
        text = resp.text()
        if is_login_page(text, getattr(resp, "url", "")):
            if write:
                raise kp.PopupStop("session_expired_after_send", what, sent_write=True)
            raise SessionLost(what or path)
        return text

    def ajax_json(self, path: str, pairs, what: str = ""):
        text = self.request("POST", path, pairs=pairs, kind="ajax", what=what or path)
        try:
            return json.loads(text)
        except ValueError:
            if is_login_page(text):
                raise SessionLost(what) from None
            raise kp.PopupStop("json_unreadable", what or path) from None

    # ---- 利用者・一覧 -------------------------------------------------------

    def load_users(self) -> list:
        if self.users is None:
            html = self.request("GET", LIST_ENTRY_URL, kind="page", what="list_entry")
            self.users = kp.parse_user_options(html)
        return self.users

    def _absorb_list(self, html: str):
        root = kp.parse_html(html)
        kp.check_list_html(html)
        msf = kp.form_defaults(root, "monthlyShiftsForm") or {}
        self.popup_ctrls = kp.form_controls(root, "formPopup")
        if self.popup_ctrls is None:
            raise kp.PopupStop("popup_form_missing")
        self.popup_static = dict(kp.serialize_controls(self.popup_ctrls))
        self.token = msf.get("tokenValue") or self.popup_static.get("tokenValue") or self.token
        return msf

    def load_list(self, ym: str, user_id: str) -> str:
        """一覧を利用者・年月で取り直す（#monthlyShiftsForm の値は直前に受け取った一覧の HTML から読む）"""
        html = self._list_html
        if not html:
            html = self.request("GET", LIST_ENTRY_URL, kind="page", what="list_entry")
            self._absorb_list(html)
        base = kp.form_controls(kp.parse_html(html), "monthlyShiftsForm")
        if base is None:
            raise kp.PopupStop("list_form_missing")
        body = kp.compose_static(base, {"serviceOfferYm": ym, "serviceStringOfferYmd": ym, "userId": user_id,
                                        "tokenValue": self.token, "isDelete": "0"})
        html2 = self.request("POST", LIST_SEARCH_PATH, pairs=body, kind="page", what="searchMonthlyShiftsList")
        self.accept_list_html(html2, ym, user_id)
        return html2

    def accept_list_html(self, html: str, ym: str, user_id: str) -> None:
        msf = self._absorb_list(html)
        self._list_html = html
        if msf.get("serviceOfferYm") != ym or msf.get("userId") != user_id:
            raise kp.PopupStop("list_not_target", {"ym": msf.get("serviceOfferYm"),
                                                   "user_matches": msf.get("userId") == user_id})

    # ---- 窓 -----------------------------------------------------------------

    def open_edit(self, row: dict) -> dict:
        pairs = kp.compose_static(self.popup_ctrls, {
            "tokenValue": self.token, "inPopupPopupMode": "edit", "inPopupServiceOfferYm": row["ym"],
            "inPopupMonthlyOrWeekly": "1", "inPopupIsFirst": "1", "inPopupUserInternalId": row["user_id"],
            "inPopupInsuranceDivision": row["insurance"], "inPopupPlanAchievementsDivision": row["division"],
            "nameScreen": row["screen"], "idMonthlyDetails": row["id_detail"], "daySelected": str(row["day"]),
        })
        j = self.ajax_json(POPUP + "doEditPopup/", pairs, what="doEditPopup")
        kp.check_popup_open(j, "doEditPopup")
        return j

    def edit_base_body(self, row, R, M, **kw) -> list:
        radio = kp.js_val(R.get("insuranceDivision")) or row["insurance"]
        return kp.build_popup_body(self.popup_static, R, M, mode="edit", ym=row["ym"], user_id=row["user_id"],
                                   radio_insurance=radio, token=self.token, name_screen=row["screen"],
                                   id_detail=row["id_detail"], day_selected=str(row["day"]), **kw)


def resolve_user(users: list, name: str):
    """利用者のお名前 → (内部 ID, None) か (None, 補足)。そろえ方は今の RPA の職員名と同じ
    （NFKC・括弧の注記を除く・異体字・空白を除く）。2 人以上に当たったら決めない。"""
    key = _normalize_staff_text(name)
    hits = [u for u in users or [] if key and _normalize_staff_text(u["name"]) == key]
    if len(hits) == 1:
        return hits[0]["id"], None
    return None, ("利用者の名前が 2 人以上に当たりました" if hits else None)


def _ym(month: str) -> str:
    return month.replace("-", "")


def _summary(e: kp.PopupStop) -> str:
    """止めた理由と、お名前を含まない補足"""
    d = e.detail
    if isinstance(d, dict):
        d = {k: v for k, v in d.items() if k not in ("msg",)}
    return f"{e.reason}: {d}" if d not in (None, "", {}) else e.reason


# =============================================================================
# 実績の時刻の 1 件（http_probe の step_edit＋_verify_edit を、実績の時刻だけの編集に絞って写した）
# =============================================================================

def _verify_after_write(t: Transport, html: str, ym: str, uid: str, day: int, before_day: int,
                        cur: dict, want: dict, raw_before: dict):
    """登録の返り（一覧）で確かめる。通れば None、だめなら理由の文字。

    12/4 の T5：編集すると行の番号（idMonthlyDetails）が新しくなる。番号ではなく、日・時刻・職員 1 で探す。
    """
    signals = kp.response_messages(html)
    markers = kp.rejection_markers(signals)
    if markers:
        return f"write_rejected_by_server:{','.join(markers)}"
    t.accept_list_html(html, ym, uid)
    rows = [r for r in kp.parse_list_rows(html) if r["ym"] == ym and r["user_id"] == uid]
    day_rows = kp.rows_on_day(rows, "02", day)
    if len(day_rows) != before_day:
        return f"day_count_mismatch:{before_day}->{len(day_rows)}"
    hits = [r for r in day_rows if (r["start"], r["end"]) == (want["start"], want["end"])
            and (not r["staff"] or r["staff"][0]["id"] in ("", want["staff1_id"]))]
    if len(hits) != 1:
        return f"new_row_not_unique:{len(hits)}"
    olds = [r for r in day_rows if (r["start"], r["end"]) == (cur["start"], cur["end"])
            and r["staff"] and r["staff"][0]["id"] == cur["staff1_id"] and r is not hits[0]]
    if olds:
        return "old_row_remains"
    # 書いた後の行を開き直し、時刻・職員 1 と、2・3 人目・同行・職種の元の値を比べる
    j = t.open_edit(hits[0])
    Ma = j.get("monthly") or {}
    now = kp.current_from_popup(j["result"], Ma)
    if (now["start"], now["end"], now["staff1_id"]) != (want["start"], want["end"], want["staff1_id"]):
        return "after_values_mismatch"
    diff = kp.snapshot_diff(raw_before, kp.raw_staff_snapshot(Ma))
    if diff:
        return f"staff_fields_changed_after_write:{','.join(diff)}"
    return None


def edit_actual_time_http(t: Transport, ym: str, uid: str, user: str, item: dict, dry_run: bool) -> dict:
    """実績の行の時刻を 1 件書き換える（接続の専用のスレッドで動く）。返りは ate._detail の形。

    送る前の止める条件は理由のコードにして返す。通信の失敗（送る前）は例外のまま投げる（呼んだ側が数える）。
    登録を送った後は、何があっても例外を投げずに error・verify_failed で返す（流し直さない）。
    """
    day = item["day"]
    t.write_sent = False
    if (item["old_start"], item["old_end"]) == (item["new_start"], item["new_end"]):
        return ate._detail(user, item, ST_SKIPPED, "no_change")

    html = t.load_list(ym, uid)
    entries = kp.collect_actual_entries_html(html)
    target, why = ate.find_target(entries, day, item["old_start"], item["staff1"], item["old_end"])
    if why == "entry_not_found":
        done = ate.match_actual_entries(entries, day, item["new_start"], item["staff1"], item["new_end"])
        if len(done) == 1 and ate.entry_times(done[0])[1] == item["new_end"]:
            return ate._detail(user, item, ST_SKIPPED, "already_applied")
        return ate._detail(user, item, ST_FAILED, "entry_not_found", observed=ate.observed_for_day(entries, day))
    if why:
        return ate._detail(user, item, ST_FAILED, why, observed=ate.observed_for_day(entries, day))

    old_s, old_e = ate.entry_times(target)
    observed_old = f"{old_s}-{old_e}"
    row = target.get("row")
    if not row or not row["id_detail"] or row["ym"] != ym or row["user_id"] != uid or row["day"] != day:
        return ate._detail(user, item, ST_FAILED, "entry_not_found", message="row_unreadable")
    if row["insurance"] != "88":
        # 直接の送信は、医療保険の行（12/4 の T2・T4 で確かめた形）だけ。介護保険の行は確かめていない
        return ate._detail(user, item, ST_FAILED, "open_failed", observed_old=observed_old,
                           message=f"insurance_not_supported:{row['insurance']}（直接の送信は医療保険の行だけ。"
                                   "旗 engine.actual を rpa にして流してください）")
    rows = [r for r in kp.parse_list_rows(html) if r["ym"] == ym and r["user_id"] == uid]
    before_day = len(kp.rows_on_day(rows, "02", day))

    try:
        j = t.open_edit(row)
        R, M = j["result"], j.get("monthly") or {}
        cur = kp.current_from_popup(R, M)
        if cur["division"] != "02":
            return ate._detail(user, item, ST_FAILED, "not_actual", observed_old=observed_old)
        ids = target.get("staff_ids") or []
        if (cur["start"], cur["end"]) != (old_s, old_e) or (ids and ids[0] and ids[0] != cur["staff1_id"]):
            return ate._detail(user, item, ST_FAILED, "dialog_mismatch", observed_old=observed_old)
        if kp.js_val(R.get("fixedFormMedical")) == "1":
            return ate._detail(user, item, ST_FAILED, "locked", message="fixed_form_medical")
        if cur["rows"] != 1:
            return ate._detail(user, item, ST_FAILED, "dialog_mismatch", observed_old=observed_old,
                               message=f"popup_rows_not_one:{cur['rows']}")
        # 12/4 の実地：doEditPopup の listDay は日だけ（["14"]）。年月で補って、行の日 1 日だけかを確かめる
        lday = kp.check_list_day(M, ym, day)
        raw_before = kp.raw_staff_snapshot(M)
        if raw_before["chargeStaff1Id"] == "-999":
            return ate._detail(user, item, ST_FAILED, "staff_missing", observed_old=observed_old)

        # 時刻だけの編集。担当（職員 1〜3・職種・同行）は doEditPopup の値のまま（職種が -999 でも替えない）
        want = {"start": item["new_start"], "end": item["new_end"], "staff1_id": cur["staff1_id"]}
        base = t.edit_base_body(row, R, M, list_day=lday)
        if want["start"] != cur["start"]:
            # 画面は開始を変えると populateEstimationEndTime を呼ぶ。返りは終了の時刻 3 欄だけを取り込む
            # （12/4 の実地：まるごと置き換えると 500、重ねると曜日の印が変わった）
            body0 = t.edit_base_body(row, R, M, times={"start": want["start"]}, list_day=lday)
            j2 = t.ajax_json(COMMON + "populateEstimationEndTime/", body0, what="populateEstimationEndTime")
            if not isinstance(j2, dict) or not isinstance(j2.get("result"), dict):
                raise kp.PopupStop("populate_end_time_failed")
            R = kp.merge_popup_result(R, {k: j2["result"].get(k) for k in kp._END_TIME_KEYS})
        times = {"start": want["start"], "end": want["end"]}
        body1 = t.edit_base_body(row, R, M, times=times, list_day=lday)
        dh = t.ajax_json(POPUP + "doDisplayHelper/", body1, what="doDisplayHelper")
        kp.check_display_helper(dh)
        M2 = dh["monthly"]
        kp.check_display_helper_one_row(M2, lday)
        body2 = t.edit_base_body(row, R, M2, times=times, list_day=lday)
        got = dict(body2)
        if got.get("chargeStaff1Id1") != want["staff1_id"]:
            return ate._detail(user, item, ST_FAILED, "staff_changed", observed_old=observed_old,
                               fields=["chargeStaff1Id1"])
        # 本文全体を元（doEditPopup から組んだもの）と比べる。変えてよいのは時刻の 6 つと tokenValue だけ
        diff = kp.body_diff_outside(base, body2, _TIME_EDIT_ALLOWED)
        if diff:
            staff = [k for k in diff if k.startswith("chargeStaff")]
            if staff:
                return ate._detail(user, item, ST_FAILED, "staff_changed", observed_old=observed_old, fields=staff)
            return ate._detail(user, item, ST_FAILED, "time_set_failed", observed_old=observed_old,
                               message="body_changed_outside_edit", fields=diff)
        sh, s1, s2 = kp.split_hhmm(want["start"])
        eh, e1, e2 = kp.split_hhmm(want["end"])
        if [got.get(k) for k in kp._TIME_FIELDS] != [sh, s1, s2, eh, e1, e2]:
            return ate._detail(user, item, ST_FAILED, "time_set_failed", observed_old=observed_old)
        v = t.ajax_json(POPUP + "validateMonthlyService/", body2, what="validateMonthlyService")
        try:
            kp.check_validate(v)
        except kp.PopupStop:
            msg = v.get("msg") if isinstance(v, dict) else None
            msgs = [str(m)[:200] for m in (msg if isinstance(msg, list) else [msg]) if m not in (None, "")]
            return ate._detail(user, item, ST_FAILED, "register_failed", observed_old=observed_old, messages=msgs,
                               message="validate_rejected")
    except kp.PopupStop as e:
        mapped = _PRE_WRITE_REASON.get(e.reason)
        if mapped is None:
            raise  # 通信・形の失敗（送る前）は呼んだ側で数える
        return ate._detail(user, item, ST_FAILED, mapped, observed_old=observed_old, message=_summary(e))

    if dry_run:
        return ate._detail(user, item, ST_DRY_RUN_OK, observed_old=observed_old)

    # ---- ここから書き込み。例外は外へ出さない（流し直さない）---------------------
    try:
        body2 = [(k, t.token if k == "tokenValue" else val) for k, val in body2]
        html2 = t.request("POST", REGIS_PATH, pairs=body2, kind="form", write=True,
                          what="regisMonthlyShiftsFromPopup")
        why = _verify_after_write(t, html2, ym, uid, day, before_day, cur, want, raw_before)
    except Exception as e:  # noqa: BLE001 （書いた後は、何でも「書いたか分からない」）
        if not t.write_sent:
            raise
        why = _summary(e) if isinstance(e, kp.PopupStop) else _reason(e)
    if why:
        return ate._detail(user, item, ST_ERROR, "verify_failed", observed_old=observed_old,
                           message=f"{why}（{UNKNOWN_ADVICE}）")
    return ate._detail(user, item, ST_SUCCESS, observed_old=observed_old)


# =============================================================================
# 記録書Ⅱ（接続のブラウザの画面で、今の care_record_time_edit をそのまま動かす）
# =============================================================================

# 記録書Ⅱの結果がこれなら、保存した（かもしれない）。実績の担当を読み直す
_CARE_MAYBE_SAVED = {"verify_failed", "verify_other_field_changed", "save_maybe_saved"}


def _actual_row_staff(t: Transport, ym: str, uid: str, cr_item: dict, *, by_staff: bool):
    """実績の行（日・実績の時刻）の担当 (名前の並び, 番号の並び, 行の番号)。

    by_staff=True は保存の前（職員 1 でも絞る＝記録書Ⅱの道具と同じ行の決め方）。False は保存の後
    （担当が入れ替わっていても見つけられるよう、日と時刻だけで探す）。決められなければ (None, 理由)。
    """
    html = t.load_list(ym, uid)
    entries = kp.collect_actual_entries_html(html)
    day = cr_item["day"]
    if by_staff:
        target, why = ate.find_target(entries, day, cr_item["actual_start"], cr_item["staff1"], cr_item["actual_end"])
        if why:
            return None, why
        hits = [target]
    else:
        hits = [e for e in entries if ate.entry_day_matches(e, day)
                and ate.entry_times(e) == (cr_item["actual_start"], cr_item["actual_end"])]
        if len(hits) != 1:
            return None, f"actual_rows:{len(hits)}"
    e = hits[0]
    return {"names": list(e.get("staff_all") or []), "ids": list(e.get("staff_ids") or [])}, None


def _staff_changed(before: dict, after: dict) -> bool:
    if before["ids"] and after["ids"] and before["ids"] != after["ids"]:
        return True
    if len(before["names"]) != len(after["names"]):
        return True
    return any(not ((not a and not b) or (a and b and _staff_text_matches(a, b)))
               for a, b in zip(before["names"], after["names"]))


def _open_schedule_page(page, month: str, user: str):
    """接続の page で月間スケジュールを開き直す（HTTP で書いた後の一覧を読むため・メニューはたどらない）。
    ログインの画面なら SessionLost（保存の前なので、接続がログインし直して 1 回だけやり直す）。"""
    from commands.auto_apply import select_user
    from lib.common import goto_monthly_schedule, set_service_month, verify_service_month
    page.goto(LIST_ENTRY_URL, timeout=REQUEST_TIMEOUT_MS)
    page.wait_for_load_state("domcontentloaded")
    if is_login_page(page.content(), page.url or ""):
        raise SessionLost("care_record_page")
    if page.locator("#user_search").count() == 0:
        goto_monthly_schedule(page)
    set_service_month(page, month)
    page.wait_for_timeout(1000)
    verify_service_month(page, month)
    if not select_user(page, user):
        return "user_not_found"
    return None


def care_record_on_page(conn, t: Transport, user: str, uid: str, cr_item: dict, month: str, dry_run: bool) -> dict:
    """記録書Ⅱを 1 件、接続の page でそろえる（接続の専用のスレッドで動く）。返りは crt._detail の形と
    "_left_open"（編集の画面から戻れなかったか。呼んだ側が見て取り除く）。"""
    from commands import care_record_time_edit as crt
    page = conn.page
    ym = _ym(month)
    if crt._on_edit_screen(page):
        return {**crt._detail(user, cr_item, ST_FAILED, "edit_screen_left_open"), "_left_open": True}
    before, why = _actual_row_staff(t, ym, uid, cr_item, by_staff=True)
    if why:
        return crt._detail(user, cr_item, ST_FAILED, why)
    # 画面で操作するので、Python の側の一覧と token は古くなる（設計 §5-2：画面の後は一覧を取り直す）
    t.forget()
    if _open_schedule_page(page, month, user):
        return crt._detail(user, cr_item, ST_SKIPPED, "user_not_found")
    c = crt.edit_care_record_time(page, user, cr_item, month, dry_run=dry_run)
    left_open = crt._on_edit_screen(page)
    if not dry_run and (c.get("status") == ST_SUCCESS or c.get("reason") in _CARE_MAYBE_SAVED) and not left_open:
        # 11/5 の事故：記録書Ⅱの保存で実績の職員名１が入れ替わった。保存の後に実績の担当を読み直して比べる。
        # ここは保存の後なので、例外も SessionLost も外へ出さない（やり直すと二重に保存するおそれ）
        try:
            after, why2 = _actual_row_staff(t, ym, uid, cr_item, by_staff=False)
        except Exception as e:  # noqa: BLE001
            after, why2 = None, _reason(e)
        if after is None:
            if c.get("status") == ST_SUCCESS:
                c = {**c, "status": ST_FAILED, "reason": "verify_failed",
                     "message": f"保存の後に実績の担当を読み直せません（{why2}）"}
        elif _staff_changed(before, after):
            c = {**c, "status": ST_FAILED, "reason": "verify_other_field_changed",
                 "fields": sorted(set((c.get("fields") or []) + ["actual_staff"])),
                 "message": f"保存で実績の担当が変わった（前: {'／'.join(before['names'])} → "
                            f"後: {'／'.join(after['names'])}）"}
    c["_left_open"] = left_open
    return c


def _care_item_from_actual(item: dict, d: dict):
    """実績の結果 d の後に記録書Ⅱをそろえる項目（commands/actual_time_edit._with_care_record と同じ決まり）"""
    cr = item.get("care_record")
    if not cr:
        return None
    if (d["status"], d.get("reason")) in ate._ACTUAL_AT_NEW:
        key = (item["new_start"], item["new_end"])
    elif d["status"] == ST_DRY_RUN_OK:
        key = (item["old_start"], item["old_end"])
    else:
        return None
    return {"item_id": item.get("item_id"), "day": item["day"], "staff1": item["staff1"],
            "actual_start": key[0], "actual_end": key[1],
            "old_start": cr["old_start"], "old_end": cr["old_end"],
            "new_start": item["new_start"], "new_end": item["new_end"]}


def _merge_care(d: dict, c: dict) -> dict:
    """記録書Ⅱの結果 c を実績の結果 d に足す（commands/actual_time_edit._with_care_record と同じ鍵）"""
    d["care_record_status"] = c["status"]
    d.pop("care_record_reason", None)
    if c.get("reason"):
        d["care_record_reason"] = c["reason"]
    extra = {k: c[k] for k in ("observed", "observed_record", "observed_after", "screen", "messages",
                               "message", "back_reason", "back_messages", "fields", "form_diff") if c.get(k)}
    if extra:
        d["care_record_detail"] = extra
    return d


# =============================================================================
# ジョブ（利用者ごとに 1 件ずつ・今の run_* と同じ返りの形）
# =============================================================================

def _page_left_open(job, err) -> bool:
    """記録書Ⅱで例外が出た後、接続の page が編集の画面に残っているか（分からなければ残っているとみなす）"""
    if _reason(err) == "call_timeout":
        return True
    try:
        from commands import care_record_time_edit as crt
        return bool(job.sess.call(lambda conn: crt._on_edit_screen(conn.page), timeout=60))
    except Exception:  # noqa: BLE001
        return True


class _Job:
    def __init__(self, session, sleep, clock):
        self.sess = session
        self.t = Transport(sleep=sleep, clock=clock)
        self._logins_seen = None

    def call(self, fn, timeout=ITEM_CALL_TIMEOUT_SEC):
        """fn(conn) を接続の専用のスレッドで動かす。送る前のセッション切れは、接続が 1 回だけログインし直して
        fn をはじめからやり直す（Python の側の一覧と token は捨てる）。"""
        t = self.t

        def op(conn):
            t.conn = conn
            # 仕事と仕事の間に接続がログインし直していたら（合図の失敗・アカウントの切り替えなど）、
            # 前のログインの一覧と token を使わない（レビューの指摘・12/5）
            logins = self._logins()
            if logins != self._logins_seen:
                if self._logins_seen is not None:
                    t.forget()
                self._logins_seen = logins
            try:
                return fn(conn)
            except SessionLost:
                t.forget()
                raise
            finally:
                # この op を抜ける時点の回数を覚える。SessionLost の後のログインし直しは op を抜けた後に起き、
                # やり直した op の入口で回数の差として拾う（そこで forget する）
                self._logins_seen = self._logins()
        return self.sess.call(lambda conn: conn.read(op), timeout=timeout)

    def _logins(self):
        if not hasattr(self.sess, "status"):  # 試験の作り物など、ログインを数えない接続
            return None
        try:
            return self.sess.status().get("logins")
        except Exception:  # noqa: BLE001（状態が読めなければ、毎回読み直す側に倒す）
            return object()


def _new_result(month, dry_run, items, with_care):
    r = {"month": month, "dry_run": dry_run, "total": len(items),
         "success": 0, "dry_run_ok": 0, "skipped": 0, "failed": 0, "error": 0, "details": []}
    if with_care:
        r["care_record"] = {k: 0 for k in ("success", "dry_run_ok", "skipped", "failed", "error")}
    return r


def _finish(result, start_ts, stopped):
    if stopped:
        result["stopped"] = True
    result["engine"] = "http"
    result["execution_time_sec"] = round(time.time() - start_ts, 1)
    result["completed_at"] = _dt.datetime.now().isoformat()
    return result


def _job_scope(sess):
    """ジョブの間は接続を夜に閉じさせない（作り物の接続には無いので、そのときは何もしない）"""
    scope = getattr(sess, "job_scope", None)
    return scope() if scope else contextlib.nullcontext()


def run_actual_time_http(items: list, month: str, dry_run: bool = True, progress_callback=None, *,
                         session=None, **kw) -> dict:
    """実績の時刻を直接の送信で（items は commands.actual_time_edit.validate_request 済み）。

    記録書Ⅱの続きは care_engine が "http" なら接続の page で 1 件ずつ、"rpa" なら実績を全部送った後に
    今の run_care_record_time_edit（別のブラウザ）でまとめて。
    """
    sess = session or get_session()
    with _job_scope(sess):
        return _run_actual_time_http(items, month, dry_run, progress_callback, session=sess, **kw)


def _run_actual_time_http(items, month, dry_run, progress_callback, *, session, care_engine: str = "http",
                          rpa_care_run=None, headless: bool = True, log=print, sleep=time.sleep,
                          clock=time.monotonic) -> dict:
    start_ts = time.time()
    job = _Job(session, sleep, clock)
    groups = ate.group_by_user(items)
    result = _new_result(month, dry_run, items, any(it.get("care_record") for it in items))
    ym = _ym(month)

    def record(d):
        result["details"].append(d)
        result[d["status"]] = result.get(d["status"], 0) + 1
        if "care_record_status" in d:
            cs = result["care_record"]
            cs[d["care_record_status"]] = cs.get(d["care_record_status"], 0) + 1
        if progress_callback:
            progress_callback({
                "processed": len(result["details"]), "total": result["total"], "current_name": d["user"],
                **{k: result[k] for k in ("success", "dry_run_ok", "skipped", "failed", "error")},
                **({"care_record": dict(result["care_record"])} if "care_record" in result else {}),
            })

    log(f"actual-time(http): 開始 {len(items)}件 利用者{len(groups)}名 dry_run={dry_run} care={care_engine}")
    users = job.call(lambda conn: job.t.load_users())  # 読めなければジョブごと失敗（何も書いていない）
    stopped, stop_reason, stop_note = False, "stopped", None
    transport_failures = 0
    rpa_pending = []  # 記録書Ⅱを RPA でまとめてそろえる行 (d, cr_item)

    for user, user_items in groups:
        if not stopped and is_stop_requested():
            stopped = True
        if stopped:
            for it in user_items:
                record(ate._detail(user, it, ST_SKIPPED, stop_reason, message=stop_note))
            continue
        uid, note = resolve_user(users, user)
        if not uid:
            for it in user_items:
                record(ate._detail(user, it, ST_SKIPPED, "user_not_found", message=note))
            continue
        for it in user_items:
            if not stopped and is_stop_requested():
                stopped = True
            if stopped:
                record(ate._detail(user, it, ST_SKIPPED, stop_reason, message=stop_note))
                continue
            job.t.write_sent = False
            try:
                d = job.call(lambda conn, it=it: edit_actual_time_http(job.t, ym, uid, user, it, dry_run))
                transport_failures = 0
                if d["status"] == ST_ERROR:
                    # 登録を送った後に確かめられなかった（書いたか分からない）→ 残りは止める
                    stopped, stop_note = True, "前の行が書いたか分からないため止めました"
                    log(f"actual-time(http): 書いたか分からない行があるので止めます（{d.get('message', '')[:80]}）")
            except Exception as e:  # noqa: BLE001
                reason = _summary(e) if isinstance(e, kp.PopupStop) else _reason(e)
                if job.t.write_sent or reason == "call_timeout":
                    # 送ったか分からない（時間切れは、接続がまだ動いているかもしれない）→ 残りは止める
                    d = ate._detail(user, it, ST_ERROR, "verify_failed", message=f"{reason}（{UNKNOWN_ADVICE}）")
                    stopped, stop_note = True, "前の行が書いたか分からないため止めました"
                else:
                    # http の口の failed・exception は「送る前の失敗」（書いていない）。RPA の口の
                    # error・exception とは扱いが違う（ACTUAL_TIME_EDIT_SPEC.md §http の口）
                    d = ate._detail(user, it, ST_FAILED, "exception", message=reason)
                    transport_failures += 1
                    if transport_failures >= STOP_AFTER_TRANSPORT_FAILURES:
                        stopped, stop_note = True, f"通信の失敗が {transport_failures} 回続いたため止めました"
                log(f"actual-time(http): 1 件を止めました（{d['status']}・{reason}）")
            cr_item = _care_item_from_actual(it, d)
            if cr_item and care_engine == "rpa":
                rpa_pending.append((d, {**cr_item, "user_name": user}))
                continue
            if cr_item:
                try:
                    c = job.call(lambda conn, cr=cr_item: care_record_on_page(conn, job.t, user, uid, cr, month,
                                                                              dry_run))
                except Exception as e:  # noqa: BLE001 （記録書Ⅱの例外は今の RPA と同じく error・exception）
                    c = {"status": ST_ERROR, "reason": "exception", "message": _reason(e)[:300],
                         "_left_open": _page_left_open(job, e)}
                left_open = c.pop("_left_open", False)
                _merge_care(d, c)
                if left_open:
                    # 編集の画面から戻れない・分からない → 次の行と取り違えないよう全体を止める
                    stopped, stop_reason, stop_note = True, "edit_screen_left_open", None
            record(d)

    if rpa_pending:
        _care_by_rpa(rpa_pending, month, dry_run, headless, rpa_care_run, record, result, log)

    log(f"actual-time(http): 完了 success={result['success']} dry_run_ok={result['dry_run_ok']} "
        f"skipped={result['skipped']} failed={result['failed']} error={result['error']}")
    return _finish(result, start_ts, stopped)


def _care_by_rpa(pending, month, dry_run, headless, rpa_care_run, record, result, log):
    """engine.care_record が rpa のとき：実績を送り終えた後、記録書Ⅱを今の RPA でまとめてそろえる"""
    if rpa_care_run is None:
        from commands.care_record_time_edit import run_care_record_time_edit as rpa_care_run
    cr_items = []
    for n, (_, cr) in enumerate(pending):
        cr_items.append({**cr, "item_id": f"__cr{n}"})
    by_key = {}
    try:
        r = rpa_care_run(cr_items, month, dry_run=dry_run, headless=headless)
        by_key = {c.get("item_id"): c for c in (r or {}).get("details") or []}
        if (r or {}).get("stopped"):
            result["stopped"] = True
    except Exception as e:  # noqa: BLE001
        log(f"actual-time(http): 記録書Ⅱ（RPA）が止まりました（{type(e).__name__}）")
        by_key = {"__error__": {"status": ST_ERROR, "reason": "exception", "message": str(e)[:300]}}
    for n, (d, _) in enumerate(pending):
        c = by_key.get(f"__cr{n}") or by_key.get("__error__") or {
            "status": ST_ERROR, "reason": "exception", "message": "記録書Ⅱの結果が返りませんでした"}
        record(_merge_care(d, c))


def run_care_record_http(items: list, month: str, dry_run: bool = True, progress_callback=None, *,
                         session=None, **kw) -> dict:
    """記録書Ⅱだけ（items は commands.care_record_time_edit.validate_request 済み）を接続の page で"""
    sess = session or get_session()
    with _job_scope(sess):
        return _run_care_record_http(items, month, dry_run, progress_callback, session=sess, **kw)


def _run_care_record_http(items, month, dry_run, progress_callback, *, session, log=print, sleep=time.sleep,
                          clock=time.monotonic) -> dict:
    from commands import care_record_time_edit as crt
    start_ts = time.time()
    job = _Job(session, sleep, clock)
    groups = ate.group_by_user(items)
    result = _new_result(month, dry_run, items, False)

    def record(d):
        result["details"].append(d)
        result[d["status"]] = result.get(d["status"], 0) + 1
        if progress_callback:
            progress_callback({
                "processed": len(result["details"]), "total": result["total"], "current_name": d["user"],
                **{k: result[k] for k in ("success", "dry_run_ok", "skipped", "failed", "error")},
            })

    log(f"care-record-time(http): 開始 {len(items)}件 利用者{len(groups)}名 dry_run={dry_run}")
    users = job.call(lambda conn: job.t.load_users())
    stopped, stop_reason = False, "stopped"
    for user, user_items in groups:
        if not stopped and is_stop_requested():
            stopped = True
        if stopped:
            for it in user_items:
                record(crt._detail(user, it, ST_SKIPPED, stop_reason))
            continue
        uid, note = resolve_user(users, user)
        if not uid:
            for it in user_items:
                record(crt._detail(user, it, ST_SKIPPED, "user_not_found", message=note))
            continue
        for it in user_items:
            if not stopped and is_stop_requested():
                stopped = True
            if stopped:
                record(crt._detail(user, it, ST_SKIPPED, stop_reason))
                continue
            try:
                c = job.call(lambda conn, it=it: care_record_on_page(conn, job.t, user, uid, it, month, dry_run))
            except Exception as e:  # noqa: BLE001
                c = {**crt._detail(user, it, ST_ERROR, "exception", message=_reason(e)[:300]),
                     "_left_open": _page_left_open(job, e)}
            if c.pop("_left_open", False):
                stopped, stop_reason = True, "edit_screen_left_open"
            record(c)
    log(f"care-record-time(http): 完了 success={result['success']} dry_run_ok={result['dry_run_ok']} "
        f"skipped={result['skipped']} failed={result['failed']} error={result['error']}")
    return _finish(result, start_ts, stopped)


# =============================================================================
# 旗を見て振り分ける（api_server.py から呼ぶ）
# =============================================================================

def actual_time_with_engine(rpa_run, items, month, *, dry_run, headless, progress_callback=None, log=print,
                            engine: str | None = None, care_engine: str | None = None, session=None,
                            rpa_care_run=None) -> dict:
    """engine.actual が "http" なら直接の送信で。"rpa"（既定）なら rpa_run をそのまま呼ぶだけ（返りも今のまま）。"""
    engine = engine or get_engine("actual")
    if engine != "http":
        return rpa_run(items, month, dry_run=dry_run, headless=headless, progress_callback=progress_callback)
    return run_actual_time_http(items, month, dry_run=dry_run, progress_callback=progress_callback,
                                care_engine=care_engine or get_engine("care_record"), rpa_care_run=rpa_care_run,
                                headless=headless, session=session, log=log)


def care_record_with_engine(rpa_run, items, month, *, dry_run, headless, progress_callback=None, log=print,
                            engine: str | None = None, session=None) -> dict:
    """engine.care_record が "http" なら接続の page で。"rpa"（既定）なら rpa_run をそのまま呼ぶだけ。"""
    engine = engine or get_engine("care_record")
    if engine != "http":
        return rpa_run(items, month, dry_run=dry_run, headless=headless, progress_callback=progress_callback)
    return run_care_record_http(items, month, dry_run=dry_run, progress_callback=progress_callback,
                                session=session, log=log)
