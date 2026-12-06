# -*- coding: utf-8 -*-
"""12/5 の読むだけの観察で記録した窓の返りから本文を組み、画面が送った「登録する」の本文と比べる（通信なし）

記録: docs/observations/2026-12-05/（token・患者様の欄は伏せてある。職員・利用者は内部 ID だけ）
設計: CareFlow02 docs/plans/kaipoke-rpa-remaining-http-design-2026-12-05.md §8

  O-A1 → O-A2：1 人の行の窓（chargeStaff2Id の鍵が無い）で 2 人目を足す。編集の本文 48 項目
  O-C1：追加の窓で 2 名の行。本文 50 項目（同行の印は未チェックで本文に出ない）
  O-H1：追加の窓で精神の 30 分ちょうど。本文 51 項目（inPopupEstimationTimeDivision=01）
  O-H2：35 分の行を 30 分に替える編集。本文 49 項目
  O-B1：2 名訪問の行から 2 人目を外す編集。本文 48 項目（O-B1b：印を付けた窓なら 49 項目）
  O-D1a：2 名訪問の行の日だけを替える編集 1 回。本文 48 項目（記録は doDisplayHelper なし）
  O-D2（12/6・docs/observations/2026-12-06/）：画面で日を替えて登録まで通した。新しい日を選んだときの
        doDisplayHelper の本文は登録と同じ 48 項目 → ajaxCheckHasRelationHelpers → validate → 登録

部品の流れ（edit_op・add_op）を作り物の通信で dry_run まで通し、validateMonthlyService に送った本文を、
記録の登録の本文と項目の名前・順・値で比べる。職員の候補は試験の作り物（HELPERS）に替え、記録の職員 ID
4592005（既定 07）を 202（高岡・07）、4465191（既定 03）を 201（熊澤・03）に、O-B1・O-D1 の
4501921 を 201、4706128 を 202 に読み替える（職種は窓の値のまま送るので記録と同じ値になる）。

    python -m pytest tests/test_kaipoke_apply_observed_bodies.py -q
"""

import copy
import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
from tests.test_http_probe import FakeKaipoke  # noqa: E402
from tests.test_kaipoke_apply import (  # noqa: E402,F401
    BEFORE, CHANGE_EST, CLEAR, DH, HELPERS, INIT, INSURANCE, POPULATE, REGIS, REL, SEARCH, ENTRY, VALIDATE, _env,
    add_corr, corr, edit_routes, plan_row, run)
from tests.test_kaipoke_actual import page_html  # noqa: E402

OBS = Path(__file__).parent.parent / "docs" / "observations" / "2026-12-05"
STAFF_MAP = {"4592005": 202, "4465191": 201,   # 記録の職員 ID → 試験の職員（職種の既定が同じ人）
             "4501921": 201, "4706128": 202}  # O-B1・O-D1（職種は窓の値のまま送る）
STAFF_FIELDS = ("chargeStaff1Id1", "chargeStaff2Id1", "chargeStaff3Id1")
# 試験の作り物で値が変わる欄（token・利用者 ID・職員 ID）。ほかは記録と同じ値であること
VARIES = {"tokenValue", "inPopupUserInternalId", "userId"}
PSY = "精神基本療養費Ⅰ・准看"  # 区分 02・01・03（記録と同じ）


def entries(name):
    return json.loads((OBS / name).read_text(encoding="utf-8"))["entries"]


def responses(es, endpoint):
    return [e["response"]["json"] for e in es
            if e["decision"] == "response" and e.get("path", "").rstrip("/").endswith("/" + endpoint)
            and "json" in e["response"]]


def registered(es):
    (form,) = [e["body"]["form"] for e in es
               if e["decision"] != "response" and e.get("path", "").endswith("/regisMonthlyShiftsFromPopup/")]
    return [tuple(p) for p in form]


def adapt(j):
    """職員の候補を HELPERS に、記録の職員 ID を試験の職員に替える（ほかの値は記録のまま）"""
    j = copy.deepcopy(j)
    for dto in (j.get("monthly") or {}).get("lsActDateDto") or []:
        dto["listCareHelper"] = HELPERS
        for k in (1, 2, 3):
            v = dto.get(f"chargeStaff{k}Id")
            if v is not None and str(v) in STAFF_MAP:
                dto[f"chargeStaff{k}Id"] = STAFF_MAP[str(v)]
    return j


def validated_pairs(kpk):
    (data,) = [c[2] for c in kpk.calls if c[1] == VALIDATE]
    return parse_qsl(data or "", keep_blank_values=True)


def assert_same_as_recorded(got, recorded):
    """項目の名前・順（数も）が同じで、値も同じ（作り物で変わる欄を除く。職員 ID は読み替えた値）"""
    assert [k for k, _ in got] == [k for k, _ in recorded]
    for (k, v), (_, rv) in zip(got, recorded):
        if k in STAFF_FIELDS:
            assert v == (rv if rv == "-999" else str(STAFF_MAP[rv])), k
        elif k not in VARIES:
            assert v == rv, k


def test_recorded_window_has_no_staff2_keys():
    """O-A1 の前提：1 人の行の窓は chargeStaff2Id の鍵が無く、同行の印（false）の鍵だけがある"""
    (j,) = responses(entries("O-A1_single_row_doEditPopup.json"), "doEditPopup")
    d0 = j["monthly"]["lsActDateDto"][0]
    assert "chargeStaff2Id" not in d0 and "chargeStaff2JobDivision" not in d0
    assert d0["chargeStaff2AccompanyFlag"] is False


def test_edit_add_staff2_body_matches_recorded_48_fields(tmp_path, monkeypatch):
    """A（O-A1 の窓 → O-A2 の本文）：2 人目を足す編集。印は未チェックのまま送らない"""
    monkeypatch.setitem(kap.HTTP_OBSERVED, "two_staff_change", True)
    es = entries("O-A2_single_row_select_staff2_register_blocked.json")
    (j,) = responses(entries("O-A1_single_row_doEditPopup.json"), "doEditPopup")
    before = page_html([plan_row("808503171", 28, "09:30 ～ 10:05", staff=("202",))])
    kpk = FakeKaipoke(edit_routes(first=adapt(j), before=before))
    c = corr(date_from="28", date_to="28", start_time_from="09:30", start_time_to="09:30", end_time_from="10:05",
             end_time_to="10:05", staff1_from="高岡真由美", staff1_to="高岡真由美", staff2_from="",
             staff2_to="熊澤妙子")
    res, rpa, _ = run(tmp_path, kpk, [c], dry_run=True)
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls, d
    assert REGIS not in [x[1] for x in kpk.calls]
    got = validated_pairs(kpk)
    assert len(got) == 48
    assert_same_as_recorded(got, registered(es))


def _add_routes(es):
    j0, = responses(es, "doInitPopup")
    dh, = responses(es, "doDisplayHelper")
    return {
        ENTRY: BEFORE, SEARCH: [BEFORE],
        INIT: j0,
        INSURANCE: responses(es, "populateInsurance")[0],
        CLEAR: responses(es, "doClearHelper")[0],
        CHANGE_EST: responses(es, "changeEstimation"),
        POPULATE: responses(es, "populateEstimationEndTime")[-1],
        DH: adapt(dh),
        VALIDATE: {"msg": [], "focus": []},
    }


@pytest.mark.parametrize("name, day, end, staff2, n", [
    ("O-C1_add_two_staff_register_blocked.json", "30", "10:05", "熊澤妙子", 50),
    ("O-H1_add_30min_psychiatric_register_blocked.json", "31", "10:00", "", 51),
])
def test_add_body_matches_recorded(tmp_path, monkeypatch, name, day, end, staff2, n):
    """C（2 名の行の追加・50 項目）と H（精神の 30 分ちょうど・51 項目）。追加の窓の流れは記録の返りのまま"""
    monkeypatch.setitem(kap.HTTP_OBSERVED, "two_staff_add", True)
    monkeypatch.setitem(kap.HTTP_OBSERVED, "psychiatric_30min", True)
    monkeypatch.setattr(kap, "PSYCHIATRIC_30MIN_DIVISION", "01")
    es = entries(name)
    kpk = FakeKaipoke(_add_routes(es))
    c = add_corr(date_to=day, start_time_to="09:30", end_time_to=end, staff1_to="高岡真由美", staff2_to=staff2,
                 service_type=PSY)
    res, rpa, _ = run(tmp_path, kpk, [c], dry_run=True)
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls, d
    got = validated_pairs(kpk)
    assert len(got) == n
    assert_same_as_recorded(got, registered(es))


def test_edit_to_30min_psychiatric_body_matches_recorded_49_fields(tmp_path, monkeypatch):
    """O-H2：35 分の行を 30 分に替える編集。区分の欄（01）が付いて 49 項目"""
    monkeypatch.setitem(kap.HTTP_OBSERVED, "psychiatric_30min", True)
    monkeypatch.setattr(kap, "PSYCHIATRIC_30MIN_DIVISION", "01")
    es = entries("O-H2_35min_row_to_30min_register_blocked.json")
    (j,) = responses(es, "doEditPopup")
    (dh,) = responses(es, "doDisplayHelper")
    before = page_html([plan_row("808503171", 28, "09:30 ～ 10:05", staff=("202",))])
    r = edit_routes(first=adapt(j), before=before)
    r[DH] = adapt(dh)
    kpk = FakeKaipoke(r)
    c = corr(date_from="28", date_to="28", start_time_from="09:30", start_time_to="09:30", end_time_from="10:05",
             end_time_to="10:00", staff1_from="高岡真由美", staff1_to="高岡真由美", service_type=PSY)
    res, rpa, _ = run(tmp_path, kpk, [c], dry_run=True)
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls, d
    got = validated_pairs(kpk)
    assert len(got) == 49 and dict(got)["inPopupEstimationTimeDivision"] == "01"
    assert_same_as_recorded(got, registered(es))


TWO_ROW = page_html([plan_row("815194616", 8, "11:00 ～ 11:35", staff=("201", "202"))])
TWO_KW = dict(date_from="8", start_time_from="11:00", start_time_to="11:00", end_time_from="11:35",
              end_time_to="11:35", staff1_from="熊澤妙子", staff1_to="熊澤妙子", staff2_from="高岡真由美",
              service_type="精神基本療養費Ⅰ・正看")


@pytest.mark.parametrize("name, ticked, n", [
    ("O-B1_two_staff_row_clear_staff2_register_blocked.json", False, 48),
    # O-B1b：画面の上だけで印を付けてから外した。窓の返りは印なしなので、窓の印を付けた形にして比べる
    ("O-B1b_accompany_ticked_then_clear_staff2_register_blocked.json", True, 49),
])
def test_edit_remove_staff2_body_matches_recorded(tmp_path, monkeypatch, name, ticked, n):
    """B（O-B1）：2 人目を外す編集。職員 2・職種 2 を -999、印は窓の値のまま（edit_remove="keep"）"""
    monkeypatch.setitem(kap.HTTP_OBSERVED, "two_staff_change", True)
    es = entries(name)
    (j,) = responses(es, "doEditPopup")
    j = adapt(j)
    d0 = j["monthly"]["lsActDateDto"][0]
    assert "chargeStaff2Id" in d0 and "chargeStaff2JobDivision" in d0  # 2 名訪問の行の窓には鍵がある
    if ticked:
        d0["chargeStaff2AccompanyFlag"] = True
    r = edit_routes(first=j, before=TWO_ROW)
    kpk = FakeKaipoke(r)
    c = corr(date_to="8", staff2_to="", **TWO_KW)
    res, rpa, _ = run(tmp_path, kpk, [c], dry_run=True)
    d = res["details"][0]
    if ticked:
        # 印の付いた 2 人目を外した後の印は T-B で確かめるまで分からない。validate の前に RPA へ回す
        assert VALIDATE not in [x[1] for x in kpk.calls] and len(rpa.calls) == 1
        assert d["message"].startswith("rerouted_to_rpa: accompany_true_remove_unverified"), d
        return
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls, d
    got = validated_pairs(kpk)
    assert len(got) == n and dict(got)["chargeStaff2Id1"] == "-999"
    assert_same_as_recorded(got, registered(es))


def test_move_two_person_row_one_edit_body_matches_recorded_48_fields(tmp_path, monkeypatch):
    """D（O-D1a）：日だけを替える編集 1 回。本文は記録の登録と同じ。doDisplayHelper（O-D2 で分かった）は
    ajaxCheckHasRelationHelpers（元の日）の前"""
    monkeypatch.setitem(kap.HTTP_OBSERVED, "two_staff_move", True)
    es = entries("O-D1a_date_change_no_helper_register_blocked.json")
    (j,) = responses(es, "doEditPopup")
    (rel,) = responses(es, "ajaxCheckHasRelationHelpers")
    # 記録の確認の文は伏せてある（<ja:58>）。同じ O-D1 の ui_state_b1_d1.json に残る 58 字の文に戻す
    shown = json.loads((OBS / "ui_state_b1_d1.json").read_text(encoding="utf-8"))["O-D1"]["ajaxCheckHasRelationHelpers"]
    assert rel == {"result": 1, "message": f"<ja:{len(shown['message'])}>"} and shown["result"] == 1
    r = edit_routes(first=adapt(j), before=TWO_ROW)
    r[REL] = dict(rel, message=shown["message"])
    kpk = FakeKaipoke(r)
    c = corr(action="date_change", date_to="9", staff2_to="高岡真由美", **TWO_KW)
    res, rpa, _ = run(tmp_path, kpk, [c], dry_run=True)
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls, d
    p = [x[1] for x in kpk.calls]
    assert REGIS not in p and p.index(DH) < p.index(REL) < p.index(VALIDATE)
    rec_rel = [e["body"]["form"] for e in es if e["decision"] != "response"
               and e.get("path", "").endswith("/ajaxCheckHasRelationHelpers/")][0]
    (sent_rel,) = [parse_qsl(x[2], keep_blank_values=True) for x in kpk.calls if x[1] == REL]
    assert sent_rel == [tuple(q) for q in rec_rel]
    got = validated_pairs(kpk)
    assert len(got) == 48 and dict(got)["listDayStr"] == "2026/12/09" and dict(got)["daySelected"] == "8"
    assert_same_as_recorded(got, registered(es))


OBS2 = OBS.parent / "2026-12-06"


def test_move_two_person_row_matches_screen_o_d2_with_display_helper(tmp_path, monkeypatch):
    """D（O-D2）：画面が通した日の変更（12/30 → 12/31）と同じ順・同じ本文で送る。
    doEditPopup → doDisplayHelper（新しい日の本文＝登録と同じ 48 項目）→ ajaxCheckHasRelationHelpers（元の日）
    → validate。12/6 の T-D は doDisplayHelper を飛ばし、登録は通っても何も変わらなかった"""
    monkeypatch.setitem(kap.HTTP_OBSERVED, "two_staff_move", True)
    es = json.loads((OBS2 / "O-D2_two_staff_date_change_screen.json").read_text(encoding="utf-8"))["events"]
    i0 = [i for i, e in enumerate(es) if e["decision"] == "passive" and e["path"].endswith("/doEditPopup/")][0]
    i1 = [i for i, e in enumerate(es) if e["decision"] == "passive"
          and e["path"].endswith("/regisMonthlyShiftsFromPopup/") and i > i0][0]
    move = es[i0:i1 + 2]  # 日の変更の 1 回分（窓を開いてから登録の返りまで）
    sends = [e for e in move if e["decision"] == "passive"]
    assert [e["path"].rstrip("/").rsplit("/", 1)[1] for e in sends] == [
        "doEditPopup", "doDisplayHelper", "ajaxCheckHasRelationHelpers", "validateMonthlyService",
        "regisMonthlyShiftsFromPopup"]
    rec = {e["path"].rstrip("/").rsplit("/", 1)[1]: [tuple(p) for p in e["body"]["form"]] for e in sends}
    assert rec["doDisplayHelper"] == rec["validateMonthlyService"] == rec["regisMonthlyShiftsFromPopup"]
    (j,) = responses(move, "doEditPopup")
    (dh,) = responses(move, "doDisplayHelper")
    (rel,) = responses(move, "ajaxCheckHasRelationHelpers")
    # 記録の確認の文は伏せてある（<ja:59>）。O-D1 の 58 字の文（「8 日の…」）の日を 30 に替えた文と同じ長さ
    shown = json.loads((OBS / "ui_state_b1_d1.json").read_text(encoding="utf-8"))["O-D1"]["ajaxCheckHasRelationHelpers"]
    msg = shown["message"].replace("8 日", "30 日", 1)
    assert rel == {"result": 1, "message": f"<ja:{len(msg)}>"}
    r = edit_routes(first=adapt(j), before=page_html([plan_row("822782768", 30, "09:30 ～ 10:05",
                                                               staff=("202", "201"))]))
    r[DH] = adapt(dh)
    r[REL] = dict(rel, message=msg)
    kpk = FakeKaipoke(r)
    c = corr(action="date_change", date_from="30", date_to="31", start_time_from="09:30", start_time_to="09:30",
             end_time_from="10:05", end_time_to="10:05", staff1_from="高岡真由美", staff1_to="高岡真由美",
             staff2_from="熊澤妙子", staff2_to="熊澤妙子", service_type=PSY)
    res, rpa, _ = run(tmp_path, kpk, [c], dry_run=True)
    d = res["details"][0]
    assert (d["status"], d["engine"]) == ("success", "http") and not rpa.calls, d
    p = [x[1] for x in kpk.calls]
    assert REGIS not in p and p.index(DH) < p.index(REL) < p.index(VALIDATE)
    (sent_dh,) = [parse_qsl(x[2], keep_blank_values=True) for x in kpk.calls if x[1] == DH]
    (sent_rel,) = [parse_qsl(x[2], keep_blank_values=True) for x in kpk.calls if x[1] == REL]
    assert sent_rel == rec["ajaxCheckHasRelationHelpers"] == [("idMonthlyDetails", "822782768"), ("daySelected", "30")]
    got = validated_pairs(kpk)
    assert len(got) == 48 and sent_dh == got
    assert (dict(got)["listDayStr"], dict(got)["daySelected"]) == ("2026/12/31", "30")
    assert_same_as_recorded(sent_dh, rec["doDisplayHelper"])
    assert_same_as_recorded(got, rec["regisMonthlyShiftsFromPopup"])
