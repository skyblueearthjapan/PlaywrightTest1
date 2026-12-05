# -*- coding: utf-8 -*-
"""カイポケの月間スケジュールの窓（#formPopup）の本文と一覧の HTML を扱う、純粋な関数（段階 3）。

tools/http_probe.py（feat/http-probe 356abe3・12/4 夜の実地の試し T1〜T7 で確かめた）から、そのまま写した。
tools/ は箱（kaipoke-api）に bind mount されていないので、本番の作りはこちらを使う。
写した関数は、tests/test_kaipoke_popup.py で tools/http_probe.py と同じ結果になるかを確かめている
（片方だけ直すと試験が落ちる）。違いは、止める例外の名前（StopProbe → PopupStop）と、許可の一覧の失敗も
PopupStop にしたことだけ。

設計: CareFlow02 docs/plans/kaipoke-rpa-full-replacement-design-2026-12-02.md（§5-1・§13-1）
      CareFlow02 docs/plans/kaipoke-internal-api-spec-2026-12-01.md（§2-2・§2-3・付録）
"""

from __future__ import annotations

import calendar
import datetime as _dt
import json
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlsplit

BASE = "https://r.kaipoke.biz"


class PopupStop(Exception):
    """止める条件に当たった。reason は短い理由のコード、detail は補足（患者様のお名前は入れない）。
    sent_write は、書き込みを送った後に当たったか（そのときは「書いたか分からない」として扱う）。"""

    def __init__(self, reason: str, detail=None, sent_write: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.sent_write = sent_write


# =============================================================================
# 送り先の許可の一覧（段階 3 で使う送り先だけ。http_probe の一覧より狭い）
# 一括の操作（dellAll・doMatchAll など）・削除・追加・記録書Ⅱの保存は入れない
# （記録書Ⅱは画面の操作。context.request からは送らない）。
# =============================================================================
_ALLOWED = [
    ("GET", r"/bizhnc/monthlyShiftsList"),
    ("POST", r"/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/?"),
    ("POST", r"/bizhnc/monthlyShiftAssignPopup/(doEditPopup|doDisplayHelper|validateMonthlyService)/"),
    ("POST", r"/bizhnc/commonShiftAssignPopup/populateEstimationEndTime/"),
    ("POST", r"/bizhnc/monthlyShiftsList/regisMonthlyShiftsFromPopup/"),
]

# 段階 4（予定の反映）で足す送り先：追加の流れ（doInitPopup・populateInsurance・doClearHelper・
# changeEstimation）と削除の流れ（ajaxCheckHasRelationHelpers・checkDelete…・dell…）。
# http_probe の一覧（12/4 の T5・T6 で通った）から、使うものだけを写した。一括の操作は入れない。
# 段階 3（月の実績）の Transport は今の _ALLOWED のまま（削除・追加の送り先を呼べない）。
_ALLOWED_APPLY = _ALLOWED + [
    ("POST", r"/bizhnc/monthlyShiftAssignPopup/(doInitPopup|doClearHelper)/"),
    ("POST", r"/bizhnc/commonShiftAssignPopup/(populateInsurance|changeEstimation)/"),
    ("POST", r"/bizhnc/monthlyShiftsList/(ajaxCheckHasRelationHelpers|checkDeleteMonthlyShiftsFromPopup"
             r"|dellMonthlyShiftsFromPopup)/"),
]

# 段階 5（イベントの書き込み）の送り先：職員スケジュール（週）の窓を開く・登録・削除だけ。
# 12/5 の画面の観察で、窓を開くのは /bizhnc/staffSchedule/initIndividualPopup/（staffScheduleDaily は 12/4 に 500）。
# 予定の一覧・窓の送り先は入れない（イベントの Transport から予定を書けないように）
_ALLOWED_EVENTS = [
    ("POST", r"/bizhnc/staffSchedule/initIndividualPopup/?"),
    ("POST", r"/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/?"),
    ("POST", r"/bizhnc/staffSchedule/deleteIndividualMonthlyShiftAssign/?"),
]

# 月の展開（週間訪問パターンから展開・旗 engine.expand）の送り先：一覧の読み取りと展開の送信だけ。
# 一覧の入口（GET）は接続の画面（page）で開くので入れない（lib/kaipoke_expand.py）
_ALLOWED_EXPAND = [
    ("POST", r"/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/?"),
    ("POST", r"/bizhnc/monthlyShiftsList/doDeployWeeklyShiftAssign/?"),
]

# 書き込みの送り先（write=True のときだけ送る）
_WRITE_PATHS = re.compile(r"/(regisMonthlyShiftsFromPopup|dellMonthlyShiftsFromPopup|updateCareRecordForm"
                          r"|addIndividualMonthlyShiftAssign|deleteIndividualMonthlyShiftAssign"
                          r"|doDeployWeeklyShiftAssign)/?$")


def _form_values(text) -> list:
    """フォームの本文・クエリの文字から (name, value) の並び（読めなければ空）"""
    if not text:
        return []
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", errors="replace")
    try:
        return parse_qsl(str(text), keep_blank_values=True)
    except ValueError:
        return []


def is_delete_ok(body_pairs) -> bool:
    """searchMonthlyShiftsList の isDelete が、全部 "0" で 1 つ以上あるか"""
    vals = [v for k, v in body_pairs if k == "isDelete"]
    return bool(vals) and all(v == "0" for v in vals)


def check_allowed(method: str, url: str, allowed=None) -> str:
    """許可の一覧（既定は段階 3 の _ALLOWED）に照らし、絶対 URL を返す。合わなければ PopupStop。"""
    full = url if url.startswith("http") else BASE + url
    parts = urlsplit(full)
    if f"{parts.scheme}://{parts.netloc}" != BASE:
        raise PopupStop("endpoint_not_allowed", parts.netloc)
    method = method.upper()
    for methods, pattern in (_ALLOWED if allowed is None else allowed):
        if method in methods.split("|") and re.fullmatch(pattern, parts.path):
            return full
    raise PopupStop("endpoint_not_allowed", f"{method} {parts.path}")


def is_write_url(url: str) -> bool:
    return bool(_WRITE_PATHS.search(urlsplit(url).path))


_ERRNO_RE = re.compile(r"(?i)error\s*no\.?\s*[:：=]?\s*([A-Za-z0-9_\-]+)")


def msg_summary(msg) -> dict:
    """カイポケのメッセージ（お名前が入りうる）を、件数と Error No だけにする"""
    if msg is None:
        items = []
    elif isinstance(msg, list):
        items = msg
    else:
        items = [msg]
    text = json.dumps(items, ensure_ascii=False, default=str)
    return {"count": len(items), "codes": sorted(set(_ERRNO_RE.findall(text)))}


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
         "source", "track", "wbr"}
_CONTROLS = {"input", "select", "textarea"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "form")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.children, self.parent, self.form = tag, attrs or {}, [], parent, None

    def get(self, k, default=None):
        return self.attrs.get(k, default)

    def classes(self):
        return (self.attrs.get("class") or "").split()

    def iter(self):
        for c in self.children:
            if isinstance(c, Node):
                yield c
                yield from c.iter()

    def find_all(self, tag=None, id=None, cls=None, name=None):
        out = []
        for n in self.iter():
            if tag and n.tag != tag:
                continue
            if id is not None and n.attrs.get("id") != id:
                continue
            if cls is not None and cls not in n.classes():
                continue
            if name is not None and n.attrs.get("name") != name:
                continue
            out.append(n)
        return out

    def find(self, **kw):
        r = self.find_all(**kw)
        return r[0] if r else None

    def ancestor(self, tag=None, cls=None):
        p = self.parent
        while p is not None:
            if (tag is None or p.tag == tag) and (cls is None or cls in p.classes()):
                return p
            p = p.parent
        return None

    def element_siblings_after(self):
        if self.parent is None:
            return []
        kids = [c for c in self.parent.children if isinstance(c, Node)]
        return kids[kids.index(self) + 1:]

    def text(self, skip_cls=()):
        parts = []
        for c in self.children:
            if isinstance(c, str):
                parts.append(c)
            elif c.tag not in ("script", "style") and not (set(c.classes()) & set(skip_cls)):
                parts.append(c.text(skip_cls))
        return " ".join(" ".join(parts).split())


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.stack = [self.root]
        self.open_form = None

    def _truncate_to(self, tags, boundary):
        for i in range(len(self.stack) - 1, 0, -1):
            t = self.stack[i].tag
            if t in boundary:
                return
            if t in tags:
                del self.stack[i:]
                return

    def handle_starttag(self, tag, attrs):
        a = {k: ("" if v is None else v) for k, v in attrs}
        if tag in ("td", "th"):
            self._truncate_to({"td", "th"}, {"tr", "table"})
        elif tag == "tr":
            self._truncate_to({"tr"}, {"table"})
        elif tag == "option":
            self._truncate_to({"option"}, {"select"})
        if tag == "form" and self.open_form is not None:
            return  # ブラウザと同じく、入れ子の <form> の開始は無視
        node = Node(tag, a, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag in _CONTROLS:
            node.form = self.open_form
        if tag == "form":
            self.open_form = node
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID and self.stack[-1].tag == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag == "form":
            self.open_form = None
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def parse_html(html: str) -> Node:
    b = _TreeBuilder()
    b.feed(html or "")
    b.close()
    return b.root


def find_form(root: Node, form_id: str):
    for n in root.iter():
        if n.tag == "form" and (n.attrs.get("id") == form_id or n.attrs.get("name") == form_id):
            return n
    return None


def normalize_user_name(name: str) -> str:
    """利用者のお名前を比べる形に：NFKC・空白を除く・括弧の注記を除く"""
    import unicodedata
    t = unicodedata.normalize("NFKC", str(name or ""))
    t = re.sub(r"[（(][^）)]*[）)]", "", t)
    return re.sub(r"\s+", "", t)


def _option_list(sel: Node) -> list:
    out = []
    for o in sel.find_all(tag="option"):
        v = o.attrs["value"] if "value" in o.attrs else o.text()
        out.append({"value": v, "text": o.text(), "selected": "selected" in o.attrs,
                    "disabled": "disabled" in o.attrs})
    return out


def form_controls(root: Node, form_id: str) -> list:
    """form の欄を文書の順に返す（送るかどうかは serialize_controls が決める）。form が無ければ None。"""
    form = find_form(root, form_id)
    if form is None:
        return None
    out = []
    for n in root.iter():
        if n.tag not in _CONTROLS or n.form is not form:
            continue
        c = {"tag": n.tag, "name": n.attrs.get("name"), "id": n.attrs.get("id"),
             "type": (n.attrs.get("type") or ("text" if n.tag == "input" else n.tag)).lower(),
             "value": n.attrs.get("value", "on" if n.attrs.get("type", "").lower() in ("checkbox", "radio") else ""),
             "checked": "checked" in n.attrs, "disabled": "disabled" in n.attrs}
        if n.tag == "select":
            c["options"] = _option_list(n)
            c["multiple"] = "multiple" in n.attrs
        elif n.tag == "textarea":
            c["value"] = "".join(x for x in n.children if isinstance(x, str))
        out.append(c)
    return out


def serialize_controls(controls: list) -> list:
    """ブラウザ（jQuery serialize・ふつうのフォーム送信）と同じ決まりで (name, value) の並び。"""
    pairs = []
    for c in controls or []:
        name = c.get("name")
        if not name or c.get("disabled"):
            continue
        t = c["type"]
        if c["tag"] == "input" and t in ("button", "submit", "reset", "image", "file"):
            continue
        if t in ("checkbox", "radio"):
            if c.get("checked"):
                pairs.append((name, c["value"]))
            continue
        if c["tag"] == "select":
            opts = c.get("options") or []
            if not opts:
                continue
            chosen = [o for o in opts if o["selected"]]
            if c.get("multiple"):
                pairs.extend((name, o["value"]) for o in chosen)
            else:
                pairs.append((name, (chosen[-1] if chosen else opts[0])["value"]))
            continue
        pairs.append((name, c.get("value") or ""))
    return pairs


def form_defaults(html_or_root, form_id: str) -> dict:
    root = html_or_root if isinstance(html_or_root, Node) else parse_html(html_or_root)
    ctrls = form_controls(root, form_id)
    return None if ctrls is None else dict(serialize_controls(ctrls))


def compose_static(controls: list, overrides: dict) -> list:
    """form の欄の順で、overrides で値を替えた本文を作る。ラジオは overrides にある値だけを送る。"""
    pairs, done = [], set()
    for c in controls or []:
        name = c.get("name")
        if not name or name in done:
            continue
        t = c["type"]
        if c["tag"] == "input" and t in ("button", "submit", "reset", "image", "file"):
            continue
        if name in overrides:
            done.add(name)
            if overrides[name] is not None:
                pairs.append((name, str(overrides[name])))
            continue
        pairs.extend(serialize_controls([c]))
        if t not in ("checkbox", "radio"):
            done.add(name)
    return pairs


# =============================================================================
# 一覧の行（showHNC097807Edit('YYYYMM', 'uid', '01'|'02', 'idDetail', 'day', 'ins', 'HNC097802')）
# =============================================================================

_ONCLICK_RE = re.compile(
    r"showHNC097807Edit\(\s*'(\d{6})'\s*,\s*'(\d*)'\s*,\s*'(0[12])'\s*,\s*'(\d*)'\s*,\s*'(\d*)'\s*,"
    r"\s*'(\d*)'\s*,\s*'([^']*)'\s*\)"
)
_TIME_RANGE_RE = re.compile(r"(\d{1,2})[:：](\d{2})\s*[～〜~\-－]\s*(\d{1,2})[:：](\d{2})")
_HELPER_RE = re.compile(r"submitLinkTabHelper\(\s*'?(\d+)'?\s*\)")
_JOB_RE = re.compile(r"job-type-(\d+)")


def parse_edit_onclick(onclick: str):
    m = _ONCLICK_RE.search(onclick or "")
    if not m:
        return None
    ym, uid, div, idd, day, ins, screen = m.groups()
    return {"ym": ym, "user_id": uid, "division": div, "id_detail": idd,
            "day": int(day) if day else None, "insurance": ins, "screen": screen}


def parse_time_range(text: str) -> tuple:
    m = _TIME_RANGE_RE.search(text or "")
    if not m:
        return "", ""
    return f"{int(m.group(1)):02d}:{m.group(2)}", f"{int(m.group(3)):02d}:{m.group(4)}"


def parse_list_rows(html_or_root) -> list:
    """一覧の HTML から行（予定・実績）を読む。明細 ID の無い空の欄は除く。患者様のお名前は読まない。"""
    root = html_or_root if isinstance(html_or_root, Node) else parse_html(html_or_root)
    rows = []
    for a in root.iter():
        if a.tag != "a":
            continue
        p = parse_edit_onclick(a.attrs.get("onclick", ""))
        if not p or not p["id_detail"]:
            continue
        area = a.ancestor(tag="div", cls="service-detail-area")
        text = ""
        has_record = False
        if area is not None:
            ach = area.find(tag="div", cls="achievement-service")
            if p["division"] == "02" and ach is not None and parse_time_range(ach.text())[0]:
                text = ach.text()
            else:
                text = area.text(skip_cls=("service-name", "record-time"))
            has_record = any(x.tag == "a" and (x.attrs.get("onclick") or "").startswith("submitForm123")
                             for x in area.iter())
        start, end = parse_time_range(text)
        staff = []
        td = a.ancestor(tag="td")
        if td is not None:
            for sib in td.element_siblings_after():
                if sib.tag == "td" and "staff-list" in sib.classes():
                    for tr in sib.find_all(tag="tr"):
                        sid, job = "", ""
                        for x in tr.iter():
                            mm = _HELPER_RE.search(x.attrs.get("onclick") or "")
                            if mm and not sid:
                                sid = mm.group(1)
                            jm = _JOB_RE.search(x.attrs.get("class") or "") if x.tag == "i" else None
                            if jm and not job:
                                job = jm.group(1)
                        if sid or job:
                            staff.append({"id": sid, "job": job})
                    break
                if sib.tag == "td" and sib.find(tag="a") is not None and \
                        parse_edit_onclick(sib.find(tag="a").attrs.get("onclick", "")):
                    break
        rows.append({**p, "start": start, "end": end, "staff": staff, "has_record": has_record})
    return rows


def rows_on_day(rows: list, division: str, day: int) -> list:
    return [r for r in rows if r["division"] == division and r["day"] == day]


def summarize_rows(rows: list) -> list:
    return [{"div": r["division"], "id": r["id_detail"], "day": r["day"], "ins": r["insurance"],
             "time": f"{r['start']}-{r['end']}", "staff": [s["id"] for s in r["staff"]],
             "job": [s["job"] for s in r["staff"]], "record": r["has_record"]} for r in rows]


# =============================================================================
# 時刻（時・10 分の位・1 分の位）
# =============================================================================


def normalize_hhmm(value) -> str:
    s = "" if value is None else str(value).strip().replace("：", ":")
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if not m:
        return ""
    h, mi = int(m.group(1)), int(m.group(2))
    return f"{h:02d}:{mi:02d}" if 0 <= h <= 23 and 0 <= mi <= 59 else ""


def split_hhmm(hhmm: str) -> tuple:
    """'09:40' → ('9', '4', '0')（時は 0 埋めなし。画面の select の値と同じ）"""
    n = normalize_hhmm(hhmm)
    if not n:
        raise ValueError(f"時刻を解釈できません: {hhmm!r}")
    h, m = int(n[:2]), int(n[3:])
    return str(h), str(m // 10), str(m % 10)


def join_hhmm(hour, min1, min2) -> str:
    """('9', '4', '0') → '09:40'。未選択（-999・空）なら ''"""
    try:
        h, a, b = int(str(hour)), int(str(min1)), int(str(min2))
    except (TypeError, ValueError):
        return ""
    if not (0 <= h <= 23 and 0 <= a <= 5 and 0 <= b <= 9):
        return ""
    return f"{h:02d}:{a}{b}"


def minutes_between(start: str, end: str):
    s, e = normalize_hhmm(start), normalize_hhmm(end)
    if not s or not e:
        return None
    d = (int(e[:2]) * 60 + int(e[3:])) - (int(s[:2]) * 60 + int(s[3:]))
    return d + 24 * 60 if d < 0 else d


# =============================================================================
# 窓（#formPopup）の本文の組み立て（仕様 §2-2・§2-3・付録 A）
# =============================================================================


_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_FLAG_KEYS = ("monPlanFlag", "tuePlanFlag", "wedPlanFlag", "thuPlanFlag", "friPlanFlag", "satPlanFlag",
              "sunPlanFlag")


def js_val(v) -> str:
    """jQuery の val() に入れたときの文字（null/undefined → ''、true → 'true'）"""
    if v is None:
        return ""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def js_truthy(v) -> bool:
    return v not in (None, False, 0, "", 0.0)


def _opt_values(lst) -> list:
    """選択肢の一覧（[{value,…}] か [{code,…}] か値の並び）から値の並び"""
    out = []
    for o in lst or []:
        if isinstance(o, dict):
            for k in ("value", "code", "id"):
                if k in o:
                    out.append(js_val(o[k]))
                    break
        else:
            out.append(js_val(o))
    return out


def _pick(options: list, wanted, fallback_first=True):
    w = js_val(wanted)
    if w in options:
        return w
    return options[0] if (options and fallback_first) else None


def format_list_day(v, ym: str | None = None) -> str:
    """monthly.listDay の 1 つを 'YYYY/MM/DD' に（文字の日付・数字 8 桁・エポックのミリ秒に対応）。
    12/4 の実地で doEditPopup の listDay は日だけ（例 ["14"]）だった。そのときは ym（YYYYMM）で補う"""
    if v is None:
        return ""
    if ym and re.fullmatch(r"\s*\d{1,2}\s*", str(v)) and 1 <= int(str(v)) <= 31:
        return ymd_slash(ym, int(str(v)))
    if isinstance(v, (int, float)) and v > 10 ** 10:
        d = _dt.datetime.fromtimestamp(v / 1000, tz=_dt.timezone(_dt.timedelta(hours=9)))
        return d.strftime("%Y/%m/%d")
    s = str(v).strip()
    m = re.fullmatch(r"(\d{4})[/\-]?(\d{1,2})[/\-]?(\d{1,2})(?:[ T].*)?", s)
    if not m:
        return ""
    return f"{int(m.group(1)):04d}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"


def list_day_str(monthly: dict, ym: str | None = None) -> str:
    days = (monthly or {}).get("listDay") or []
    if not isinstance(days, list):
        days = [days]
    return ",".join(sorted(x for x in (format_list_day(d, ym) for d in days) if x))


def ymd_slash(ym: str, day: int) -> str:
    return f"{ym[:4]}/{ym[4:6]}/{int(day):02d}"


def week_flags_for_days(ym: str, days: list, base_flags: dict) -> dict:
    """setWeeklyFlag の再現：選んだ日の曜日は、月の中のその曜日を全部選んだときだけ 'true'。触らない曜日は元のまま"""
    y, m = int(ym[:4]), int(ym[4:6])
    n = calendar.monthrange(y, m)[1]
    chosen = set(int(d) for d in days)
    flags = dict(base_flags)
    for d in chosen:
        wd = _dt.date(y, m, d).weekday()
        all_days = {x for x in range(1, n + 1) if _dt.date(y, m, x).weekday() == wd}
        flags[f"inPopup{_DAYS[wd]}PlanFlag"] = "true" if all_days <= chosen else "false"
    return flags


def parse_accompany(v) -> bool:
    """同行の印。True/"true"/1/"1" は真、False/None/"false"/0/"0"/"" は偽、ほかは止める"""
    if v is True or (type(v) is int and v == 1) or (isinstance(v, str) and v in ("true", "1")):
        return True
    if v is False or v is None or (type(v) is int and v == 0) or (isinstance(v, str) and v in ("false", "0", "")):
        return False
    raise PopupStop("accompany_flag_unknown", {"type": type(v).__name__})


def _is_unset(v) -> bool:
    return js_val(v) in ("", "-999")


def staff_fields(monthly: dict, insurance_radio: str, overrides=None, accompany_overrides=None) -> list:
    """担当の欄（§2-3）。overrides = {(行番号 1 始まり, k): 職員ID}（職種は listCareHelper の defaultJobDivision）

    元の値が入っている（空・-999 でない）のに選択肢（listCareHelper・jobDivisionList）に無いときは、
    黙って -999 にせずに止める（staff_not_in_list・job_division_not_in_list）。
    accompany_overrides = {(行, k): 真偽}（k=2,3）：同行の印を窓の値の代わりにこの値で送る（真なら "true"、
    偽なら送らない。仕様 §2-3 のチェックボックスと同じ）。無い (行, k) は窓の値のまま。
    """
    overrides = overrides or {}
    accompany_overrides = accompany_overrides or {}
    m = monthly or {}
    dtos = m.get("lsActDateDto") or []
    jobs = _opt_values(m.get("jobDivisionList"))
    job_enabled = insurance_radio == "88" and js_truthy(m.get("enableJobDivisionDropdown"))
    out = []
    for i, dto in enumerate(dtos, start=1):
        dto = dto or {}
        helpers = dto.get("listCareHelper") or []
        helper_values = _opt_values(helpers)
        defaults = {js_val(h.get("value")): js_val(h.get("defaultJobDivision"))
                    for h in helpers if isinstance(h, dict)}
        for k in (1, 2, 3):
            idv = dto.get(f"chargeStaff{k}Id")
            new_id = overrides.get((i, k))
            new_job = None
            if isinstance(new_id, tuple):
                new_id, new_job = new_id
            if new_id is None and not _is_unset(idv) and js_val(idv) not in helper_values:
                raise PopupStop("staff_not_in_list", {"row": i, "k": k})
            if idv != "" and helper_values:
                if new_id is not None:
                    val = js_val(new_id)
                    if val not in helper_values:
                        raise PopupStop("staff_not_in_list", {"row": i, "k": k, "override": True})
                else:
                    val = "-999" if _is_unset(idv) else js_val(idv)
                out.append((f"chargeStaff{k}Id{i}", val))
            jv = dto.get(f"chargeStaff{k}JobDivision")
            if new_id is not None:
                # 職種は明示（new_job）が先。無ければ職員の既定（defaultJobDivision）
                # 12/4 の実地：既定が -999（未設定）の職員がいる。今の RPA も氏名→職種の表で入れている
                jv = new_job if new_job else defaults.get(js_val(new_id), jv)
            if job_enabled and not _is_unset(jv) and js_val(jv) not in jobs:
                raise PopupStop("job_division_not_in_list", {"row": i, "k": k})
            if job_enabled and jv != "" and jobs:
                out.append((f"chargeStaff{k}JobDivision{i}", "-999" if _is_unset(jv) else js_val(jv)))
            if k in (2, 3):
                if (i, k) in accompany_overrides:
                    if accompany_overrides[(i, k)]:
                        out.append((f"chargeStaff{k}AccompanyFlag{i}", "true"))
                    continue
                av = dto.get(f"chargeStaff{k}AccompanyFlag")
                if av != "" and parse_accompany(av):
                    out.append((f"chargeStaff{k}AccompanyFlag{i}", "true"))
    return out


def raw_staff_snapshot(monthly: dict, exclude_staff1=False) -> dict:
    """doEditPopup の lsActDateDto[0] の担当の値そのもの（本文に組む前）。比べる用。

    空・None・-999 は同じ「担当なし」（-999）として扱う。同行は真偽に直す（知らない値は止める）。
    """
    dtos = (monthly or {}).get("lsActDateDto") or [{}]
    d0 = dtos[0] or {}
    snap = {}
    for k in (1, 2, 3):
        if not (exclude_staff1 and k == 1):
            for f in (f"chargeStaff{k}Id", f"chargeStaff{k}JobDivision"):
                v = d0.get(f)
                snap[f] = "-999" if _is_unset(v) else js_val(v)
        if k in (2, 3):
            snap[f"chargeStaff{k}AccompanyFlag"] = "true" if parse_accompany(
                d0.get(f"chargeStaff{k}AccompanyFlag")) else "false"
    return snap


def staff_snapshot(pairs, exclude_staff1=False) -> dict:
    """担当の欄だけ（比べる用）。exclude_staff1 なら 1 人目の職員・職種を除く"""
    snap = {}
    for k, v in pairs:
        if not k.startswith("chargeStaff"):
            continue
        if exclude_staff1 and re.fullmatch(r"chargeStaff1(Id|JobDivision)\d+", k):
            continue
        snap[k] = v
    return snap


def helper_entry(monthly: dict, staff_id: str, row: int = 1):
    """listCareHelper の中の職員（value が一致）。無ければ None"""
    dtos = (monthly or {}).get("lsActDateDto") or []
    if len(dtos) < row:
        return None
    for h in (dtos[row - 1] or {}).get("listCareHelper") or []:
        if isinstance(h, dict) and js_val(h.get("value")) == js_val(staff_id) and js_val(staff_id) not in ("", "-999"):
            return h
    return None


def build_popup_body(static: dict, R: dict, M, *, mode: str, ym: str, user_id: str, radio_insurance: str,
                     token: str, name_screen: str = "", id_detail: str = "", day_selected: str = "",
                     plan_radio=None, estimates=None, times=None, list_day=None, flags=None,
                     staff_overrides=None, sticky=None, accompany_overrides=None) -> list:
    """doEditPopup・doInitPopup などの返り（R=result, M=monthly）から、画面が送る #formPopup の本文を作る。

    決まった 48 項目を並べるのではなく、R/M にある値をすべて仕様の規則で写し、指定の欄だけ替える。
    estimates = {番号(1 始まり): 値} / times = {'start': 'HH:MM', 'end': 'HH:MM'} /
    staff_overrides = {(行, k): 職員ID} / sticky = 画面に残る状態（inPopupDiscount） /
    accompany_overrides = {(行, k): 真偽}（同行の印。staff_fields を見る）
    """
    R = R or {}
    static = static or {}
    sticky = sticky if sticky is not None else {}
    med = radio_insurance == "88"
    rendered_ins = js_val(R.get("insuranceDivision"))
    care = rendered_ins == "01"
    pairs = [
        ("tokenValue", token),
        ("inPopupPopupMode", mode),
        ("inPopupPopupDivision", static.get("inPopupPopupDivision", "")),
        ("inPopupServiceOfferYm", ym),
        ("inPopupMonthlyOrWeekly", "1"),
        ("inPopupIsFirst", "1"),
        ("inPopupOneCompany", js_val(R.get("oneCompanyPlant"))),
        ("inPopupUserInternalId", user_id),
    ]
    fl = {f"inPopup{d}PlanFlag": js_val(R.get(k)) for d, k in zip(_DAYS, _FLAG_KEYS)}
    if flags:
        fl.update(flags)
    pairs += [(f"inPopup{d}PlanFlag", fl[f"inPopup{d}PlanFlag"]) for d in _DAYS]
    week_unit = js_val(R.get("weekUnitAssignmentDivision"))
    if flags is not None:
        week_unit = "01" if any(v == "true" for v in fl.values()) else ""
    pairs.append(("inPopupWeekUnitAssignmentDivision", week_unit))
    pairs.append(("inPopupInsuranceDivision", radio_insurance))
    if rendered_ins and not (mode == "edit" and js_val(R.get("fixedFormMedical")) == "1"):
        pairs.append(("insuranceDivOff", rendered_ins))
    if care and R.get("serviceKindId") is not None:
        pairs.append(("inPopupServiceKindId", js_val(R.get("serviceKindId"))))
    service_cd = ""
    if care and js_val(R.get("serviceKindId")) not in ("", "-999"):
        service_cd = js_val(R.get("serviceCd"))
    pairs.append(("inPopupServiceCd", service_cd))
    plants = _opt_values(R.get("servicePlantList"))
    plant = _pick(plants, R.get("servicePlant"))
    if plant is not None:
        pairs.append(("inPopupServicePlant", plant))
    if rendered_ins == "02":
        cats = _opt_values(R.get("insuranceOtherCategoryList"))
        cat = _pick(cats, R.get("insuranceOtherCategoryName"))
        if cat is not None:
            pairs.append(("inPopupInsuranceOtherCategoryName", cat))
    else:
        v = R.get("insuranceOtherCategoryName")
        pairs.append(("inPopupInsuranceOtherCategoryName", "null" if v is None else js_val(v)))
    est_values = {}
    dto_list = R.get("estimationDtoList") or []
    for i, dto in enumerate(dto_list, start=1):
        dto = dto or {}
        opts = _opt_values(dto.get("lsEstimationDivision"))
        if med and i >= 2 and est_values.get(1) == "-999":
            opts = ["-999"]
        if estimates and i in estimates:
            val = js_val(estimates[i])
        else:
            val = _pick(opts, dto.get("estimationSelected"))
        if val is None:
            continue
        est_values[i] = val
        pairs.append((f"inPopupEstimate{i}", val))
    pairs.append(("inPopupAmplifierCount", static.get("inPopupAmplifierCount", "")))
    pairs.append(("inPopupUnit", js_val(R.get("unit")) if care else ""))
    if care and R.get("discount") is not None:
        sticky["inPopupDiscount"] = js_val(R.get("discount"))
    if sticky.get("inPopupDiscount"):
        pairs.append(("inPopupDiscount", sticky["inPopupDiscount"]))
    pairs.append(("inPopupDiscountRate", static.get("inPopupDiscountRate", "")))
    est_time = ""
    if rendered_ins == "02" and R.get("isHideTrEstimationTime") is False:
        est_time = js_val(R.get("estimationTime"))
    elif care:
        est_time = js_val(R.get("estimateTimeTotal"))
    pairs.append(("inPopupEstimationTime", est_time))
    sh = js_val(R.get("selectedStartHour")) or "-999"
    s1 = js_val(R.get("selectedStartMinute1")) or "-999"
    s2 = js_val(R.get("selectedStartMinute2")) or "-999"
    eh = js_val(R.get("selectedEndHour")) or "-999"
    e1 = js_val(R.get("selectedEndMinute1")) or "-999"
    e2 = js_val(R.get("selectedEndMinute2")) or "-999"
    if times and times.get("start"):
        sh, s1, s2 = split_hhmm(times["start"])
    if times and times.get("end"):
        eh, e1, e2 = split_hhmm(times["end"])
    pairs += [("inPopupStartHour", sh), ("inPopupStartMinute1", s1), ("inPopupStartMinute2", s2),
              ("inPopupEndHour", eh), ("inPopupEndMinute1", e1), ("inPopupEndMinute2", e2)]
    st, en = join_hhmm(sh, s1, s2), join_hhmm(eh, e1, e2)
    if med and est_values.get(1) == "02" and est_values.get(2) in ("01", "03") and minutes_between(st, en) == 30:
        pairs.append(("inPopupEstimationTimeDivision", js_val(R.get("selectedEstimationTimeDivision")) or "01"))
    pairs.append(("inPopupAmount", js_val(R.get("amount")) if rendered_ins == "02" else ""))
    pad = js_val(R.get("planAchievementsDivision"))
    if not pad and plan_radio:
        pad = plan_radio
    pairs.append(("planAchievementDivision", pad))
    if plan_radio:
        pairs.append(("inPopupPlanAchievementsDivision", plan_radio))
    pairs.append(("listDayStr", list_day if list_day is not None else list_day_str(M, ym)))
    if M is not None:
        pairs += staff_fields(M, radio_insurance, staff_overrides, accompany_overrides)
    pairs += [("nameScreen", name_screen), ("idMonthlyDetails", id_detail), ("daySelected", day_selected),
              ("userId", static.get("userId", "")), ("isBoxSearch", static.get("isBoxSearch", "0"))]
    return pairs


_END_TIME_KEYS = ("selectedEndHour", "selectedEndMinute1", "selectedEndMinute2")


def merge_popup_result(base: dict, update: dict) -> dict:
    """doEditPopup の result に、後の返り（populateEstimationEndTime など）の値を重ねる。null は重ねない"""
    out = dict(base or {})
    for k, v in (update or {}).items():
        if v is not None:
            out[k] = v
    return out


def current_from_popup(R: dict, M: dict) -> dict:
    """doEditPopup の返りから、今の開始・終了・職員 1（expect と比べる値）"""
    R, M = R or {}, M or {}
    dtos = M.get("lsActDateDto") or [{}]
    d0 = dtos[0] or {}
    return {
        "start": join_hhmm(R.get("selectedStartHour"), R.get("selectedStartMinute1"), R.get("selectedStartMinute2")),
        "end": join_hhmm(R.get("selectedEndHour"), R.get("selectedEndMinute1"), R.get("selectedEndMinute2")),
        "staff1_id": js_val(d0.get("chargeStaff1Id")),
        "division": js_val(R.get("planAchievementsDivision")),
        "insurance": js_val(R.get("insuranceDivision")),
        "rows": len(dtos),
    }


def expect_mismatch(expect: dict, current: dict) -> list:
    """expect（start・end・staff1_id）と今の値の違う鍵"""
    out = []
    for k in ("start", "end"):
        if normalize_hhmm(expect.get(k)) != current.get(k):
            out.append(k)
    if js_val(expect.get("staff1_id")) != current.get("staff1_id"):
        out.append("staff1_id")
    return out


# =============================================================================
# 返りの見分け（止める条件の判定・純粋関数）
# =============================================================================


def check_list_html(html: str) -> None:
    if 'id="monthlyShiftsForm"' not in (html or "") and "id='monthlyShiftsForm'" not in (html or ""):
        raise PopupStop("list_form_missing")


def check_display_helper(j: dict) -> None:
    if not isinstance(j, dict) or js_val(j.get("error")) != "0":
        jd = j if isinstance(j, dict) else {}
        raise PopupStop("display_helper_error", {"error": jd.get("error"), "msg": msg_summary(jd.get("msg"))})
    if not ((j.get("monthly") or {}).get("lsActDateDto") or []):
        raise PopupStop("display_helper_no_rows")


def check_display_helper_one_row(monthly: dict, lday: str) -> None:
    """編集の doDisplayHelper の返りは 1 日 1 行だけ。listDay があれば、行の日と同じであること"""
    n = len((monthly or {}).get("lsActDateDto") or [])
    if n != 1:
        raise PopupStop("display_helper_rows_not_one", n)
    if (monthly or {}).get("listDay") not in (None, [], ""):
        got = list_day_str(monthly, lday[:4] + lday[5:7] if len(lday) >= 7 else None)
        if got != lday:
            raise PopupStop("display_helper_list_day_unexpected", {"want": lday, "got": got})


def check_validate(j: dict) -> None:
    msg = (j or {}).get("msg") if isinstance(j, dict) else None
    if not isinstance(msg, list) or msg:
        raise PopupStop("validate_rejected", {**msg_summary(msg),
                                              "focus": (j or {}).get("focus") if isinstance(j, dict) else None})


def check_popup_open(j: dict, what: str) -> None:
    if not isinstance(j, dict) or js_val(j.get("error")) == "1" or not isinstance(j.get("result"), dict):
        raise PopupStop("popup_open_failed", {"what": what,
                                              "msg": msg_summary(j.get("msg") if isinstance(j, dict) else None)})


_TIME_FIELDS = ("inPopupStartHour", "inPopupStartMinute1", "inPopupStartMinute2",
                "inPopupEndHour", "inPopupEndMinute1", "inPopupEndMinute2")


def body_diff_outside(base, body, allowed=()) -> list:
    """2 つの本文（(name, value) の並び）で、allowed の外で違う欄の名前（無い・増えた・値が違う）"""
    a, b = dict(base), dict(body)
    keys = set(a) | set(b)
    return sorted(k for k in keys if k not in set(allowed) and (k not in a or k not in b or a[k] != b[k]))


def check_list_day(monthly: dict, ym: str, day: int) -> str:
    """doEditPopup の monthly.listDay が、行の日（1 日だけ）と同じか。同じなら listDayStr を返す"""
    got = list_day_str(monthly, ym)
    if got != ymd_slash(ym, day):
        raise PopupStop("list_day_unexpected", {"raw": (monthly or {}).get("listDay"), "formatted": got})
    return got


def snapshot_diff(before: dict, after: dict) -> list:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


_RESTORE_CALL_RE = re.compile(r"restorePopupHNC097807\s*\(")
_ERROR_WORDS = ("エラー", "できません", "してください", "失敗", "不正", "error")


def _restore_popup_called(html: str) -> bool:
    """restorePopupHNC097807( の「呼び出し」があるか（function の定義は数えない）"""
    for m in _RESTORE_CALL_RE.finditer(html or ""):
        before = (html or "")[max(0, m.start() - 40):m.start()]
        if re.search(r"function\s+$", before):
            continue
        return True
    return False


def response_messages(html: str) -> dict:
    """登録・削除の返り（一覧の HTML）にある、失敗の見込みの印（仕様 §4）。

    文（お名前が入りうる）は持たず、有無と長さだけ。全文は保存した返りの HTML にある。
    """
    root = parse_html(html)
    out = {"restore_popup_call": _restore_popup_called(html)}
    flag = root.find(id="isErrorPopup")
    out["is_error_popup"] = flag is not None and \
        (flag.attrs.get("value") if "value" in flag.attrs else flag.text()).strip().lower() == "true"
    for zid in ("messageZoneHNC097802", "zoneMessagePopup"):
        z = root.find(id=zid)
        if z is not None and z.text():
            t = z.text()
            cls = " ".join(z.classes() + [c for n in z.iter() for c in n.classes()]).lower()
            out[zid] = {"len": len(t), "error_like": ("error" in cls or "danger" in cls
                                                      or any(w in t.lower() for w in _ERROR_WORDS))}
    return out


def rejection_markers(signals: dict) -> list:
    """response_messages の印のうち、サーバーが受け付けなかったとみる印"""
    out = []
    if signals.get("restore_popup_call"):
        out.append("restore_popup_call")
    if signals.get("is_error_popup"):
        out.append("is_error_popup")
    if signals.get("zoneMessagePopup"):
        out.append("zoneMessagePopup")
    if (signals.get("messageZoneHNC097802") or {}).get("error_like"):
        out.append("messageZoneHNC097802")
    return out



# =============================================================================
# 一覧の HTML を、今の RPA と同じ形で読む（段階 3 で足した。http_probe には無い）
# =============================================================================

def _text_content(node) -> str:
    """DOM の textContent と同じく、子孫の文字を間に何も足さずにつなぐ"""
    parts = []

    def walk(n):
        for c in n.children:
            if isinstance(c, str):
                parts.append(c)
            else:
                walk(c)
    walk(node)
    return "".join(parts)


def _norm(text: str) -> str:
    """RPA の _COLLECT_JS の norm（空白の続きを 1 つにして前後を除く）"""
    return " ".join((text or "").split())


def _prev_element_siblings(node) -> list:
    """近いものから順に、前の兄弟の要素"""
    if node.parent is None:
        return []
    kids = [c for c in node.parent.children if isinstance(c, Node)]
    return list(reversed(kids[:kids.index(node)]))


def _has_classes(node, *classes) -> bool:
    return set(classes) <= set(node.classes())


def collect_actual_entries_html(html_or_root) -> list:
    """一覧の HTML から実績側の行を、commands/actual_time_edit.py の _COLLECT_JS と同じ形で読む。

    RPA の行の特定（find_target・match_actual_entries・entry_times・observed_for_day）を
    そのまま使えるように、鍵（day・onclick_day・achievement・record・area_text・staff1・staff_all・
    record_onclick・record_time）を同じにする。足したのは staff_ids（submitLinkTabHelper の職員の番号）と
    row（parse_edit_onclick の結果）だけ。idx・rec_idx は画面の操作用なので -1 にする。
    """
    root = html_or_root if isinstance(html_or_root, Node) else parse_html(html_or_root)
    out = []
    for a in root.iter():
        if a.tag != "a":
            continue
        oc = a.attrs.get("onclick") or ""
        if "showHNC097807Edit" not in oc:
            continue
        params = re.findall(r"'([^']*)'", oc)
        if len(params) < 3 or params[2] != "02":
            continue
        area = a.ancestor(tag="div", cls="service-detail-area")
        ach = area.find(tag="div", cls="achievement-service") if area is not None else None
        rec = area.find(tag="div", cls="record-time") if area is not None else None
        rec_box = rec
        if area is None:
            tr = a.ancestor(tag="tr")
            boxes = tr.find_all(tag="div", cls="record-time") if tr is not None else []
            if len(boxes) == 1:
                rec_box = boxes[0]
        rec_a = None
        rec_span = None
        if rec_box is not None:
            rec_a = next((x for x in rec_box.iter() if x.tag == "a"
                          and (x.attrs.get("onclick") or "").startswith("submitForm123")), None)
            rec_span = rec_box.find(tag="span", cls="time-difference-care-record-document2")
        td = a.ancestor(tag="td")
        day = ""
        for sib in (_prev_element_siblings(td) if td is not None else []):
            if sib.tag == "td" and _has_classes(sib, "tac", "nowrap"):
                day = _norm(_text_content(sib))
                break
        staff, staff_ids = [], []
        for sib in (td.element_siblings_after() if td is not None else []):
            if sib.tag == "td" and "staff-list" in sib.classes():
                for tr in sib.find_all(tag="tr"):
                    cell = next((x for x in tr.iter() if x.tag == "td" and "job-type" not in x.classes()), None)
                    if cell is None:
                        continue
                    staff.append(_norm(_text_content(cell)))
                    sid = ""
                    for x in tr.iter():
                        mm = _HELPER_RE.search(x.attrs.get("onclick") or "")
                        if mm:
                            sid = mm.group(1)
                            break
                    staff_ids.append(sid)
                break
        out.append({
            "idx": -1, "onclick": oc, "day": day, "onclick_day": params[4] if len(params) > 4 else "",
            "achievement": _norm(_text_content(ach)) if ach is not None else "",
            "record": _norm(_text_content(rec)) if rec is not None else "",
            "area_text": _norm(_text_content(area)) if area is not None else "",
            "staff1": staff[0] if staff else "", "staff_all": staff, "staff_ids": staff_ids,
            "record_onclick": (rec_a.attrs.get("onclick") or "") if rec_a is not None else "",
            "rec_idx": -1,
            "record_time": (_norm(_text_content(rec_span)) if rec_span is not None
                            else (_norm(_text_content(rec_box)) if rec_box is not None else "")),
            "row": parse_edit_onclick(oc),
        })
    return out


def collect_plan_entries_html(html_or_root) -> list:
    """一覧の HTML から予定側（onclick の 3 番目が '01'）の行を読む（段階 4 で足した）。

    行の特定を今の RPA（commands/auto_apply._select_target）と同じ決まりでするため、時刻の文字
    （time_text）と職員 1 の名前（staff_text＝td.staff-list の 1 行目の名前の欄）をそろえる。
    時刻は parse_list_rows と同じ読み方（service-name・record-time を除いた欄の文字）。
    """
    root = html_or_root if isinstance(html_or_root, Node) else parse_html(html_or_root)
    out = []
    for a in root.iter():
        if a.tag != "a":
            continue
        row = parse_edit_onclick(a.attrs.get("onclick", ""))
        if not row or row["division"] != "01" or not row["id_detail"]:
            continue
        area = a.ancestor(tag="div", cls="service-detail-area")
        start, end = parse_time_range(area.text(skip_cls=("service-name", "record-time")) if area is not None else "")
        staff, staff_ids = [], []
        td = a.ancestor(tag="td")
        for sib in (td.element_siblings_after() if td is not None else []):
            if sib.tag == "td" and "staff-list" in sib.classes():
                for tr in sib.find_all(tag="tr"):
                    cell = next((x for x in tr.iter() if x.tag == "td" and "job-type" not in x.classes()), None)
                    if cell is None:
                        continue
                    staff.append(_norm(_text_content(cell)))
                    sid = ""
                    for x in tr.iter():
                        mm = _HELPER_RE.search(x.attrs.get("onclick") or "")
                        if mm:
                            sid = mm.group(1)
                            break
                    staff_ids.append(sid)
                break
            if sib.tag == "td" and sib.find(tag="a") is not None and \
                    parse_edit_onclick(sib.find(tag="a").attrs.get("onclick", "")):
                break
        service = " ".join(_norm(n.text()) for n in (area.iter() if area is not None else [])
                           if "service-name" in n.classes())
        out.append({"row": row, "start": start, "end": end,
                    "time_text": f"{start} ～ {end}" if start else "",
                    "staff_text": staff[0] if staff else "", "staff_all": staff, "staff_ids": staff_ids,
                    "service": service})
    return out


def parse_user_options(html_or_root) -> list:
    """一覧の画面の利用者の選び（div#user_search select）から [{id, name}]（http_probe の load_users と同じ読み方）"""
    root = html_or_root if isinstance(html_or_root, Node) else parse_html(html_or_root)
    box = next((n for n in root.iter() if n.attrs.get("id") == "user_search"), None)
    sels = box.find_all(tag="select") if box is not None else []
    if not sels:
        raise PopupStop("user_select_missing")
    users = [{"id": o["value"], "name": o["text"].strip()} for o in _option_list(sels[0])
             if re.fullmatch(r"\d+", str(o["value"] or ""))]
    if not users:
        raise PopupStop("user_select_empty")
    return users
