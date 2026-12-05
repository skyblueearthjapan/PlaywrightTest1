# -*- coding: utf-8 -*-
"""立ち会いの書き込みの試し（T-A〜T-E）を 1 件ずつ流す道具。

設計: CareFlow02 docs/plans/kaipoke-rpa-remaining-http-design-2026-12-05.md（§7・§8-4・§9 の手順）
前の試しの形: 全面設計 §13-4・§13-6（箱の中の別の写し /tmp/<dir> で lib を動かす・本番の旗と lib は触らない）

置き方（VPS の上。本番の /app の lib・commands・config は触らない）:

    cd /root/PlaywrightTest1 && git fetch origin && \\
      git archive <ブランチ> lib tools commands | docker exec -i kaipoke-api sh -c \\
      'rm -rf /tmp/attended && mkdir -p /tmp/attended && tar -x -C /tmp/attended'

使い方（箱の中。ログイン情報は本番の RPA と同じ /app/.env から読み、表示しない）:

    docker exec -w /tmp/attended kaipoke-api python tools/attended_case.py --case T-A \\
        --user-id 11801866 --day 28 --start 09:30 --end 10:05 --staff1 4592005 --staff2 4465191 \\
        --service psy-jun [--write] [--revert] [--retry-revert] [--compare-to T-A] [--state-dir /tmp/attended_state]

状態（state）の置き場は置き方の /tmp/attended の外（既定 /tmp/attended_state・--state-dir で替える）。置き直し
（rm -rf /tmp/attended）で消えないように。前向きに書いたら、その都度 docker cp で VPS の上へ写しておく（§9）

1 回の起動でする段（どれも 1 行の JSON を出す。患者様・職員のお名前は出さない＝内部 ID か伏せた印）
  1 status   RPA の口 /api/status が空いているか（current_task・job・接続の busy）。空いていなければ止める
  2 csv      事業所全体の月の予定の CSV を直接の取得で取り、sha256・行数・対象の方の行（伏せた形）を出す
  2b precheck 試しの前の CSV の対象の方の行が、思っている形か（元の行がちょうど 1 行・区分・職員１・職員２、
             足す先・移す先に同じ時刻の行が無い）。--write のときは違えば止める
  3 dryrun   本番と同じ部品（plan_routes → run_apply_mixed → apply_one → edit_op/add_op/move/delete_op）で
             dry_run。振り分け（route の種類と要る旗、旗を本番の値・リポジトリの既定で見たときの行き先）と、
             送る本文の欄の名前（validate・削除の確認まで）を出す
  4 write    --write のときだけ。HTTP_OBSERVED のそのケースだけをこのプロセスの中で True にして送る
             （リポジトリの既定も本番の config/engine.json も変えない）。旗もこのプロセスの中だけで http。
             書き込みの本文は、送る前に dry_run の同じ段の本文（validate・削除の確認）と tokenValue のほかを
             全部比べ、違えば送らずに止める。同じ段で削除を送った後の追加（と足し直し）だけは、画面の状態の欄
             （_SCREEN_STATE：daySelected・nameScreen）の違いを soft_diff として出して止めない。ほかの欄は
             全部同じでなければ送らない（許す欄を名指しする）。足し直しは dry_run の追加と区分の欄のほかが同じで、
             区分の欄が元の行（削除の確かめの本文）と同じときだけ送る。
             一度止めたら、その後の書き込み（足し直しも）は送らない。書いた直後に /api/status をもう一度出す
  5 diff     書いた後に CSV を取り直し、行のハッシュの集合の差・対象の方の行・職員２/職種２/同行２ を出す
  6 revert   --revert は逆の操作（T-A↔T-B・T-C は消す・T-D は日を戻す・T-E は区分を戻す）。--write と組むと
             送り、CSV の行（数つきの集合）が試しの前（state/<ケース>.json）と同じかを出す（restored）。
             試しの間に RPA の job が動いたか（rpa_job_ran_during_test：job の id・started_at を前向きと戻しの
             status の各点で比べる。読めない点があれば null）、各点で RPA の仕事（current_task）が見えたか
             （rpa_task_seen_at_checks）、ほかの方の行だけが変わったか（concurrent_edit_suspected）も出す。
             対象の方の行は戻ったが、ほかの方の行だけが変わったときは、警告を出して数字 5 で終え、記録は
             戻し済み（.reverted.json）にする
  7 end      RPA の状態・本番の config/engine.json が試しの前と同じか

守り
  - --write が無ければ何も書かない（dry_run だけ）。dry_run が success でなければ書かない
  - 書く前にもう一度 /api/status を見る。RPA が動いていれば止める
  - RPA は呼ばない（振り分けが RPA に回る形なら、書く前に止める。窓を開いてから RPA へ回す形が出たら、
    RPA の代わりの作り物が skipped を返すだけ）
  - 同じケースの前向きの書き込みは 1 回だけ（state/<ケース>.json があれば止める。戻すと .reverted に替わる）
  - T-D・T-E の --write は state/T-C.json があるときだけ。T-C.json の行（月・利用者・日・時刻・職員・区分）と
    引数が合わなければ止める（対象が T-C で足した試しの行であること。T-D で日を替えた後は替えた先の日、
    T-E で区分を替えた後は替えた先の区分。T-E の戻しの --to-service は T-E.json の替えた先の区分）
  - 戻しの書き込みも 1 回だけ（送る前に state/<ケース>.revert_sent.json を書く。もう一度は --retry-revert）
  - 箱の中でログインすると、PO の Chrome のカイポケのセッションが切れることがある（同じアカウントのため）
  - 本番の接続（api_server の中）とは別のログイン。本番の接続は次の仕事でログインし直す
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import csv
import datetime as _dt
import hashlib
import io
import json
import os
import re
import secrets
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from commands import auto_apply as aa  # noqa: E402
from lib import kaipoke_actual as ka  # noqa: E402
from lib import kaipoke_apply as kap  # noqa: E402
from lib.diff_engine import Correction  # noqa: E402
from lib.kaipoke_session import export_csv_op, load_engine_config  # noqa: E402

RPA_STATUS_URL = "http://127.0.0.1:5000/api/status"
PROD_CONFIG = Path("/app/config/engine.json")
STATE_DIR = "/tmp/attended_state"  # 置き方の /tmp/attended の外（置き直しで消さない）
MEDICAL = "医療保険"

SERVICES = {"psy-jun": "精神基本療養費Ⅰ・准看", "psy-sei": "精神基本療養費Ⅰ・正看",
            "gen-jun": "基本療養費Ⅰ・准看", "gen-sei": "基本療養費Ⅰ・正看"}

# ケース → (前向きで True にする HTTP_OBSERVED, 戻しで True にする HTTP_OBSERVED, 前向きの形, 戻しの形)
CASES = {
    "T-A": (("two_staff_change",), ("two_staff_change",), "2 人目を足す", "2 人目を外す（T-B の形）"),
    "T-B": (("two_staff_change",), ("two_staff_change",), "2 人目を外す", "2 人目を足し戻す（T-A の形）"),
    "T-C": (("two_staff_add",), (), "2 名の行を足す", "足した 2 名の行を消す（旗 apply_two_staff・観察済み）"),
    "T-D": (("two_staff_move",), ("two_staff_move",), "2 名の行の日を替える（編集 1 回）", "日を戻す（編集 1 回）"),
    "T-E": (("two_staff_add",), ("two_staff_add",), "2 名の行の区分を替える（消して足す）", "区分を戻す"),
}

# 送る本文のうち値も出す欄（内部 ID・職種・印・日・時刻・区分。お名前・自由な文は無い）
_SHOW = re.compile(r"^(chargeStaff[123](Id|JobDivision|AccompanyFlag)1|listDayStr|daySelected|idMonthlyDetails|"
                   r"inPopupEstimate[123]|inPopupEstimationTimeDivision|inPopupInsuranceDivision|inPopupPopupMode|"
                   r"inPopup(Start|End)(Hour|Minute1|Minute2))$")
# 削除を送った後の追加・足し直しで、dry_run と違ってよい欄（許す欄を名指しする。ほかの欄は全部同じでなければ送らない）。
# どちらも add_op が一覧の画面の値（t.popup_static の daySelected・nameScreen：lib/kaipoke_apply.py の add_op の
# common）から入れる画面の状態で、削除の後に読み直す一覧で替わりうる（12/5 の T-E の作り物の試しで daySelected）。
# ほかの欄は、替わる証拠（観察の記録・lib のコード）が無いので許さない（違いは止める）
_SCREEN_STATE = re.compile(r"^(daySelected|nameScreen)$")
_GRADE = re.compile(r"^(inPopupEstimate\d+|inPopupEstimationTimeDivision)$")  # 足し直しで元の行の値になる欄
_WATCH = ("doDisplayHelper", "validateMonthlyService", "ajaxCheckHasRelationHelpers",
          "checkDeleteMonthlyShiftsFromPopup", "regisMonthlyShiftsFromPopup", "dellMonthlyShiftsFromPopup")

CSV_COLS = {"staff1": "職員名１", "job1": "職種１", "staff2": "職員名２", "job2": "職種２", "acc2": "同行２",
            "staff3": "職員名３", "job3": "職種３", "acc3": "同行３", "date": "日付", "user": "利用者",
            "business": "業務種別", "service": "サービス内容", "start": "開始時間", "end": "終了時間",
            "minutes": "提供時間（分）", "note": "備考"}


class Abort(Exception):
    """止める（書いていない）。reason は短いコード"""

    def __init__(self, reason, **info):
        super().__init__(reason)
        self.reason = reason
        self.info = info


# =============================================================================
# 出力（お名前を必ず伏せる）
# =============================================================================

class Out:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.names = {}  # お名前 → 伏せた印

    def hide(self, name, token):
        n = (name or "").strip()
        if n and n not in ("-", "未割当"):
            for v in {n, n.replace("　", " "), n.replace(" ", ""), n.replace("　", ""),
                      aa.normalize_name(n), aa.normalize_name(n).replace(" ", "")}:
                if v:
                    self.names[v] = token

    def mask(self, text: str) -> str:
        for name in sorted(self.names, key=len, reverse=True):
            text = text.replace(name, self.names[name])
        return text

    def emit(self, step, **data):
        line = self.mask(json.dumps({"step": step, **data}, ensure_ascii=False, default=str))
        print(line, file=self.stream, flush=True)
        return data


# =============================================================================
# 1 status
# =============================================================================

def fetch_status(timeout=5.0):
    token = os.environ.get("KAIPOKE_API_TOKEN", "")
    req = urllib.request.Request(RPA_STATUS_URL, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310（127.0.0.1 の固定の URL）
        return json.loads(r.read().decode("utf-8"))


def status_view(st) -> dict:
    """/api/status の要るところだけ（秘密は無い）。busy は止める理由（空いていれば None）"""
    if not isinstance(st, dict):
        return {"busy": "rpa_status_unreadable"}
    ct, job, ses = st.get("current_task") or {}, st.get("job") or {}, st.get("session") or {}
    busy = ("rpa_running" if ct.get("running") else "rpa_job_running" if job.get("state") == "running"
            else "connector_busy" if ses.get("busy") else "stop_requested" if st.get("stop_requested") else None)
    return {"busy": busy, "current_task": {k: ct.get(k) for k in ("running", "command", "started_at")},
            "job": {k: job.get(k) for k in sorted(job) if k in ("state", "id", "job_id", "kind", "started_at")},
            "connector": {k: ses.get(k) for k in ("started", "busy", "logged_in", "logins", "relogins", "last_error")}}


def check_idle(out, fetch, label):
    try:
        v = status_view(fetch())
    except Exception as e:  # noqa: BLE001
        raise Abort("rpa_status_unreachable", error=type(e).__name__) from None
    out.emit("status", when=label, **v)
    if v["busy"]:
        raise Abort(v["busy"])
    return v


def _job_mark(view):
    """status_view の job の見分け（id・job_id・started_at）。読めなければ None"""
    if not isinstance(view, dict) or not isinstance(view.get("job"), dict):
        return None
    j = view["job"]
    return [j.get("id"), j.get("job_id"), j.get("started_at")]


def rpa_activity(points) -> dict:
    """前向きと戻しの /api/status の各点（古い順）から、試しの間に RPA が動いたか。
    rpa_job_ran_during_test：job の印（id・started_at。終わっても残る）が点のあいだで変われば真。最初と最後の
    点が読めて変わらなければ偽。読めない点があって変わりも見えなければ null（分からない）。
    rpa_task_seen_at_checks：どこかの点で current_task が動いていた・command か started_at が入っていれば真。
    current_task は終わると空に戻るので、偽は「見た時点では動いていなかった」だけ。読めない点があれば null"""
    marks = [_job_mark(v) for v in points]
    known = [m for m in marks if m is not None]
    if any(m != known[0] for m in known):
        job = True
    elif len(marks) >= 2 and marks[0] is not None and marks[-1] is not None and len(known) == len(marks):
        job = False
    else:
        job = None
    tasks = [v.get("current_task") if isinstance(v, dict) else None for v in points]
    seen = any(isinstance(t, dict) and (t.get("running") or t.get("command") or t.get("started_at")) for t in tasks)
    task = True if seen else (False if points and all(isinstance(t, dict) for t in tasks) else None)
    return {"rpa_job_ran_during_test": job, "rpa_task_seen_at_checks": task}


def file_sha(path: Path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


# =============================================================================
# 2・5 CSV（行はハッシュと伏せた形だけを持つ。CSV のファイルは読んだらすぐ消す）
# =============================================================================

def load_salt(state_dir: Path) -> str:
    p = state_dir / ".salt"
    if not p.exists():
        state_dir.mkdir(parents=True, exist_ok=True)
        p.write_text(secrets.token_hex(16), encoding="utf-8")
        os.chmod(p, 0o600)
    return p.read_text(encoding="utf-8").strip()


def _h(salt, text, n=8):
    return hashlib.sha256((salt + "\x00" + text).encode("utf-8")).hexdigest()[:n]


def _csv_day(v, y=None, m=None):
    """CSV の日付の欄 → 日（int）。本番の CSV は日だけ（"28"・"3"）。"2026/12/28"・"12/28"・"2026-12-28" も読む。
    年・月が書いてあれば y・m と比べ、違えば None（ほかの月の行）。読めなければ None"""
    parts = re.findall(r"\d+", v or "")
    if not parts or len(parts) > 3:
        return None
    if len(parts) == 3 and y is not None and (int(parts[0]), int(parts[1])) != (int(y), int(m)):
        return None
    if len(parts) == 2 and m is not None and int(parts[0]) != int(m):
        return None
    return int(parts[-1])


def _norm(name):
    return aa._normalize_staff_text(name or "")


def snapshot(body: bytes, user_name: str, staff_ids: dict, salt: str, month: str | None = None) -> dict:
    """CSV（cp932）→ sha256・行数・行のハッシュ（数つき）・伏せた行・対象の方の行。
    staff_ids は {そろえた職員名: 内部 ID}（当たれば staff:ID、ほかは s:ハッシュ）。month（"2026-12"）は対象の方の行の並べ替えで日を読むときに使う"""
    y, m = month.split("-") if month else (None, None)
    text = body.decode("cp932")
    rows = list(csv.DictReader(io.StringIO(text)))
    target = _norm(user_name)

    def staff(v):
        v = (v or "").strip()
        if v in ("", "-"):
            return v
        sid = staff_ids.get(_norm(v))
        return f"staff:{sid}" if sid else f"s:{_h(salt, _norm(v))}"

    def clean(r):
        g = {k: (r.get(col) or "").strip() for k, col in CSV_COLS.items()}
        is_target = bool(target) and _norm(g["user"]) == target
        return {"user": "target" if is_target else (f"u:{_h(salt, _norm(g['user']))}" if g["user"] else ""),
                "date": g["date"], "start": g["start"], "end": g["end"], "minutes": g["minutes"],
                "business": g["business"] if g["business"] in ("医療保険", "介護保険", "") else
                f"e:{_h(salt, g['business'])}",
                "service": g["service"], "staff1": staff(g["staff1"]), "job1": g["job1"],
                "staff2": staff(g["staff2"]), "job2": g["job2"], "acc2": g["acc2"],
                "staff3": staff(g["staff3"]), "job3": g["job3"], "acc3": g["acc3"],
                "note": f"n:{_h(salt, g['note'])}" if g["note"] else ""}

    hashes = collections.Counter()
    by_hash = {}
    target_rows = []
    for r in rows:
        raw = "\x1f".join(f"{k}={r.get(k) or ''}" for k in sorted(k for k in r if k is not None))
        h = _h(salt, raw, 16)
        hashes[h] += 1
        c = clean(r)
        by_hash[h] = c
        if c["user"] == "target":
            target_rows.append(c)
    target_rows.sort(key=lambda c: (_csv_day(c["date"], y, m) or 0, c["date"], c["start"], c["end"]))
    return {"sha256": hashlib.sha256(body).hexdigest(), "rows": len(rows), "row_hashes": dict(hashes),
            "rows_by_hash": by_hash, "target_rows": target_rows}


def snap_view(s):
    return {"sha256": s["sha256"], "rows": s["rows"], "target_rows": s["target_rows"]}


def diff_snaps(pre: dict, post: dict) -> dict:
    a, b = collections.Counter(pre["row_hashes"]), collections.Counter(post["row_hashes"])
    removed = [pre["rows_by_hash"][h] for h in (a - b).elements()]
    added = [post["rows_by_hash"][h] for h in (b - a).elements()]
    pick = ("date", "start", "end", "staff2", "job2", "acc2")
    return {"same_sha256": pre["sha256"] == post["sha256"], "rows": [pre["rows"], post["rows"]],
            "removed": removed, "added": added,
            "others_changed": sum(1 for r in removed + added if r["user"] != "target"),
            "target_before": pre["target_rows"], "target_after": post["target_rows"],
            "target_staff2_before": [{k: r[k] for k in pick} for r in pre["target_rows"]],
            "target_staff2_after": [{k: r[k] for k in pick} for r in post["target_rows"]]}


def restore_view(base: dict, post: dict) -> tuple:
    """試しの前（base）と今（post）を行の集合（数つき）で比べる。sha256 は並びが変わるだけでも違うので、
    戻ったかは rows_equal で見る。対象の方の行は戻ったのに、ほかの方の行が変わっていれば、試しの間に
    だれかが書いた疑い（concurrent_edit_suspected）"""
    d = diff_snaps(base, post)
    rows_equal = collections.Counter(base["row_hashes"]) == collections.Counter(post["row_hashes"])
    target_restored = not any(r["user"] == "target" for r in d["removed"] + d["added"])
    return {"same_sha256": d["same_sha256"], "rows_equal": rows_equal, "target_restored": target_restored,
            "others_changed": d["others_changed"],
            "concurrent_edit_suspected": target_restored and not rows_equal}, d


def precheck(a, pre: dict) -> dict:
    """書く前に、試しの前の CSV の対象の方の行が思っている形かを見る（HIGH-2）。
    元の行（日・開始・終了）がちょうど 1 行、区分が元の区分、職員１が --staff1、職員２は足す形（T-A・T-B の戻し）
    なら空・ほかは --staff2。T-C の足す・T-D は、足す先・移す先の日に同じ時刻の行が無いこと"""
    y, m = a.month.split("-")
    start, end = kap._hhmm(a.start), kap._hhmm(a.end)

    def at(day):  # 本番の CSV の日付は日だけ（"28"）。両方を int の日にして比べる
        return [r for r in pre["target_rows"]
                if (_csv_day(r["date"], y, m), kap._hhmm(r["start"]), kap._hhmm(r["end"])) == (int(day), start, end)]

    problems = []
    src_day = a.to_day if (a.case == "T-D" and a.revert) else a.day
    dest_day = None
    if a.case == "T-C" and not a.revert:
        src_day, dest_day = None, a.day
    elif a.case == "T-D":
        dest_day = a.day if a.revert else a.to_day
    expect = {"source_day": src_day, "destination_day": dest_day, "start": start, "end": end}
    if src_day is not None:
        service = a.to_service if (a.case == "T-E" and a.revert) else a.service
        adds_staff2 = (a.case, a.revert) in (("T-A", False), ("T-B", True))
        staff2 = "" if adds_staff2 else f"staff:{a.staff2}"
        expect.update(service=service, staff1=f"staff:{a.staff1}", staff2=staff2)
        rows = at(src_day)
        if not service:
            problems.append("service_not_given")
        if len(rows) != 1:
            problems.append(f"source_rows:{len(rows)}")
        else:
            r = rows[0]
            if r["service"] != service:
                problems.append("service")
            if r["staff1"] != f"staff:{a.staff1}":
                problems.append("staff1")
            if (r["staff2"] != staff2) if staff2 else (r["staff2"] not in ("", "-")):
                problems.append("staff2")
    if dest_day is not None and at(dest_day):
        problems.append("destination_has_row")
    return {"ok": not problems, "problems": problems, "expect": expect}


def take_csv(sess, month: str, work: Path) -> bytes:
    f = work / f"plan_{month}_{_dt.datetime.now().strftime('%H%M%S%f')}.csv"
    try:
        sess.call(lambda conn: conn.read(export_csv_op(month, "plan", f)))
        return f.read_bytes()
    finally:
        with contextlib.suppress(OSError):
            f.unlink()


# =============================================================================
# 内部 ID → お名前（窓の listCareHelper・利用者の一覧から。表示はしない）
# =============================================================================

def _rows(entries, days):
    return [{"id_detail": e["row"]["id_detail"], "day": e["row"]["day"], "start": e["start"], "end": e["end"],
             "staff_ids": e["staff_ids"], "insurance": e["row"]["insurance"]}
            for e in entries if e["row"]["day"] in days]


def lookup(job, ym: str, uid: str, ref, staff_ids: tuple, days: tuple) -> dict:
    """利用者の名前、ref（日・開始・終了）の行の窓の listCareHelper から職員の名前、days の行の一覧（ID だけ）。
    ref が None なら一覧だけ（読むだけ：一覧の取得と doEditPopup）"""
    def op(conn):
        t = job.t
        users = t.load_users()
        hits = [u for u in users if u["id"] == uid]
        if len(hits) != 1:
            raise Abort("user_id_not_found")
        entries = kap._plan_entries(t.load_list(ym, uid), ym, uid)
        rows = _rows(entries, days)
        if ref is None:
            return {"rows": rows}
        cand = [e for e in entries if (e["row"]["day"], e["start"], e["end"]) == tuple(ref)]
        if len(cand) != 1:
            raise Abort("ref_row_not_unique", ref=list(ref), found=len(cand), rows=rows)
        j = t.open_edit(cand[0]["row"])
        dtos = (j.get("monthly") or {}).get("lsActDateDto") or [{}]
        helpers = {ka.kp.js_val(h.get("value")): str(h.get("text") or "")
                   for h in (dtos[0] or {}).get("listCareHelper") or [] if isinstance(h, dict)}
        names = {}
        for sid in staff_ids:
            if not helpers.get(sid):
                raise Abort("staff_id_not_in_listCareHelper", staff_id=sid, ref=list(ref))
            names[sid] = helpers[sid]
        return {"user": hits[0]["name"], "staff": names, "rows": rows,
                "ref": {"id_detail": cand[0]["row"]["id_detail"], "staff_ids": cand[0]["staff_ids"]}}
    return job.call(op)


# =============================================================================
# 3・4 本番と同じ部品で流す
# =============================================================================

def build_correction(case: str, revert: bool, *, user, staff1, staff2, day, start, end, to_day=None,
                     service="", to_service="") -> Correction:
    d = str(day)
    c = dict(user_name=user, date_from=d, date_to=d, start_time_from=start, start_time_to=start,
             end_time_from=end, end_time_to=end, staff1_from=staff1, staff1_to=staff1,
             staff2_from=staff2, staff2_to=staff2, service_type=service, action="edit", business_type=MEDICAL)
    if case in ("T-A", "T-B"):
        add = (case == "T-A") != revert
        c.update(staff2_from="" if add else staff2, staff2_to=staff2 if add else "")
    elif case == "T-C":
        if revert:
            c.update(action="delete")
        else:
            c.update(action="add", date_from="", start_time_from="", end_time_from="", staff1_from="", staff2_from="")
    elif case == "T-D":
        if not to_day:
            raise Abort("to_day_required")
        d0, d1 = (d, str(to_day)) if not revert else (str(to_day), d)
        c.update(action="date_change", date_from=d0, date_to=d1, service_type_from=service)
    elif case == "T-E":
        if not to_service:
            raise Abort("to_service_required")
        f, t = (service, to_service) if not revert else (to_service, service)
        c.update(grade_change=True, service_type=t, service_type_from=f)
    else:
        raise Abort("unknown_case")
    return Correction(**c)


@contextlib.contextmanager
def forced_observed(keys):
    """HTTP_OBSERVED のそのケースだけを、このプロセスの中で True にする（ファイルは変えない・抜けたら戻す）"""
    saved = dict(kap.HTTP_OBSERVED)
    kap.HTTP_OBSERVED.update({k: True for k in keys})
    try:
        yield
    finally:
        kap.HTTP_OBSERVED.clear()
        kap.HTTP_OBSERVED.update(saved)


def routing(c, keys, prod_engines: dict) -> dict:
    """振り分けの決め（リポジトリの既定・このプロセスで観察済みにしたとき・本番の旗で）"""
    default = kap.route(c)
    with forced_observed(keys):
        r = kap.route(c)
        flags = list(r[1]) if r else []
        forced_http = kap.plan_routes([c], {f: "http" for f in flags})
        prod = kap.plan_routes([c], prod_engines)
    return {"kind": r[0] if r else None, "flags": flags, "forced_observed": list(keys),
            "repo_default_route": default[0] if default else "rpa",
            "prod_flags": {f: prod_engines.get(f) for f in flags},
            "with_prod_flags": "http" if prod[0] else "rpa",
            "with_forced_flags": "http" if forced_http[0] and not forced_http[1] else "rpa",
            "accompany_on_select": dict(kap.ACCOMPANY_ON_SELECT),
            "psychiatric_30min_division": kap.PSYCHIATRIC_30MIN_DIVISION}


# 書き込み → その本文を前もって確かめる段（本文は同じものを送る：edit_op・add_op・move_edit_op・delete_op）
_CHECK_FOR = {"regisMonthlyShiftsFromPopup": "validateMonthlyService",
              "dellMonthlyShiftsFromPopup": "checkDeleteMonthlyShiftsFromPopup"}


class WriteBodyMismatch(kap._Fail):
    """書き込みの本文が dry_run の同じ段の本文と違う（送っていない）"""

    def __init__(self, info):
        super().__init__("write_body_mismatch", info["problem"])
        self.info = info


def _values(body) -> dict:
    """本文 → {欄: [値…]}（同じ欄が何度か出ても、その並びのまま比べる）"""
    d = collections.defaultdict(list)
    for k, v in body:
        d[k].append(v)
    return d


def _differs(a, b, keep) -> list:
    """a・b の本文で値の違う欄のうち keep(欄) が真のもの"""
    va, vb = _values(a), _values(b)
    return sorted(k for k in set(va) | set(vb) if keep(k) and va.get(k) != vb.get(k))


class RecordingTransport(kap.ApplyTransport):
    """送る本文の欄の名前と、内部 ID などの値だけを残す（token・お名前・自由な文は残さない）。
    dry_run（expected が None）では、書く前の確かめの段（_CHECK_FOR の値）の本文を checks に残す（表示しない）。
    書く run では、k 番目の書き込みの本文を dry_run の k 番目の確かめの本文と tokenValue のほかを全部比べ、
    違えば送らずに WriteBodyMismatch を上げる（_guard が fail にする。送っていないので流し直しもしない）。
    同じ run で削除を送った後（T-E の消して足す）は、一覧が替わるので画面の状態の欄（_SCREEN_STATE）が変わりうる。
      - 追加：_SCREEN_STATE のほかの欄が全部 dry_run の追加と同じで、欄の並びも同じなら送る。_SCREEN_STATE の
        違いは soft_diff に出す（欄の並びだけの違いは止める）
      - 足し直し（削除の後の 2 つ目の追加）：_SCREEN_STATE と区分の欄（_GRADE）のほかが dry_run の追加と同じで、
        区分の欄が元の行（dry_run の削除の確かめの本文）と同じなら送る
    足し直しの見分けは doInitPopup の数による。add_op は 1 回の追加で doInitPopup をちょうど 1 回呼ぶ
    （lib/kaipoke_apply.py の add_op。試験 test_add_op_calls_do_init_popup_once_per_add が押さえる）
    一度止めたら、その run の後の書き込みは比べずに送らない（refused に残す）"""
    sink: list = []
    checks: list = []         # dry_run：[(what, 本文 tokenValue なし)]
    expected: list | None = None  # 書く run：dry_run の checks
    writes: list = []         # 書く run：比べて送った（送りかけた）書き込み
    mismatch: list = []       # 書く run：比べて止めた書き込み
    refused: list = []        # 書く run：止めた後に来たので送らなかった書き込み
    adds_after_delete: int = 0  # 書く run：削除を送った後に始めた追加（doInitPopup）の数

    @staticmethod
    def _compare(what, body):
        R = RecordingTransport
        exp = R.expected
        i = len(R.writes)
        rec = {"index": i, "what": what}
        if R.mismatch:
            R.refused.append({**rec, "problem": "after_blocked"})
            raise WriteBodyMismatch({**rec, "problem": "after_blocked"})
        deleted = any(w["what"] == "dellMonthlyShiftsFromPopup" for w in R.writes)
        readd = deleted and what == "regisMonthlyShiftsFromPopup" and R.adds_after_delete >= 2
        if readd:
            rec["mode"] = "readd"
            adds = [j for j, (w, _) in enumerate(exp or []) if w == "validateMonthlyService"]
            dels = [j for j, (w, _) in enumerate(exp or []) if w == "checkDeleteMonthlyShiftsFromPopup"
                    and adds and j < adds[-1]]
            if not adds or not dels:
                rec["problem"] = "no_dry_run_step"
            else:
                add_body, orig = exp[adds[-1]][1], exp[dels[-1]][1]
                hard = _differs(add_body, body, lambda k: not _SCREEN_STATE.match(k) and not _GRADE.match(k))
                grade = _differs(orig, body, lambda k: bool(_GRADE.match(k)))
                soft = _differs(add_body, body, lambda k: bool(_SCREEN_STATE.match(k)))
                if hard or grade:
                    rec.update(problem="body_differs", fields=hard, grade_not_original=grade,
                               values={k: [_values(add_body).get(k), _values(body).get(k)] for k in hard
                                       if _SHOW.match(k)},
                               grade_values={k: [_values(orig).get(k), _values(body).get(k)] for k in grade})
                elif soft:
                    rec["soft_diff"] = soft
        elif exp is None or i >= len(exp):
            rec["problem"] = "no_dry_run_step"
        elif exp[i][0] != _CHECK_FOR.get(what):
            rec.update(problem="step_differs", dry_run_what=exp[i][0])
        elif exp[i][1] != body:
            if deleted:
                rec["mode"] = "after_delete"
                hard = _differs(exp[i][1], body, lambda k: not _SCREEN_STATE.match(k))
                soft = _differs(exp[i][1], body, lambda k: bool(_SCREEN_STATE.match(k)))
                if hard:
                    rec.update(problem="body_differs", fields=hard,
                               values={k: [_values(exp[i][1]).get(k), _values(body).get(k)] for k in hard
                                       if _SHOW.match(k)})
                elif [k for k, _ in exp[i][1]] != [k for k, _ in body]:  # 欄の並びだけの違いも替わる証拠が無い
                    rec.update(problem="body_differs", fields=["<order_or_duplicates>"])
                else:
                    rec["soft_diff"] = soft
            else:
                a, b = dict(exp[i][1]), dict(body)
                fields = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
                rec.update(problem="body_differs", fields=fields or ["<order_or_duplicates>"],
                           values={k: [a.get(k), b.get(k)] for k in fields if _SHOW.match(k)})
        if "problem" in rec:
            R.mismatch.append(rec)
            raise WriteBodyMismatch(rec)
        R.writes.append({**rec, "matched": True})

    def request(self, method, url, *, pairs=None, kind="ajax", write=False, what=""):
        body = [(k, v) for k, v in (pairs or []) if k != "tokenValue"]
        if what in _CHECK_FOR.values() and RecordingTransport.expected is None:
            RecordingTransport.checks.append((what, body))
        if (what == "doInitPopup" and RecordingTransport.expected is not None
                and any(w["what"] == "dellMonthlyShiftsFromPopup" for w in RecordingTransport.writes)):
            RecordingTransport.adds_after_delete += 1
        if write:
            RecordingTransport._compare(what, body)  # 送る前（違えば上げる）
        rec = None
        if what in _WATCH:
            pairs = list(pairs or [])
            rec = {"what": what, "write": write, "n_fields": len(pairs), "fields": [k for k, _ in pairs],
                   "values": {k: v for k, v in pairs if _SHOW.match(k)}}
            RecordingTransport.sink.append(rec)
        text = super().request(method, url, pairs=pairs, kind=kind, write=write, what=what)
        if rec is not None and what == "ajaxCheckHasRelationHelpers":
            with contextlib.suppress(ValueError):
                j = json.loads(text)
                rec["result"] = ka.kp.js_val(j.get("result")) if isinstance(j, dict) else None
        if rec is not None and what == "validateMonthlyService":
            with contextlib.suppress(ValueError):
                j = json.loads(text)
                rec["msg_count"] = len(j.get("msg") or []) if isinstance(j, dict) else None
        return text


def _no_rpa(**kw):
    """RPA の代わり。窓を開いてから RPA へ回す形が出たら、送らずに skipped を返す"""
    sheet = json.loads(Path(kw["correction_sheet"]).read_text(encoding="utf-8"))
    Path(kw["correction_sheet"]).unlink()
    cs = sheet.get("corrections") or []
    return {"success": 0, "failed": 0, "skipped": len(cs), "warnings": [],
            "details": [{"user": c["user_name"], "date": c["date_from"] or c["date_to"], "action": c["action"],
                         "business_type": c["business_type"], "status": "skipped",
                         "reason": "attended_case_does_not_call_rpa"} for c in cs]}


def run_case(sess, month: str, c, keys, *, dry_run: bool, work: Path, log=None, expected=None) -> dict:
    """本番の /api/apply と同じ道（plan_routes → run_apply_mixed）で 1 行を流す。旗と HTTP_OBSERVED は
    このプロセスの中だけで入れる。RPA には回さない（回る形なら止める）。
    dry_run なら確かめの段の本文を RecordingTransport.checks に残す。書く run は expected（dry_run の checks）と
    書き込みの本文を比べる（違えば送らない）"""
    logs = []
    if dry_run:
        RecordingTransport.checks, RecordingTransport.expected = [], None
    else:
        RecordingTransport.expected = list(expected or [])
    RecordingTransport.writes, RecordingTransport.mismatch, RecordingTransport.refused = [], [], []
    RecordingTransport.adds_after_delete = 0
    with forced_observed(keys):
        r = kap.route(c)
        if not r:
            raise Abort("route_is_rpa", note="観察済みにしても直接の送信に当たりません")
        engines = {f: "http" for f in r[1]}
        http_users, rpa_rows = kap.plan_routes([c], engines)
        if rpa_rows or len(http_users) != 1:
            raise Abort("route_is_rpa")
        RecordingTransport.sink = []
        saved = kap.ApplyTransport
        kap.ApplyTransport = RecordingTransport
        sheet = work / "attended_sheet.json"
        try:
            res = kap.run_apply_mixed(_no_rpa, [c], http_users, [], month=month, headless=True, dry_run=dry_run,
                                      correction_sheet=str(sheet), session=sess, log=log or logs.append,
                                      engines=engines)
        finally:
            kap.ApplyTransport = saved
            with contextlib.suppress(OSError):
                sheet.with_name("correction_sheet_rpa_part.json").unlink()
    details = [{k: ("target" if k == "user" else v) for k, v in d.items()} for d in res.get("details") or []]
    return {"dry_run": dry_run, "status": details[0]["status"] if len(details) == 1 else None,
            "details": details, "counts": {k: res.get(k) for k in ("success", "failed", "skipped", "unknown")},
            "stopped": res.get("stopped", False), "stop_reason": res.get("stop_reason"),
            "engine": res.get("engine"), "requests": RecordingTransport.sink, "log": logs,
            **({} if dry_run else {"write_body_check": {"sent": list(RecordingTransport.writes),
                                                        "blocked": list(RecordingTransport.mismatch),
                                                        "refused": list(RecordingTransport.refused)}})}


# =============================================================================
# 本体
# =============================================================================

def parse_args(argv=None):
    p = argparse.ArgumentParser(description="立ち会いの書き込みの試し（T-A〜T-E）")
    p.add_argument("--case", required=True, choices=sorted(CASES))
    p.add_argument("--user-id", required=True, help="利用者の内部 ID")
    p.add_argument("--month", default="2026-12")
    p.add_argument("--day", type=int, required=True, help="対象の行の日（T-C は足す日、T-D は元の日）")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--staff1", required=True, help="職員 1 の内部 ID")
    p.add_argument("--staff2", required=True, help="職員 2 の内部 ID")
    p.add_argument("--service", default="", help="区分（psy-jun・psy-sei・gen-jun・gen-sei かその文字）")
    p.add_argument("--to-day", type=int, help="T-D：替える先の日")
    p.add_argument("--to-service", default="", help="T-E：替える先の区分")
    p.add_argument("--ref-day", type=int, help="職員の名前を引く行（既定は対象の行。T-C の足す前は要る）")
    p.add_argument("--ref-start")
    p.add_argument("--ref-end")
    p.add_argument("--write", action="store_true", help="実際に書く（無ければ dry_run だけ）")
    p.add_argument("--revert", action="store_true", help="逆の操作（state/<ケース>.json の試しの前と比べる）")
    p.add_argument("--retry-revert", action="store_true",
                   help="戻しの書き込みをもう一度送る（<ケース>.revert_sent.json があるとき。前の戻しを確かめてから）")
    p.add_argument("--compare-to", choices=sorted(CASES), help="書いた後の CSV を、このケースの試しの前とも比べる")
    p.add_argument("--work", default=str(ROOT / "attended_out"))
    p.add_argument("--state-dir", default=STATE_DIR, help="試しの前の CSV・塩・印の置き場（置き方の外）")
    p.add_argument("--prod-config", default=str(PROD_CONFIG))
    a = p.parse_args(argv)
    a.service = SERVICES.get(a.service, a.service)
    a.to_service = SERVICES.get(a.to_service, a.to_service)
    return a


def state_row(a) -> dict:
    """前向きの記録に残す、書いた行の形（T-D・T-E が T-C の行かを確かめるため）"""
    return {"day": a.day, "to_day": a.to_day, "start": a.start, "end": a.end, "staff1": a.staff1,
            "staff2": a.staff2, "service": a.service, "to_service": a.to_service}


def t_c_row_check(a, state_dir: Path) -> list:
    """T-D・T-E の --write の対象が、T-C で足した試しの行か（T-C.json の行と引数を比べる）。違いのコードの並び。
    月・利用者・開始・終了・職員１・職員２・区分は T-C と同じ。書く行の日は T-C の日。ただし T-D の戻しは
    T-D で替えた先の日（--to-day が T-D.json の to_day）、T-D を戻す前の T-E も T-D で替えた先の日。
    区分は T-C の区分。ただし T-E を戻す前（T-E.json がある）の T-D は T-E で替えた先の区分（T-E.json の
    to_service）。T-E の戻しは --to-service も T-E.json の to_service と比べる"""
    tc = json.loads((state_dir / "T-C.json").read_text(encoding="utf-8"))
    row = tc.get("row") if isinstance(tc, dict) else None
    if not isinstance(row, dict):
        return ["t_c_row_missing"]
    te_file = state_dir / "T-E.json"
    te_row = (json.loads(te_file.read_text(encoding="utf-8")).get("row") or {}) if te_file.exists() else None
    service = te_row.get("to_service") if (te_row is not None and a.case != "T-E") else row.get("service")
    pairs = (("month", a.month, tc.get("month")), ("user_id", a.user_id, tc.get("user_id")),
             ("staff1", a.staff1, row.get("staff1")), ("staff2", a.staff2, row.get("staff2")),
             ("service", a.service, service))
    problems = [k for k, mine, theirs in pairs if mine != theirs]
    if a.case == "T-E" and a.revert and (te_row is None or a.to_service != te_row.get("to_service")):
        problems.append("to_service")
    for k in ("start", "end"):
        if kap._hhmm(getattr(a, k)) != kap._hhmm(row.get(k) or ""):
            problems.append(k)
    td_file = state_dir / "T-D.json"
    moved = None
    if td_file.exists():  # T-D で日を替えて、まだ戻していない
        moved = (json.loads(td_file.read_text(encoding="utf-8")).get("row") or {}).get("to_day")
    if a.case == "T-D":
        if a.day != row.get("day"):
            problems.append("day")
        if a.revert and (moved is None or a.to_day != moved):
            problems.append("to_day")
    elif a.day != (moved if moved is not None else row.get("day")):
        problems.append("day")
    return problems


def _ref(a):
    if a.ref_day:
        return a.ref_day, a.ref_start or a.start, a.ref_end or a.end
    if a.case == "T-C" and not a.revert:
        raise Abort("ref_required", note="T-C の足す前は --ref-day/--ref-start/--ref-end（職員の名前を引く行）が要る")
    day = a.to_day if (a.case == "T-D" and a.revert) else a.day
    return day, a.start, a.end


def main(argv=None, *, out=None, session_factory=None, fetch=None, csv_fn=None, now=None) -> int:
    a = parse_args(argv)
    out = out or Out()
    if fetch is None or session_factory is None:
        # /api/status の token（KAIPOKE_API_TOKEN）もログイン情報も /app/.env にある。最初の status の前に読む
        from dotenv import load_dotenv
        load_dotenv("/app/.env")  # 値は表示しない
    fetch = fetch or fetch_status
    csv_fn = csv_fn or take_csv
    work = Path(a.work)
    state_dir = Path(a.state_dir)
    for d in (work, state_dir):
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
    state_file = state_dir / f"{a.case}.json"
    revert_mark = state_dir / f"{a.case}.revert_sent.json"
    fwd_keys, rev_keys, fwd_label, rev_label = CASES[a.case]
    keys = rev_keys if a.revert else fwd_keys
    ym = a.month.replace("-", "")
    prod_cfg = Path(a.prod_config)
    sess = None
    st0 = cfg_sha0 = None
    code = 0
    try:
        out.emit("start", case=a.case, mode="revert" if a.revert else "forward",
                 op=rev_label if a.revert else fwd_label, write=a.write, month=a.month,
                 lib=str(Path(kap.__file__).resolve().parent), observed_repo_default=dict(kap.HTTP_OBSERVED))
        if not str(Path(kap.__file__).resolve()).startswith(str(ROOT)):
            raise Abort("lib_not_from_this_copy")
        st0 = check_idle(out, fetch, "before")
        cfg_sha0 = file_sha(prod_cfg)
        if a.revert and not state_file.exists():
            raise Abort("no_state_for_revert", note=f"{state_file.name} がありません（前向きの書き込みが無い）")
        if a.write and not a.revert and state_file.exists():
            raise Abort("already_written", note=f"{state_file.name} があります。先に --revert で戻す")
        if a.write and a.case in ("T-D", "T-E") and not (state_dir / "T-C.json").exists():
            raise Abort("t_c_row_required", note="T-D・T-E は T-C で足した試しの行に書く。T-C.json がありません")
        if a.write and a.case in ("T-D", "T-E"):
            tc_problems = t_c_row_check(a, state_dir)
            if tc_problems:
                raise Abort("t_c_row_mismatch", problems=tc_problems,
                            note="引数が T-C.json の行（月・利用者・日・時刻・職員・区分）と合いません")
        if a.write and a.revert and revert_mark.exists() and not a.retry_revert:
            raise Abort("revert_already_sent", note=f"{revert_mark.name} があります。CSV で今の形を確かめてから "
                                                    "--retry-revert")
        if session_factory is None:
            from lib.kaipoke_session import KaipokeSession
            session_factory = lambda: KaipokeSession(night_close=False, log=lambda *_: None)  # noqa: E731
        sess = session_factory()
        job = ka._Job(sess, time.sleep, time.monotonic)
        job.t = kap.ApplyTransport()
        days = tuple(sorted({a.day} | ({a.to_day} if a.to_day else set())))
        names = lookup(job, ym, a.user_id, _ref(a), (a.staff1, a.staff2), days)
        out.hide(names["user"], "<利用者>")
        for sid, n in names["staff"].items():
            out.hide(n, f"staff:{sid}")
        out.emit("target", user_id=a.user_id, ref=names["ref"], rows=names["rows"])

        salt = load_salt(state_dir)
        staff_by_norm = {_norm(n): sid for sid, n in names["staff"].items()}
        pre = snapshot(csv_fn(sess, a.month, work), names["user"], staff_by_norm, salt, a.month)
        out.emit("csv", when="before", **snap_view(pre))
        pc = out.emit("precheck", **precheck(a, pre))
        if a.write and not pc["ok"]:
            raise Abort("precheck_failed", problems=pc["problems"])

        c = build_correction(a.case, a.revert, user=names["user"], staff1=names["staff"][a.staff1],
                             staff2=names["staff"][a.staff2], day=a.day, start=a.start, end=a.end,
                             to_day=a.to_day, service=a.service, to_service=a.to_service)
        prod_engines = load_engine_config(prod_cfg)
        out.emit("route", action=c.action, grade_change=c.grade_change, date_from=c.date_from, date_to=c.date_to,
                 **routing(c, keys, prod_engines))
        dry = run_case(sess, a.month, c, keys, dry_run=True, work=work)
        dry_checks = list(RecordingTransport.checks)  # 書き込みの本文と比べる（表示しない）
        out.emit("dryrun", **dry)
        if dry["status"] != "success":
            raise Abort("dry_run_not_success")
        if not a.write:
            out.emit("note", message="--write が無いので書いていません")
        else:
            st_bw = check_idle(out, fetch, "before_write")
            prev_mark = None
            if not a.revert:
                saved_state = {"case": a.case, "month": a.month, "user_id": a.user_id, "row": state_row(a),
                               "created_at": (now or _dt.datetime.now)().isoformat(),
                               "status_before": st0, "status_points": [st0, st_bw], "pre": pre}
                state_file.write_text(json.dumps(saved_state, ensure_ascii=False), encoding="utf-8")
                os.chmod(state_file, 0o600)
            else:
                # 戻しは 1 回だけ（送る前に印を書く。2 回目は --retry-revert）
                prev_mark = revert_mark.read_text(encoding="utf-8") if revert_mark.exists() else None
                n = json.loads(prev_mark).get("attempt", 0) if prev_mark else 0
                revert_mark.write_text(json.dumps({"case": a.case, "attempt": n + 1,
                                                   "sent_at": (now or _dt.datetime.now)().isoformat()}),
                                       encoding="utf-8")
                os.chmod(revert_mark, 0o600)
            res = run_case(sess, a.month, c, keys, dry_run=False, work=work, expected=dry_checks)
            out.emit("write", **res)
            sent = res["write_body_check"]["sent"]
            if not sent:
                # 何も送っていない（本文の違いで止めた・送る前に失敗した）。戻すものは無いので、この回の印を外す。
                # --retry-revert の 2 回目より後なら、前の回の印（前の戻しは送った）に戻す
                with contextlib.suppress(OSError):
                    if prev_mark is not None:
                        revert_mark.write_text(prev_mark, encoding="utf-8")
                    else:
                        (revert_mark if a.revert else state_file).unlink()
                if res["write_body_check"]["blocked"]:
                    raise Abort("write_body_mismatch", blocked=res["write_body_check"]["blocked"])
            try:  # 書いた直後の RPA の状態（CSV を取る前）
                st_w = status_view(fetch())
            except Exception as e:  # noqa: BLE001
                st_w = {"busy": "rpa_status_unreachable", "error": type(e).__name__}
            out.emit("status", when="after_write", **st_w)
            if not a.revert and sent:
                saved_state["status_points"].append(st_w)  # 戻しで、試しの間に RPA が動いたかを見る点
                state_file.write_text(json.dumps(saved_state, ensure_ascii=False), encoding="utf-8")
            post = snapshot(csv_fn(sess, a.month, work), names["user"], staff_by_norm, salt, a.month)
            out.emit("csv", when="after", **snap_view(post))
            out.emit("diff", against="this_run_before", **diff_snaps(pre, post))
            out.emit("target", when="after", rows=lookup(job, ym, a.user_id, None, (), days)["rows"])
            if res["status"] != "success" or res["write_body_check"]["blocked"]:
                code = 3
            if a.revert:
                saved = json.loads(state_file.read_text(encoding="utf-8"))
                base = saved["pre"]
                view, d = restore_view(base, post)
                restored = view["rows_equal"]
                points = (saved.get("status_points") or [saved.get("status_before")]) + [st0, st_bw, st_w]
                activity = rpa_activity(points)
                out.emit("revert_check", restored=restored, **view, pre_test_sha256=base["sha256"],
                         now_sha256=post["sha256"], **activity,
                         **({} if restored else {"diff": d}))
                # 対象の方の行は戻り、ほかの方の行だけが変わった（試しの間にだれかが書いた疑い）。この試しの
                # 戻しは済んだので記録は戻し済みにし、数字 5 で知らせる（ほかの方の行は人が確かめる）
                only_others = view["concurrent_edit_suspected"] and code == 0
                if only_others:
                    out.emit("warning", reason="concurrent_edit_suspected", others_changed=view["others_changed"],
                             rpa_job_ran_during_test=activity["rpa_job_ran_during_test"],
                             message="対象の方の行は戻りました。ほかの方の行が試しの間に変わっています。"
                                     "その時刻の RPA・らく助の記録と、カイポケの画面で確かめてください")
                    code = 5
                if restored or only_others:
                    state_file.replace(state_file.with_name(f"{a.case}.reverted.json"))
                    with contextlib.suppress(OSError):
                        revert_mark.unlink()
                else:
                    code = 3
            if a.compare_to:
                other = state_dir / f"{a.compare_to}.json"
                if not other.exists():  # 戻し済みのケースの試しの前（最初の CSV と比べるとき）
                    other = state_dir / f"{a.compare_to}.reverted.json"
                if other.exists():
                    base = json.loads(other.read_text(encoding="utf-8"))["pre"]
                    view, d = restore_view(base, post)
                    out.emit("compare", to=a.compare_to, **view, **({} if view["rows_equal"] else {"diff": d}))
                else:
                    out.emit("compare", to=a.compare_to, missing=True)
    except Abort as e:
        out.emit("abort", reason=e.reason, **e.info)
        code = 2
    except Exception as e:  # noqa: BLE001（例外の文はログイン情報やお名前を含みうるので、型と理由のコードだけ）
        out.emit("error", type=type(e).__name__, reason=getattr(e, "reason", None) if isinstance(
            getattr(e, "reason", None), str) else None)
        code = 4
    finally:
        if sess is not None and hasattr(sess, "shutdown"):
            with contextlib.suppress(Exception):
                sess.shutdown()
        try:
            st1 = status_view(fetch())
        except Exception:  # noqa: BLE001
            st1 = {"current_task": None, "job": None, "connector": None}
        out.emit("end", config_unchanged=None if st0 is None else file_sha(prod_cfg) == cfg_sha0,
                 rpa_state_unchanged=None if st0 is None else
                 (st1["current_task"], st1["job"]) == (st0["current_task"], st0["job"]),
                 connector=st1["connector"], exit_code=code)
    return code


if __name__ == "__main__":
    _real = sys.stdout
    sys.stdout = sys.stderr  # 部品の print（ログインの進み具合など）は標準エラーへ。JSON だけ標準出力
    sys.exit(main(out=Out(_real)))
