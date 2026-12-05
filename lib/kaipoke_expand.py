# -*- coding: utf-8 -*-
"""月の展開（週間訪問パターンから展開）を、接続のセッションで直接送る。旗 engine.expand（既定 "rpa"＝今の
commands/expand.run_expand のまま）。

12/5 の画面の観察（読み取りだけ・2027-03 の一覧）
  - 展開のボタン onclick="doCheckDeployWeeklyShiftAssign()" は $(".isReset").val(1) をしてから
    form#doCheckDeployWeekly を POST /bizhnc/monthlyShiftsList/doDeployWeeklyShiftAssign/ へふつうに送る
    （ajax ではない）。欄は serviceOfferYm・serviceStringOfferYmd・serviceOfferDay・userId・
    staffMemberInternalId・tokenValue・messageDeployConfirm・isReset・showPopUpCompare・isBoxSearch。
  - 画面の doDeployWeeklyShiftAssign() は、隠し欄 #messageDeployConfirm に文があれば confirm(文) を出し、
    OK なら同じ form をもう一度送る。つまり、その月に割当がもうあるとき、1 回目の返りは「上書きしますか？」を
    持った画面で、上書きは 2 回目の送信で起きる。割当が無ければ 1 回目で展開される。
  - 月の選び selectServiceOfferYm は 200904〜202703（いまの月＋3 か月まで）。
  - パターンの無い利用者は、ボタンが無いか disabled。

確かめていないこと（実地で見るまで、返りは疑ってかかる）
  - 2 回目の本文（isReset の値・messageDeployConfirm を送り返すか）。ここでは画面と同じく、1 回目の返りの
    form をそのまま送る（ブラウザが confirm の OK の後に同じ form を送るのと同じ）。
  - 返りの画面で成功・失敗がどう見えるか。一覧の form が無い・利用者や月が違う・失敗の印がある・知らない
    問いが返った・展開した後に予定の行が 0 件、のどれも「書いたか分からない」（unknown）にして全体を止める。

決まり
  - mode="skip_existing"（既定）：その月に予定の行がもうある利用者には 1 回目も送らない（exists・rows_present）。
    行が無いのに上書きを問われたら 2 回目を送らない（exists）。問われずに展開されたら new。
    問われた後に一覧を読み直し、予定の行（日・開始・終了・職員・サービス）が 1 回目の前と違えば unknown。
  - mode="overwrite"：問われたら 2 回目を送る（overwritten）。今の RPA と同じ動き。
  - 行がある月で、1 回目が問われずに展開されたら unknown（上書きか足し込みか分からない）。
  - 書き込みは流し直さない。1 件でも unknown なら残りは送らない。送る前の通信の失敗が 2 件続いたら止める。
  - 月の守り（12/5 PO）：来月〜いまの月＋3 か月だけ。いまの月と過ぎた月、その先と、画面の月の選びに
    無い月は断る（どれも送る前）。/api/expand では RPA の道にも同じ守りを掛ける。allow_past は試験の中だけ。
  - 利用者の順は今の RPA と同じ「次へ」（td.linkNextUser a の changeUserFromPopupList(ID)）をたどる。
    始めは利用者の選びの先頭（共有の接続が前に開いていた利用者ではない）。たどらなかった利用者は not_visited。
    user_ids を渡したときは、その順で（画面の利用者の選びに無い ID は送らずに failed）。
  - 一覧の入口（GET）は接続の画面（page）で開く。context.request で送るのは一覧の読み取りと展開だけ
    （kp._ALLOWED_EXPAND）。
  - 記録（log）に利用者のお名前は書かない（返りの users[] には今の RPA と同じくお名前を入れる）。
"""

from __future__ import annotations

import datetime as _dt
import re
import time

from lib import kaipoke_actual as ka
from lib import kaipoke_apply as kap
from lib import kaipoke_popup as kp
from lib.kaipoke_session import JST, REQUEST_TIMEOUT_MS, SessionLost, _reason, get_engine, get_session, \
    is_login_page
from lib.stop_signal import is_stop_requested

DEPLOY_PATH = ka.LISTP + "doDeployWeeklyShiftAssign/"
DEPLOY_FORM = "doCheckDeployWeekly"
CONFIRM_FIELD = "messageDeployConfirm"
OVERWRITE_WORD = "上書き"      # 「既に当月の月間パターン割当が登録されています。上書きしますか？」
MONTH_SELECT = "selectServiceOfferYm"
MONTHS_AHEAD_MAX = 3           # 月の選びは、いまの月＋3 か月まで（12/5 の観察）
MODES = ("skip_existing", "overwrite")
DEFAULT_MODE = "skip_existing"
MAX_USERS = 200                # 今の RPA と同じ安全の上限
STOP_AFTER_TRANSPORT_FAILURES = kap.STOP_AFTER_TRANSPORT_FAILURES

_BUTTON_ONCLICK = "doCheckDeployWeeklyShiftAss"
_BUTTON_TITLE = "週間訪問パターンから展開"
_NEXT_RE = re.compile(r"changeUserFromPopupList\(\s*'?(\d+)'?\s*\)")
_MONTH_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


class ExpandRefused(ValueError):
    """送る前に断った（何も送っていない）。reason は短い理由のコード"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


# =============================================================================
# 月の守り
# =============================================================================

def _add_months(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7]) - 1 + n
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def check_month(month: str, *, allow_past: bool = False, now: _dt.datetime | None = None) -> None:
    """YYYY-MM で、いまの月より先（allow_past なら問わない）、いまの月＋3 か月まで。合わなければ ExpandRefused"""
    if not _MONTH_RE.fullmatch(str(month or "")):
        raise ExpandRefused("month_required", "month は YYYY-MM で指定してください")
    cur = (now or _dt.datetime.now(JST)).astimezone(JST).strftime("%Y-%m")
    if month <= cur and not allow_past:
        raise ExpandRefused("month_not_future", f"{month} はいまの月か過ぎた月です（展開は来月から）")
    if month > _add_months(cur, MONTHS_AHEAD_MAX):
        raise ExpandRefused("month_beyond_selectable", f"{month} は選べる月（いまの月＋{MONTHS_AHEAD_MAX} か月）より先です")


# =============================================================================
# 画面の読み取り（純粋関数）
# =============================================================================

def _deploy_buttons(root) -> list:
    btns = [n for n in root.iter() if n.tag == "button" and _BUTTON_ONCLICK in (n.attrs.get("onclick") or "")]
    return btns or [n for n in root.iter() if n.tag == "button" and n.attrs.get("title") == _BUTTON_TITLE]


def _next_user_id(root) -> str | None:
    for td in root.iter():
        if td.tag == "td" and "linkNextUser" in td.classes():
            for a in td.find_all(tag="a"):
                m = _NEXT_RE.search((a.attrs.get("onclick") or "") + " " + (a.attrs.get("href") or ""))
                if m:
                    return m.group(1)
    return None


def _month_options(root) -> list:
    for n in root.iter():
        if n.tag == "select" and MONTH_SELECT in (n.attrs.get("name"), n.attrs.get("id")):
            return [o["value"] for o in kp._option_list(n) if re.fullmatch(r"\d{6}", str(o["value"] or ""))]
    return []


def page_info(html: str) -> dict:
    """一覧の画面から、展開に要るものだけを読む（お名前は読まない）。一覧の form が無ければ PopupStop"""
    kp.check_list_html(html)
    root = kp.parse_html(html)
    msf = kp.form_defaults(root, "monthlyShiftsForm") or {}
    deploy = kp.form_controls(root, DEPLOY_FORM)
    btns = _deploy_buttons(root)
    button = "none" if not btns else ("disabled" if "disabled" in btns[0].attrs else "enabled")
    confirm = None
    for c in deploy or []:
        if c.get("name") == CONFIRM_FIELD or c.get("id") == CONFIRM_FIELD:
            confirm = c.get("value") or ""
            break
    if confirm is None:
        n = root.find(id=CONFIRM_FIELD)
        confirm = (n.attrs.get("value") or "") if n is not None else ""
    ym, uid = msf.get("serviceOfferYm"), msf.get("userId")
    return {"ym": ym, "user_id": uid, "deploy_ctrls": deploy, "button": button, "confirm": confirm.strip(),
            "next_user_id": _next_user_id(root), "months": _month_options(root),
            "plan_rows": len(kap._plan_entries(html, ym, uid)) if ym and uid else 0}


def deploy_body(info: dict, ym: str, uid: str, *, first: bool) -> list:
    """展開の本文。1 回目はボタンと同じく isReset=1 にして送る。2 回目（上書きの OK）は返りの form をそのまま送る"""
    ctrls = info.get("deploy_ctrls")
    if ctrls is None:
        raise kp.PopupStop("deploy_form_missing")
    vals = dict(kp.serialize_controls(ctrls))
    if vals.get("serviceOfferYm") != ym or vals.get("userId") != uid:
        raise kp.PopupStop("deploy_form_not_target", {"ym": vals.get("serviceOfferYm"),
                                                      "user_matches": vals.get("userId") == uid})
    if "isReset" not in vals or CONFIRM_FIELD not in vals or not vals.get("tokenValue"):
        raise kp.PopupStop("deploy_form_unexpected", sorted(vals))
    if not first:
        return kp.serialize_controls(ctrls)
    return kp.compose_static(ctrls, {"isReset": "1"})


def classify_response(html: str, ym: str, uid: str):
    """展開を送った後の返り → (kind, info)。kind は "done"・"confirm"（上書きの問い）・ほかは分からない理由"""
    try:
        info = page_info(html)
    except kp.PopupStop as e:
        return f"response_{e.reason}", None
    if info["ym"] != ym or info["user_id"] != uid:
        return "response_not_target", info
    rejected = kap._rejected(html)
    if rejected:
        return rejected, info
    if info["confirm"]:
        return ("confirm" if OVERWRITE_WORD in info["confirm"] else "unknown_question"), info
    return "done", info


# =============================================================================
# 送る
# =============================================================================

class ExpandTransport(ka.Transport):
    """一覧の読み取りと展開の送信だけを許す。一覧の入口は接続の画面（page）で開く"""
    allowed = kp._ALLOWED_EXPAND

    def _absorb_list(self, html: str):
        kp.check_list_html(html)
        msf = kp.form_defaults(html, "monthlyShiftsForm") or {}
        self.token = msf.get("tokenValue") or self.token
        return msf

    def load_entry(self) -> str:
        page = self.conn.page
        page.goto(ka.LIST_ENTRY_URL, timeout=REQUEST_TIMEOUT_MS)
        page.wait_for_load_state("domcontentloaded")
        html = page.content()
        if is_login_page(html, page.url or ""):
            raise SessionLost("list_entry")
        self._absorb_list(html)
        self._list_html = html
        return html

    def load_list(self, ym: str, user_id: str) -> str:
        if not self._list_html:
            self.load_entry()
        return super().load_list(ym, user_id)

    def adopt(self, html: str) -> None:
        """書いた後の返りが一覧なら、次の読み取りの form と token に使う（一覧でなければ入口から開き直す）"""
        try:
            self._absorb_list(html)
            self._list_html = html
        except kp.PopupStop:
            self.forget()


def _rows_now(t: ExpandTransport, ym: str, uid: str) -> int:
    return len(kap._plan_entries(t.load_list(ym, uid), ym, uid))


def plan_keys(html: str, ym: str, uid: str) -> list:
    """予定の行の中身（日・開始・終了・職員・サービス）を並べたもの。前後で同じ行がそろっているかを比べる"""
    return sorted((e["row"]["day"] or 0, e["start"], e["end"], tuple(e["staff_all"]), e.get("service", ""))
                  for e in kap._plan_entries(html, ym, uid))


def expand_user_op(t: ExpandTransport, ym: str, uid: str, mode: str) -> dict:
    """1 人の展開（1 回の job.call）。返りは kap._out の形：o は new・overwritten・exists・skipped・fail・unknown"""
    html0 = t.load_list(ym, uid)
    info = page_info(html0)
    base = {"rows_before": info["plan_rows"], "next_user_id": info["next_user_id"]}
    if info["button"] != "enabled":
        return kap._out("skipped", "no_pattern", f"button_{info['button']}", **base)
    if info["confirm"]:
        raise kp.PopupStop("confirm_before_send")
    if mode != "overwrite" and info["plan_rows"] > 0:
        # 予定の行がもうある月は、1 回目も送らない（問いが出ずに上書き・足し込みされるのを避ける）
        return kap._out("exists", "rows_present", **base)
    keys_before = plan_keys(html0, ym, uid)
    body = deploy_body(info, ym, uid, first=True)
    try:
        html = t.request("POST", DEPLOY_PATH, pairs=body, kind="page", write=True, what="doDeployWeeklyShiftAssign")
        kind, info1 = classify_response(html, ym, uid)
        if kind == "done" and base["rows_before"] > 0:
            # 行がある月なのに問われずに展開された：上書きか足し込みか分からない
            return kap._out("unknown", message="done_without_confirm_on_existing_rows", **base)
        if kind == "confirm":
            if mode != "overwrite":
                t.adopt(html)
                after_html = t.load_list(ym, uid)
                after, keys_after = len(kap._plan_entries(after_html, ym, uid)), plan_keys(after_html, ym, uid)
                if keys_after != keys_before:
                    return kap._out("unknown", message=f"rows_changed_without_confirm:{base['rows_before']}->{after}",
                                    **base, rows_after=after)
                return kap._out("exists", **base, rows_after=after)
            body2 = deploy_body(info1, ym, uid, first=False)
            html = t.request("POST", DEPLOY_PATH, pairs=body2, kind="page", write=True,
                             what="doDeployWeeklyShiftAssign(confirm)")
            kind, _ = classify_response(html, ym, uid)
            if kind != "done":
                return kap._out("unknown", message=f"after_confirm:{kind}", **base)
            status, extra = "overwritten", {"confirm_is_reset": dict(body2).get("isReset")}
        elif kind == "done":
            status, extra = "new", {}
        else:
            return kap._out("unknown", message=kind, **base)
        t.adopt(html)
        after = _rows_now(t, ym, uid)
        if after == 0:
            return kap._out("unknown", message="no_rows_after_deploy", **base, rows_after=0)
        return kap._out(status, **base, rows_after=after, **extra)
    except Exception as e:  # noqa: BLE001（送った後は何が起きても流し直さない）
        if not t.write_sent:
            raise
        return kap._out("unknown", message=ka._summary(e) if isinstance(e, kp.PopupStop) else _reason(e), **base)


def entry_op(t: ExpandTransport) -> dict:
    html = t.load_entry()
    info = page_info(html)
    return {"months": info["months"], "users": kp.parse_user_options(html)}


# =============================================================================
# ジョブ
# =============================================================================

_STATUS = {"new": "success", "overwritten": "overwritten", "skipped": "skipped", "exists": "exists",
           "fail": "failed", "unknown": "unknown"}
_STOP_NOTE = {"write_unverified": "前の利用者が書いたか分からないため送っていません",
              "page_broken": "通信の失敗が続いたため送っていません",
              "stopped": "止める合図で送っていません"}


def _new_result(month, mode):
    return {"success": 0, "skipped": 0, "failed": 0, "total": 0, "details": {"new": 0, "overwritten": 0},
            "exists": 0, "unknown": 0, "not_attempted": 0, "users": [], "engine": "http", "mode": mode,
            "month": month}


def _record(result, entry):
    result["users"].append(entry)
    result["total"] += 1
    st = entry["status"]
    if st == "success":
        result["success"] += 1
        result["details"]["new"] += 1
    elif st == "overwritten":
        result["success"] += 1
        result["details"]["overwritten"] += 1
    else:
        result[{"skipped": "skipped", "exists": "exists", "failed": "failed", "unknown": "unknown",
                "not_attempted": "not_attempted"}[st]] += 1


def run_expand_http(month: str, *, mode: str = DEFAULT_MODE, user_ids=None, limit: int | None = None,
                    allow_past: bool = False, session=None, log=print, sleep=time.sleep, clock=time.monotonic,
                    now: _dt.datetime | None = None) -> dict:
    """返りは今の run_expand と同じ鍵（success・skipped・failed・total・details{new, overwritten}・users[]）に、
    exists・unknown・not_attempted・engine・mode・month（止めたら stopped・stop_reason）を足したもの"""
    if mode not in MODES:
        raise ExpandRefused("mode_unknown", f"mode は {' / '.join(MODES)} のどれかです")
    check_month(month, allow_past=allow_past, now=now)
    if user_ids is not None:
        user_ids = list(dict.fromkeys(str(u) for u in user_ids))
        if not user_ids or not all(re.fullmatch(r"\d+", u) for u in user_ids):
            raise ExpandRefused("user_ids_invalid", "user_ids は利用者の内部 ID（数字）の並びです")
    if limit is not None and (not isinstance(limit, int) or isinstance(limit, bool) or limit < 1):
        raise ExpandRefused("limit_invalid", "limit は 1 以上の整数です")
    sess = session or get_session()
    with ka._job_scope(sess):
        return _run(month, mode, user_ids, limit, sess, log, sleep, clock)


def _run(month, mode, user_ids, limit, sess, log, sleep, clock):
    start_ts = time.time()
    ym = month.replace("-", "")
    job = ka._Job(sess, sleep, clock)
    job.t = ExpandTransport(sleep=sleep, clock=clock)
    entry = job.call(lambda conn: entry_op(job.t))  # 読めなければジョブごと失敗（何も送っていない）
    if not entry["months"]:
        raise ExpandRefused("month_select_missing", "画面の月の選びが読めませんでした")
    if ym not in entry["months"]:
        raise ExpandRefused("month_not_selectable", f"{month} は画面の月の選びにありません")
    names = {u["id"]: u["name"] for u in entry["users"]}
    result = _new_result(month, mode)
    log(f"expand(http): 開始 month={month} mode={mode} "
        f"{'利用者' + str(len(user_ids)) + '名を指定' if user_ids else '先頭から' + str(limit or MAX_USERS) + '名まで'}")

    queue = list(user_ids) if user_ids else None
    # 全員のときは、共有の接続が前に開いていた利用者ではなく、利用者の選びの先頭から始める
    uid = None if queue is not None else (entry["users"][0]["id"] if entry["users"] else None)
    seen, stop, failures, index = set(), None, 0, 0
    cap = len(queue) if queue is not None else min(limit or MAX_USERS, MAX_USERS)

    while index < cap:
        if queue is not None:
            uid = queue[index]
        if not uid or uid in seen:
            break
        index += 1
        seen.add(uid)
        entry_base = {"index": index, "name": names.get(uid, ""), "user_id": uid}
        if stop is None and is_stop_requested():
            stop = "stopped"
        if stop:
            _record(result, {**entry_base, "status": "not_attempted", "reason": stop, "message": _STOP_NOTE[stop]})
            if queue is None:
                break
            continue
        if uid not in names:
            _record(result, {**entry_base, "status": "failed", "reason": "user_not_found"})
            continue
        out, sig = kap._step(job, lambda t, u=uid: expand_user_op(t, ym, u, mode))
        e = {**entry_base, "status": _STATUS[out["o"]]}
        for k in ("rows_before", "rows_after", "confirm_is_reset"):
            if k in out:
                e[k] = out[k]
        if out["o"] in ("fail", "skipped", "unknown"):
            e["reason"] = out["reason"] or ("write_unverified" if out["o"] == "unknown" else "not_sent")
            if out["message"]:
                e["message"] = out["message"] + (f"（{ka.UNKNOWN_ADVICE}）" if out["o"] == "unknown" else "")
        elif out["o"] == "exists" and out["reason"]:
            e["reason"] = out["reason"]
        _record(result, e)
        log(f"expand(http): [{index}] {e['status']} {e.get('reason') or ''}")
        if sig in ("unknown", "timeout"):
            stop = "write_unverified"
            log("expand(http): 書いたか分からない利用者があるので、残りは送りません")
        elif sig == "transport":
            failures += 1
            if failures >= STOP_AFTER_TRANSPORT_FAILURES:
                stop = "page_broken"
                log(f"expand(http): 通信の失敗が {failures} 回続いたので止めます")
        else:
            failures = 0
        if queue is None:
            nxt = out.get("next_user_id")
            if "next_user_id" not in out:
                # 画面を読み終える前に止まった利用者の次は、利用者の選びの順でたどる
                ids = [u["id"] for u in entry["users"]]
                nxt = ids[ids.index(uid) + 1] if uid in ids and ids.index(uid) + 1 < len(ids) else None
            uid = nxt

    if stop:
        result["stopped"] = True
        if stop != "stopped":
            result["stop_reason"] = stop
    if queue is None and index >= cap and uid and uid not in seen and not stop:
        result["limit_reached"] = True
    if queue is None:
        # 利用者の選びにあって、たどらなかった利用者（「次へ」の鎖から外れた・上限・止めた）
        result["not_visited"] = [u["id"] for u in entry["users"] if u["id"] not in seen]
    result["execution_time_sec"] = round(time.time() - start_ts, 1)
    result["completed_at"] = _dt.datetime.now().isoformat()
    log(f"expand(http): 完了 new={result['details']['new']} overwritten={result['details']['overwritten']} "
        f"exists={result['exists']} skipped={result['skipped']} failed={result['failed']} "
        f"unknown={result['unknown']} not_attempted={result['not_attempted']}")
    return result


# =============================================================================
# 旗を見て振り分ける（api_server.py から呼ぶ）
# =============================================================================

def expand_with_engine(rpa_run, *, month: str, headless: bool, mode: str | None = None, user_ids=None,
                       limit: int | None = None, log=print, engine: str | None = None,
                       session=None, now=None) -> dict:
    """engine.expand が "http" なら直接の送信で。"rpa"（既定）なら rpa_run を今のまま呼ぶ（RPA は残り（上書き）しか
    できないので、mode="skip_existing" を明示されたら断る）。書き込みなので、http の失敗で RPA に戻さない。
    月はどちらの道でも、来月〜いまの月＋3 か月だけ（12/5 PO：いまの月と過ぎた月は展開しない）"""
    check_month(month, now=now)
    engine = engine or get_engine("expand")
    if engine != "http":
        if mode not in (None, "overwrite"):
            raise ExpandRefused("mode_not_supported_by_rpa", "RPA の展開は上書きだけです（mode=overwrite）")
        kw = {"month": month, "headless": headless}
        if user_ids is not None:
            kw["user_ids"] = list(user_ids)
        if limit is not None:
            kw["max_users"] = limit
        return rpa_run(**kw)
    return run_expand_http(month, mode=mode or DEFAULT_MODE, user_ids=user_ids, limit=limit,
                           session=session, log=log, now=now)
