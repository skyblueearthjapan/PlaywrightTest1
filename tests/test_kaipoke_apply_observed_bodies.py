# -*- coding: utf-8 -*-
"""12/5 の読むだけの観察で記録した窓の返りから本文を組み、画面が送った「登録する」の本文と比べる（通信なし）

記録: docs/observations/2026-12-05/（token・患者様の欄は伏せてある。職員・利用者は内部 ID だけ）
設計: CareFlow02 docs/plans/kaipoke-rpa-remaining-http-design-2026-12-05.md §8

  O-A1 → O-A2：1 人の行の窓（chargeStaff2Id の鍵が無い）で 2 人目を足す。編集の本文 48 項目
  O-C1：追加の窓で 2 名の行。本文 50 項目（同行の印は未チェックで本文に出ない）
  O-H1：追加の窓で精神の 30 分ちょうど。本文 51 項目（inPopupEstimationTimeDivision=01）
  O-H2：35 分の行を 30 分に替える編集。本文 49 項目

部品の流れ（edit_op・add_op）を作り物の通信で dry_run まで通し、validateMonthlyService に送った本文を、
記録の登録の本文と項目の名前・順・値で比べる。職員の候補は試験の作り物（HELPERS）に替え、記録の職員 ID
4592005（既定 07）を 202（高岡・07）、4465191（既定 03）を 201（熊澤・03）に読み替える。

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
    BEFORE, CHANGE_EST, CLEAR, DH, HELPERS, INIT, INSURANCE, POPULATE, REGIS, SEARCH, ENTRY, VALIDATE, _env,
    add_corr, corr, edit_routes, plan_row, run)
from tests.test_kaipoke_actual import page_html  # noqa: E402

OBS = Path(__file__).parent.parent / "docs" / "observations" / "2026-12-05"
STAFF_MAP = {"4592005": 202, "4465191": 201}  # 記録の職員 ID → 試験の職員（職種の既定が同じ人）
WANT_STAFF = {"chargeStaff1Id1": "202", "chargeStaff2Id1": "201"}
# 試験の作り物で値が変わる欄（token・利用者 ID・職員 ID）。ほかは記録と同じ値であること
VARIES = {"tokenValue", "inPopupUserInternalId", "userId", "chargeStaff1Id1", "chargeStaff2Id1"}
PSY = "精神基本療養費Ⅰ・准看"  # 区分 02・01・03（記録と同じ）


def entries(name):
    return json.loads((OBS / name).read_text(encoding="utf-8"))["entries"]


def responses(es, endpoint):
    return [e["response"]["json"] for e in es
            if e["decision"] == "response" and e["path"].rstrip("/").endswith("/" + endpoint)
            and "json" in e["response"]]


def registered(es):
    (form,) = [e["body"]["form"] for e in es
               if e["decision"] != "response" and e["path"].endswith("/regisMonthlyShiftsFromPopup/")]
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
    assert [k for k, _ in got] == [k for k, _ in recorded]  # 項目の名前と順（数も）
    for (k, v), (_, rv) in zip(got, recorded):
        if k in WANT_STAFF:
            if rv != "-999":
                assert v == WANT_STAFF[k], k
            else:
                assert v == "-999", k
        elif k not in VARIES:
            assert v == rv, k
    assert not any(k.startswith("chargeStaff2AccompanyFlag") for k, _ in got)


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
