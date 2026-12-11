# -*- coding: utf-8 -*-
"""予定の反映（段階 4）：/api/apply の行を、種類ごとの旗で直接の送信（http）か今の RPA へ振り分ける。

設計: CareFlow02 docs/plans/kaipoke-rpa-full-replacement-design-2026-12-02.md（§4・§9 の段階 4・§12・§13-1）
      CareFlow02 docs/plans/kaipoke-http-connector-design-2026-12-02.md（§3-4 追加・§3-5 削除）
試しの道具: tools/http_probe.py の step_edit・_verify_edit・step_add・step_delete（12/4 夜の T2・T3・T5・T6 で
      確かめた手順と止める条件）を写した。窓の本文は lib/kaipoke_popup.py、送る部品は lib/kaipoke_actual.Transport。

旗（config/engine.json・既定 "rpa"＝今のまま）
  apply_edit_staff   変更：担当だけ（1 人訪問・医療）→ その場の編集
  apply_edit_time    変更：時刻（と担当）（1 人訪問・医療）→ その場の編集
  apply_delete       削除（1 人訪問・医療）
  apply_add          追加（医療・サービス内容あり）
  apply_date_change  日の変更（1 人訪問・医療）→ 今の _apply_move_with_reorder と同じ順の「足して消す」
  apply_two_staff    段階 6：2 名訪問の行（医療）の変更（時刻・担当 1・担当 2）→ その場の編集、と削除。
                     同行の印（chargeStaff2AccompanyFlag1）と 2 人目の職種は窓の値のまま送る（12/4 の T2）。
                     2 人目を外す・足す変更、2 名訪問の行の追加・日の変更は RPA のまま（下の「段階 6 の決め事」）
  apply_grade_change 段階 6：請求区分（正看/准看）の変更（1 人訪問・医療の変更と日の変更）→ 今の
                     _apply_move_with_reorder と同じ「足して消す」。足せなければ service_type_from で元を足し直す
                     （理由は今の RPA と同じ grade_change_rollback）。service_type_from が無い行は RPA

残りの RPA（12/5・設計 kaipoke-rpa-remaining-http-design-2026-12-05.md）。どれも既定 "rpa"。さらに、実地で
確かめるまでは旗が http でも RPA に回す（下の HTTP_OBSERVED が False の間は振り分けで外し、窓で分かったものは
_Unsupported で利用者ごと RPA へ回す）。分からない本文の欄・値は推し量って送らない。
  apply_two_staff_change  A・B：2 人目を足す（1 人の行に）・外す（2 名訪問の行から）→ その場の編集
  apply_two_staff_add     C・D・E：2 名訪問の追加、2 名訪問の日の変更・請求区分の変更（足して消す）。
                          D・E は apply_date_change／apply_grade_change も http のときだけ。E は 2 名の行の削除
                          （apply_two_staff）も要り、前後とも 2 名で区分だけ替わる行だけ（ほかは RPA）。
                          A・B は 2 人目だけが替わる行だけ（時刻・担当 1・サービス内容も替わる行は RPA）。
                          D で日だけを替えるときは、HTTP_OBSERVED["two_staff_move"] なら画面と同じく同じ明細の
                          編集 1 回（12/5 の O-D1・12/6 の O-D2）を先に使う。日のほかも替えるときは今までどおり足して消す。
                          足してから消す順（D）は HTTP_OBSERVED["two_staff_add_first"]
                          も要る（12/6：C・E は T-C・T-E で確かめた。D は T-D の編集 1 回が効かず、足して消すは未試験）
  apply_psychiatric_30min H：精神の 30 分ちょうど（本文に inPopupEstimationTimeDivision が付く）。値は
                          PSYCHIATRIC_30MIN_DIVISION（PO・事業所が決める。None の間は送らない）と同じときだけ送る
  apply_three_staff       F：3 人の行（窓で職員 3 がいると分かる）。その場の編集と削除で、職員 3 は窓の値のまま
  apply_care_insurance    G：介護保険の行の削除（1 人の行）。追加・変更は送り先の形が分からないので作らない
  同行の印（A・C・D・E）：PO の決め事（12/5）は「今のロボットと同じ（印は触らず、カイポケの既定のまま）」。
  画面が職員 2 を選んだ・空にしたときに印をどうするかは ACCOMPANY_ON_SELECT（None の間は送らない。"keep"＝窓の
  値のまま、"true"／"false"＝画面がその値にする）。12/5 の O-A2・O-B1・O-C1 で、どれも "keep" と分かった。

イベントの行（段階 5・旗 events_write）：追加の行で日・時刻・職員・名前がそろうものは、http の利用者の後に
lib/kaipoke_events.py で 1 行ずつ直接送る（職員は週の画面の名前から引く。同じイベントがあれば skipped）。
旗 events_delete（12/5・I）：削除の行も同じく直接送る（今の RPA は送らない。旗が rpa なら今のまま送らない）。
  この旗は、らく助がイベントの削除を意図して出すようにするまで rpa のままにする（今のらく助は削除の行を出さない。
  出るのは差分の作り違いのとき）。守りとして、1 回のジョブで削除の行が 3 件を超えたら、どれも送らず warnings
  （type: event_delete_guard）に書く（12/5 レビュー M2）。
ほかのイベントの行は今の RPA の Phase 2。

RPA のままにする行（旗が http でも）：医療保険でない行（介護保険・業務種別が空・イベント）、上の旗に当たらない
2 名訪問の行・請求区分の変更、担当なし（未割当・空）、日・時刻が読めない行、サービス内容が空の追加・日の変更、
何も変わらない変更、精神の 30 分（旗 apply_psychiatric_30min）、3 人訪問の行（窓を開いて分かったら RPA へ回す。
旗 apply_three_staff）。下の 12/5 の旗と HTTP_OBSERVED を見る。

段階 6 の決め事（仕様に書いていないところ。12/5 の旗 apply_two_staff_change・apply_two_staff_add で作ったが、
実地で確かめるまでは下のとおり RPA）
  - 2 人目を外す（staff2_to が空）：窓の欄で「2 人目なし」と同行の印をどう送るかを実地で見ていないので RPA。
  - 2 人目を足す（staff2_from が空・staff2_to あり）：同行の印を付けるかがらく助の行から決まらないので RPA。
  - 2 名訪問の行の追加・日の変更：追加の窓にも 2 人目の欄はある（T3 の 50 項目に chargeStaff2Id1・JobDivision1）が、
    新しい行の同行の印をどうするか（今の RPA は画面の既定のまま）が決まらないので RPA。
  - 2 人目の職種は 1 人目と同じ決め方（STAFF_QUALIFICATIONS → 職員の既定。-999・空なら送らない）。
  - 2 人目が変わらないときは、2 人目の職員・職種・同行の印を窓の値のまま送り、送った後に同じかを確かめる。
  - 請求区分の変更で 2 名訪問の行は RPA（足す側が 2 名訪問の追加になるため）。

振り分けの決まり（同じジョブで http と RPA を混ぜる）
  - 利用者ごとに決める。その利用者の予定の行が全部 http に当たるときだけ、その利用者を http で送る。
    1 行でも RPA に当たれば、その利用者の行は全部 RPA（利用者の中の順＝日付→削除・日の変更・変更・追加を
    今の RPA と同じに保つため。同じ日の行を 2 つの仕組みに分けると、順の守りが崩れる）。
  - 先に http の利用者を全部送り、接続の仕事が終わってから、残り（RPA の利用者とイベント）を今の
    run_auto_apply に 1 回で渡す。接続の仕事と RPA のブラウザが同時に動くことはない。
  - 旗が全部 rpa、または http に当たる利用者がいなければ、run_auto_apply を今と同じ引数でそのまま呼ぶ。

止める決まり（書き込みは流し直さない）
  - 送る前の失敗は failed（書いていない）。ふつうの 1 件の失敗では止めない。
  - 登録・削除を送った後に確かめられない（返りの失敗の印・セッション切れ・一覧の読み直しの違い）は
    error（書いたか分からない）。その利用者の残りの行は送らない（skipped・not_attempted_page_broken。
    利用者の中の順を保つため）が、ほかの利用者・イベントの行は 1 件ずつ続けて送る（12/5：「1 件の失敗で
    残りが飛ぶ」の手当て。直接の送信は 1 件ずつ独立で、画面の崩れがない）。
    接続の仕事の時間切れ（call_timeout）だけは、接続がまだ書いているかもしれないので、http の残りも
    RPA の分も送らない（stop_reason: write_unverified）。
    ただし（12/5 レビュー M1）送った後の例外（通信が切れた・セッション切れ）は、次の通信の失敗と合わせて
    「通信の失敗が続く」に数える（続く数を戻さない）。続く数を戻すのは、返りの確かめの違いだけ。
    また 1 回のジョブで「書いたか分からない」行が 2 件になったら、http の残りも RPA の分も送らない
    （stop_reason: write_unverified）。
  - 窓を開いてから直接の送信の対象外と分かった行（2 名訪問・固定の様式・保険・窓の行が 1 つでない・
    精神の 30 分の境）は、その利用者にまだ何も書いていなければ、その利用者の行を全部 RPA へ回す
    （details は RPA の返りに message「rerouted_to_rpa: …」を付ける）。もう書いていれば、その行は
    failed（message「http_not_supported: …」）。
  - RPA の分が例外で止まった・返りに無い行は error（書いたか分からない・要目視）にする。
  - 通信の失敗（送る前）が 2 件続いたら止める（今の RPA の「利用者の選択が 2 人続けて失敗」と同じ扱い）。
  - 止める合図（/api/stop）は 1 件の区切りと、RPA の分を呼ぶ直前に見る（run_auto_apply は始めに合図を
    消すため）。残りは今の RPA と同じく details に載せない。

件数（返りと進み具合）
  - failed は今までどおり「書けたか分からない」行（status=error）も含む（らく助の古い版が failed を読むため）。
  - unknown ＝ status=error の行の数（書けたか分からない・要目視）。failed_only ＝ failed − unknown
    （本当の失敗だけ）。進み具合にも unknown を載せる。らく助は unknown があれば failed から引いて分けて出す。

試し（dry_run）：validateMonthlyService（削除は checkDeleteMonthlyShiftsFromPopup）まで送って止める。
返りの形は今の run_auto_apply と同じ（details[] の鍵・status・reason のコード）。details に engine を足す。
記録（add_log）に患者様のお名前は書かない。
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import json
import time
from pathlib import Path

from commands import auto_apply as aa
from lib import kaipoke_actual as ka
from lib import kaipoke_popup as kp
from lib.diff_engine import load_correction_sheet
from lib.kaipoke_session import (APPLY_ENGINE_OPS, DEFAULT_ENGINE, WRITE_UNKNOWN_MSG, _reason, get_session,
                                 load_engine_config)
from lib.stop_signal import is_stop_requested

POPUP = ka.POPUP
COMMON = ka.COMMON
LISTP = ka.LISTP
REGIS_PATH = ka.REGIS_PATH
DELL_PATH = LISTP + "dellMonthlyShiftsFromPopup/"

MEDICAL = "医療保険"
UNASSIGNED = ("未割当", "-")
ACTION_ORDER = {"delete": 0, "date_change": 1, "edit": 2, "add": 3}  # 今の run_auto_apply と同じ
STOP_AFTER_TRANSPORT_FAILURES = 2
STOP_AFTER_UNKNOWN_ROWS = 2  # 1 回のジョブで「書いたか分からない」行がこの数になったら全部止める（12/5 レビュー M1）
NOT_ATTEMPTED = "not_attempted_page_broken"
UNKNOWN_ADVICE = ka.UNKNOWN_ADVICE

# 送る前の PopupStop のうち、通信・画面の形の失敗（続けば止める）。ほかは 1 件の止める条件（failed）
_TRANSPORT_STOPS = {"http_status", "json_unreadable", "list_form_missing", "popup_form_missing",
                    "list_not_target", "endpoint_not_allowed", "user_select_missing", "user_select_empty"}

# 職種の番号（仕様 §2-3：03 看護師・07 准看護師）。jobDivisionList に名前が無いときだけ使う
_QUAL_CODE = {"看護師": "03", "准看護師": "07"}
_JOB_LABEL_KEYS = ("name", "text", "label", "jobDivisionName", "nameJobDivision")

MEDICAL_INS = "88"  # 窓・一覧の保険の区分（医療）
CARE_INS = "01"     # 介護（仕様 §2-2 の insuranceDivision。一覧の onclick の値は未観察：O-G1）
# 2・3 人の行を消すときの ajaxCheckHasRelationHelpers の確認の文（result 1）。12/5 の O-D1a・O-D1b の画面の確認
# 「…複数の職員が登録されています。削除すると該当の職員以外の職員の予定も削除されます。よろしいですか？」の一部
_MULTI_STAFF_WARNING = "複数の職員が登録されています"

# 実地で確かめた形か（設計 kaipoke-rpa-remaining-http-design-2026-12-05.md §2・§6・§8）。False の間は、旗が http
# でもその行を RPA に回す。観察（読むだけ）と立ち会いの書き込みの試しが済んだら True にする。
HTTP_OBSERVED = {
    "two_staff_change": True,    # A・B：O-A1・O-A2・O-B1、12/6 の T-A・T-B で確かめた
    "two_staff_add": True,       # C・E（消して足す）：O-C1、12/6 の T-C・T-E（と T-C の戻しの 2 名の行の削除）で確かめた
    "two_staff_add_first": False,  # D（足してから消す）：12/6 は試していない。E は区分だけ替わる行に絞ったので使わない
    "two_staff_move": False,     # D の編集 1 回（日だけ替える）：O-D1・O-D2。12/6 の T-D（doDisplayHelper なし）は
                                 # 登録が通っても何も変わらなかった。画面（O-D2）どおり足したので、立ち会いの T-D2 の後に True
    "psychiatric_30min": False,  # H：O-H1・O-H2、T-H（と PSYCHIATRIC_30MIN_DIVISION）
    "three_staff": False,        # F：O-F1、T-F
    "care_insurance": False,     # G：O-G1、T-G
}

# 画面で職員 2 を選んだ・空にしたときの同行の印（O-A2・O-B1・O-C1 で見る）。None＝未観察（送らない）、
# "keep"＝画面は印を触らない（窓の値のまま送る）、"true"／"false"＝画面がその値にする（同じ値で送る）
ACCOMPANY_ON_SELECT = {
    "edit_add": "keep",   # A：1 人の行の窓で職員 2 を選ぶ（12/5 の O-A2：画面は印に触らない・未チェックは本文に出ない）
    "edit_remove": "keep",  # B：2 名訪問の行の窓で職員 2 を空にする（12/5 の O-B1：画面は印に触らない）
    "new_row": "keep",    # C・D・E：追加の窓で職員 2 を選ぶ（12/5 の O-C1：既定は未チェック・本文に出ない）
}

# 精神の 30 分ちょうどの inPopupEstimationTimeDivision の値（§5 Q3：PO・事業所が決める）。None の間は送らない。
# 決めた値と、窓が組む値（selectedEstimationTimeDivision、無ければ "01"）が違えば送らない（値を推し量らない）
PSYCHIATRIC_30MIN_DIVISION = None


class ApplyTransport(ka.Transport):
    """段階 4 の送り先（追加・削除の流れ）まで許す Transport"""
    allowed = kp._ALLOWED_APPLY


class _Fail(Exception):
    """送る前に止める（書いていない）。reason は今の理由のコード（None なら行の種類の既定）、message は補足"""

    def __init__(self, reason, message=""):
        super().__init__(message or reason or "")
        self.reason = reason
        self.message = message


class _Unsupported(_Fail):
    """窓を開いてから直接の送信の対象外と分かった（書いていない）。その利用者を RPA へ回せるかは呼び手が決める"""

    def __init__(self, message):
        super().__init__(None, message)


def _out(o, reason=None, message="", **kw):
    return {"o": o, "reason": reason, "message": message, **kw}


def _hhmm(v) -> str:
    return kp.normalize_hhmm(v)


def _staff_ok(name) -> bool:
    n = (name or "").strip()
    return bool(n) and n not in UNASSIGNED


def _day_ok(d) -> bool:
    return (d or "").strip().isdigit() and 1 <= int(d.strip()) <= 31


# =============================================================================
# 振り分け
# =============================================================================

def _psychiatric_30min(service_type, start, end) -> bool:
    """精神（区分 1 が 02・区分 2 が 01/03）で 30 分ちょうど＝本文に inPopupEstimationTimeDivision が付く場合"""
    st = (service_type or "").strip()
    if not st:
        return False
    sel = aa.resolve_medical_selects(st)
    return (sel["estimate1"] == "02" and sel["estimate2"] in ("01", "03")
            and kp.minutes_between(start, end) == 30)


def _observed(case) -> bool:
    return bool(HTTP_OBSERVED.get(case))


def _psychiatric_ready() -> bool:
    """H を送ってよいか（実地で確かめ、送る値も決まっている）"""
    return _observed("psychiatric_30min") and PSYCHIATRIC_30MIN_DIVISION is not None


def _two_sides_ok(s2f, s2t) -> bool:
    """2 人目の前後で、入っている側がどれも担当あり（未割当・- でない）"""
    return all(_staff_ok(s) for s in (s2f, s2t) if s)


def _classify_two(c, old_ok, new_ok) -> str | None:
    """2 名訪問の行（段階 6）。変更（時刻・担当 1・担当 2）と削除。12/5 から 2 人目を足す・外す（A・B）と
    2 名訪問の追加（C）も（どれも HTTP_OBSERVED が True のときだけ）。日の変更（D）は route が見る"""
    s2f, s2t = (c.staff2_from or "").strip(), (c.staff2_to or "").strip()
    if c.action == "delete":
        return "apply_two_staff" if old_ok and _staff_ok(s2f) else None
    if c.action == "add":
        ok = new_ok and bool((c.service_type or "").strip()) and _staff_ok(s2t) and not s2f
        return "apply_two_staff_add" if ok and _observed("two_staff_add") else None
    if c.action != "edit" or not (old_ok and new_ok) or c.date_from.strip() != c.date_to.strip():
        return None
    if not (_staff_ok(s2f) and _staff_ok(s2t)):
        # 2 人目を足す・外す（A・B）。未割当は RPA（上の「段階 6 の決め事」）。12/6 の T-A・T-B で確かめたのは
        # 2 人目だけが替わる形。時刻・担当 1・サービス内容も替わる行は RPA
        one_side = (not s2f and _staff_ok(s2t)) or (not s2t and _staff_ok(s2f))
        rest_same = ((_hhmm(c.start_time_from), _hhmm(c.end_time_from)) == (_hhmm(c.start_time_to), _hhmm(c.end_time_to))
                     and aa._staff_text_matches(c.staff1_from, c.staff1_to)
                     and (not (c.service_type_from or "").strip()
                          or (c.service_type_from or "").strip() == (c.service_type or "").strip()))
        return "apply_two_staff_change" if one_side and rest_same and _observed("two_staff_change") else None
    changed = ((_hhmm(c.start_time_from), _hhmm(c.end_time_from)) != (_hhmm(c.start_time_to), _hhmm(c.end_time_to))
               or not aa._staff_text_matches(c.staff1_from, c.staff1_to) or not aa._staff_text_matches(s2f, s2t))
    return "apply_two_staff" if changed else None


def _only_day_moves(c) -> bool:
    """日の変更で、日のほか（時刻・担当 1・担当 2・区分・サービス内容）が同じか。2 名訪問の行の編集 1 回
    （D・O-D1）の対象。編集 1 回は窓の区分のまま送るので、サービス内容が替わる行は対象にしない"""
    s2f, s2t = (c.staff2_from or "").strip(), (c.staff2_to or "").strip()
    return (c.action == "date_change" and not c.grade_change and bool(s2f)
            and c.date_from.strip() != c.date_to.strip()
            and (_hhmm(c.start_time_from), _hhmm(c.end_time_from)) == (_hhmm(c.start_time_to), _hhmm(c.end_time_to))
            and aa._staff_text_matches(c.staff1_from, c.staff1_to) and aa._staff_text_matches(s2f, s2t)
            and (not (c.service_type_from or "").strip()
                 or (c.service_type_from or "").strip() == (c.service_type or "").strip()))


def _classify_grade(c, old_ok, new_ok, service) -> str | None:
    """請求区分の変更（段階 6）。今の RPA と同じ「足して消す」で送れる行だけ（精神の 30 分は route が見る）"""
    if c.action not in ("edit", "date_change") or not (old_ok and new_ok and service):
        return None
    if not (c.service_type_from or "").strip():
        return None  # 足し直す区分が分からない（RPA は grade_change_rollback_no_source で止める）
    return "apply_grade_change"


def _route_care(c):
    """介護保険（G）：1 人の行の削除だけ（追加・変更は窓の送り先の形を観察していないので作らない）"""
    if not _observed("care_insurance") or (c.staff2_from or "").strip() or (c.staff2_to or "").strip():
        return None
    old_ok = _day_ok(c.date_from) and _staff_ok(c.staff1_from) and _hhmm(c.start_time_from) and _hhmm(c.end_time_from)
    if c.action == "delete" and old_ok and not c.grade_change:
        return "apply_delete", ("apply_delete", "apply_care_insurance")
    return None


def route(c):
    """1 行の (行の種類, 要る旗の並び)。旗がどれも http のときだけ直接送る。RPA のままなら None。
    行の種類は送り方（apply_one の分かれ道）で、要る旗はその種類の旗に、ケースの旗（2 名訪問の追加・
    精神の 30 分・介護保険）を足したもの"""
    if c.business_type == "介護保険":
        return _route_care(c)
    if c.business_type != MEDICAL:
        return None
    old_ok = _day_ok(c.date_from) and _staff_ok(c.staff1_from) and _hhmm(c.start_time_from) and _hhmm(c.end_time_from)
    new_ok = _day_ok(c.date_to) and _staff_ok(c.staff1_to) and _hhmm(c.start_time_to) and _hhmm(c.end_time_to)
    service = bool((c.service_type or "").strip())
    s2f, s2t = (c.staff2_from or "").strip(), (c.staff2_to or "").strip()
    two = bool(s2f or s2t)
    # 精神の 30 分ちょうど（H）：足す行（新しい姿）と、足し直す行（日の変更・区分の変更の元の姿）
    moves = c.grade_change or c.action == "date_change"
    psy = ((c.action in ("add", "date_change") or c.grade_change)
           and (_psychiatric_30min(c.service_type, c.start_time_to, c.end_time_to)
                or (moves and _psychiatric_30min(c.service_type_from or c.service_type,
                                                 c.start_time_from, c.end_time_from))))
    if psy and not _psychiatric_ready():
        return None
    extra = ("apply_psychiatric_30min",) if psy else ()
    if c.grade_change:
        kind = _classify_grade(c, old_ok, new_ok, service)
        if not kind:
            return None
        if two:
            # E：2 名訪問の区分の変更は、2 名の行の削除（apply_two_staff）と 2 名訪問の追加（apply_two_staff_add）。
            # 12/6 の T-E で確かめたのは、前後とも 2 名で、日・開始・終了・担当 1・担当 2 が同じ（区分だけ替わる）
            # 「消して足す」だけ。ほかは RPA
            only_grade = (c.date_from.strip() == c.date_to.strip()
                          and (_hhmm(c.start_time_from), _hhmm(c.end_time_from))
                          == (_hhmm(c.start_time_to), _hhmm(c.end_time_to))
                          and aa._staff_text_matches(c.staff1_from, c.staff1_to)
                          and aa._staff_text_matches(s2f, s2t))
            if not (_observed("two_staff_add") and _staff_ok(s2f) and _staff_ok(s2t) and only_grade):
                return None
            return kind, (kind, "apply_two_staff", "apply_two_staff_add") + extra
        return kind, (kind,) + extra
    if two and c.action == "date_change":
        # D：2 名訪問の日の変更。日だけ替えるなら編集 1 回（O-D1・two_staff_move）を先に使い、ほかは足して消す
        # （足す側が 2 名訪問の追加・two_staff_add。足してから消す順は two_staff_add_first。12/6 は未試験）
        ok = ((_observed("two_staff_add") and _observed("two_staff_add_first"))
              or (_only_day_moves(c) and _observed("two_staff_move")))
        if not (old_ok and new_ok and service and _two_sides_ok(s2f, s2t) and ok):
            return None
        return "apply_date_change", ("apply_date_change", "apply_two_staff_add") + extra
    if two:
        kind = _classify_two(c, old_ok, new_ok)
        return (kind, (kind,) + extra) if kind else None
    kind = None
    if c.action == "delete":
        kind = "apply_delete" if old_ok else None
    elif c.action == "add":
        kind = "apply_add" if new_ok and service else None
    elif c.action == "date_change":
        kind = "apply_date_change" if old_ok and new_ok and service else None
    elif c.action == "edit" and old_ok and new_ok and c.date_from.strip() == c.date_to.strip():
        if (_hhmm(c.start_time_from), _hhmm(c.end_time_from)) != (_hhmm(c.start_time_to), _hhmm(c.end_time_to)):
            kind = "apply_edit_time"
        elif not aa._staff_text_matches(c.staff1_from, c.staff1_to):
            kind = "apply_edit_staff"
    return (kind, (kind,) + extra) if kind else None


def classify(c) -> str | None:
    """1 行が直接の送信の対象なら行の種類（旗の名前）、RPA のままなら None。要る旗は route"""
    r = route(c)
    return r[0] if r else None


def _sort_key(c):
    day = (int(c.date_from) if c.date_from and c.date_from.isdigit() else
           int(c.date_to) if c.date_to and c.date_to.isdigit() else 99)
    return (day, ACTION_ORDER.get(c.action, 9))


def plan_routes(corrections: list, engines: dict):
    """(http の利用者 [(名前, [行…])], RPA へ渡す行 [行…]（元の順）)。その利用者の行が全部、今の旗で直接
    送れる（要る旗がどれも http）ときだけ http"""
    groups = {}
    for c in corrections:
        if c.is_schedule():
            groups.setdefault(c.user_name, []).append(c)
    http_users, http_ids = [], set()
    for user, cs in groups.items():
        routes = [route(c) for c in cs]
        if all(r and all(engines.get(f, DEFAULT_ENGINE) == "http" for f in r[1]) for r in routes):
            ordered = sorted(zip(cs, [r[0] for r in routes]), key=lambda ck: _sort_key(ck[0]))
            http_users.append((user, ordered))
            http_ids.update(id(c) for c in cs)
    rpa = [c for c in corrections if id(c) not in http_ids]
    return http_users, rpa


# 旗 events_delete の守り（12/5 レビュー M2）。今のらく助はイベントの削除の行を出さない（出すのは差分の作り違い
# などの事故のとき）。1 回のジョブで削除の行がこの数を超えたら、どれも直接送らない（RPA は削除を送らない）。
# 旗 events_delete は、らく助がイベントの削除を意図して出すようにするまで rpa のままにする
EVENT_DELETE_MAX_PER_RUN = 3


def event_delete_overflow(rows: list, engines: dict) -> int:
    """旗 events_delete が http で、直接送れる削除の行が EVENT_DELETE_MAX_PER_RUN を超えるなら、その数。ほかは 0"""
    if engines.get("events_delete", DEFAULT_ENGINE) != "http":
        return 0
    from lib.kaipoke_events import is_http_event_delete
    n = sum(1 for c in rows if is_http_event_delete(c))
    return n if n > EVENT_DELETE_MAX_PER_RUN else 0


def plan_event_routes(rows: list, engines: dict):
    """(http で送るイベントの行 [行…], RPA へ渡す行 [行…]（元の順））。追加は旗 events_write、削除は旗
    events_delete（12/5・I）が http のときだけ。削除の行が多すぎるとき（event_delete_overflow）は削除を
    どれも RPA へ渡す（＝送らない）"""
    add_on = engines.get("events_write", DEFAULT_ENGINE) == "http"
    del_on = engines.get("events_delete", DEFAULT_ENGINE) == "http" and not event_delete_overflow(rows, engines)
    if not (add_on or del_on):
        return [], list(rows)
    from lib.kaipoke_events import is_http_event, is_http_event_delete
    http = [c for c in rows if (add_on and is_http_event(c)) or (del_on and is_http_event_delete(c))]
    ids = {id(c) for c in http}
    return http, [c for c in rows if id(c) not in ids]


def filter_corrections(corrections, limit=None, action_filter=None, business_type_filter=None, target_users=None):
    """run_auto_apply と同じ絞り込み（順も同じ）"""
    if action_filter:
        corrections = [c for c in corrections if c.action == action_filter]
    if business_type_filter:
        if business_type_filter == "イベント":
            corrections = [c for c in corrections if c.is_event()]
        else:
            corrections = [c for c in corrections if c.business_type == business_type_filter]
    if target_users:
        targets = [aa.normalize_name(u) for u in target_users]
        corrections = [c for c in corrections if aa.normalize_name(c.user_name) in targets]
    if limit:
        corrections = corrections[:limit]
    return corrections


# =============================================================================
# 窓の読み取りと止める条件（接続の専用のスレッドで動く）
# =============================================================================

def _plan_entries(html, ym, uid):
    return [e for e in kp.collect_plan_entries_html(html) if e["row"]["ym"] == ym and e["row"]["user_id"] == uid]


def _find(entries, day, start, end, staff):
    """今の RPA と同じ決まり（_select_target：日・開始・終了・職員 1 の完全一致、2 行以上なら選ばない）"""
    cands = [e for e in entries if e["row"]["day"] == day]
    target, why, _ = aa._select_target(cands, start, end, staff)
    return target, why


def _day_count(entries, day):
    return len([e for e in entries if e["row"]["day"] == day])


def _helper_by_name(monthly, name):
    """listCareHelper（その日に選べる職員）から名前で 1 人。当たらなければ staff_not_found"""
    dtos = (monthly or {}).get("lsActDateDto") or []
    helpers = ((dtos[0] or {}).get("listCareHelper") or []) if dtos else []
    hits = [h for h in helpers if isinstance(h, dict) and kp.js_val(h.get("value")) not in ("", "-999")
            and aa._staff_text_matches(name, str(h.get("text") or ""))]
    if len(hits) != 1:
        raise _Fail("staff_not_found", "staff_ambiguous" if hits else "staff_not_in_listCareHelper")
    return hits[0]


def resolve_job(monthly, helper, staff_name) -> str:
    """職種を決める。今の RPA と同じ氏名→資格の表（STAFF_QUALIFICATIONS）が先、無ければ職員の既定
    （defaultJobDivision）。両方あって違えば止める（設計 §3-3：初めは両方を比べる）。どちらも無ければ止める
    （12/4 の実地：既定が -999 の職員がいる。-999・空のまま登録しない）。"""
    qual = aa._staff_qualification(staff_name)
    from_table = None
    if qual:
        for o in (monthly or {}).get("jobDivisionList") or []:
            if isinstance(o, dict) and any(str(o.get(k) or "").strip() == qual for k in _JOB_LABEL_KEYS):
                from_table = kp.js_val(o.get("code", o.get("value")))
                break
        from_table = from_table or _QUAL_CODE.get(qual)
    default = kp.js_val((helper or {}).get("defaultJobDivision"))
    default = None if default in ("", "-999") else default
    if from_table and default and from_table != default:
        raise _Fail(None, f"job_division_mismatch:table={from_table},default={default}")
    job = from_table or default
    if not job:
        raise _Fail(None, "job_division_unset（STAFF_QUALIFICATIONS にも職員の既定にも職種がありません）")
    return job


def _open_checked(t, entry, start, end, two=False, staff2_names=(), *, staff2_mode="keep", three=False, care=False):
    """行の窓を開き、一覧で選んだ行と同じか・直接送ってよい行かを確かめる（http_probe の step_edit の守り）。
    two（段階 6）なら 2 名訪問の行だけを通し、窓の 2 人目がらく助の 2 人目（staff2_names のどれか）かを確かめる。
    12/5：staff2_mode "add"（A・1 人の行に足す）・"remove"（B・外す）は、2 人目がいない行も通す（もう姿が
    そろっているかは呼び手が見る）。three（F）なら職員 3 のいる行も通す（職員 3 は触らない）。care（G）なら
    介護保険の行を通す"""
    row = entry["row"]
    ins_ok = (MEDICAL_INS, CARE_INS) if care else (MEDICAL_INS,)
    if row["insurance"] not in ins_ok:
        raise _Unsupported(f"insurance_not_supported:{row['insurance']}")
    j = t.open_edit(row)
    R, M = j["result"], j.get("monthly") or {}
    cur = kp.current_from_popup(R, M)
    if cur["division"] != "01":
        raise _Fail(None, f"division_mismatch:{cur['division']}")
    if kp.js_val(R.get("insuranceDivision")) not in ins_ok:
        raise _Unsupported(f"insurance_not_supported:{kp.js_val(R.get('insuranceDivision'))}")
    if kp.js_val(R.get("insuranceDivision")) != row["insurance"]:
        raise _Fail(None, "dialog_mismatch")
    ids = entry.get("staff_ids") or []
    if (cur["start"], cur["end"]) != (start, end) or (ids and ids[0] and ids[0] != cur["staff1_id"]):
        raise _Fail(None, "dialog_mismatch")
    if kp.js_val(R.get("fixedFormMedical")) == "1":
        raise _Unsupported("fixed_form_medical")
    if cur["rows"] != 1:
        raise _Unsupported(f"popup_rows_not_one:{cur['rows']}")
    lday = kp.check_list_day(M, row["ym"], row["day"])
    raw = kp.raw_staff_snapshot(M)
    if raw["chargeStaff1Id"] == "-999":
        raise _Fail(None, "staff1_unset")
    if not two:
        if raw["chargeStaff2Id"] != "-999" or raw["chargeStaff3Id"] != "-999":
            raise _Unsupported("two_person_row（2 名訪問の行は RPA で送ります）")
        return R, M, cur, lday, raw
    if raw["chargeStaff3Id"] != "-999" and not three:
        raise _Unsupported("three_person_row（3 人の行は RPA で送ります）")
    if raw["chargeStaff2Id"] == "-999":
        if raw["chargeStaff3Id"] != "-999":
            raise _Unsupported("staff3_without_staff2")
        if staff2_mode == "keep":
            raise _Fail(None, "staff2_not_in_row")
        dtos = M.get("lsActDateDto")
        d0 = dtos[0] if isinstance(dtos, list) and len(dtos) == 1 else None
        # 12/5 の O-A1：実際の 1 人の行の窓には chargeStaff2Id・chargeStaff2JobDivision の鍵が無く、
        # chargeStaff2AccompanyFlag（false）だけがある。鍵が無いのは「2 人目なし」（-999）と同じで、本文は
        # chargeStaff2Id1・chargeStaff2JobDivision1 を出す（O-A2 の 48 項目と同じ）。窓の形が違うとき
        # （行が無い・印の鍵が無い・鍵があって空＝本文に職員 2 が出ない）は推し量らずに RPA へ回す
        if staff2_mode == "add" and (not isinstance(d0, dict) or "chargeStaff2AccompanyFlag" not in d0
                                     or d0.get("chargeStaff2Id") == ""):
            raise _Unsupported("staff2_field_absent")
        # 窓の印が既に付いている 1 人の行に 2 人目を足す形は観察していない（O-A1 は false だけ）
        if staff2_mode == "add" and kp.parse_accompany(d0["chargeStaff2AccompanyFlag"]):
            raise _Unsupported("accompany_true_add_unverified")
        return R, M, cur, lday, raw
    if len(ids) > 1 and ids[1] and ids[1] != raw["chargeStaff2Id"]:
        raise _Fail(None, "dialog_mismatch")
    name2 = str((kp.helper_entry(M, raw["chargeStaff2Id"]) or {}).get("text") or "")
    if not any(n and aa._staff_text_matches(n, name2) for n in staff2_names):
        raise _Fail(None, "staff2_mismatch")
    return R, M, cur, lday, raw


def _accompany_setting(case):
    """ACCOMPANY_ON_SELECT の値（None＝未観察なら送らない）"""
    v = ACCOMPANY_ON_SELECT.get(case)
    if v not in ("keep", "true", "false"):
        raise _Unsupported(f"accompany_default_unobserved:{case}（同行の印の画面の既定を観察していません）")
    return v


def _psychiatric_check(got, allowed):
    """本文に inPopupEstimationTimeDivision が付くとき（精神の 30 分ちょうど）。allowed でなければ RPA へ回し、
    allowed でも窓が組んだ値が決めた値と違えば送らない（値を推し量らない）。返りは送る値（付かなければ None）"""
    if "inPopupEstimationTimeDivision" not in got:
        return None
    if not allowed or PSYCHIATRIC_30MIN_DIVISION is None:
        raise _Unsupported("psychiatric_30min（精神の 30 分ちょうどは RPA で送ります）")
    if got["inPopupEstimationTimeDivision"] != PSYCHIATRIC_30MIN_DIVISION:
        raise _Fail(None, f"psychiatric_division_mismatch:{got['inPopupEstimationTimeDivision']}")
    return PSYCHIATRIC_30MIN_DIVISION


def _psychiatric_after(R, want):
    """送った後の窓（doEditPopup の result）の精神の 30 分の区分。違えば理由の文字"""
    if want is None:
        return None
    got = kp.js_val((R or {}).get("selectedEstimationTimeDivision"))
    return None if got == want else f"psychiatric_division_after_write:{got or 'none'}"


def _validate(t, body):
    v = t.ajax_json(POPUP + "validateMonthlyService/", body, what="validateMonthlyService")
    try:
        kp.check_validate(v)
    except kp.PopupStop:
        msg = v.get("msg") if isinstance(v, dict) else None
        msgs = [str(m)[:200] for m in (msg if isinstance(msg, list) else [msg]) if m not in (None, "")]
        raise _Fail("register_failed", "validate_rejected:" + " / ".join(msgs)) from None


def _post_write(t, fn):
    """書き込みと、その後の確かめ。何が起きても例外を外へ出さない（流し直さない）。
    返り：None（確かめた）か、理由の文字（書いたか分からない）。送った後の例外（通信が切れた・セッション切れ
    など）のときは t.unknown_by_exception を立てる（ジョブは通信の失敗にも数える。確かめの違いとは分ける）"""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        if not t.write_sent:
            raise
        t.unknown_by_exception = True
        return ka._summary(e) if isinstance(e, kp.PopupStop) else _reason(e)


def _rejected(html):
    markers = kp.rejection_markers(kp.response_messages(html))
    return f"write_rejected_by_server:{','.join(markers)}" if markers else None


# =============================================================================
# 段（1 回の job.call に 1 つ。書き込みは多くて 1 本）
# =============================================================================

def edit_op(t, ym, uid, c, dry_run, two=False, *, staff2_mode="keep", three=False, psychiatric=False):
    """変更（担当だけ／時刻と担当）をその場の編集で（http_probe.step_edit・_verify_edit の写し）。
    two（段階 6）は 2 名訪問の行：2 人目も替えられる。同行の印・替えない人の職種は窓の値のまま。
    staff2_mode（12/5）："add"＝1 人の行に 2 人目を足す（A）・"remove"＝2 人目を外す（B）。同行の印は
    ACCOMPANY_ON_SELECT（未観察なら送らない）。three（F）は職員 3 を窓の値のまま送る。psychiatric（H）なら
    本文に精神の 30 分の区分が付く時刻の変更も送る（値は PSYCHIATRIC_30MIN_DIVISION と同じときだけ）"""
    day = int(c.date_from)
    s0, e0, s1, e1 = _hhmm(c.start_time_from), _hhmm(c.end_time_from), _hhmm(c.start_time_to), _hhmm(c.end_time_to)
    html = t.load_list(ym, uid)
    entries = _plan_entries(html, ym, uid)
    target, why = _find(entries, day, s0, e0, c.staff1_from)
    if target is None:
        if why == "entry_not_found" and _find(entries, day, s1, e1, c.staff1_to)[0] is not None \
                and staff2_mode == "keep":
            return _out("already", message="already_applied")
        return _out("fail", "entry_not_found", why or "")
    before_day = _day_count(entries, day)
    row = target["row"]
    names2 = {"keep": (c.staff2_from, c.staff2_to), "add": (c.staff2_to,), "remove": (c.staff2_from,)}[staff2_mode]
    R, M, cur, lday, raw_before = _open_checked(t, target, s0, e0, two=two, staff2_names=names2,
                                                staff2_mode=staff2_mode, three=three)
    if staff2_mode == "remove" and raw_before["chargeStaff2AccompanyFlag"] == "true":
        # 印の付いた 2 人目を外した後の印（サーバーが消すか残すか）は T-B で確かめるまで RPA へ回す
        raise _Unsupported("accompany_true_remove_unverified")
    want = {"start": s1, "end": e1, "staff1_id": cur["staff1_id"], "staff2_id": raw_before["chargeStaff2Id"]}
    overrides = {}  # {(行, k): (職員ID, 職種)}
    for k, name_from, name_to in ((1, c.staff1_from, c.staff1_to), (2, c.staff2_from, c.staff2_to)):
        if (k == 2 and not two) or aa._staff_text_matches(name_from, name_to):
            continue
        if k == 2 and not (name_to or "").strip():
            sid, job = "-999", "-999"  # B：2 人目を外す（画面で職員 2 を先頭の「-」にし、職種を空にする）
        else:
            h = _helper_by_name(M, name_to)
            sid = kp.js_val(h.get("value"))
            job = None
        if sid != want[f"staff{k}_id"]:
            overrides[(1, k)] = (sid, job or resolve_job(M, h, name_to))
        want[f"staff{k}_id"] = sid
    if two and want["staff1_id"] == want["staff2_id"]:
        raise _Fail(None, "staff1_equals_staff2")
    if (want["start"], want["end"], want["staff1_id"], want["staff2_id"]) == \
            (cur["start"], cur["end"], cur["staff1_id"], raw_before["chargeStaff2Id"]):
        return _out("already", message="already_applied")
    accompany = {}  # {(行, k): 真偽}（A・B で 2 人目が変わるときだけ）
    if staff2_mode != "keep" and (1, 2) in overrides:
        setting = _accompany_setting("edit_add" if staff2_mode == "add" else "edit_remove")
        if setting != "keep":
            accompany[(1, 2)] = setting == "true"
    want_accompany = (accompany[(1, 2)] if (1, 2) in accompany
                      else raw_before["chargeStaff2AccompanyFlag"] == "true")

    base = t.edit_base_body(row, R, M, list_day=lday)
    if want["start"] != cur["start"]:
        # 画面は開始を変えると populateEstimationEndTime を呼ぶ。返りは終了の時刻 3 欄だけを取り込む
        # （12/4 の実地：まるごと置き換えると 500、重ねると曜日の印が変わった）
        body0 = t.edit_base_body(row, R, M, times={"start": want["start"]}, list_day=lday)
        j2 = t.ajax_json(COMMON + "populateEstimationEndTime/", body0, what="populateEstimationEndTime")
        if not isinstance(j2, dict) or not isinstance(j2.get("result"), dict):
            raise _Fail(None, "populate_end_time_failed")
        R = kp.merge_popup_result(R, {k: j2["result"].get(k) for k in kp._END_TIME_KEYS})
    times = {"start": want["start"], "end": want["end"]}
    extra = {"accompany_overrides": accompany} if accompany else {}
    body1 = t.edit_base_body(row, R, M, times=times, staff_overrides=overrides, list_day=lday, **extra)
    dh = t.ajax_json(POPUP + "doDisplayHelper/", body1, what="doDisplayHelper")
    kp.check_display_helper(dh)
    M2 = dh["monthly"]
    kp.check_display_helper_one_row(M2, lday)
    if any(sid != "-999" and kp.helper_entry(M2, sid) is None for sid, _ in overrides.values()):
        raise _Fail("staff_not_found", "staff_not_in_doDisplayHelper")
    body2 = t.edit_base_body(row, R, M2, times=times, staff_overrides=overrides, list_day=lday, **extra)
    got = dict(body2)
    if got.get("chargeStaff1Id1") != want["staff1_id"]:
        raise _Fail(None, "staff1_not_kept")
    if two and got.get("chargeStaff2Id1") != want["staff2_id"]:
        raise _Fail(None, "staff2_not_kept")
    if staff2_mode != "keep" and (got.get("chargeStaff2AccompanyFlag1") == "true") != want_accompany:
        raise _Fail(None, "accompany_not_kept")
    allowed = set(kp._TIME_FIELDS) | {"tokenValue"}
    for (_, k) in overrides:
        allowed |= {f"chargeStaff{k}Id1", f"chargeStaff{k}JobDivision1"}
    if accompany:
        allowed.add("chargeStaff2AccompanyFlag1")
    diff = kp.body_diff_outside(base, body2, allowed)
    psy_div = None
    if "inPopupEstimationTimeDivision" in diff:
        # 精神の 30 分の境をまたぐ時刻の変更 → H の旗が無ければ RPA へ回す
        if not psychiatric:
            raise _Unsupported(f"body_changed_outside_edit:{','.join(diff)}")
        psy_div = _psychiatric_check(got, psychiatric)
        diff = [d for d in diff if d != "inPopupEstimationTimeDivision"]
    if diff:
        raise _Fail(None, f"body_changed_outside_edit:{','.join(diff)}")
    sh, sm1, sm2 = kp.split_hhmm(want["start"])
    eh, em1, em2 = kp.split_hhmm(want["end"])
    if [got.get(k) for k in kp._TIME_FIELDS] != [sh, sm1, sm2, eh, em1, em2]:
        raise _Fail(None, "time_set_failed")
    for (_, k), (_, job) in overrides.items():
        field = f"chargeStaff{k}JobDivision1"
        if field not in got:
            raise _Fail("register_failed", "job_division_field_missing")  # 職種を送れないまま担当を替えない
        if got[field] != job:
            raise _Fail(None, f"job_division_not_set:{got[field]}")
    _validate(t, body2)
    if dry_run:
        return _out("done", message="dry_run_validated")

    def write():
        final = [(k, t.token if k == "tokenValue" else v) for k, v in body2]
        html2 = t.request("POST", REGIS_PATH, pairs=final, kind="form", write=True,
                          what="regisMonthlyShiftsFromPopup")
        return _verify_edit(t, html2, ym, uid, day, before_day, cur, want, raw_before, overrides,
                            accompany=accompany, psy_div=psy_div)
    why = _post_write(t, write)
    return _out("unknown", message=why) if why else _out("done")


def _verify_edit(t, html, ym, uid, day, before_day, cur, want, raw_before, overrides, accompany=None, psy_div=None):
    """登録の返り（一覧）で確かめる。12/4 の T5：編集すると行の番号が新しくなるので、日・時刻・職員 1 で探す"""
    accompany = accompany or {}
    why = _rejected(html)
    if why:
        return why
    t.accept_list_html(html, ym, uid)
    day_rows = kp.rows_on_day([r for r in kp.parse_list_rows(html) if r["ym"] == ym and r["user_id"] == uid],
                              "01", day)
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
    j = t.open_edit(hits[0])
    Ma = j.get("monthly") or {}
    now = kp.current_from_popup(j["result"], Ma)
    if (now["start"], now["end"], now["staff1_id"]) != (want["start"], want["end"], want["staff1_id"]):
        return "after_values_mismatch"
    changed = {f"chargeStaff{k}{f}" for (_, k) in overrides for f in ("Id", "JobDivision")}
    changed |= {f"chargeStaff{k}AccompanyFlag" for (_, k) in accompany}
    # B（2 人目を外す）は印が false の行だけを送る（edit_op）。外した後の印も false のままかを確かめる
    after = kp.raw_staff_snapshot(Ma)
    diff = kp.snapshot_diff({k: v for k, v in raw_before.items() if k not in changed},
                            {k: v for k, v in after.items() if k not in changed})
    if diff:
        return f"staff_fields_changed_after_write:{','.join(diff)}"
    for (_, k), (sid, job) in overrides.items():
        if after[f"chargeStaff{k}Id"] != sid:
            return f"staff{k}_after_write"
        if after[f"chargeStaff{k}JobDivision"] != job:
            return "job_division_after_write" if k == 1 else f"staff{k}_job_division_after_write"
    for (_, k), val in accompany.items():
        if after[f"chargeStaff{k}AccompanyFlag"] != ("true" if val else "false"):
            return f"staff{k}_accompany_after_write"
    return _psychiatric_after(j["result"], psy_div)


def add_op(t, ym, uid, day, start, end, staff_name, service_type, dry_run, check_existing=True, *, staff2_name="",
           psychiatric=False):
    """予定を 1 件足す（http_probe.step_add の写し。区分は service_type から resolve_medical_selects で決める）。
    12/5：staff2_name があれば 2 名訪問の行として足す（C・D・E。同行の印は ACCOMPANY_ON_SELECT["new_row"]、
    未観察なら送らない）。psychiatric（H）なら精神の 30 分ちょうども送る（値は PSYCHIATRIC_30MIN_DIVISION）"""
    st = (service_type or "").strip()
    sel = aa.resolve_medical_selects(st)
    if not st or sel["expected_content"] != st:
        # 分からないサービス内容は送らない（設計 §4。らく助の門番 rpa_capability と同じ 4 通りだけ）
        raise _Fail(None, "service_type_unknown")
    estimates = [sel["estimate1"], sel["estimate2"], sel["estimate3"]]
    html = t.load_list(ym, uid)
    entries = _plan_entries(html, ym, uid)
    if check_existing:
        hit, why = _find(entries, day, start, end, staff_name)
        if hit is not None or why == "ambiguous_entry":
            return _out("already", message="already_applied")
    before_ids = {e["row"]["id_detail"] for e in entries if e["row"]["day"] == day}

    common = dict(ym=ym, user_id=uid, name_screen=t.popup_static.get("nameScreen", ""), id_detail="0",
                  day_selected=t.popup_static.get("daySelected", ""))
    init_pairs = kp.compose_static(t.popup_ctrls, {
        "tokenValue": t.token, "inPopupPopupMode": "add", "inPopupServiceOfferYm": ym,
        "inPopupMonthlyOrWeekly": "1", "inPopupIsFirst": "1", "inPopupUserInternalId": uid,
        "inPopupInsuranceDivision": "01", "idMonthlyDetails": "0"})
    j0 = t.ajax_json(POPUP + "doInitPopup/", init_pairs, what="doInitPopup")
    kp.check_popup_open(j0, "doInitPopup")
    R, M = j0["result"], j0.get("monthly")
    sticky = {}

    def body(R_, M_, **kw):
        kw.setdefault("staff_overrides", None)
        return kp.build_popup_body(t.popup_static, R_, M_, mode="add", radio_insurance="88", token=t.token,
                                   plan_radio="01", sticky=sticky, **common, **kw)

    # 保険を医療に：changeDivision は区分を先頭に戻す → populateInsurance。返りは doInitPopup の値に重ねる
    # （返りに無い欄を消さない・12/4 の実地）
    first_est = {i + 1: (kp._opt_values((d or {}).get("lsEstimationDivision")) or ["-999"])[0]
                 for i, d in enumerate(R.get("estimationDtoList") or [])}
    j1 = t.ajax_json(COMMON + "populateInsurance/", body(R, M, estimates=first_est, list_day=""),
                     what="populateInsurance")
    if not isinstance(j1, dict) or not isinstance(j1.get("result"), dict):
        raise _Fail(None, "populate_insurance_failed")
    R = kp.merge_popup_result(R, j1["result"])
    if kp.js_val(R.get("insuranceDivision")) not in ("88", ""):
        raise _Fail(None, "insurance_not_medical_after_populate")
    jc = t.ajax_json(POPUP + "doClearHelper/", [], what="doClearHelper")
    M = (jc or {}).get("monthly") if isinstance(jc, dict) else None
    chosen = {}
    for i, val in enumerate(estimates, start=1):
        dtos = R.get("estimationDtoList") or []
        if i > len(dtos):
            raise _Fail(None, "estimation_slots_differ")
        if val not in kp._opt_values((dtos[i - 1] or {}).get("lsEstimationDivision")):
            raise _Fail(None, f"estimation_value_not_offered:{i}")
        chosen[i] = val
        b = [(k, "" if k == "inPopupAmplifierCount" else v) for k, v in body(R, M, estimates=dict(chosen), list_day="")]
        jj = t.ajax_json(COMMON + "changeEstimation/", b, what=f"changeEstimation{i}")
        if not isinstance(jj, dict) or not isinstance(jj.get("result"), dict):
            raise _Fail(None, f"change_estimation_failed:{i}")
        R = kp.merge_popup_result(R, jj["result"])
        got = kp.js_val(((R.get("estimationDtoList") or [{}] * i)[i - 1] or {}).get("estimationSelected"))
        if got != val:
            raise _Fail(None, f"estimation_not_kept:{i}")
    je = t.ajax_json(COMMON + "populateEstimationEndTime/", body(R, M, times={"start": start}, list_day=""),
                     what="populateEstimationEndTime")
    if not isinstance(je, dict) or not isinstance(je.get("result"), dict):
        raise _Fail(None, "populate_end_time_failed")
    R = kp.merge_popup_result(R, {k: je["result"].get(k) for k in kp._END_TIME_KEYS})
    lday = kp.ymd_slash(ym, day)
    base_flags = {f"inPopup{d}PlanFlag": kp.js_val(R.get(k)) for d, k in zip(kp._DAYS, kp._FLAG_KEYS)}
    flags = kp.week_flags_for_days(ym, [day], base_flags)
    times = {"start": start, "end": end}
    dh = t.ajax_json(POPUP + "doDisplayHelper/", body(R, M, times=times, list_day=lday, flags=flags),
                     what="doDisplayHelper")
    kp.check_display_helper(dh)
    M2 = dh["monthly"]
    kp.check_display_helper_one_row(M2, lday)
    h = _helper_by_name(M2, staff_name)
    staff = kp.js_val(h.get("value"))
    want_job = resolve_job(M2, h, staff_name)
    overrides = {(1, 1): (staff, want_job)}
    accompany, second = {}, None  # second = (職員ID, 職種, 同行の印) の 2 人目（C）
    if (staff2_name or "").strip():
        setting = _accompany_setting("new_row")
        h2 = _helper_by_name(M2, staff2_name)
        sid2 = kp.js_val(h2.get("value"))
        if sid2 == staff:
            raise _Fail(None, "staff1_equals_staff2")
        overrides[(1, 2)] = (sid2, resolve_job(M2, h2, staff2_name))
        if setting != "keep":
            accompany[(1, 2)] = setting == "true"
        d0 = ((M2.get("lsActDateDto") or [{}])[0] or {})
        if "chargeStaff2AccompanyFlag" not in d0 and setting == "keep":
            raise _Unsupported("accompany_field_absent")  # 窓の既定が読めない（O-C1 で見る）
        acc = accompany.get((1, 2), kp.parse_accompany(d0.get("chargeStaff2AccompanyFlag")))
        second = (sid2, overrides[(1, 2)][1], acc)
    extra = {"accompany_overrides": accompany} if accompany else {}
    final = body(R, M2, times=times, list_day=lday, flags=flags, staff_overrides=overrides, **extra)
    got = dict(final)
    if got.get("chargeStaff1Id1") != staff:
        raise _Fail(None, "staff1_not_set")
    if "chargeStaff1JobDivision1" not in got:
        raise _Fail("register_failed", "job_division_field_missing")  # 職種を送れないまま担当を入れない
    if got["chargeStaff1JobDivision1"] != want_job:
        raise _Fail(None, "job_division_not_set")
    others = {k: v for k, v in kp.staff_snapshot(final, exclude_staff1=True).items() if "Id" in k}
    if second:
        if got.get("chargeStaff2Id1") != second[0]:
            raise _Fail(None, "staff2_not_set")
        if "chargeStaff2JobDivision1" not in got:
            raise _Fail("register_failed", "job_division_field_missing")
        if got["chargeStaff2JobDivision1"] != second[1]:
            raise _Fail(None, "staff2_job_division_not_set")
        if (got.get("chargeStaff2AccompanyFlag1") == "true") != second[2]:
            raise _Fail(None, "accompany_not_set")
        others = {k: v for k, v in others.items() if not k.startswith("chargeStaff2")}
    if any(v != "-999" for v in others.values()):
        raise _Fail(None, "staff23_not_empty")
    psy_div = _psychiatric_check(got, psychiatric)
    _validate(t, final)
    if dry_run:
        return _out("done", message="dry_run_validated")

    def write():
        body_w = [(k, t.token if k == "tokenValue" else v) for k, v in final]
        html2 = t.request("POST", REGIS_PATH, pairs=body_w, kind="form", write=True,
                          what="regisMonthlyShiftsFromPopup")
        return _verify_add(t, html2, ym, uid, day, start, end, staff, want_job, estimates, before_ids,
                           second=second, psy_div=psy_div)
    why = _post_write(t, write)
    return _out("unknown", message=why) if why else _out("done")


def _verify_add(t, html, ym, uid, day, start, end, staff, want_job, estimates, before_ids, second=None,
                psy_div=None):
    why = _rejected(html)
    if why:
        return why
    t.accept_list_html(html, ym, uid)
    after = kp.rows_on_day([r for r in kp.parse_list_rows(html) if r["ym"] == ym and r["user_id"] == uid], "01", day)
    new = [r for r in after if r["id_detail"] not in before_ids]
    if len(after) != len(before_ids) + 1 or len(new) != 1:
        return f"day_count_mismatch:{len(before_ids)}->{len(after)}"
    n = new[0]
    if (n["start"], n["end"]) != (start, end) or (n["staff"] and n["staff"][0]["id"] not in ("", staff)):
        return "new_row_mismatch"
    ja = t.open_edit(n)
    Ra, Ma = ja["result"], ja.get("monthly") or {}
    now = kp.current_from_popup(Ra, Ma)
    raw = kp.raw_staff_snapshot(Ma)
    got_est = [kp.js_val((d or {}).get("estimationSelected")) for d in Ra.get("estimationDtoList") or []]
    problems = []
    if (now["start"], now["end"]) != (start, end):
        problems.append("time")
    if now["insurance"] != "88":
        problems.append("insurance")
    if got_est[:len(estimates)] != list(estimates):
        problems.append("estimates")
    if raw["chargeStaff1Id"] != staff:
        problems.append("staff1_id")
    if raw["chargeStaff1JobDivision"] != want_job:
        problems.append("staff1_job_division")
    if second:
        if (raw["chargeStaff2Id"], raw["chargeStaff2JobDivision"]) != second[:2]:
            problems.append("staff2")
        if raw["chargeStaff2AccompanyFlag"] != ("true" if second[2] else "false"):
            problems.append("staff2_accompany")
        if raw["chargeStaff3Id"] != "-999":
            problems.append("staff3_not_empty")
    elif raw["chargeStaff2Id"] != "-999" or raw["chargeStaff3Id"] != "-999":
        problems.append("staff23_not_empty")
    psy = _psychiatric_after(Ra, psy_div)
    if psy:
        problems.append(psy)
    return f"after_add_mismatch:{','.join(problems)}" if problems else None


def _check_relation_helpers(rel, multi):
    """ajaxCheckHasRelationHelpers の返りを確かめる。1 人の行は result 0、2・3 人の行は result 1 で、文があれば
    _MULTI_STAFF_WARNING を含むものだけを通す。観察していない返りは推し量らずに RPA へ回す（理由で見分けられる
    ように single / multi と、受けた result か msg_mismatch を付ける）"""
    got_rel = kp.js_val(rel.get("result")) if isinstance(rel, dict) else None
    rel_msg = str(rel.get("message") or "") if isinstance(rel, dict) else ""
    kind = "multi" if multi else "single"
    if got_rel != ("1" if multi else "0"):
        raise _Unsupported(f"has_relation_helpers_unexpected:{kind}:{got_rel}")
    if multi and rel_msg and _MULTI_STAFF_WARNING not in rel_msg:
        raise _Unsupported(f"has_relation_helpers_unexpected:{kind}:msg_mismatch")


def delete_op(t, ym, uid, day, start, end, staff_name, dry_run, two=False, staff2_name="", *, three=False,
              care=False):
    """予定を 1 件消す（http_probe.step_delete の写し）。two（段階 6）は 2 名訪問の行（窓の 2 人目を確かめる）。
    three（F）は職員 3 のいる行も、care（G）は介護保険の行も消す。
    ajaxCheckHasRelationHelpers は、1 人の行は result 0、2・3 人の行（窓の職員 2・3 がいる）は result 1
    （「複数の職員が登録されています。削除すると…」の確認。12/5 の O-D1a・O-D1b、画面と RPA は OK で進む）だけを
    通す。ほかの返りは何も書かずに RPA へ回す。送った後は、その明細が消え、同じ日のほかの明細がそのまま
    残っていることを一覧で確かめる（2 人目の職員の側の予定は、同じ明細なので一緒に消える＝画面の確認どおり。
    2 人目の職員の一覧は読まない）"""
    html = t.load_list(ym, uid)
    entries = _plan_entries(html, ym, uid)
    target, why = _find(entries, day, start, end, staff_name)
    if target is None:
        return _out("fail", "entry_not_found", why or "", why=why)
    before_day = _day_count(entries, day)
    before_ids = {r["id_detail"] for r in kp.rows_on_day(
        [r for r in kp.parse_list_rows(html) if r["ym"] == ym and r["user_id"] == uid], "01", day)}
    row = target["row"]
    R, M, cur, lday, raw = _open_checked(t, target, start, end, two=two, staff2_names=(staff2_name,), three=three,
                                         care=care)
    idd = row["id_detail"]
    multi = raw["chargeStaff2Id"] != "-999" or raw["chargeStaff3Id"] != "-999"
    rel = t.ajax_json(LISTP + "ajaxCheckHasRelationHelpers/", [("idMonthlyDetails", idd), ("daySelected", str(day))],
                      what="ajaxCheckHasRelationHelpers")
    _check_relation_helpers(rel, multi)
    body = t.edit_base_body(row, R, M)
    chk = t.ajax_json(LISTP + "checkDeleteMonthlyShiftsFromPopup/", body, what="checkDeleteMonthlyShiftsFromPopup")
    if not isinstance(chk, dict) or chk.get("result") is not False:
        raise _Fail("delete_not_accepted", "delete_check_rejected")
    if dry_run:
        return _out("done", message="dry_run_validated")

    def write():
        body_w = [(k, t.token if k == "tokenValue" else v) for k, v in body]
        html2 = t.request("POST", DELL_PATH, pairs=body_w, kind="form", write=True, what="dellMonthlyShiftsFromPopup")
        why2 = _rejected(html2)
        if why2:
            return why2
        t.accept_list_html(html2, ym, uid)
        after = kp.rows_on_day([r for r in kp.parse_list_rows(html2) if r["ym"] == ym and r["user_id"] == uid],
                               "01", day)
        if any(r["id_detail"] == idd for r in after):
            return "row_still_present"
        if len(after) != before_day - 1:
            return f"day_count_mismatch:{before_day}->{len(after)}"
        lost = before_ids - {idd} - {r["id_detail"] for r in after}
        if lost:
            return f"other_rows_lost:{','.join(sorted(lost))}"
        return None
    why = _post_write(t, write)
    return _out("unknown", message=why) if why else _out("done")


def move_edit_op(t, ym, uid, c, dry_run, *, psychiatric=False):
    """2 名訪問の行の日だけを、同じ明細の編集 1 回で替える（D・12/6 の O-D2 の画面の手順の写し）。
    本文は窓の値のまま listDayStr だけ新しい日（daySelected は元の日）→ doDisplayHelper（その本文のまま。
    画面が新しい日を選んだときに送る。O-D2 は登録と同じ本文。返りの担当は未選択に戻るが、画面は選び直して
    同じ値を送るので、本文は替えない）→ ajaxCheckHasRelationHelpers（元の日・2 名訪問の行は result 1 の確認で、
    画面は OK で進む）→ validate → 登録。12/6 の T-D は doDisplayHelper を飛ばし、登録は通っても何も
    変わらなかった。担当・職種・同行の印は窓の値のまま。3 人の行は RPA へ回す。
    送った後は、元の日に行が残っていないこと、新しい日の窓の担当 1〜3・職種・印が元と同じことを確かめる"""
    d0, d1 = int(c.date_from), int(c.date_to)
    s0, e0 = _hhmm(c.start_time_from), _hhmm(c.end_time_from)
    s2 = (c.staff2_from or "").strip()
    html = t.load_list(ym, uid)
    entries = _plan_entries(html, ym, uid)
    target, why = _find(entries, d0, s0, e0, c.staff1_from)
    moved, why1 = _find(entries, d1, s0, e0, c.staff1_to)
    if target is None:
        if why == "entry_not_found" and moved is not None:
            return _out("already", message="already_applied")
        return _out("fail", "entry_not_found", why or "")
    if moved is not None or why1 == "ambiguous_entry":
        # 新しい日にもう同じ行がある。動かすと 2 行になるので、どちらを残すかは人が見る
        return _out("fail", "new_date_row_exists", "new_row_already_present")
    before_old, before_new = _day_count(entries, d0), _day_count(entries, d1)
    row = target["row"]
    R, M, cur, _lday, raw_before = _open_checked(t, target, s0, e0, two=True, staff2_names=(s2,))
    est_before = [kp.js_val((d or {}).get("estimationSelected")) for d in R.get("estimationDtoList") or []]
    idd = row["id_detail"]
    base = t.edit_base_body(row, R, M)
    new_day = kp.ymd_slash(ym, d1)
    body = t.edit_base_body(row, R, M, list_day=new_day)
    got = dict(body)
    diff = kp.body_diff_outside(base, body, {"listDayStr"})
    if diff or got.get("listDayStr") != new_day or got.get("daySelected") != str(d0):
        raise _Fail(None, f"body_changed_outside_move:{','.join(diff)}")
    if kp.staff_snapshot(body) != kp.staff_snapshot(base) or got.get("chargeStaff2Id1") != raw_before["chargeStaff2Id"]:
        raise _Fail(None, "staff_not_kept")
    psy_div = _psychiatric_check(got, psychiatric)
    dh = t.ajax_json(POPUP + "doDisplayHelper/", body, what="doDisplayHelper")
    kp.check_display_helper(dh)
    kp.check_display_helper_one_row(dh["monthly"], new_day)
    if any(sid != "-999" and kp.helper_entry(dh["monthly"], sid) is None
           for sid in (got.get(f"chargeStaff{k}Id1", "-999") for k in (1, 2, 3))):
        raise _Fail("staff_not_found", "staff_not_in_doDisplayHelper")
    rel = t.ajax_json(LISTP + "ajaxCheckHasRelationHelpers/", [("idMonthlyDetails", idd), ("daySelected", str(d0))],
                      what="ajaxCheckHasRelationHelpers")
    # 2 名訪問の行で観察したのは result 1（O-D1a・O-D2）だけ。ほかの返りは何も書かずに RPA へ回す
    _check_relation_helpers(rel, True)
    _validate(t, body)
    if dry_run:
        return _out("done", message="dry_run_validated")

    def write():
        final = [(k, t.token if k == "tokenValue" else v) for k, v in body]
        html2 = t.request("POST", REGIS_PATH, pairs=final, kind="form", write=True,
                          what="regisMonthlyShiftsFromPopup")
        why2 = _rejected(html2)
        if why2:
            return why2
        t.accept_list_html(html2, ym, uid)
        rows = [r for r in kp.parse_list_rows(html2) if r["ym"] == ym and r["user_id"] == uid]
        old_rows, new_rows = kp.rows_on_day(rows, "01", d0), kp.rows_on_day(rows, "01", d1)
        if any(r["id_detail"] == idd and r["day"] == d0 for r in old_rows):
            return "old_row_remains"
        if (len(old_rows), len(new_rows)) != (before_old - 1, before_new + 1):
            return f"day_count_mismatch:{before_old},{before_new}->{len(old_rows)},{len(new_rows)}"
        hits = [r for r in new_rows if (r["start"], r["end"]) == (s0, e0)
                and (not r["staff"] or r["staff"][0]["id"] in ("", cur["staff1_id"]))]
        if len(hits) != 1:
            return f"new_row_not_unique:{len(hits)}"
        j = t.open_edit(hits[0])
        Ma = j.get("monthly") or {}
        now = kp.current_from_popup(j["result"], Ma)
        if (now["start"], now["end"], now["staff1_id"]) != (s0, e0, cur["staff1_id"]):
            return "after_values_mismatch"
        problems = []
        if now["insurance"] != cur["insurance"]:
            problems.append("insurance")
        est_after = [kp.js_val((d or {}).get("estimationSelected")) for d in j["result"].get("estimationDtoList") or []]
        if est_after != est_before:
            problems.append("estimates")
        if problems:
            return f"after_move_mismatch:{','.join(problems)}"
        diff2 = kp.snapshot_diff(raw_before, kp.raw_staff_snapshot(Ma))
        if diff2:
            return f"staff_fields_changed_after_write:{','.join(diff2)}"
        return _psychiatric_after(j["result"], psy_div)
    why3 = _post_write(t, write)
    return _out("unknown", message=why3) if why3 else _out("done")


def exists_op(t, ym, uid, day, start, end, staff_name):
    """読むだけ：行があるか（"found"・"absent"・"ambiguous"）"""
    entries = _plan_entries(t.load_list(ym, uid), ym, uid)
    target, why = _find(entries, day, start, end, staff_name)
    return _out("done", found="found" if target is not None else ("ambiguous" if why == "ambiguous_entry"
                                                                   else "absent"))


# =============================================================================
# 1 行（行の種類ごとに段を組み、今の理由のコードで返す）
# =============================================================================

def _guard(fn, t):
    try:
        return fn(t)
    except _Unsupported as e:
        return _out("unsupported", None, e.message)
    except _Fail as e:
        return _out("fail", e.reason, e.message)
    except kp.PopupStop as e:
        if e.reason in _TRANSPORT_STOPS or e.sent_write:
            raise
        return _out("fail", None, ka._summary(e))


def _step(job, fn):
    """1 つの段を接続のスレッドで動かす。返り (結果, 合図)。合図は None・"unknown"（書いたか分からない）・
    "timeout"（接続の仕事の時間切れ＝接続がまだ書いているかもしれない）・"transport"（送る前の通信の失敗）・
    "unsupported"（窓を開いてから対象外と分かった。結果は fail・message は http_not_supported: …）。
    job.user_wrote は、その利用者に書き込みを送ったか（呼び手が利用者ごとに False にする）"""
    job.t.write_sent = False
    try:
        out = job.call(lambda conn: _guard(fn, job.t))
    except Exception as e:  # noqa: BLE001
        job.user_wrote = getattr(job, "user_wrote", False) or job.t.write_sent
        reason = ka._summary(e) if isinstance(e, kp.PopupStop) else _reason(e)
        if reason == "call_timeout":  # 理由のコードは変えず、人が読む文を添える
            return _out("unknown", message=f"{reason}: {WRITE_UNKNOWN_MSG}"), "timeout"
        if job.t.write_sent:
            job.t.unknown_by_exception = True
            return _out("unknown", message=reason), "unknown"
        return _out("fail", None, f"exception:{reason}"), "transport"
    job.user_wrote = getattr(job, "user_wrote", False) or job.t.write_sent
    if out["o"] == "unsupported":
        job.unsupported_why = out["message"]
        return _out("fail", None, f"http_not_supported: {out['message']}"), "unsupported"
    return out, ("unknown" if out["o"] == "unknown" else None)


def _detail(user, c, status, reason=None, message=""):
    d = {"user": user, "date": c.date_from or c.date_to, "action": c.action, "business_type": c.business_type,
         "status": status, "engine": "http"}
    if reason is not None:
        d["reason"] = reason
    if message:
        d["message"] = message
    return d


def _advise(msg):
    """書いたか分からない文に、確かめるお願いを 1 回だけ添える。時間切れ（_step の "timeout"）の文は、
    もう WRITE_UNKNOWN_MSG を持つので添えない（2 回読ませない）"""
    return msg if WRITE_UNKNOWN_MSG in (msg or "") else f"{msg}（{UNKNOWN_ADVICE}）"


def _unknown_msg(msg, tag=None):
    if WRITE_UNKNOWN_MSG in (msg or ""):
        return msg  # 時間切れは確かめに失敗したのではない（verify_failed を頭に付けない）
    tag = tag or ("session_expired_after_send" if "session_expired_after_send" in (msg or "") else "verify_failed")
    return f"{tag}:{msg}（{UNKNOWN_ADVICE}）"


def _simple(user, c, out, fail_reason, unknown_reason, edit=False):
    o = out["o"]
    if o == "done":
        return _detail(user, c, "success")
    if o == "already":
        return _detail(user, c, "skipped", "", "already_applied")
    if o == "unknown":
        return _detail(user, c, "error", unknown_reason, _unknown_msg(out["message"]) if edit
                       else _advise(out['message']))
    return _detail(user, c, "failed", out["reason"] or fail_reason, out["message"])


def _allowed(job, flag, case) -> bool:
    """窓を開いてから分かるケース（H・F）を、このジョブで直接送ってよいか（旗が http で、実地で確かめた）"""
    return (getattr(job, "engines", None) or {}).get(flag) == "http" and _observed(case)


def _opts(job, c) -> dict:
    return {"three": _allowed(job, "apply_three_staff", "three_staff"),
            "psychiatric": _allowed(job, "apply_psychiatric_30min", "psychiatric_30min") and _psychiatric_ready(),
            "care": c.business_type == "介護保険" and _allowed(job, "apply_care_insurance", "care_insurance")}


def apply_one(job, ym, uid, user, c, kind, dry_run):
    """1 行を送る。返り (details の 1 件, 合図)"""
    o = _opts(job, c)
    if kind in ("apply_edit_staff", "apply_edit_time"):
        out, sig = _step(job, lambda t: edit_op(t, ym, uid, c, dry_run, psychiatric=o["psychiatric"]))
        return _simple(user, c, out, "register_failed", "register_failed", edit=True), sig
    if kind == "apply_delete":
        out, sig = _step(job, lambda t: delete_op(t, ym, uid, int(c.date_from), _hhmm(c.start_time_from),
                                                  _hhmm(c.end_time_from), c.staff1_from, dry_run, care=o["care"]))
        return _simple(user, c, out, "delete_error", "delete_not_verified"), sig
    if kind == "apply_add":
        out, sig = _step(job, lambda t: add_op(t, ym, uid, int(c.date_to), _hhmm(c.start_time_to),
                                               _hhmm(c.end_time_to), c.staff1_to, c.service_type, dry_run,
                                               psychiatric=o["psychiatric"]))
        return _simple(user, c, out, "register_failed", "add_may_have_registered"), sig
    if kind == "apply_two_staff_add":
        out, sig = _step(job, lambda t: add_op(t, ym, uid, int(c.date_to), _hhmm(c.start_time_to),
                                               _hhmm(c.end_time_to), c.staff1_to, c.service_type, dry_run,
                                               staff2_name=c.staff2_to, psychiatric=o["psychiatric"]))
        return _simple(user, c, out, "register_failed", "add_may_have_registered"), sig
    if kind == "apply_date_change":
        return move(job, ym, uid, user, c, dry_run)
    if kind == "apply_grade_change":
        return move(job, ym, uid, user, c, dry_run, grade=True)
    if kind == "apply_two_staff":
        if c.action == "delete":
            out, sig = _step(job, lambda t: delete_op(t, ym, uid, int(c.date_from), _hhmm(c.start_time_from),
                                                      _hhmm(c.end_time_from), c.staff1_from, dry_run, two=True,
                                                      staff2_name=c.staff2_from, three=o["three"]))
            return _simple(user, c, out, "delete_error", "delete_not_verified"), sig
        out, sig = _step(job, lambda t: edit_op(t, ym, uid, c, dry_run, two=True, three=o["three"],
                                                psychiatric=o["psychiatric"]))
        return _simple(user, c, out, "register_failed", "register_failed", edit=True), sig
    if kind == "apply_two_staff_change":
        mode = "add" if not (c.staff2_from or "").strip() else "remove"
        out, sig = _step(job, lambda t: edit_op(t, ym, uid, c, dry_run, two=True, staff2_mode=mode,
                                                three=o["three"], psychiatric=o["psychiatric"]))
        return _simple(user, c, out, "register_failed", "register_failed", edit=True), sig
    raise ValueError(kind)


def move(job, ym, uid, user, c, dry_run, grade=False):
    """足して消す（今の _apply_move_with_reorder と同じ順・同じ理由のコード）

    キー（日・開始）が違えば「足す → 消す」（足せなければ何も消さない）。同じなら「消す → 足す →
    だめなら元を足し直す」。どの段も、送った後に確かめられなければ、その先は送らない。
    grade（段階 6・請求区分の変更）：足すのは service_type（新しい区分）、足し直すのは service_type_from
    （元の区分）。足し直せたときの理由は今の RPA と同じ grade_change_rollback。
    12/5（D・E）：2 名訪問の行は、消す・確かめる側を staff2_from の 2 名訪問の行、足す側を staff2_to の
    2 名訪問の追加にする（足し直しは staff2_from）。同行の印は add_op が決める（ACCOMPANY_ON_SELECT）。
    """
    old = (int(c.date_from), _hhmm(c.start_time_from), _hhmm(c.end_time_from), c.staff1_from)
    new = (int(c.date_to), _hhmm(c.start_time_to), _hhmm(c.end_time_to), c.staff1_to)
    s2f, s2t = (c.staff2_from or "").strip(), (c.staff2_to or "").strip()
    o = _opts(job, c)
    old_kw = {"two": bool(s2f), "staff2_name": s2f}  # 消す・確かめる元の行
    D = lambda *a: _detail(user, c, *a)  # noqa: E731
    if not grade and _only_day_moves(c) and _observed("two_staff_move"):
        # D で日だけ替える：同じ明細の編集 1 回（O-D1）。足して消さないので、同行の印も窓の値のまま残る
        out, sig = _step(job, lambda t: move_edit_op(t, ym, uid, c, dry_run, psychiatric=o["psychiatric"]))
        if out["o"] == "unknown":
            return D("error", "register_failed", _unknown_msg(out["message"])), sig
        return _simple(user, c, out, "add_failed_nothing_deleted", "register_failed"), sig
    if (s2f or s2t) and ACCOMPANY_ON_SELECT.get("new_row") not in ("keep", "true", "false"):
        # 2 名訪問の足す段が送れないと分かっているのに消さない（同じキーは先に消すため）。何も書かずに RPA へ
        why = "accompany_default_unobserved:new_row（同行の印の画面の既定を観察していません）"
        if job is not None:
            job.unsupported_why = why
        return D("failed", None, f"http_not_supported: {why}"), "unsupported"
    if aa._needs_add_first(c.date_from, c.start_time_from, c.date_to, c.start_time_to):
        if not dry_run:
            # 足す前に、元の行を窓で確かめる（削除の確認の段まで・書き込みなし）。2 名訪問・固定の様式などが
            # 足した後に分かると、新旧 2 行が残るため（段階 4 の再レビューの指摘・12/5）。試しでは削除の
            # 試しが同じ確かめをするので省く
            p, sig = _step(job, lambda t: delete_op(t, ym, uid, *old, True, **old_kw))
            if sig == "unsupported":
                return D("failed", "add_failed_nothing_deleted", p["message"]), sig
            # 元の行が無いだけなら、今までどおり先へ（すでに反映済みかを足す段で見分ける）。
            # 2 行以上に当たる・窓が開けないなどは、足す前に止める（何も書いていない）
            missing = p.get("reason") == "entry_not_found" and p.get("why") != "ambiguous_entry"
            if p["o"] != "done" and not missing:
                return D("failed", "add_failed_nothing_deleted", p.get("message", "")), sig
        a, sig = _step(job, lambda t: add_op(t, ym, uid, *new, c.service_type, dry_run, staff2_name=s2t,
                                             psychiatric=o["psychiatric"]))
        if a["o"] == "unknown":
            return D("error", "add_may_have_registered", _advise(a['message'])), sig
        if a["o"] == "fail":
            return D("failed", "add_failed_nothing_deleted", a["message"]), sig
        if a["o"] == "already":
            if grade:
                # 足す段の重なりの判定は日・時刻・職員だけで、区分（サービス内容）を比べない。
                # 古い区分のままの行を「済み」と取り違えないよう、何も書かずに止めて人が見る（レビューの指摘・12/5）
                return D("failed", "add_failed_nothing_deleted", "grade_change_target_row_exists; 区分を目で確かめる"), None
            # 新しい行がもうある。元の行も残っていれば、どちらを消すかは人が見る（ここでは何も消さない）
            x, sig = _step(job, lambda t: exists_op(t, ym, uid, *old))
            if x["o"] != "done":
                return D("failed", "add_failed_nothing_deleted", x["message"]), sig
            if x["found"] == "absent":
                return D("skipped", "", "already_applied"), None
            return D("failed", "old_row_remains_duplicate", "new_row_already_present"), None
        r, sig = _step(job, lambda t: delete_op(t, ym, uid, *old, dry_run, **old_kw))
        if r["o"] == "unknown":
            return D("error", "delete_not_verified", _advise(f"new_row_added; {r['message']}")), sig
        if r["o"] == "fail":
            reason = "old_row_remains_ambiguous" if r.get("why") == "ambiguous_entry" else "old_row_remains_duplicate"
            return D("failed", reason, r["message"]), sig
        return D("success"), None

    # 同じキー：消す → 足す → だめなら元を足し直す
    r, sig = _step(job, lambda t: delete_op(t, ym, uid, *old, dry_run, **old_kw))
    if r["o"] == "unknown":
        return D("error", "delete_not_verified", _advise(r['message'])), sig
    if r["o"] == "fail":
        return D("failed", r["reason"] or "delete_error", r["message"]), sig
    a, sig = _step(job, lambda t: add_op(t, ym, uid, *new, c.service_type, dry_run, check_existing=False,
                                         staff2_name=s2t, psychiatric=o["psychiatric"]))
    if a["o"] == "done":
        return D("success"), None
    if a["o"] == "unknown":
        return D("error", "add_may_have_registered", _advise(a['message'])), sig
    back = c.service_type_from or c.service_type
    if grade and not (c.service_type_from or "").strip():
        # 今の RPA と同じ：元の区分が分からないまま足し直さない（classify が外すので、ここには来ない）
        return D("failed", "grade_change_rollback_no_source", a["message"]), sig
    b, sig2 = _step(job, lambda t: add_op(t, ym, uid, *old, back, dry_run, check_existing=False, staff2_name=s2f,
                                          psychiatric=o["psychiatric"]))
    if b["o"] == "done":
        return D("failed", "grade_change_rollback" if grade else "add_failed_rolled_back", a["message"]), sig
    if b["o"] == "unknown":
        return D("error", "add_failed_row_lost", _advise(f"rollback: {b['message']}")), sig2
    return D("failed", "add_failed_row_lost", f"{a['message']} / rollback: {b['message']}"), sig2 or sig


# =============================================================================
# ジョブ
# =============================================================================

def _rpa_skip_detail(c, reason, status="skipped", message=""):
    """RPA の分の行（今の run_auto_apply の details と同じ形）"""
    if c.is_event():
        d = {"staff": c.staff1_to, "date": c.date_to, "action": "event_add", "business_type": c.business_type,
             "status": status, "reason": reason, "engine": "rpa"}
    else:
        d = {"user": c.user_name, "date": c.date_from or c.date_to, "action": c.action,
             "business_type": c.business_type, "status": status, "reason": reason, "engine": "rpa"}
    if message:
        d["message"] = message
    return d


def run_apply_mixed(rpa_run, corrections, http_users, rpa_rows, *, month, headless, dry_run, correction_sheet,
                    progress_callback=None, session=None, log=print, sleep=time.sleep, clock=time.monotonic,
                    http_events=(), read_week=None, engines=None) -> dict:
    """http の利用者を先に直接送り、次に http のイベントの行、終わってから残りを run_auto_apply へ 1 回で渡す。
    engines は窓を開いてから分かるケース（3 人の行・精神の 30 分）を直接送ってよいかを見るのに使う"""
    start_ts = time.time()
    schedule = [c for c in corrections if c.is_schedule()]
    http_event_ids = {id(c) for c in http_events}
    events = [c for c in corrections if c.is_event() and (c.action == "add" or id(c) in http_event_ids)]
    result = {"total": len(corrections), "schedule_total": len(schedule), "event_total": len(events),
              "success": 0, "failed": 0, "skipped": 0, "unknown": 0, "warnings": [], "details": [],
              "engine": "http+rpa" if rpa_rows else "http"}
    processed = 0

    def progress(phase, name):
        if progress_callback:
            progress_callback({"processed": processed, "total": len(corrections), "phase": phase,
                               "current_name": name, "success": result["success"], "failed": result["failed"],
                               "skipped": result["skipped"], "unknown": result["unknown"]})

    def _key(d):
        # 送らなかった行 (前の行が書けたか分からない・失敗が続いた) は、status が skipped でも
        # 失敗に数える。らく助は終わった後これを失敗として扱うので、実行中の数とそろえる。
        if d.get("reason") == NOT_ATTEMPTED:
            return "failed"
        return {"success": "success", "skipped": "skipped"}.get(d["status"], "failed")  # error も failed に数える

    def record(d, phase="phase1"):
        nonlocal processed
        result["details"].append(d)
        result[_key(d)] += 1
        result["unknown"] += d["status"] == "error"
        processed += 1
        progress(phase, d.get("user") or d.get("staff") or "")

    def unrecord(from_index):
        """RPA へ回す利用者の、もう載せた行を外す（どれも書いていない）"""
        nonlocal processed
        for d in result["details"][from_index:]:
            result[_key(d)] -= 1
            result["unknown"] -= d["status"] == "error"
            processed -= 1
        del result["details"][from_index:]

    progress("initializing", "")
    n_http = sum(len(cs) for _, cs in http_users)
    log(f"apply(http): 開始 http {n_http}件（利用者 {len(http_users)}名）・イベント {len(http_events)}件・"
        f"rpa {len(rpa_rows)}件 dry_run={dry_run}")
    sess = session or get_session()
    ym = month.replace("-", "")
    stop = None  # None・"stopped"（止める合図）・"page_broken"・"write_unverified"
    # RPA の分も送らないか。通信の失敗が続いた・接続の仕事の時間切れ（接続がまだ書いているかもしれない）のとき。
    # ほかの「書いたか分からない」（確かめの違い・送った後のセッション切れ）は、http の残りだけ止め、
    # 接続の仕事は終わっているので RPA の分（ほかの利用者）は送る（GAS_APPLY_COMPLETION_SPEC.md §9-4）
    hold_rpa = False
    unknown_rows = 0
    transport_failures = 0

    def after_unknown(t):
        """「書いたか分からない」行の後。返りは止める理由（None なら続ける）。送った後の例外（通信が切れた など）は
        通信の失敗に数え（続く数を戻さない）、返りの確かめの違いだけを「接続は動いている」として数を戻す。
        1 回のジョブで STOP_AFTER_UNKNOWN_ROWS 行になったら、http の残りも RPA の分も送らない（12/5 レビュー M1）"""
        nonlocal unknown_rows, transport_failures, hold_rpa
        unknown_rows += 1
        if getattr(t, "unknown_by_exception", False):
            transport_failures += 1
        else:
            transport_failures = 0
        if unknown_rows >= STOP_AFTER_UNKNOWN_ROWS:
            hold_rpa = True
            log(f"apply(http): 書いたか分からない行が {unknown_rows} 件になったので、http の残りも RPA の分も送りません")
            return "write_unverified"
        if transport_failures >= STOP_AFTER_TRANSPORT_FAILURES:
            hold_rpa = True
            log(f"apply(http): 通信の失敗が {transport_failures} 回続いたので止めます")
            return "page_broken"
        return None

    rerouted = {}  # 利用者 → 理由（窓を開いてから対象外と分かり、何も書く前に RPA へ回した）
    with ka._job_scope(sess):
        job = ka._Job(sess, sleep, clock)
        job.t = ApplyTransport(sleep=sleep, clock=clock)
        job.engines = dict(engines or {})
        if http_users:
            progress("setup", "接続のセッションで利用者の一覧を読んでいます")
            users = job.call(lambda conn: job.t.load_users())  # 読めなければジョブごと失敗（何も書いていない）
        for user, items in http_users:
            if stop is None and is_stop_requested():
                stop = "stopped"
            if stop == "stopped":
                break
            if stop:
                for c, _ in items:
                    record({**_detail(user, c, "skipped", NOT_ATTEMPTED), "message": _stop_note(stop)})
                continue
            uid, note = ka.resolve_user(users, user)
            if not uid:
                for c, _ in items:
                    record(_detail(user, c, "skipped", "user_not_found", note or ""))  # 今の RPA と同じ skipped
                continue
            job.user_wrote = False
            first = len(result["details"])
            user_stop = None  # この利用者だけ止める（書いたか分からない行の後。ほかの利用者は続ける）
            for c, kind in items:
                if stop is None and is_stop_requested():
                    stop = "stopped"
                if stop == "stopped":
                    break
                if stop or user_stop:
                    record({**_detail(user, c, "skipped", NOT_ATTEMPTED), "message": _stop_note(stop or user_stop)})
                    continue
                job.t.unknown_by_exception = False
                d, sig = apply_one(job, ym, uid, user, c, kind, dry_run)
                if sig == "unsupported" and not job.user_wrote:
                    unrecord(first)
                    rerouted[user] = job.unsupported_why
                    log(f"apply(http): {c.action}/{kind} は直接送れない行でした。この利用者は RPA で送ります")
                    break
                record(d)
                log(f"apply(http): {c.action}/{kind} → {d['status']} {d.get('reason') or ''}")
                if sig == "timeout":
                    stop = "write_unverified"
                    hold_rpa = True
                    log("apply(http): 接続の仕事が時間切れになったので、http の残りも RPA の分も送りません")
                elif sig == "unknown":
                    # 12/5：1 件の「書いたか分からない」で残りを全部飛ばさない。この利用者の残りだけ送らない
                    # （利用者の中の順を保つ）。接続の仕事は終わっているので、ほかの利用者は続ける
                    user_stop = "write_unverified"
                    stop = after_unknown(job.t)
                    if not stop:
                        log("apply(http): 書いたか分からない行があるので、この利用者の残りは送りません（ほかの方は続けます）")
                elif sig == "transport":
                    transport_failures += 1
                    if transport_failures >= STOP_AFTER_TRANSPORT_FAILURES:
                        stop = "page_broken"
                        hold_rpa = True
                        log(f"apply(http): 通信の失敗が {transport_failures} 回続いたので止めます")
                else:
                    transport_failures = 0

        if http_events:
            from lib import kaipoke_events as kev
            ejob = kev._new_job(sess, sleep, clock)
            for c in http_events:
                if stop is None and is_stop_requested():
                    stop = "stopped"
                if stop == "stopped":
                    break
                if stop:
                    record({**kev.event_detail(c, "skipped", NOT_ATTEMPTED), "message": _stop_note(stop)}, "phase2")
                    continue
                ejob.t.unknown_by_exception = False
                d, sig = kev.apply_event_row(ejob, month, c, dry_run, read_week or kev.read_week_html)
                record(d, "phase2")
                log(f"apply(http): {d['action']} → {d['status']} {d.get('reason') or ''}")
                if sig == "timeout":
                    stop = "write_unverified"
                    hold_rpa = True
                    log("apply(http): 接続の仕事が時間切れになったので、http の残りも RPA の分も送りません")
                elif sig == "unknown":
                    # 12/5：イベントは 1 件ずつ独立（足す前に同じイベントの有無を見る）。この行だけ error にして続ける
                    stop = after_unknown(ejob.t)
                    if not stop:
                        log("apply(http): 書いたか分からないイベントがあります（要目視）。ほかの行は続けます")
                elif sig == "transport":
                    transport_failures += 1
                    if transport_failures >= STOP_AFTER_TRANSPORT_FAILURES:
                        stop = "page_broken"
                        hold_rpa = True
                        log(f"apply(http): 通信の失敗が {transport_failures} 回続いたので止めます")
                else:
                    transport_failures = 0

    rpa_ids = {id(c) for c in rpa_rows}
    rpa_rows = [c for c in corrections if id(c) in rpa_ids or (c.is_schedule() and c.user_name in rerouted)]
    if rerouted:
        result["engine"] = "http+rpa"
    # run_auto_apply は始めに止める合図を消すので、呼ぶ前にもう一度見る（最後の http の行の間の合図を失わない）
    if rpa_rows and stop is None and is_stop_requested():
        stop = "stopped"
    signal = stop == "stopped" or (rpa_rows and is_stop_requested())
    if stop:
        result["stopped"] = True
        if stop != "stopped":
            result["stop_reason"] = stop
    if rpa_rows and signal:
        result["stopped"] = True  # 止める合図：RPA の分は送らない（今の RPA と同じく details に載せない）
    elif rpa_rows and hold_rpa:
        for c in rpa_rows:
            if c.is_schedule() or (c.is_event() and c.action == "add"):
                record(_rpa_skip_detail(c, NOT_ATTEMPTED, message=_stop_note(stop)))
    elif rpa_rows:
        _run_rpa_part(rpa_run, rpa_rows, result, month=month, headless=headless, dry_run=dry_run,
                      correction_sheet=correction_sheet, progress_callback=progress_callback,
                      offset=lambda: processed, total=len(corrections), log=log, rerouted=rerouted)
    result["execution_time_sec"] = round(time.time() - start_ts, 1)
    result["completed_at"] = _dt.datetime.now().isoformat()
    log(f"apply(http): 完了 success={result['success']} failed={result['failed']} skipped={result['skipped']} "
        f"unknown={result['unknown']}")
    return result


def _stop_note(stop):
    return {"write_unverified": "前の行が書いたか分からないため送っていません",
            "page_broken": "通信の失敗が続いたため送っていません"}.get(stop, "")


# RPA の分の行が書いたか分からないときの理由（今の「書いたか分からない」のコードを使う）
_RPA_UNKNOWN_REASON = {"add": "add_may_have_registered", "date_change": "add_may_have_registered",
                       "delete": "delete_not_verified", "edit": "register_failed"}


def _rpa_row_key(c):
    if c.is_event():
        return ("e", c.staff1_to, c.date_to)
    return ("u", c.user_name, c.date_from or c.date_to, c.action)


def _rpa_detail_key(d):
    if d.get("action") == "event_add":
        return ("e", d.get("staff"), d.get("date"))
    return ("u", d.get("user"), d.get("date"), d.get("action"))


def _run_rpa_part(rpa_run, rows, result, *, month, headless, dry_run, correction_sheet, progress_callback,
                  offset, total, log, rerouted=None):
    """残りの行を今の run_auto_apply に 1 回で渡す（絞り込みは済んでいるので、引数の絞り込みは渡さない）

    RPA の分が例外で止まった・返りに無い行は、書いたか分からないので error（要目視）にして数える
    （らく助が通知する）。ただし止める合図で止まったとき（stopped で stop_reason なし）は、今の RPA と同じく
    残りを載せない。rerouted（利用者 → 理由）の行には message「rerouted_to_rpa: …」を付ける。
    """
    rerouted = rerouted or {}
    sheet = Path(correction_sheet).with_name("correction_sheet_rpa_part.json")
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_text(json.dumps({"corrections": [dataclasses.asdict(c) for c in rows]}, ensure_ascii=False,
                                indent=2), encoding="utf-8")
    base = {k: result[k] for k in ("success", "failed", "skipped", "unknown")}
    done = offset()
    sent = [c for c in rows if c.is_schedule() or (c.is_event() and c.action == "add")]  # RPA が details に載せる行

    def on_progress(p):
        if progress_callback:
            progress_callback({**p, "processed": done + (p.get("processed") or 0), "total": total,
                               **{k: base[k] + (p.get(k) or 0) for k in base}})

    def note(d):
        why = rerouted.get(d.get("user")) if d.get("action") != "event_add" else None
        if why:
            d["message"] = f"rerouted_to_rpa: {why}" + (f"; {d['message']}" if d.get("message") else "")
        return d

    def unknown_rows(cs, what):
        for c in cs:
            action = "add" if c.is_event() else c.action
            result["details"].append(note(_rpa_skip_detail(
                c, _RPA_UNKNOWN_REASON.get(action, "register_failed"), status="error",
                message=f"rpa_part_failed: {what}; 要目視")))
            result["failed"] += 1
            result["unknown"] += 1

    log(f"apply: 残りの {len(rows)}件を RPA で送ります")
    try:
        r = rpa_run(correction_sheet=str(sheet), month=month, headless=headless, dry_run=dry_run,
                    progress_callback=on_progress) or {}
    except Exception as e:  # noqa: BLE001
        # RPA の分は結果が分からない。送った行を全部 error（要目視）にする
        log(f"apply: RPA の分が止まりました（{type(e).__name__}）")
        result["rpa_error"] = str(e)[:300]
        result["warnings"].append({"type": "rpa_error", "message": f"RPA の分が途中で止まりました: {str(e)[:200]}"})
        unknown_rows(sent, type(e).__name__)
        return
    got = {}
    for d in r.get("details") or []:
        result["details"].append(note({**d, "engine": "rpa"}))
        k = _rpa_detail_key(d)
        got[k] = got.get(k, 0) + 1
    for k in ("success", "failed", "skipped"):
        result[k] += r.get(k) or 0
    result["unknown"] += sum(1 for d in r.get("details") or [] if d.get("status") == "error")
    result["warnings"].extend(r.get("warnings") or [])
    if r.get("stopped"):
        result["stopped"] = True
    if r.get("stop_reason"):
        result["stop_reason"] = r["stop_reason"]
    if r.get("stopped") and not r.get("stop_reason"):
        return  # 止める合図：残りは載せない（今の RPA と同じ）
    missing = []
    for c in sent:
        k = _rpa_row_key(c)
        if got.get(k):
            got[k] -= 1
        else:
            missing.append(c)
    if missing:
        log(f"apply: RPA の返りに無い行が {len(missing)}件あります（要目視）")
        unknown_rows(missing, "not_in_result")


def apply_with_engine(rpa_run, *, correction_sheet, month, headless, dry_run, limit=None, action_filter=None,
                      business_type_filter=None, target_users=None, progress_callback=None, log=print,
                      engines: dict | None = None, session=None, sleep=time.sleep, clock=time.monotonic,
                      read_week=None) -> dict:
    """/api/apply の入口。旗が全部 rpa（既定）か、http に当たる利用者・イベントの行がなければ rpa_run を今のまま呼ぶ"""
    rpa_args = dict(correction_sheet=correction_sheet, month=month, headless=headless, dry_run=dry_run, limit=limit,
                    action_filter=action_filter, business_type_filter=business_type_filter,
                    target_users=target_users, progress_callback=progress_callback)
    engines = engines or load_engine_config()
    if all(engines.get(op, DEFAULT_ENGINE) != "http" for op in APPLY_ENGINE_OPS + ("events_write", "events_delete")):
        return with_unknown_counts(rpa_run(**rpa_args))
    corrections = filter_corrections(load_correction_sheet(correction_sheet), limit, action_filter,
                                     business_type_filter, target_users)
    http_users, rpa_rows = plan_routes(corrections, engines)
    over = event_delete_overflow(rpa_rows, engines)
    http_events, rpa_rows = plan_event_routes(rpa_rows, engines)
    if not http_users and not http_events:
        return with_unknown_counts(_with_event_delete_guard(rpa_run(**rpa_args), over, log))
    return with_unknown_counts(_with_event_delete_guard(
        run_apply_mixed(rpa_run, corrections, http_users, rpa_rows, month=month, headless=headless,
                        dry_run=dry_run, correction_sheet=correction_sheet, progress_callback=progress_callback,
                        session=session, log=log, sleep=sleep, clock=clock, http_events=http_events,
                        read_week=read_week, engines=engines), over, log))


def with_unknown_counts(result):
    """返りに unknown（status=error の行の数）と failed_only（failed − unknown）を付ける。
    failed は今までどおり error の行も含む（らく助の古い版が failed を読むため変えない）"""
    if isinstance(result, dict):
        details = result.get("details") or []
        result["unknown"] = sum(1 for d in details if isinstance(d, dict) and d.get("status") == "error")
        result["failed_only"] = max(0, (result.get("failed") or 0) - result["unknown"])
    return result


def _with_event_delete_guard(result, over, log):
    """削除の行が多すぎて送らなかったことを warnings に書く（RPA は削除を送らないので、黙って消えないように）"""
    if over and isinstance(result, dict):
        msg = (f"イベントの削除の行が {over} 件あり、1 回の上限（{EVENT_DELETE_MAX_PER_RUN} 件）を超えたので、"
               "削除はどれも送っていません。差分が正しいかを確かめ、要る削除はカイポケで行ってください")
        result.setdefault("warnings", []).append({"type": "event_delete_guard", "message": msg})
        log(f"apply(http): {msg}")
    return result
