# -*- coding: utf-8 -*-
"""lib/kaipoke_apply.py の残りの RPA（12/5）の単体テスト（通信なし・作り物だけ）

設計: CareFlow02 docs/plans/kaipoke-rpa-remaining-http-design-2026-12-05.md
  A・B 2 人目を足す・外す（apply_two_staff_change）／C・D・E 2 名訪問の追加・日の変更・区分の変更
  （apply_two_staff_add）／F 3 人の行（apply_three_staff）／G 介護保険の削除（apply_care_insurance）／
  H 精神の 30 分ちょうど（apply_psychiatric_30min）。I（イベントの削除）は tests/test_kaipoke_events.py。

作り物の窓・一覧は tests/test_kaipoke_apply.py と同じ（12/4・12/5 の実地で見た形）。実地で見ていない形
（HTTP_OBSERVED・ACCOMPANY_ON_SELECT・PSYCHIATRIC_30MIN_DIVISION）は、試験の中だけ monkeypatch で入れる。

    python -m pytest tests/test_kaipoke_apply_remaining.py -q
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
import lib.kaipoke_session as ks  # noqa: E402
from tests.test_kaipoke_apply import (  # noqa: E402,F401
    ALL_HTTP, BEFORE, CHK, DELL, DH, EDIT, ENTRY, REGIS, REL, REL_MULTI, SEARCH, TWO_BEFORE, VALIDATE, _env,
    add_corr, add_routes, corr, del_routes, ej, ej2, edit_routes, grade_corr, paths, plan_row, run, sent, two_corr,
    two_routes)
from tests.test_kaipoke_actual import page_html  # noqa: E402

NEW_OPS = ("apply_two_staff_change", "apply_two_staff_add", "apply_psychiatric_30min", "apply_three_staff",
           "apply_care_insurance")


def observe(monkeypatch, *cases, accompany="keep", psy_div=None):
    """実地で確かめた形を、試験の中だけ入れる"""
    for case in cases:
        monkeypatch.setitem(kap.HTTP_OBSERVED, case, True)
    for k in kap.ACCOMPANY_ON_SELECT:
        monkeypatch.setitem(kap.ACCOMPANY_ON_SELECT, k, accompany)
    monkeypatch.setattr(kap, "PSYCHIATRIC_30MIN_DIVISION", psy_div)


# -----------------------------------------------------------------------------
# 旗：既定は今のまま（rpa）。実地で確かめるまでは旗が http でも RPA
# -----------------------------------------------------------------------------

ADD2 = two_corr(staff2_from="", staff2_to="高岡真由美")                     # A
REMOVE2 = two_corr(staff2_to="")                                           # B
ADD_TWO = add_corr(staff2_to="熊澤妙子")                                    # C
MOVE_TWO = two_corr(action="date_change", date_to="6")                     # D
GRADE_TWO = grade_corr(staff2_from="高岡真由美", staff2_to="高岡真由美")      # E
PSY_ADD = add_corr(service_type="精神基本療養費Ⅰ・正看", start_time_to="10:00", end_time_to="10:30")  # H
CARE_DEL = corr(action="delete", business_type="介護保険")                  # G
CASES = [ADD2, REMOVE2, ADD_TWO, MOVE_TWO, GRADE_TWO, PSY_ADD, CARE_DEL]


def test_new_flags_default_to_rpa():
    cfg = ks.load_engine_config()
    assert all(cfg[op] == "rpa" for op in NEW_OPS + ("events_delete",))
    assert set(NEW_OPS) <= set(ks.APPLY_ENGINE_OPS) and "events_delete" in ks.ENGINE_OPS


def unobserve(monkeypatch):
    monkeypatch.setattr(kap, "HTTP_OBSERVED", {k: False for k in kap.HTTP_OBSERVED})


def test_repo_default_observed_only_what_attended_tests_proved():
    """12/6 の立ち会いの試しで確かめたもの（A・B＝T-A・T-B、C・E＝T-C・T-E）だけが True。D（T-D は効かなかった・
    足してから消す順は未試験）・F・G・H は False のまま"""
    assert kap.HTTP_OBSERVED == {"two_staff_change": True, "two_staff_add": True, "two_staff_add_first": False,
                                 "two_staff_move": False, "psychiatric_30min": False, "three_staff": False,
                                 "care_insurance": False}
    assert kap.PSYCHIATRIC_30MIN_DIVISION is None
    assert [kap.route(c) for c in CASES] == [
        ("apply_two_staff_change", ("apply_two_staff_change",)),
        ("apply_two_staff_change", ("apply_two_staff_change",)),
        ("apply_two_staff_add", ("apply_two_staff_add",)),
        None,                                                              # D：RPA のまま
        ("apply_grade_change", ("apply_grade_change", "apply_two_staff", "apply_two_staff_add")),
        None, None]
    # D は日だけ替える形でも、日と時刻を替える形でも RPA。E でも日・開始が替わる（足してから消す）形は RPA
    assert kap.route(MOVE_TWO.__class__(**{**MOVE_TWO.__dict__, "start_time_to": "10:00", "end_time_to": "10:35"})) is None
    assert kap.route(GRADE_TWO.__class__(**{**GRADE_TWO.__dict__, "action": "date_change", "date_to": "6"})) is None
    assert kap.route(GRADE_TWO.__class__(**{**GRADE_TWO.__dict__, "start_time_to": "10:00",
                                          "end_time_to": "10:35"})) is None


def test_unobserved_cases_stay_on_rpa_even_when_all_flags_are_http(monkeypatch):
    """HTTP_OBSERVED が全部 False なら：新しい旗を http にしても振り分けは今と同じ"""
    unobserve(monkeypatch)
    assert kap.PSYCHIATRIC_30MIN_DIVISION is None
    # 12/5 の観察（O-A2・O-B1・O-C1）で入れた値：画面はどれも同行の印に触らない
    assert kap.ACCOMPANY_ON_SELECT == {"edit_add": "keep", "edit_remove": "keep", "new_row": "keep"}
    for c in CASES:
        assert kap.route(c) is None
    http, rpa = kap.plan_routes(CASES, ALL_HTTP)
    assert http == [] and rpa == CASES


def test_unobserved_cases_call_run_auto_apply_unchanged(tmp_path, monkeypatch):
    from tests.test_kaipoke_apply import Boom, Recorder, write_sheet
    unobserve(monkeypatch)
    rpa = Recorder()
    sheet = write_sheet(tmp_path, CASES)
    kap.apply_with_engine(rpa, correction_sheet=sheet, month="2026-12", headless=True, dry_run=False,
                          engines=ALL_HTTP, session=Boom())
    assert len(rpa.calls) == 1 and rpa.calls[0]["correction_sheet"] == sheet


@pytest.mark.parametrize("c, kind, flags", [
    (ADD2, "apply_two_staff_change", ("apply_two_staff_change",)),
    (REMOVE2, "apply_two_staff_change", ("apply_two_staff_change",)),
    (ADD_TWO, "apply_two_staff_add", ("apply_two_staff_add",)),
    (MOVE_TWO, "apply_date_change", ("apply_date_change", "apply_two_staff_add")),
    (two_corr(action="date_change", date_to="6", staff2_from=""), "apply_date_change",
     ("apply_date_change", "apply_two_staff_add")),                        # 1 人の行を 2 名にして動かす
    (GRADE_TWO, "apply_grade_change", ("apply_grade_change", "apply_two_staff", "apply_two_staff_add")),
    (PSY_ADD, "apply_add", ("apply_add", "apply_psychiatric_30min")),
    (corr(action="date_change", date_to="6", end_time_from="09:30"), "apply_date_change",
     ("apply_date_change", "apply_psychiatric_30min")),                    # 足し直しが精神の 30 分
    (CARE_DEL, "apply_delete", ("apply_delete", "apply_care_insurance")),
    # 観察しても RPA のまま
    (two_corr(staff2_to="未割当"), None, None),
    (two_corr(staff2_from="", staff2_to="未割当"), None, None),
    (MOVE_TWO.__class__(**{**MOVE_TWO.__dict__, "staff2_to": "未割当"}), None, None),
    (add_corr(staff2_to="熊澤妙子", service_type=""), None, None),
    (corr(business_type="介護保険", staff1_to="宇田川優莉"), None, None),   # 介護保険の変更は作らない
    (add_corr(business_type="介護保険"), None, None),                      # 介護保険の追加も作らない
    (corr(action="delete", business_type="介護保険", staff2_from="高岡真由美"), None, None),
])
def test_route_when_observed(monkeypatch, c, kind, flags):
    observe(monkeypatch, *kap.HTTP_OBSERVED, psy_div="01")
    r = kap.route(c)
    assert (r[0] if r else None, r[1] if r else None) == (kind, flags)


def _with(c, **kw):
    return c.__class__(**{**c.__dict__, **kw})


@pytest.mark.parametrize("c", [
    _with(ADD2, start_time_to="09:10", end_time_to="09:45"),               # 2 人目を足す＋時刻
    _with(ADD2, end_time_to="09:45"),                                      # 2 人目を足す＋終了
    _with(ADD2, staff1_to="宇田川優莉"),                                    # 2 人目を足す＋担当 1
    _with(REMOVE2, start_time_to="09:10", end_time_to="09:45"),            # 2 人目を外す＋時刻
    _with(REMOVE2, staff1_to="宇田川優莉"),                                 # 2 人目を外す＋担当 1
    _with(ADD2, service_type_from="基本療養費Ⅰ・准看"),                      # サービス内容も替わる
    _with(GRADE_TWO, end_time_to="09:45"),                                 # E＋終了
    _with(GRADE_TWO, start_time_to="09:10", end_time_to="09:45"),          # E＋時刻
    _with(GRADE_TWO, staff1_to="宇田川優莉"),                               # E＋担当 1
    _with(GRADE_TWO, staff2_to="宇田川優莉"),                               # E＋担当 2
    _with(GRADE_TWO, staff2_to=""),                                        # E で 2 名→1 人
    _with(GRADE_TWO, staff2_from=""),                                      # E で 1 人→2 名
    _with(GRADE_TWO, action="date_change", date_to="6"),                   # E＋日
])
def test_only_shapes_proven_on_12_6_go_http(monkeypatch, c):
    """12/6 の立ち会いの試しで確かめた形（2 人目だけの足し外し・区分だけの変更）のほかは、全部を観察済みにしても RPA"""
    observe(monkeypatch, *kap.HTTP_OBSERVED, psy_div="01")
    assert kap.route(c) is None
    assert kap.plan_routes([c], ALL_HTTP) == ([], [c])


def test_proven_shapes_still_go_http_with_repo_defaults():
    for c, kind in ((ADD2, "apply_two_staff_change"), (REMOVE2, "apply_two_staff_change"),
                    (GRADE_TWO, "apply_grade_change")):
        assert kap.route(c)[0] == kind
        assert kap.plan_routes([c], ALL_HTTP) == ([(c.user_name, [(c, kind)])], [])


def test_two_person_grade_change_needs_two_staff_delete_flag():
    """E は 2 名の行の削除も使うので、apply_two_staff が rpa なら RPA"""
    engines = {**ALL_HTTP, "apply_two_staff": "rpa"}
    assert kap.plan_routes([GRADE_TWO], engines) == ([], [GRADE_TWO])
    assert kap.plan_routes([GRADE_TWO], {**ALL_HTTP, "apply_two_staff_add": "rpa"}) == ([], [GRADE_TWO])


def test_observed_but_flag_rpa_keeps_user_on_rpa(monkeypatch):
    observe(monkeypatch, *kap.HTTP_OBSERVED, psy_div="01")
    for c in CASES:
        _, flags = kap.route(c)
        for f in flags:
            engines = {op: ("rpa" if op == f else "http") for op in ks.APPLY_ENGINE_OPS}
            assert kap.plan_routes([c], engines) == ([], [c]), (c.action, f)


# -----------------------------------------------------------------------------
# A：2 人目を足す（1 人の行に）
# -----------------------------------------------------------------------------

AFTER_TWO = page_html([plan_row("5002", 5, "09:00 ～ 09:35", staff=("201", "202"))], token="b" * 40)


def test_add_staff2_keeps_accompany_as_window(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change", accompany="keep")
    kpk = __import__("tests.test_http_probe", fromlist=["x"]).FakeKaipoke(
        edit_routes(first=ej(), after=AFTER_TWO, after_json=ej2(accompany=False)))
    res, rpa, _ = run(tmp_path, kpk, [ADD2])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff1Id1"], body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"]) == ("201", "202", "07")
    assert "chargeStaff2AccompanyFlag1" not in body  # 窓の印（false）のまま＝送らない


def test_add_staff2_sets_accompany_when_screen_sets_it(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change", accompany="true")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(edit_routes(first=ej(), after=AFTER_TWO, after_json=ej2(accompany=True)))
    res, _, _ = run(tmp_path, kpk, [ADD2])
    assert res["details"][0]["status"] == "success"
    assert sent(kpk, REGIS)[0]["chargeStaff2AccompanyFlag1"] == "true"
    # 送った後の窓で印が違えば「書いたか分からない」
    kpk = FakeKaipoke(edit_routes(first=ej(), after=AFTER_TWO, after_json=ej2(accompany=False)))
    res, _, _ = run(tmp_path, kpk, [ADD2])
    d = res["details"][0]
    assert d["status"] == "error" and "staff2_accompany_after_write" in d["message"]


def test_add_staff2_refuses_when_accompany_default_is_unobserved(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change", accompany=None)
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(edit_routes(first=ej(), after=AFTER_TWO))
    res, rpa, _ = run(tmp_path, kpk, [ADD2])
    assert REGIS not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: accompany_default_unobserved:edit_add")


def test_add_staff2_when_popup_has_no_staff2_keys_like_real_single_row(tmp_path, monkeypatch):
    """12/5 の O-A1：実際の 1 人の行の窓には chargeStaff2Id・chargeStaff2JobDivision の鍵が無い（印の鍵だけ）。
    鍵が無いのは「2 人目なし」と同じに扱い、2 人目を足して送る"""
    observe(monkeypatch, "two_staff_change")
    from tests.test_http_probe import FakeKaipoke
    j = ej()
    for k in ("chargeStaff2Id", "chargeStaff2JobDivision", "chargeStaff3Id", "chargeStaff3JobDivision"):
        del j["monthly"]["lsActDateDto"][0][k]
    kpk = FakeKaipoke(edit_routes(first=j, after=AFTER_TWO, after_json=ej2(accompany=False)))
    res, rpa, _ = run(tmp_path, kpk, [ADD2])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"]) == ("202", "07")
    assert (body["chargeStaff3Id1"], body["chargeStaff3JobDivision1"]) == ("-999", "-999")
    assert "chargeStaff2AccompanyFlag1" not in body


@pytest.mark.parametrize("shape", ["no_accompany_key", "staff2_id_empty", "no_rows", "rows_not_list"])
def test_add_staff2_refuses_when_popup_shape_is_unexpected(tmp_path, monkeypatch, shape):
    """窓の形が見たものと違えば推し量らずに RPA へ回す（印の鍵が無い・鍵があって空＝本文に職員 2 が出ない・
    行が無い）"""
    observe(monkeypatch, "two_staff_change")
    from tests.test_http_probe import FakeKaipoke
    j = ej()
    d0 = j["monthly"]["lsActDateDto"][0]
    if shape == "no_accompany_key":
        del d0["chargeStaff2AccompanyFlag"]
    elif shape == "staff2_id_empty":
        d0["chargeStaff2Id"] = ""
    else:
        # 行の無い窓は時刻も 1 人目も読めない。2 人目の守りの手前で止まり、送らない（RPA へも回さない）
        j["monthly"]["lsActDateDto"] = [] if shape == "no_rows" else {"0": d0}
    kpk = FakeKaipoke(edit_routes(first=j, after=AFTER_TWO))
    res, rpa, _ = run(tmp_path, kpk, [ADD2])
    assert REGIS not in paths(kpk) and VALIDATE not in paths(kpk)
    msg = res["details"][0]["message"]
    if shape in ("no_accompany_key", "staff2_id_empty"):
        assert msg.startswith("rerouted_to_rpa: staff2_field_absent") and len(rpa.calls) == 1
    else:
        assert res["details"][0]["status"] == "failed" and not rpa.calls


def test_add_staff2_refuses_when_single_row_accompany_is_already_true(tmp_path, monkeypatch):
    """1 人の行の窓で印が既に付いている形は観察していない（O-A1 は false だけ）。何も書かずに RPA へ回す"""
    observe(monkeypatch, "two_staff_change")
    from tests.test_http_probe import FakeKaipoke
    j = ej()
    j["monthly"]["lsActDateDto"][0]["chargeStaff2AccompanyFlag"] = True
    kpk = FakeKaipoke(edit_routes(first=j, after=AFTER_TWO))
    res, rpa, _ = run(tmp_path, kpk, [ADD2])
    assert REGIS not in paths(kpk) and VALIDATE not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: accompany_true_add_unverified")


def test_add_staff2_already_present_is_skipped(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes())
    res, _, _ = run(tmp_path, kpk, [ADD2])
    d = res["details"][0]
    assert (d["status"], d["message"]) == ("skipped", "already_applied") and REGIS not in paths(kpk)


def test_add_staff2_other_person_already_in_row_is_not_sent(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(staff2="203", job2="03")))
    kpk.routes[ENTRY] = kpk.routes[SEARCH] = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "203"))])
    res, _, _ = run(tmp_path, kpk, [ADD2])
    assert res["details"][0]["message"] == "staff2_mismatch" and REGIS not in paths(kpk)


# -----------------------------------------------------------------------------
# B：2 人目を外す
# -----------------------------------------------------------------------------

def test_remove_staff2_sends_unset_and_keeps_accompany_like_rpa(tmp_path, monkeypatch):
    """今のロボットと同じ：職員 2 を「-」、職種を空にし、同行の印は触らない（窓の値 false のまま＝送らない）"""
    observe(monkeypatch, "two_staff_change", accompany="keep")
    from tests.test_http_probe import FakeKaipoke
    after = page_html([plan_row("5002", 5, "09:00 ～ 09:35")], token="b" * 40)
    kpk = FakeKaipoke(two_routes(first=ej2(accompany=False), after_staff=("201",), after_json=ej()))
    kpk.routes[REGIS] = after
    res, _, _ = run(tmp_path, kpk, [REMOVE2])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http")
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"]) == ("-999", "-999")
    assert "chargeStaff2AccompanyFlag1" not in body


def test_remove_staff2_accompany_after_write_changed_is_unknown(tmp_path, monkeypatch):
    """外した後の印も見る（前は false。後に true なら送った結果が違う）"""
    observe(monkeypatch, "two_staff_change", accompany="keep")
    from tests.test_http_probe import FakeKaipoke
    after_json = ej()
    after_json["monthly"]["lsActDateDto"][0]["chargeStaff2AccompanyFlag"] = True
    kpk = FakeKaipoke(two_routes(first=ej2(accompany=False), after_staff=("201",), after_json=after_json))
    kpk.routes[REGIS] = page_html([plan_row("5002", 5, "09:00 ～ 09:35")], token="b" * 40)
    res, _, _ = run(tmp_path, kpk, [REMOVE2])
    d = res["details"][0]
    assert d["status"] == "error" and "staff_fields_changed_after_write:chargeStaff2AccompanyFlag" in d["message"]


def test_remove_staff2_with_accompany_true_is_rerouted_before_write(tmp_path, monkeypatch):
    """印の付いた 2 人目を外した後の印は T-B で確かめるまで分からない。何も書かずに RPA へ回す"""
    observe(monkeypatch, "two_staff_change", accompany="keep")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(accompany=True)))
    res, rpa, _ = run(tmp_path, kpk, [REMOVE2])
    assert REGIS not in paths(kpk) and VALIDATE not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: accompany_true_remove_unverified")


def test_remove_staff2_not_removed_after_write_is_unknown(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(accompany=False), after_json=ej2(accompany=False)))
    res, _, _ = run(tmp_path, kpk, [REMOVE2])
    d = res["details"][0]
    assert d["status"] == "error" and "staff2_after_write" in d["message"]


def test_remove_staff2_unobserved_accompany_reroutes(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_change", accompany=None)
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(accompany=False)))
    res, rpa, _ = run(tmp_path, kpk, [REMOVE2])
    assert REGIS not in paths(kpk) and len(rpa.calls) == 1
    assert "accompany_default_unobserved:edit_remove" in res["details"][0]["message"]


# -----------------------------------------------------------------------------
# C：2 名訪問の追加
# -----------------------------------------------------------------------------

def new_two_json(acc=False, staff2="201", job2="03", **kw):
    kw = {"start": (10, 0, 0), "end": (10, 3, 0), "staff1": "202", "job": "07", "day": "6",
          "est": ("01", "01", "03"), **kw}
    j = ej(**kw)
    j["monthly"]["lsActDateDto"][0].update(chargeStaff2Id=staff2, chargeStaff2JobDivision=job2,
                                           chargeStaff2AccompanyFlag=acc)
    return j


def test_add_two_person_row(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add", accompany="keep")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(add_routes(new_json=new_two_json()))
    res, rpa, _ = run(tmp_path, kpk, [ADD_TWO])
    d = res["details"][0]
    assert (d["status"], d["engine"], d["action"]) == ("success", "http", "add") and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff1Id1"], body["chargeStaff1JobDivision1"]) == ("202", "07")
    assert (body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"]) == ("201", "03")
    assert "chargeStaff2AccompanyFlag1" not in body and body["chargeStaff3Id1"] == "-999"


def test_add_two_person_row_with_accompany_and_after_write_mismatch(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add", accompany="true")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(add_routes(new_json=new_two_json(acc=True)))
    res, _, _ = run(tmp_path, kpk, [ADD_TWO])
    assert res["details"][0]["status"] == "success" and sent(kpk, REGIS)[0]["chargeStaff2AccompanyFlag1"] == "true"
    kpk = FakeKaipoke(add_routes(new_json=new_two_json(acc=True, staff2="203")))
    res, _, _ = run(tmp_path, kpk, [ADD_TWO])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("error", "add_may_have_registered") and "staff2" in d["message"]


def test_add_two_person_row_refuses_without_observation(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add", accompany=None)
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(add_routes(new_json=new_two_json()))
    res, rpa, _ = run(tmp_path, kpk, [ADD_TWO])
    assert REGIS not in paths(kpk) and len(rpa.calls) == 1
    assert "accompany_default_unobserved:new_row" in res["details"][0]["message"]


def test_add_two_person_same_staff_is_not_sent(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(add_routes())
    res, _, _ = run(tmp_path, kpk, [add_corr(staff2_to="高岡真由美")])
    assert res["details"][0]["message"] == "staff1_equals_staff2" and REGIS not in paths(kpk)


# -----------------------------------------------------------------------------
# D：2 名訪問の日の変更（足して消す）・E：区分の変更
# -----------------------------------------------------------------------------

def dc_two_routes(**over):
    after_add = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202")),
                           plan_row("5100", 6, "09:00 ～ 09:35", staff=("201", "202"))], token="c" * 40)
    after_del = page_html([plan_row("5100", 6, "09:00 ～ 09:35", staff=("201", "202"))], token="d" * 40)
    r = add_routes(after=after_add, new_json=ej2(accompany=False, day="6", est=("02", "01", "01")))
    r[ENTRY] = TWO_BEFORE
    r[SEARCH] = [TWO_BEFORE, TWO_BEFORE, after_add]  # はじめは足す前の確かめ
    r[EDIT] = [ej2()] + r[EDIT] + [ej2()]
    r.update({REL: REL_MULTI, CHK: {"result": False, "msg": []}, DELL: after_del})
    r.update(over)
    return r


def test_move_two_person_row_adds_two_then_deletes_two(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add", "two_staff_add_first")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(dc_two_routes())
    res, _, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert (d["status"], d["action"], d["engine"]) == ("success", "date_change", "http")
    p = paths(kpk)
    assert p.index(REGIS) < p.index(DELL) and p.count(REGIS) == 1 and p.count(DELL) == 1
    (add,) = sent(kpk, REGIS)
    assert (add["listDayStr"], add["chargeStaff2Id1"], add["chargeStaff2JobDivision1"]) == ("2026/12/06", "202", "07")
    (dele,) = sent(kpk, DELL)
    assert (dele["idMonthlyDetails"], dele["chargeStaff2Id1"]) == ("5001", "202")


def test_move_two_person_row_refuses_before_any_write_without_accompany_observation(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add", "two_staff_add_first", accompany=None)
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(dc_two_routes())
    res, rpa, _ = run(tmp_path, kpk, [MOVE_TWO])
    assert REGIS not in paths(kpk) and DELL not in paths(kpk) and EDIT not in paths(kpk)  # 窓も開かない
    assert len(rpa.calls) == 1 and "accompany_default_unobserved:new_row" in res["details"][0]["message"]


def test_move_three_person_row_is_rerouted_before_add(tmp_path, monkeypatch):
    """3 人の行は足す側が 3 人目を持てないので、F の旗があっても日の変更は RPA"""
    observe(monkeypatch, "two_staff_add", "two_staff_add_first", "three_staff")
    from tests.test_http_probe import FakeKaipoke
    r = dc_two_routes()
    r[EDIT] = [ej2(staff3="204")] + r[EDIT][1:]
    kpk = FakeKaipoke(r)
    res, rpa, _ = run(tmp_path, kpk, [MOVE_TWO])
    assert REGIS not in paths(kpk) and DELL not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: three_person_row")


# D を編集 1 回で（12/5 の O-D1：同じ明細の listDayStr だけ新しい日・daySelected は元の日・doDisplayHelper なし）

MOVED = page_html([plan_row("5003", 6, "09:00 ～ 09:35", staff=("201", "202"))], token="b" * 40)


def move1_routes(first=None, after=MOVED, after_json=None):
    r = edit_routes(before=TWO_BEFORE, first=first or ej2(), after=after,
                    after_json=after_json or ej2(day="6"))
    r[REL] = REL_MULTI  # 2 名訪問の行は「ほかの職員の予定も消えます」の確認（画面は OK で進む）
    return r


def test_move_two_person_row_by_one_edit_keeps_staff_and_accompany(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(move1_routes())
    res, rpa, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert (d["status"], d["action"], d["engine"]) == ("success", "date_change", "http") and not rpa.calls
    p = paths(kpk)
    assert p.count(REGIS) == 1 and DELL not in p and CHK not in p and p.count(DH) == 1
    assert p.index(DH) < p.index(REL) < p.index(VALIDATE) < p.index(REGIS)  # 画面（O-D2）の順
    (rel,) = sent(kpk, REL)
    assert rel == {"idMonthlyDetails": "5001", "daySelected": "5"}
    (body,) = sent(kpk, REGIS)
    assert (body["listDayStr"], body["daySelected"], body["idMonthlyDetails"]) == ("2026/12/06", "5", "5001")
    assert (body["chargeStaff1Id1"], body["chargeStaff2Id1"], body["chargeStaff2JobDivision1"],
            body["chargeStaff2AccompanyFlag1"]) == ("201", "202", "07", "true")
    (dh,) = sent(kpk, DH)
    assert dh == body  # 新しい日を選んだときの doDisplayHelper は登録と同じ本文（O-D2）


def test_move_two_person_row_by_one_edit_accompany_lost_after_write_is_unknown(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(move1_routes(after_json=ej2(day="6", accompany=False)))
    res, _, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert d["status"] == "error" and "staff_fields_changed_after_write:chargeStaff2AccompanyFlag" in d["message"]


def test_move_two_person_row_by_one_edit_old_row_remains_is_unknown(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    both = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202")),
                      plan_row("5003", 6, "09:00 ～ 09:35", staff=("201", "202"))], token="b" * 40)
    kpk = FakeKaipoke(move1_routes(after=both))
    res, _, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert d["status"] == "error" and "old_row_remains" in d["message"]


def test_move_two_person_row_new_day_already_has_row_is_not_sent(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    r = move1_routes()
    r[ENTRY] = r[SEARCH] = page_html([plan_row("5001", 5, "09:00 ～ 09:35", staff=("201", "202")),
                                      plan_row("5003", 6, "09:00 ～ 09:35", staff=("201", "202"))])
    kpk = FakeKaipoke(r)
    res, _, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert (d["status"], d["reason"]) == ("failed", "new_date_row_exists") and REGIS not in paths(kpk)


@pytest.mark.parametrize("rel, why", [
    ({"result": 0, "message": ""}, "multi:0"), ({"result": 2, "message": "x"}, "multi:2"),
    ({"message": "x"}, "multi:"), ({"result": 1, "message": "x"}, "multi:msg_mismatch"),
])
def test_move_two_person_row_relation_check_other_than_1_is_rerouted_before_write(tmp_path, monkeypatch, rel, why):
    """2 名訪問の行で観察した ajaxCheckHasRelationHelpers の返りは result 1（文は消すときと同じ確認）だけ。
    ほかは何も書かずに RPA"""
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    r = move1_routes()
    r[REL] = rel
    kpk = FakeKaipoke(r)
    res, rpa, _ = run(tmp_path, kpk, [MOVE_TWO])
    assert REGIS not in paths(kpk) and VALIDATE not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"] == f"rerouted_to_rpa: has_relation_helpers_unexpected:{why}"


def _dh_variant(kind):
    """move1_routes() の doDisplayHelper の返りを、見ていない形に替える"""
    base = move1_routes()[DH]

    def f(data):
        j = base(data)
        m = j["monthly"]
        if kind == "error":
            return {"error": "1", "msg": ["x"], "monthly": m}
        if kind == "no_rows":
            m["lsActDateDto"] = []
        elif kind == "two_rows":
            m["lsActDateDto"] = m["lsActDateDto"] * 2
        elif kind == "staff2_missing":
            m["lsActDateDto"][0]["listCareHelper"] = [h for h in m["lsActDateDto"][0]["listCareHelper"]
                                                       if h["value"] != "202"]
        return j
    return f


@pytest.mark.parametrize("kind, want", [
    ("error", "display_helper_error"), ("no_rows", "display_helper_no_rows"),
    ("two_rows", "display_helper_rows_not_one"), ("staff2_missing", "staff_not_in_doDisplayHelper"),
])
def test_move_two_person_row_display_helper_unexpected_stops_before_write(tmp_path, monkeypatch, kind, want):
    """新しい日の doDisplayHelper が見ていない返り（error が 0 でない・0 行・2 行・担当が候補に無い）なら、
    関係の確認・validate・登録を送らずに失敗で止める（RPA へも回さない）"""
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    r = move1_routes()
    r[DH] = _dh_variant(kind)
    kpk = FakeKaipoke(r)
    res, rpa, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("failed", "http") and d["message"].startswith(want) and not rpa.calls
    assert d["reason"] == ("staff_not_found" if kind == "staff2_missing" else "add_failed_nothing_deleted")
    p = paths(kpk)
    assert p.count(DH) == 1 and REL not in p and VALIDATE not in p and REGIS not in p


@pytest.mark.parametrize("change, want", [
    ({"insuranceDivision": "01"}, "after_move_mismatch:insurance"),
    ({"estimationDtoList": "02"}, "after_move_mismatch:estimates"),
])
def test_move_two_person_row_after_write_insurance_or_estimates_differ_is_unknown(tmp_path, monkeypatch, change,
                                                                                    want):
    """送った後の窓の保険（医療 88）と区分（estimationSelected）も元と同じかを確かめる"""
    observe(monkeypatch, "two_staff_move")
    from tests.test_http_probe import FakeKaipoke
    after_json = ej2(day="6")
    if "insuranceDivision" in change:
        after_json["result"]["insuranceDivision"] = change["insuranceDivision"]
    else:
        after_json["result"]["estimationDtoList"][0]["estimationSelected"] = change["estimationDtoList"]
    kpk = FakeKaipoke(move1_routes(after_json=after_json))
    res, _, _ = run(tmp_path, kpk, [MOVE_TWO])
    d = res["details"][0]
    assert d["status"] == "error" and want in d["message"]


def test_move_two_person_row_with_service_type_change_is_not_one_edit(monkeypatch):
    """サービス内容が替わる日の変更は編集 1 回（窓の区分のまま）で送らない"""
    observe(monkeypatch, "two_staff_move")
    same = MOVE_TWO.__class__(**{**MOVE_TWO.__dict__, "service_type_from": MOVE_TWO.service_type})
    other = MOVE_TWO.__class__(**{**MOVE_TWO.__dict__, "service_type_from": "精神基本療養費Ⅰ・准看"})
    assert kap._only_day_moves(MOVE_TWO) and kap._only_day_moves(same)
    assert not kap._only_day_moves(other)
    assert kap.route(other) is None


def test_move_three_person_row_by_one_edit_is_rerouted(tmp_path, monkeypatch):
    """3 人の行で日を替える形は観察していない（O-F1 の対象なし）。窓で分かったら何も書かずに RPA"""
    observe(monkeypatch, "two_staff_move", "three_staff")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(move1_routes(first=ej2(staff3="204")))
    res, rpa, _ = run(tmp_path, kpk, [MOVE_TWO])
    assert REGIS not in paths(kpk) and REL not in paths(kpk) and len(rpa.calls) == 1
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: three_person_row")


def test_move_two_person_row_with_time_change_needs_add_and_delete_observation(monkeypatch):
    """日のほかも替える日の変更は編集 1 回の対象外（足して消す＝two_staff_add の観察が要る）"""
    observe(monkeypatch, "two_staff_move")
    assert kap.route(MOVE_TWO) == ("apply_date_change", ("apply_date_change", "apply_two_staff_add"))
    for c in (two_corr(action="date_change", date_to="6", start_time_to="09:10", end_time_to="09:45"),
              two_corr(action="date_change", date_to="6", staff2_to="宇田川優莉")):
        assert kap.route(c) is None


def test_grade_change_two_person_row_deletes_then_adds_two(tmp_path, monkeypatch):
    observe(monkeypatch, "two_staff_add")
    from tests.test_http_probe import FakeKaipoke
    new_row = page_html([plan_row("5200", 5, "09:00 ～ 09:35", staff=("201", "202"))], token="e" * 40)
    r = add_routes(after=new_row, new_json=ej2(accompany=False, est=("02", "01", "03")))
    empty = page_html([], token="d" * 40)
    r[ENTRY] = TWO_BEFORE
    r[SEARCH] = [TWO_BEFORE, empty, empty]
    r[EDIT] = [ej2(est=("02", "01", "01"))] + r[EDIT]
    r.update({REL: REL_MULTI, CHK: {"result": False, "msg": []}, DELL: empty})
    kpk = FakeKaipoke(r)
    res, _, _ = run(tmp_path, kpk, [GRADE_TWO])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http")
    p = paths(kpk)
    assert p.index(DELL) < p.index(REGIS)
    (body,) = sent(kpk, REGIS)
    assert (body["inPopupEstimate3"], body["chargeStaff2Id1"]) == ("03", "202")


# -----------------------------------------------------------------------------
# F：3 人の行（職員 3 は窓の値のまま）
# -----------------------------------------------------------------------------

def test_three_person_row_edit_keeps_staff3(tmp_path, monkeypatch):
    observe(monkeypatch, "three_staff")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(staff3="204"), after_time="09:10 ～ 09:45",
                                 after_json=ej2(staff3="204", start=(9, 1, 0), end=(9, 4, 5))))
    res, rpa, _ = run(tmp_path, kpk, [two_corr(start_time_to="09:10", end_time_to="09:45")])
    assert res["details"][0]["status"] == "success" and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert (body["chargeStaff3Id1"], body["chargeStaff3JobDivision1"]) == ("204", "03")


def test_three_person_row_staff3_changed_after_write_is_unknown(tmp_path, monkeypatch):
    observe(monkeypatch, "three_staff")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(staff3="204"), after_time="09:10 ～ 09:45",
                                 after_json=ej2(start=(9, 1, 0), end=(9, 4, 5))))
    res, _, _ = run(tmp_path, kpk, [two_corr(start_time_to="09:10", end_time_to="09:45")])
    d = res["details"][0]
    assert d["status"] == "error" and "chargeStaff3Id" in d["message"]


def test_three_person_row_flag_rpa_still_reroutes(tmp_path, monkeypatch):
    observe(monkeypatch, "three_staff")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(two_routes(first=ej2(staff3="204")))
    engines = {op: "http" for op in ks.APPLY_ENGINE_OPS if op != "apply_three_staff"}
    from tests.test_kaipoke_apply import FakeConn, FakeSession, Recorder, write_sheet
    res = kap.apply_with_engine(Recorder(), correction_sheet=write_sheet(tmp_path, [two_corr(
        start_time_to="09:10", end_time_to="09:45")]), month="2026-12", headless=True, dry_run=False,
        log=lambda *_: None, engines=engines, session=FakeSession(FakeConn(kpk)), sleep=lambda s: None)
    assert REGIS not in paths(kpk) and res["details"][0]["message"].startswith("rerouted_to_rpa: three_person_row")


def test_three_person_row_delete(tmp_path, monkeypatch):
    observe(monkeypatch, "three_staff")
    from tests.test_http_probe import FakeKaipoke
    routes = dict(del_routes(), **{ENTRY: TWO_BEFORE, SEARCH: [TWO_BEFORE], EDIT: [ej2(staff3="204")],
                                   REL: REL_MULTI})
    kpk = FakeKaipoke(routes)
    res, _, _ = run(tmp_path, kpk, [two_corr(action="delete")])
    assert res["details"][0]["status"] == "success" and sent(kpk, DELL)[0]["chargeStaff3Id1"] == "204"


# -----------------------------------------------------------------------------
# G：介護保険の削除
# -----------------------------------------------------------------------------

def care_json():
    j = ej()
    j["result"]["insuranceDivision"] = "01"
    return j


def test_care_insurance_delete(tmp_path, monkeypatch):
    observe(monkeypatch, "care_insurance")
    from tests.test_http_probe import FakeKaipoke
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35", ins="01")])
    kpk = FakeKaipoke(dict(del_routes(), **{ENTRY: before, SEARCH: [before], EDIT: [care_json()]}))
    res, rpa, _ = run(tmp_path, kpk, [CARE_DEL])
    d = res["details"][0]
    assert (d["status"], d["engine"], d["business_type"]) == ("success", "http", "介護保険") and not rpa.calls
    (body,) = sent(kpk, DELL)
    assert (body["inPopupInsuranceDivision"], body["insuranceDivOff"]) == ("01", "01")


def test_care_insurance_delete_on_medical_window_is_not_sent(tmp_path, monkeypatch):
    """一覧は介護なのに窓が医療（取り違え）なら送らない"""
    observe(monkeypatch, "care_insurance")
    from tests.test_http_probe import FakeKaipoke
    before = page_html([plan_row("5001", 5, "09:00 ～ 09:35", ins="01")])
    kpk = FakeKaipoke(dict(del_routes(), **{ENTRY: before, SEARCH: [before], EDIT: [ej()]}))
    res, _, _ = run(tmp_path, kpk, [CARE_DEL])
    assert res["details"][0]["message"] == "dialog_mismatch" and DELL not in paths(kpk)


def test_medical_delete_does_not_accept_care_window(tmp_path, monkeypatch):
    """医療の行の削除は、G の旗があっても介護の窓を通さない（今のまま）"""
    observe(monkeypatch, "care_insurance")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(dict(del_routes(), **{EDIT: [care_json()]}))
    res, rpa, _ = run(tmp_path, kpk, [corr(action="delete")])
    assert DELL not in paths(kpk) and res["details"][0]["message"].startswith("rerouted_to_rpa: insurance_not_supported")


# -----------------------------------------------------------------------------
# H：精神の 30 分ちょうど
# -----------------------------------------------------------------------------

PSY_NEW = ej(start=(10, 0, 0), end=(10, 3, 0), staff1="202", job="07", day="6", est=("02", "01", "01"))
PSY_AFTER = page_html([plan_row("5001", 5, "09:00 ～ 09:35"), plan_row("5100", 6, "10:00 ～ 10:30", staff=("202",))],
                      token="c" * 40)


def psy_routes(div="01"):
    nj = __import__("copy").deepcopy(PSY_NEW)
    if div is not None:
        nj["result"]["selectedEstimationTimeDivision"] = div
    return add_routes(after=PSY_AFTER, new_json=nj)


def test_psychiatric_30min_add_sends_decided_division(tmp_path, monkeypatch):
    observe(monkeypatch, "psychiatric_30min", psy_div="01")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(psy_routes())
    res, rpa, _ = run(tmp_path, kpk, [PSY_ADD])
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls
    (body,) = sent(kpk, REGIS)
    assert body["inPopupEstimationTimeDivision"] == "01" and len(body) == 51


def test_psychiatric_30min_add_after_write_division_differs_is_unknown(tmp_path, monkeypatch):
    observe(monkeypatch, "psychiatric_30min", psy_div="01")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(psy_routes(div="02"))
    res, _, _ = run(tmp_path, kpk, [PSY_ADD])
    d = res["details"][0]
    assert d["status"] == "error" and "psychiatric_division_after_write:02" in d["message"]


def test_psychiatric_30min_add_window_value_differs_from_decision_is_not_sent(tmp_path, monkeypatch):
    """決めた値（02）と窓が組む値（既定の 01）が違えば、値を推し量らずに送らない"""
    observe(monkeypatch, "psychiatric_30min", psy_div="02")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(psy_routes())
    res, _, _ = run(tmp_path, kpk, [PSY_ADD])
    d = res["details"][0]
    assert (d["status"], d["message"]) == ("failed", "psychiatric_division_mismatch:01") and REGIS not in paths(kpk)


def test_psychiatric_30min_edit_crossing_boundary_is_sent_with_flag(tmp_path, monkeypatch):
    """時刻の変更で 30 分ちょうどになる（窓を開いて分かる）。H の旗があれば送り、送った後の区分も確かめる"""
    observe(monkeypatch, "psychiatric_30min", psy_div="01")
    from tests.test_http_probe import FakeKaipoke
    after_json = ej(start=(9, 0, 0), end=(9, 3, 0), est=("02", "01", "01"))
    after_json["result"]["selectedEstimationTimeDivision"] = "01"
    r = edit_routes(first=ej(est=("02", "01", "01")),
                    after=page_html([plan_row("5002", 5, "09:00 ～ 09:30")], token="b" * 40), after_json=after_json)
    kpk = FakeKaipoke(r)
    res, rpa, _ = run(tmp_path, kpk, [corr(start_time_to="09:00", end_time_to="09:30")])
    assert res["details"][0]["status"] == "success" and not rpa.calls
    assert sent(kpk, REGIS)[0]["inPopupEstimationTimeDivision"] == "01"


def test_psychiatric_30min_edit_without_flag_is_rerouted_like_before(tmp_path, monkeypatch):
    observe(monkeypatch, "psychiatric_30min", psy_div="01")
    from tests.test_http_probe import FakeKaipoke
    kpk = FakeKaipoke(edit_routes(first=ej(est=("02", "01", "01"))))
    engines = {op: "http" for op in ks.APPLY_ENGINE_OPS if op != "apply_psychiatric_30min"}
    from tests.test_kaipoke_apply import FakeConn, FakeSession, Recorder, write_sheet
    res = kap.apply_with_engine(Recorder(), correction_sheet=write_sheet(tmp_path, [corr(
        start_time_to="09:00", end_time_to="09:30")]), month="2026-12", headless=True, dry_run=False,
        log=lambda *_: None, engines=engines, session=FakeSession(FakeConn(kpk)), sleep=lambda s: None)
    assert REGIS not in paths(kpk)
    assert res["details"][0]["message"].startswith("rerouted_to_rpa: body_changed_outside_edit")


# -----------------------------------------------------------------------------
# 1 件の失敗で残りが飛ばない（直接の送信）
# -----------------------------------------------------------------------------

def test_failed_row_does_not_stop_the_rest(tmp_path):
    """送る前の失敗（failed）は 1 行だけ。同じ利用者の次の行も、ほかの方も送る（今までどおり）"""
    from tests.test_http_probe import FakeKaipoke
    from tests.test_kaipoke_apply import staff_edit
    r = edit_routes()
    r[VALIDATE] = [{"msg": ["NG"]}, {"msg": []}]
    kpk = FakeKaipoke(r)
    cs = [staff_edit(), staff_edit(staff1_to="知らない人", date_from="5")]
    res, _, _ = run(tmp_path, kpk, cs)
    assert [x["status"] for x in res["details"]] == ["failed", "failed"]
