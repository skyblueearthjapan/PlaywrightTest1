# -*- coding: utf-8 -*-
"""lib/kaipoke_expand.py（月の展開の直接の送信・旗 engine.expand）と、run_expand の max_users・user_ids、
/api/expand の振り分けの単体テスト（通信なし・作り物だけ）

    python -m pytest tests/test_kaipoke_expand.py -q
"""

import contextlib
import datetime as _dt
import sys
import types
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_expand as kx  # noqa: E402
import lib.kaipoke_popup as kp  # noqa: E402
import lib.kaipoke_session as ks  # noqa: E402
from tests.test_http_probe import FakeResp  # noqa: E402
from tests.test_kaipoke_actual import FakeConn, FakeSession  # noqa: E402

SEARCH = "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/"
DEPLOY = "/bizhnc/monthlyShiftsList/doDeployWeeklyShiftAssign/"
MONTH, YM = "2027-03", "202703"
NOW = _dt.datetime(2026, 12, 5, 10, 0, tzinfo=ks.JST)
QUESTION = "既に当月の月間パターン割当が登録されています。上書きしますか？"
LOGIN = '<html><input id="form:corporation_id"></html>'


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(ks, "ENGINE_CONFIG_PATH", tmp_path / "engine.json")
    monkeypatch.setattr(kx, "is_stop_requested", lambda: False)


# -----------------------------------------------------------------------------
# 作り物の画面と、展開を覚えるカイポケ
# -----------------------------------------------------------------------------

def list_html(uid="", ym=YM, token="t1", users=(), next_uid=None, button="enabled", confirm="", rows=0,
              months=("202612", "202701", "202702", "202703"), is_reset="0", deploy_form=True):
    opts = "".join(f'<option value="{u}">利用者{u}</option>' for u in users)
    month_sel = ('<select id="selectServiceOfferYm" name="selectServiceOfferYm">'
                 + "".join(f'<option value="{m}">{m}</option>' for m in months) + "</select>")
    msf = ('<form id="monthlyShiftsForm" method="post" action="/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/">'
           + "".join(f'<input type="hidden" name="{k}" value="{v}">' for k, v in (
               ("serviceOfferYm", ym), ("serviceStringOfferYmd", ym), ("serviceOfferDay", "05"), ("userId", uid),
               ("staffMemberInternalId", "0"), ("tokenValue", token), ("typeTab", "1"), ("typeTabCurrent", "1"),
               ("showPopUpCompare", "0"), ("p", "0"), ("isSearch", "1"), ("isBoxSearch", "0"), ("isDelete", "0")))
           + '<input type="hidden" class="isReset" name="isReset" value="0"></form>')
    dep = ""
    if deploy_form:
        dep = ('<form id="doCheckDeployWeekly" method="post" '
               'action="/bizhnc/monthlyShiftsList/doDeployWeeklyShiftAssign/">'
               + "".join(f'<input type="hidden" name="{k}" value="{v}">' for k, v in (
                   ("serviceOfferYm", ym), ("serviceStringOfferYmd", ym), ("serviceOfferDay", "05"),
                   ("userId", uid), ("staffMemberInternalId", "0"), ("tokenValue", token)))
               + f'<input type="hidden" id="messageDeployConfirm" name="messageDeployConfirm" value="{confirm}">'
               f'<input type="hidden" class="isReset" name="isReset" value="{is_reset}">'
               '<input type="hidden" name="showPopUpCompare" value="0">'
               '<input type="hidden" name="isBoxSearch" value="0"></form>')
    btn = {"enabled": '<button onclick="doCheckDeployWeeklyShiftAssign()">週間訪問パターンから展開</button>',
           "disabled": '<button disabled onclick="doCheckDeployWeeklyShiftAssign()">週間訪問パターンから展開</button>',
           "none": "週間訪問パターンから展開"}[button]
    nxt = (f'<td class="linkNextUser"><a onclick="changeUserFromPopupList({next_uid})">次へ</a></td>'
           if next_uid else '<td class="linkNextUser"></td>')
    trs = "".join(
        f'<tr><td><div class="service-detail-area"><a onclick="showHNC097807Edit(\'{ym}\', \'{uid}\', \'01\', '
        f'\'{9000 + n}\', \'{n + 1}\', \'1\', \'HNC097802\')">09:00 ～ 10:00</a></div></td>'
        f'<td class="staff-list"><table><tr><td>職員{n}</td></tr></table></td></tr>' for n in range(rows))
    return (f'<html><body><div id="user_search"><select>{opts}</select></div>{month_sel}{msf}{dep}{btn}'
            f'<table><tr>{nxt}</tr></table><table>{trs}</table></body></html>')


class Kpk:
    """展開を覚える作り物。users = {uid: {"pattern": 行数(0 ならボタンなし), "rows": 今の行数, "assigned": bool}}。
    order は「次へ」の順（利用者の選びの順は ids_sorted）"""

    def __init__(self, users, order=None, entry_uid=None, button_disabled=()):
        self.users = users
        self.order = order or list(users)
        self.entry_uid = entry_uid if entry_uid is not None else self.order[0]
        self.disabled = set(button_disabled)
        self.calls = []
        self.n = 0
        self.overrides = {}   # (path, 何回目) → 返り（文字か FakeResp）
        self.search_fail = {}  # uid → 返り（失敗を返す回数ぶんの並び）

    def _next(self, uid):
        i = self.order.index(uid)
        return self.order[i + 1] if i + 1 < len(self.order) else None

    def page(self, uid, confirm="", is_reset="0", ym=YM):
        u = self.users[uid]
        self.n += 1
        btn = "none" if not u["pattern"] else ("disabled" if uid in self.disabled else "enabled")
        return list_html(uid, ym=ym, token=f"t{self.n}", users=sorted(self.users), next_uid=self._next(uid), button=btn,
                         confirm=confirm, rows=u["rows"], is_reset=is_reset)

    def fetch(self, url, method=None, data=None, headers=None, timeout=None):
        path = url.replace(kp.BASE, "").split("?")[0]
        self.calls.append((method, path, data))
        body = dict(parse_qsl(data or "", keep_blank_values=True))
        k = (path, sum(1 for c in self.calls if c[1] == path))
        if k in self.overrides:
            r = self.overrides[k]
            return r if isinstance(r, FakeResp) else FakeResp(r)
        uid = body.get("userId")
        if path == SEARCH:
            fails = self.search_fail.get(uid)
            if fails:
                r = fails.pop(0)
                return r if isinstance(r, FakeResp) else FakeResp(r)
            return FakeResp(self.page(uid))
        if path == DEPLOY:
            u = self.users[uid]
            if body.get("messageDeployConfirm"):
                u["rows"], u["assigned"] = u["pattern"], True
                return FakeResp(self.page(uid))
            if u["assigned"]:
                return FakeResp(self.page(uid, confirm=QUESTION, is_reset="1"))
            u["rows"], u["assigned"] = u["rows"] + u["pattern"], True
            return FakeResp(self.page(uid))
        raise AssertionError(f"呼ばれない送り先: {path}")

    def sent(self, path):
        return [dict(parse_qsl(c[2] or "", keep_blank_values=True)) for c in self.calls if c[1] == path]


class FakePage:
    def __init__(self, kpk, html=None):
        self.kpk, self.html, self.url, self.gotos = kpk, html, "", []

    def goto(self, url, timeout=None):
        self.url = url
        self.gotos.append(url)

    def wait_for_load_state(self, *_a, **_k):
        pass

    def content(self):
        if self.html is not None:
            return self.html
        return self.kpk.page(self.kpk.entry_uid, ym="202612")  # 入口はいまの月の一覧


def users(spec):
    return {uid: {"pattern": p, "rows": r, "assigned": a} for uid, (p, r, a) in spec.items()}


def run(kpk, page=None, **kw):
    sess = FakeSession(FakeConn(kpk, page or FakePage(kpk)))
    kw.setdefault("now", NOW)
    res = kx.run_expand_http(kw.pop("month", MONTH), session=sess, log=lambda *_: None, sleep=lambda s: None, **kw)
    return res, sess


# -----------------------------------------------------------------------------
# 1 人の展開
# -----------------------------------------------------------------------------

def test_new_month_deploys_once_with_is_reset_1():
    kpk = Kpk(users({"101": (4, 0, False)}))
    res, _ = run(kpk, user_ids=["101"])
    assert res["users"] == [{"index": 1, "name": "利用者101", "user_id": "101", "status": "success",
                             "rows_before": 0, "rows_after": 4}]
    assert (res["success"], res["details"], res["total"], res["engine"]) == (1, {"new": 1, "overwritten": 0}, 1, "http")
    dep = kpk.sent(DEPLOY)
    assert len(dep) == 1 and dep[0]["isReset"] == "1" and dep[0]["messageDeployConfirm"] == ""
    assert dep[0]["userId"] == "101" and dep[0]["serviceOfferYm"] == YM and dep[0]["tokenValue"]
    assert "stopped" not in res


def test_skip_existing_with_rows_sends_nothing():
    kpk = Kpk(users({"101": (4, 4, True), "102": (2, 0, False)}))
    res, _ = run(kpk, user_ids=["101", "102"], mode="skip_existing")
    u = res["users"][0]
    assert (u["status"], u["reason"], u["rows_before"]) == ("exists", "rows_present", 4)
    assert res["exists"] == 1 and res["success"] == 1
    assert [d["userId"] for d in kpk.sent(DEPLOY)] == ["102"]
    assert "stopped" not in res


def test_skip_existing_does_not_send_second_post():
    kpk = Kpk(users({"101": (4, 0, True)}))  # 行は無いが、割当はある（問いが返る）
    res, _ = run(kpk, user_ids=["101"], mode="skip_existing")
    assert res["users"][0]["status"] == "exists" and res["exists"] == 1 and res["success"] == 0
    assert "reason" not in res["users"][0]
    assert len(kpk.sent(DEPLOY)) == 1
    assert "stopped" not in res


def test_done_without_question_on_existing_rows_is_unknown_and_stops():
    kpk = Kpk(users({"101": (4, 4, False), "102": (2, 0, False)}))  # 行があるのに問われずに展開された
    res, _ = run(kpk, user_ids=["101", "102"], mode="overwrite")
    assert [u["status"] for u in res["users"]] == ["unknown", "not_attempted"]
    assert "done_without_confirm_on_existing_rows" in res["users"][0]["message"]
    assert res["stop_reason"] == "write_unverified" and len(kpk.sent(DEPLOY)) == 1


def test_overwrite_sends_the_returned_form_as_is():
    kpk = Kpk(users({"101": (4, 4, True)}))
    res, _ = run(kpk, user_ids=["101"], mode="overwrite")
    dep = kpk.sent(DEPLOY)
    assert len(dep) == 2
    assert dep[1]["messageDeployConfirm"] == QUESTION and dep[1]["isReset"] == "1"
    assert dep[1]["tokenValue"] != dep[0]["tokenValue"]  # 返りの form の token
    u = res["users"][0]
    assert u["status"] == "overwritten" and u["confirm_is_reset"] == "1"
    assert res["details"] == {"new": 0, "overwritten": 1} and res["success"] == 1


def test_overwrite_mode_on_empty_month_is_new():
    kpk = Kpk(users({"101": (3, 0, False)}))
    res, _ = run(kpk, user_ids=["101"], mode="overwrite")
    assert res["users"][0]["status"] == "success" and len(kpk.sent(DEPLOY)) == 1


@pytest.mark.parametrize("disabled", [False, True])
def test_no_pattern_is_skipped_without_sending(disabled):
    kpk = Kpk(users({"101": (0 if not disabled else 4, 0, False)}), button_disabled={"101"} if disabled else ())
    res, _ = run(kpk, user_ids=["101"])
    assert res["users"][0]["status"] == "skipped" and res["users"][0]["reason"] == "no_pattern"
    assert res["skipped"] == 1 and kpk.sent(DEPLOY) == []


# -----------------------------------------------------------------------------
# 利用者のたどり方
# -----------------------------------------------------------------------------

def test_walks_next_links_from_first_select_user_up_to_limit():
    kpk = Kpk(users({"101": (2, 0, False), "102": (2, 0, False), "103": (2, 0, False)}), order=["101", "103", "102"])
    res, _ = run(kpk, limit=2)
    assert [u["user_id"] for u in res["users"]] == ["101", "103"]
    assert [d["userId"] for d in kpk.sent(DEPLOY)] == ["101", "103"]
    assert res["limit_reached"] is True and res["not_visited"] == ["102"]


def test_walk_starts_from_first_select_user_not_the_user_the_session_had_open():
    kpk = Kpk(users({"101": (2, 0, False), "102": (2, 0, False), "103": (2, 0, False)}), entry_uid="103")
    res, _ = run(kpk)
    assert [u["user_id"] for u in res["users"]] == ["101", "102", "103"]
    assert res["not_visited"] == []


def test_walk_reports_select_users_off_the_next_chain_as_not_visited():
    kpk = Kpk(users({"101": (2, 0, False), "102": (2, 0, False), "103": (2, 0, False)}), order=["101", "103"])
    res, _ = run(kpk)
    assert [u["user_id"] for u in res["users"]] == ["101", "103"]
    assert res["not_visited"] == ["102"] and kpk.sent(DEPLOY)[-1]["userId"] == "103"


def test_walks_to_the_last_user():
    kpk = Kpk(users({"101": (2, 0, False), "102": (0, 0, False)}))
    res, _ = run(kpk)
    assert [(u["user_id"], u["status"]) for u in res["users"]] == [("101", "success"), ("102", "skipped")]
    assert "limit_reached" not in res and res["not_visited"] == []


def test_user_ids_run_has_no_not_visited():
    kpk = Kpk(users({"101": (2, 0, False), "102": (2, 0, False)}))
    res, _ = run(kpk, user_ids=["101"])
    assert "not_visited" not in res


def test_user_ids_in_given_order_and_unknown_id_is_not_sent():
    kpk = Kpk(users({"101": (2, 0, False), "102": (2, 0, False)}))
    res, _ = run(kpk, user_ids=["102", "999", "101"])
    assert [(u["user_id"], u["status"]) for u in res["users"]] == [
        ("102", "success"), ("999", "failed"), ("101", "success")]
    assert res["users"][1]["reason"] == "user_not_found"
    assert [d["userId"] for d in kpk.sent(DEPLOY)] == ["102", "101"]


def test_entry_is_opened_with_the_page_not_the_request():
    kpk = Kpk(users({"101": (2, 0, False)}))
    page = FakePage(kpk)
    run(kpk, page=page, user_ids=["101"])
    assert page.gotos == [kx.ka.LIST_ENTRY_URL]
    assert all(c[0] == "POST" and c[1] in (SEARCH, DEPLOY) for c in kpk.calls)


# -----------------------------------------------------------------------------
# 止める決まり
# -----------------------------------------------------------------------------

def _two(kpk_users=None):
    return Kpk(kpk_users or users({"101": (2, 0, False), "102": (2, 0, False), "103": (2, 0, False)}))


@pytest.mark.parametrize("resp, why", [
    ("<html>システムエラー</html>", "response_list_form_missing"),
    (FakeResp("x", status=500), "http_status"),
    (LOGIN, "session_expired_after_send"),
])
def test_unknown_after_first_post_stops_everything(resp, why):
    kpk = _two()
    kpk.overrides[(DEPLOY, 1)] = resp
    res, sess = run(kpk, user_ids=["101", "102", "103"])
    assert [u["status"] for u in res["users"]] == ["unknown", "not_attempted", "not_attempted"]
    assert why in res["users"][0]["message"] and kx.ka.UNKNOWN_ADVICE in res["users"][0]["message"]
    assert res["stopped"] is True and res["stop_reason"] == "write_unverified"
    assert len(kpk.sent(DEPLOY)) == 1 and sess.conn.relogins == 0
    assert (res["unknown"], res["not_attempted"]) == (1, 2)


def test_unknown_question_is_not_confirmed():
    kpk = _two()
    kpk.overrides[(DEPLOY, 1)] = Kpk(users({"101": (2, 0, False)})).page("101", confirm="別の問いです")
    res, _ = run(kpk, user_ids=["101", "102"], mode="overwrite")
    assert res["users"][0]["status"] == "unknown" and "unknown_question" in res["users"][0]["message"]
    assert len(kpk.sent(DEPLOY)) == 1 and res["users"][1]["status"] == "not_attempted"


def test_question_again_after_confirm_is_unknown():
    kpk = _two(users({"101": (2, 2, True), "102": (2, 0, False)}))
    kpk.overrides[(DEPLOY, 2)] = kpk.page("101", confirm=QUESTION)
    res, _ = run(kpk, user_ids=["101", "102"], mode="overwrite")
    assert res["users"][0]["status"] == "unknown" and "after_confirm:confirm" in res["users"][0]["message"]
    assert len(kpk.sent(DEPLOY)) == 2 and res["stopped"] is True


def test_response_for_other_user_is_unknown():
    kpk = _two()
    kpk.overrides[(DEPLOY, 1)] = kpk.page("102")
    res, _ = run(kpk, user_ids=["101", "102"])
    assert res["users"][0]["status"] == "unknown" and "response_not_target" in res["users"][0]["message"]


def test_error_marker_in_response_is_unknown():
    kpk = _two()
    kpk.overrides[(DEPLOY, 1)] = kpk.page("101").replace(
        "</body>", '<div id="messageZoneHNC097802"><span class="error">展開できませんでした</span></div></body>')
    res, _ = run(kpk, user_ids=["101"])
    assert res["users"][0]["status"] == "unknown" and "write_rejected_by_server" in res["users"][0]["message"]


def test_no_rows_after_deploy_is_unknown():
    kpk = _two(users({"101": (2, 0, False)}))
    kpk.overrides[(DEPLOY, 1)] = list_html("101", users=["101"], token="t50")
    kpk.overrides[(SEARCH, 2)] = list_html("101", users=["101"], token="t51")
    res, _ = run(kpk, user_ids=["101"])
    assert res["users"][0]["status"] == "unknown" and "no_rows_after_deploy" in res["users"][0]["message"]
    assert res["users"][0]["rows_after"] == 0


def test_rows_changed_although_server_asked_is_unknown():
    kpk = _two(users({"101": (4, 0, True)}))
    kpk.overrides[(SEARCH, 2)] = list_html("101", users=["101"], rows=2, token="t99")
    res, _ = run(kpk, user_ids=["101"], mode="skip_existing")
    assert res["users"][0]["status"] == "unknown" and "rows_changed_without_confirm:0->2" in res["users"][0]["message"]
    assert len(kpk.sent(DEPLOY)) == 1 and res["stop_reason"] == "write_unverified"


def test_plan_keys_compare_contents_not_only_counts():
    a = list_html("101", users=["101"], rows=2)
    b = a.replace("職員1", "職員9")
    c = a.replace("09:00 ～ 10:00", "10:00 ～ 11:00", 1)
    d = a.replace('<div class="service-detail-area">', '<div class="service-detail-area">'
                  '<span class="service-name">訪看I2</span>', 1)
    keys = kx.plan_keys(a, YM, "101")
    assert len(keys) == 2 and keys == kx.plan_keys(a, YM, "101")
    for other in (b, c, d):
        assert len(kx.plan_keys(other, YM, "101")) == 2 and kx.plan_keys(other, YM, "101") != keys


def test_session_lost_before_send_relogs_and_sends_once():
    kpk = _two(users({"101": (2, 0, False)}))
    kpk.search_fail["101"] = [LOGIN]
    res, sess = run(kpk, user_ids=["101"])
    assert res["users"][0]["status"] == "success" and sess.conn.relogins == 1
    assert len(kpk.sent(DEPLOY)) == 1


def test_two_transport_failures_stop():
    kpk = _two()
    for u in ("101", "102"):
        kpk.search_fail[u] = [FakeResp("x", status=500)]
    res, _ = run(kpk, user_ids=["101", "102", "103"])
    assert [u["status"] for u in res["users"]] == ["failed", "failed", "not_attempted"]
    assert res["stop_reason"] == "page_broken" and kpk.sent(DEPLOY) == []


def test_one_transport_failure_continues_and_walk_falls_back_to_select_order():
    kpk = _two()
    kpk.search_fail["101"] = [FakeResp("x", status=500)]
    res, _ = run(kpk)
    assert [(u["user_id"], u["status"]) for u in res["users"]] == [
        ("101", "failed"), ("102", "success"), ("103", "success")]
    assert "stopped" not in res


def test_form_problem_before_send_is_failed_not_unknown():
    kpk = _two(users({"101": (2, 0, False), "102": (2, 0, False)}))
    kpk.search_fail["101"] = [list_html("101", users=["101", "102"], next_uid="102", deploy_form=False)]
    res, _ = run(kpk)
    assert [(u["user_id"], u["status"]) for u in res["users"]] == [("101", "failed"), ("102", "success")]
    assert res["users"][0]["reason"] == "not_sent" and "deploy_form_missing" in res["users"][0]["message"]


def test_stop_signal_marks_rest_not_attempted(monkeypatch):
    kpk = _two()
    calls = iter([False, True, True])
    monkeypatch.setattr(kx, "is_stop_requested", lambda: next(calls))
    res, _ = run(kpk, user_ids=["101", "102", "103"])
    assert [u["status"] for u in res["users"]] == ["success", "not_attempted", "not_attempted"]
    assert res["stopped"] is True and "stop_reason" not in res


def test_call_timeout_is_treated_as_unknown():
    kpk = _two()

    class Timeout(FakeSession):
        def call(self, fn, timeout=None):
            self.calls += 1
            if self.calls == 2:
                raise ks.ConnectorError("call_timeout", "300s")
            return fn(self.conn)

    sess = Timeout(FakeConn(kpk, FakePage(kpk)))
    res = kx.run_expand_http(MONTH, user_ids=["101", "102"], session=sess, log=lambda *_: None,
                             sleep=lambda s: None, now=NOW)
    assert [u["status"] for u in res["users"]] == ["unknown", "not_attempted"]
    assert res["stop_reason"] == "write_unverified"


# -----------------------------------------------------------------------------
# 月の守り・引数の守り
# -----------------------------------------------------------------------------

@pytest.mark.parametrize("month, allow, reason", [
    ("2026-12", False, "month_not_future"),
    ("2026-11", False, "month_not_future"),
    ("2027-04", False, "month_beyond_selectable"),
    ("2027-04", True, "month_beyond_selectable"),
    ("2027-3", False, "month_required"),
])
def test_month_guard_refuses_before_anything(month, allow, reason):
    kpk = _two()
    with pytest.raises(kx.ExpandRefused) as ei:
        run(kpk, month=month, allow_past=allow)
    assert ei.value.reason == reason and kpk.calls == []


def test_month_guard_allows_current_when_explicit():
    kx.check_month("2026-12", allow_past=True, now=NOW)
    kx.check_month("2027-03", now=NOW)
    kx.check_month("2027-01", now=_dt.datetime(2026, 10, 31, 16, 0, tzinfo=_dt.timezone.utc))  # JST では 11/1


def test_month_not_in_page_select_is_refused_before_any_post():
    kpk = _two()
    page = FakePage(kpk, html=list_html("101", ym="202612", users=["101"], months=("202612", "202701")))
    with pytest.raises(kx.ExpandRefused) as ei:
        run(kpk, page=page, month="2027-02")
    assert ei.value.reason == "month_not_selectable" and kpk.calls == []


def test_month_select_missing_is_refused():
    kpk = _two()
    page = FakePage(kpk, html=list_html("101", ym="202612", users=["101"], months=()))
    with pytest.raises(kx.ExpandRefused) as ei:
        run(kpk, page=page)
    assert ei.value.reason == "month_select_missing" and kpk.calls == []


@pytest.mark.parametrize("kw, reason", [
    ({"mode": "force"}, "mode_unknown"),
    ({"user_ids": []}, "user_ids_invalid"),
    ({"user_ids": ["12a"]}, "user_ids_invalid"),
    ({"limit": 0}, "limit_invalid"),
    ({"limit": True}, "limit_invalid"),
])
def test_bad_arguments_are_refused(kw, reason):
    kpk = _two()
    with pytest.raises(kx.ExpandRefused) as ei:
        run(kpk, **kw)
    assert ei.value.reason == reason and kpk.calls == []


def test_login_page_at_entry_relogs_once():
    kpk = _two(users({"101": (2, 0, False)}))

    class Page(FakePage):
        n = 0

        def content(self):
            Page.n += 1
            return LOGIN if Page.n == 1 else super().content()

    res, sess = run(kpk, page=Page(kpk), user_ids=["101"])
    assert sess.conn.relogins == 1 and res["users"][0]["status"] == "success"


# -----------------------------------------------------------------------------
# 送り先の許可の一覧
# -----------------------------------------------------------------------------

def test_transport_allows_only_search_and_deploy():
    t = kx.ExpandTransport(sleep=lambda s: None)
    t.conn = FakeConn(_two())
    for method, url, write in (("GET", kx.ka.LIST_ENTRY_URL, False),
                               ("POST", "/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/", True),
                               ("POST", "/bizhnc/monthlyShiftAssignPopup/doEditPopup/", False),
                               ("POST", DEPLOY, False)):
        with pytest.raises(kp.PopupStop) as ei:
            t.request(method, url, pairs=[("isDelete", "0")], write=write)
        assert ei.value.reason == "endpoint_not_allowed"
    assert t.conn.context.request.calls == []


def test_deploy_path_is_a_write_url():
    assert kp.is_write_url(kp.BASE + DEPLOY) and not kp.is_write_url(kp.BASE + SEARCH)


def test_deploy_body_refuses_other_user_and_unexpected_form():
    info = kx.page_info(list_html("101", users=["101"]))
    with pytest.raises(kp.PopupStop) as ei:
        kx.deploy_body(info, YM, "102", first=True)
    assert ei.value.reason == "deploy_form_not_target"
    html = list_html("101", users=["101"]).replace('name="messageDeployConfirm"', 'name="x"').replace(
        'id="messageDeployConfirm"', "")
    with pytest.raises(kp.PopupStop) as ei:
        kx.deploy_body(kx.page_info(html), YM, "101", first=True)
    assert ei.value.reason == "deploy_form_unexpected"


def test_page_info_reads_next_user_and_months():
    info = kx.page_info(list_html("101", users=["101", "102"], next_uid="102", rows=3))
    assert (info["next_user_id"], info["months"][-1], info["plan_rows"], info["button"]) == ("102", "202703", 3,
                                                                                            "enabled")


# -----------------------------------------------------------------------------
# 旗と振り分け
# -----------------------------------------------------------------------------

def test_engine_op_expand_defaults_to_rpa_and_can_be_set():
    assert ks.get_engine("expand") == "rpa"
    assert ks.save_engine_config({"expand": "http"})["expand"] == "http"
    assert ks.get_engine("expand") == "http"


def test_with_engine_rpa_calls_run_expand_unchanged():
    calls = []
    rpa = lambda **kw: calls.append(kw) or {"ok": 1}  # noqa: E731
    assert kx.expand_with_engine(rpa, month="2027-01", headless=False, now=NOW) == {"ok": 1}
    kx.expand_with_engine(rpa, month="2027-02", headless=True, mode="overwrite", user_ids=["1", "2"], limit=10,
                          now=NOW)
    assert calls == [{"month": "2027-01", "headless": False},
                     {"month": "2027-02", "headless": True, "user_ids": ["1", "2"], "max_users": 10}]


@pytest.mark.parametrize("engine", ["rpa", "http"])
@pytest.mark.parametrize("month, reason", [("2026-12", "month_not_future"), ("2026-11", "month_not_future"),
                                           ("2027-04", "month_beyond_selectable")])
def test_with_engine_month_guard_applies_to_both_engines(engine, month, reason, monkeypatch):
    monkeypatch.setattr(kx, "run_expand_http", lambda *a, **k: pytest.fail("http を呼んだ"))
    with pytest.raises(kx.ExpandRefused) as ei:
        kx.expand_with_engine(lambda **kw: pytest.fail("RPA を呼んだ"), month=month, headless=True,
                              engine=engine, now=NOW)
    assert ei.value.reason == reason


def test_with_engine_rpa_refuses_skip_existing():
    with pytest.raises(kx.ExpandRefused) as ei:
        kx.expand_with_engine(lambda **kw: pytest.fail("RPA を呼んだ"), month="2027-02", headless=True,
                              mode="skip_existing", now=NOW)
    assert ei.value.reason == "mode_not_supported_by_rpa"


def test_with_engine_http_does_not_fall_back_to_rpa(monkeypatch):
    def boom(*a, **k):
        raise ks.ConnectorError("login_failed")
    monkeypatch.setattr(kx, "run_expand_http", boom)
    with pytest.raises(ks.ConnectorError):
        kx.expand_with_engine(lambda **kw: pytest.fail("RPA を呼んだ"), month=MONTH, headless=True, engine="http",
                              now=NOW)


def test_with_engine_http_default_mode_is_skip_existing(monkeypatch):
    got = {}
    monkeypatch.setattr(kx, "run_expand_http", lambda month, **kw: got.update(kw, month=month) or {"engine": "http"})
    ks.save_engine_config({"expand": "http"})
    kx.expand_with_engine(None, month=MONTH, headless=True, user_ids=["1"], limit=None, now=NOW)
    assert got["mode"] == "skip_existing" and got["user_ids"] == ["1"] and "allow_past" not in got


# -----------------------------------------------------------------------------
# run_expand（RPA）の max_users・user_ids
# -----------------------------------------------------------------------------

class _RpaWorld:
    def __init__(self, ids):
        self.ids, self.i, self.pressed = ids, 0, []


@pytest.fixture
def rpa(monkeypatch):
    import commands.expand as ex
    world = _RpaWorld(["101", "102", "103", "104"])
    closer = types.SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(ex, "sync_playwright", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(ex, "create_browser_context",
                        lambda p, headless: (closer, closer, types.SimpleNamespace(on=lambda *a: None)))
    monkeypatch.setattr(ex, "setup_monthly_schedule_page", lambda *a: None)
    monkeypatch.setattr(ex, "clear_stop", lambda: None)
    monkeypatch.setattr(ex, "is_stop_requested", lambda: False)
    monkeypatch.setattr(ex, "get_current_user_info", lambda page: f"名{world.ids[world.i]}")
    monkeypatch.setattr(ex, "get_current_user_id", lambda page: world.ids[world.i])
    monkeypatch.setattr(ex, "has_next_user", lambda page: world.i + 1 < len(world.ids))

    def nxt(page):
        world.i += 1
        return True
    monkeypatch.setattr(ex, "click_next_user", nxt)
    monkeypatch.setattr(ex, "expand_weekly_pattern",
                        lambda page, tr: world.pressed.append(world.ids[world.i]) or "success")
    world.run = ex.run_expand
    return world


def test_run_expand_default_is_all_users(rpa):
    res = rpa.run(month="2027-02")
    assert rpa.pressed == ["101", "102", "103", "104"] and res["total"] == 4 and "not_found" not in res
    assert "user_id" not in res["users"][0]


def test_run_expand_max_users(rpa):
    res = rpa.run(month="2027-02", max_users=2)
    assert rpa.pressed == ["101", "102"] and res["total"] == 2


def test_run_expand_user_ids_passes_others_and_stops_when_all_found(rpa):
    res = rpa.run(month="2027-02", user_ids=["103", "101"])
    assert rpa.pressed == ["101", "103"] and rpa.i == 2
    assert [(u["user_id"], u["status"]) for u in res["users"]] == [("101", "success"), ("103", "success")]
    assert res["total"] == 2 and res["not_found"] == []


def test_run_expand_user_ids_reports_not_found(rpa):
    res = rpa.run(month="2027-02", user_ids=["102", "999"])
    assert rpa.pressed == ["102"] and res["not_found"] == ["999"] and "not_attempted" not in res


def test_run_expand_stopped_reports_rest_as_not_attempted(rpa, monkeypatch):
    import commands.expand as ex
    monkeypatch.setattr(ex, "is_stop_requested", lambda: bool(rpa.pressed))
    res = rpa.run(month="2027-02", user_ids=["101", "103"])
    assert rpa.pressed == ["101"] and res["stopped"] is True
    assert res["not_attempted"] == ["103"] and res["not_found"] == []


def test_run_expand_does_not_print_names(rpa, capsys):
    rpa.run(month="2027-02", user_ids=["102"])
    rpa.run(month="2027-02", max_users=1)
    out = capsys.readouterr().out
    assert "名10" not in out and "id=102" in out


# -----------------------------------------------------------------------------
# /api/expand
# -----------------------------------------------------------------------------

@pytest.fixture
def client(monkeypatch):
    import api_server
    calls = []
    monkeypatch.setattr(api_server, "run_expand", lambda **kw: calls.append(kw) or {"ok": True})
    monkeypatch.setattr(api_server, "apply_request_credentials", lambda data: None)
    real_check = kx.check_month
    monkeypatch.setattr(kx, "check_month", lambda month, **kw: real_check(month, **{**kw, "now": NOW}))
    api_server.app.config["TESTING"] = True
    c = api_server.app.test_client()
    c.calls, c.api = calls, api_server
    return c


def post(c, body):
    return c.post("/api/expand", json=body, headers={"Authorization": f"Bearer {c.api.API_TOKEN}"})


@pytest.mark.parametrize("body", [
    {"month": "2027-02", "mode": "force"},
    {"month": "2027-02", "user_ids": "101"},
    {"month": "2027-02", "user_ids": []},
    {"month": "2027-02", "user_ids": ["1x"]},
    {"month": "2027-02", "limit": 0},
    {"month": "2027-02", "limit": "10"},
    {"month": "2027-02", "mode": "overwrite", "dryRun": True},
    {"month": "2027-02", "user_ids": ["101"], "limit": 1},
    {"month": "2027-02", "allow_past": True},
    {"month": "2027-02", "allow_past": False},
    {"month": "2026-12", "allow_past": True},
])
def test_api_refuses_bad_options(client, body):
    r = post(client, body)
    assert r.status_code == 400 and client.calls == []
    assert client.api.current_task["running"] is False


@pytest.mark.parametrize("engine", ["rpa", "http"])
@pytest.mark.parametrize("month, reason", [("2026-12", "month_not_future"), ("2026-10", "month_not_future"),
                                           ("2027-04", "month_beyond_selectable")])
def test_api_month_guard_applies_to_both_engines(client, monkeypatch, engine, month, reason):
    monkeypatch.setattr(kx, "run_expand_http", lambda *a, **k: pytest.fail("http を呼んだ"))
    ks.save_engine_config({"expand": engine})
    r = post(client, {"month": month, "mode": "overwrite"})
    assert r.status_code == 400 and reason in r.get_json()["error"]
    assert client.calls == [] and client.api.current_task["running"] is False


def test_api_rpa_passes_user_ids(client):
    r = post(client, {"month": "2027-02", "user_ids": [101, "102"]})
    assert r.status_code == 200
    assert client.calls == [{"month": "2027-02", "headless": False, "user_ids": ["101", "102"]}]


def test_api_rpa_passes_limit(client):
    r = post(client, {"month": "2027-01", "limit": 10})
    assert r.status_code == 200
    assert client.calls == [{"month": "2027-01", "headless": False, "max_users": 10}]


def test_api_rpa_refuses_skip_existing(client):
    r = post(client, {"month": "2027-02", "mode": "skip_existing"})
    assert r.status_code == 400 and "mode_not_supported_by_rpa" in r.get_json()["error"]
    assert client.calls == [] and client.api.current_task["running"] is False


def test_api_http_engine_routes_to_http(client, monkeypatch):
    got = {}
    monkeypatch.setattr(kx, "run_expand_http",
                        lambda month, **kw: got.update(kw, month=month) or {"engine": "http", "users": [{"name": "x"}]})
    ks.save_engine_config({"expand": "http"})
    r = post(client, {"month": "2027-03", "mode": "overwrite", "user_ids": ["101"]})
    assert r.status_code == 200 and r.get_json()["result"]["engine"] == "http"
    assert client.calls == [] and got["mode"] == "overwrite" and got["user_ids"] == ["101"]
    assert "allow_past" not in got


def test_api_http_refusal_is_400(client):
    ks.save_engine_config({"expand": "http"})
    r = post(client, {"month": "2026-12"})
    assert r.status_code == 400 and "month_not_future" in r.get_json()["error"]
    assert client.api.current_task["running"] is False
