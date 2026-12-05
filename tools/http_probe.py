# -*- coding: utf-8 -*-
"""カイポケ（訪問看護 /bizhnc/）を「画面を通さず HTTP で直接」動かせるかを確かめる試しの道具。

設計: CareFlow02 docs/plans/kaipoke-http-connector-design-2026-12-02.md（§3・§4-3・§4-5・§6 の T1〜T8）
仕様: CareFlow02 docs/plans/kaipoke-internal-api-spec-2026-12-01.md（§1・§2-2・§2-3・§3・§5・付録 A〜F）

置き方（tools/ は箱に bind mount されていない。docker cp で /app/tools に入れる）:

    docker cp tools/http_probe.py kaipoke-api:/app/tools/http_probe.py

使い方（VPS の上。ログイン情報はコマンドの行に書かない＝シェルの履歴・ps に残さない）:

    # ログイン情報のファイルを 600 で作り、使い終わったらすぐ消す
    umask 077; cat > /root/creds.json      # {"corp_id":"...","user_id":"...","password":"..."} を貼って Ctrl-D
    docker exec -i kaipoke-api python tools/http_probe.py --plan plan.json [--commit] [--out DIR] \\
        < /root/creds.json
    shred -u /root/creds.json

    # またはファイルを作らずに（read -rs は画面に出さない）
    read -rs KP_JSON; printf '%s' "$KP_JSON" | docker exec -i kaipoke-api python tools/http_probe.py \\
        --plan plan.json; unset KP_JSON

- ログイン情報は標準入力の JSON 1 つで受け取る。ログインの間だけ os.environ
  （KAIPOKE_CORP_ID / KAIPOKE_USER_ID / KAIPOKE_PASSWORD）に置き、ログインの直後に消す。
  画面にも記録にも出さない（出力は全部、ログイン情報の文字を伏せてから書く）。
- 1 回の起動で 1 回ログインする（同期の Playwright・Firefox・headless・lib.common.setup_yoriyori_page）。
  その後の送信はすべて context.request（ブラウザと Cookie を共有。Imperva・AWS ALB の Cookie のため）。
  画面（page）を使うのは、記録書Ⅱ（care_record）と、イベントの週の読み取りだけ。
- 既定は「確かめだけ」（check）。書き込みの直前（validateMonthlyService など）で止まる。
  書き込みを送るのは、--commit を付け、かつその step に "commit": true があり、
  かつ expect（今の姿）が一致したときだけ（二重の了承）。

RPA との排他について（大事）:
  この道具は排他（ロック）を取らない。api_server.py の Flask のメモリの中の排他（current_task）は
  別のプロセスから取れないため。この道具がするのは「空いているかの確かめ」だけ：
  ログインの前と、書き込みの前ごとに、RPA の口 GET http://127.0.0.1:5000/api/status
  （Authorization: Bearer $KAIPOKE_API_TOKEN）を読み、current_task.running が true なら止める。
  確かめた直後に RPA が動き出すことは防げない。/api/status から見えない口もある
  （/api/kaipoke/run＝GAS からの口。PO の判断で閉じてある前提）。
  そこで、試しの間は PO が夜の予約（月の実績 22:00 など）とらく助からの送信を止める（12/2 の取り決め）。
  状態が読めないときも止める（安全側）。

守り（設計 §6 の止める条件）:
  HTTP 200 以外／一覧に #monthlyShiftsForm が無い／ログインの画面が返った／
  doDisplayHelper の error が "0" でない／validateMonthlyService の msg が空でない／
  対象の日の行の数が見込みと違う／2・3 人目・同行・職種が前と違う／
  2・3 人目・職種の値が選択肢に無い／同行の印が知らない値／
  doDisplayHelper の後の本文が、変える欄（時刻 6 つ・担当 1 の職員と職種・tokenValue）の外で変わった／
  登録の返りに失敗の印（restorePopupHNC097807( の呼び出し・isErrorPopup・窓のメッセージ）がある。
  どれかが出たら、理由を出して 0 以外で終わる。後の step には進まない。
  書き込みを 1 本でも送りかけた後に止まったとき（時間切れ・書いた後の確かめの失敗も含む）は、
  必ず verdict "UNKNOWN_check_kaipoke"（write_sent: true）を出す。カイポケの画面か CSV で確かめること。

画面（page）からの書き込みの守り:
  記録書Ⅱ・週の切り替え・page.goto は context.request を通らないので、context.route("**/*") で
  書き込みの送り先（登録・削除・一括・展開・照合・反映・前月の写しなど）を止める（route.abort）。
  その step が許した送り先（記録書Ⅱの保存だけ）を除く。止めた URL はパスだけ出す。

追加の区分（inPopupEstimate1〜3）:
  本番の設計では service_type（らく助のサービス内容）から commands/auto_apply.resolve_medical_selects で決める。
  plan に service_type があればそれを使い、無いときだけ copy_from（ほかの行の写し）を使う。
  copy_from のときは、写した区分 3（職員資格）が新しい担当の defaultJobDivision と合うか確かめる
  （03→"01"・07→"03"。対応の分からない職種は止める）。

doClearHelper の順番（T3 で確かめる）:
  いまは populateInsurance の直後に送る（仕様 §3 の 3 の書き方）。付録 D の観察では区分を選んだ後
  （changeEstimation の後）だった。どちらが正しいかは T3 で確かめる。

そのほか:
  - カイポケへの送信は 1 本ずつ、間を 0.4 秒あける。書き込みは送り直さない。
  - 読み取りは、ログインの画面が返ったら 1 回だけログインし直して送り直す
    （一覧・合図・CSV・週の読み取りだけ。窓の途中の段はサーバーに窓の状態があるので、やり直さず止める）。
  - 送り先は許可の一覧（_ALLOWED）にあるものだけ。ほかは例外（EndpointNotAllowed）。
  - 標準出力は 1 step 1 行の JSON。患者様のお名前は出さない。tokenValue は伏せる。
    カイポケのメッセージの文（お名前が入りうる）は標準出力に出さず、件数と Error No だけ出す（全文は記録の置き場）。
  - 送った本文・doEditPopup の返りなどは --out（既定 artifacts/http_probe/<日時>/）に置く。
    ファイルは umask 077 で作り、tokenValue は伏せて書く。
"""

from __future__ import annotations

import argparse
import calendar
import contextlib
import datetime as _dt
import hashlib
import html as _html
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BASE = "https://r.kaipoke.biz"
RPA_STATUS_URL = "http://127.0.0.1:5000/api/status"
THROTTLE_SEC = 0.4
REQUEST_TIMEOUT_MS = 60000

LIST_ENTRY_URL = BASE + "/bizhnc/monthlyShiftsList?isFromMenuBizhnc=true"
LIST_SEARCH_PATH = "/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/"
POPUP = "/bizhnc/monthlyShiftAssignPopup/"
COMMON = "/bizhnc/commonShiftAssignPopup/"
LISTP = "/bizhnc/monthlyShiftsList/"
HEARTBEAT_URL = BASE + "/kaipokebiz/servlet/ajaxservlet"

CRED_ENV = ("KAIPOKE_CORP_ID", "KAIPOKE_USER_ID", "KAIPOKE_PASSWORD")
CRED_KEYS = ("corp_id", "user_id", "password")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_STOPPED = 2
EXIT_USAGE = 3

# =============================================================================
# 送り先の許可の一覧（設計 §4-5-9）。一括の操作（dellAll・doMatchAll など）は入れない。
# =============================================================================
_ALLOWED = [
    ("POST", r"/kaipokebiz/servlet/ajaxservlet"),
    ("GET", r"/bizhnc/monthlyShiftsList"),
    ("POST", r"/bizhnc/monthlyShiftsList/searchMonthlyShiftsList/?"),
    ("POST", r"/bizhnc/monthlyShiftAssignPopup/(doEditPopup|doInitPopup|doDisplayHelper|doClearHelper"
             r"|validateMonthlyService)/"),
    ("POST", r"/bizhnc/commonShiftAssignPopup/(populateInsurance|changeEstimation|populateEstimationEndTime)/"),
    ("POST", r"/bizhnc/monthlyShiftsList/(ajaxCheckHasRelationHelpers|checkDeleteMonthlyShiftsFromPopup"
             r"|regisMonthlyShiftsFromPopup|dellMonthlyShiftsFromPopup)/"),
    ("POST", r"/bizhnc/visitingScheduleExport/exportCsv/"),
    ("GET|POST", r"/bizhnc/careRecordEdit/(careRecordViewEdit|updateCareRecordForm)?"),
    ("GET|POST", r"/bizhnc/staffSchedule(Daily)?(/searchScheduleStaff)?/?"),
    ("POST", r"/bizhnc/(staffSchedule|staffScheduleDaily|monthlyShiftsList)/initIndividualPopup/?"),
    ("POST", r"/bizhnc/(staffSchedule|staffScheduleDaily|monthlyShiftsList)/addIndividualMonthlyShiftAssign/?"),
    ("POST", r"/bizhnc/(staffSchedule|staffScheduleDaily|monthlyShiftsList)/deleteIndividualMonthlyShiftAssign/?"),
]

# 書き込みの送り先（--commit と step の "commit": true と expect の一致が無ければ送らない）
_WRITE_PATHS = re.compile(
    r"/(regisMonthlyShiftsFromPopup|dellMonthlyShiftsFromPopup|updateCareRecordForm"
    r"|addIndividualMonthlyShiftAssign|deleteIndividualMonthlyShiftAssign)/?$"
)

# 個別業務の窓を開く送り先（12/5 の画面の観察。staffScheduleDaily は 12/4 の T8 で 500）
EVENT_INIT_PATH = "/bizhnc/staffSchedule/initIndividualPopup/"

# 個別業務の削除の送り先（パスがこれと完全に一致するものだけ）
_EVENT_DELETE_PATH = re.compile(
    r"/bizhnc/(staffSchedule|staffScheduleDaily|monthlyShiftsList)/deleteIndividualMonthlyShiftAssign/?")

# 画面（page）の通信の守り（context.route）。パスの 1 区切りがこれに当たれば書き込みとみなす
_ROUTE_WRITE_SEG = re.compile(
    r"(regisMonthlyShiftsFromPopup|dellMonthlyShiftsFromPopup|dellAllMonthlyShiftsFromPopup|updateCareRecordForm"
    r"|addIndividualMonthlyShiftAssign|(delete|dell)Individual\w*|doDeploy\w*|doMatch\w*|doReflect\w*|doCopyPrev\w*)")
# 一括の操作は、どの step でも許さない
_ROUTE_ALWAYS_BLOCK_SEG = re.compile(r"(dellAll\w*|doDeploy\w*|doMatch\w*|doReflect\w*|doCopyPrev\w*)")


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


def route_block_reason(url: str, method: str, post_data, allowed_names=()):
    """画面の通信を止める理由（止めないなら None）。allowed_names はその時だけ許す書き込みの区切りの名前"""
    parts = urlsplit(url or "")
    segs = [s.split(";")[0] for s in parts.path.split("/") if s]
    for s in segs:
        if _ROUTE_ALWAYS_BLOCK_SEG.fullmatch(s):
            return "bulk_write"
        if _ROUTE_WRITE_SEG.fullmatch(s) and s not in set(allowed_names or ()):
            return "write_not_allowed"
    if "searchMonthlyShiftsList" in segs:
        pairs = _form_values(parts.query) + _form_values(post_data)
        has = any(k == "isDelete" for k, _ in pairs)
        if (has or (method or "").upper() == "POST") and not is_delete_ok(pairs):
            return "search_is_delete_not_zero"
    return None


class EndpointNotAllowed(Exception):
    """許可の一覧に無い送り先"""


class StopProbe(Exception):
    """止める条件に当たった。reason は短い理由のコード、detail は補足（患者様のお名前は入れない）"""

    def __init__(self, reason: str, detail=None, sent_write: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.sent_write = sent_write


class SessionLost(Exception):
    """ログインの画面が返った（セッション切れ）"""


def check_allowed(method: str, url: str) -> str:
    """許可の一覧に照らし、絶対 URL を返す。合わなければ EndpointNotAllowed。"""
    full = url if url.startswith("http") else BASE + url
    parts = urlsplit(full)
    if f"{parts.scheme}://{parts.netloc}" != BASE:
        raise EndpointNotAllowed(f"許可されていない送り先: {parts.netloc}")
    method = method.upper()
    for methods, pattern in _ALLOWED:
        if method in methods.split("|") and re.fullmatch(pattern, parts.path):
            return full
    raise EndpointNotAllowed(f"許可されていない送り先: {method} {parts.path}")


def is_write_url(url: str) -> bool:
    return bool(_WRITE_PATHS.search(urlsplit(url).path))


def commit_allowed(cli_commit: bool, step: dict) -> bool:
    """二重の了承: --commit と、step の "commit": true（真偽値の true だけ）の両方"""
    return bool(cli_commit) and isinstance(step, dict) and step.get("commit") is True


# =============================================================================
# 伏せる・書き出す
# =============================================================================

def mask_token(value) -> str:
    s = "" if value is None else str(value)
    return f"***({len(s)})" if s else ""


def mask_pairs(pairs) -> list:
    return [[k, mask_token(v) if k == "tokenValue" else v] for k, v in pairs]


_TOKEN_ATTR_RES = (
    re.compile(r"""(name\s*=\s*["']tokenValue["'][^>]*?value\s*=\s*["'])([^"']*)""", re.I),
    re.compile(r"""(value\s*=\s*["'])([^"']*)(["'][^>]*?name\s*=\s*["']tokenValue["'])""", re.I),
    re.compile(r"""("tokenValue"\s*:\s*")([^"]*)"""),
    re.compile(r"""(tokenValue=)([^&\s"']*)"""),
)


def mask_token_text(text: str, known=()) -> str:
    """HTML・JSON・本文の文字の中の tokenValue の値を伏せる（知っている token の文字も伏せる）"""
    s = text or ""
    for t in sorted({t for t in known if t and len(t) >= 8}, key=len, reverse=True):
        s = s.replace(t, mask_token(t))

    def mt(v):
        return v if v.startswith("***(") else mask_token(v)
    s = _TOKEN_ATTR_RES[0].sub(lambda m: m.group(1) + mt(m.group(2)), s)
    s = _TOKEN_ATTR_RES[1].sub(lambda m: m.group(1) + mt(m.group(2)) + m.group(3), s)
    s = _TOKEN_ATTR_RES[2].sub(lambda m: m.group(1) + mt(m.group(2)), s)
    s = _TOKEN_ATTR_RES[3].sub(lambda m: m.group(1) + mt(m.group(2)), s)
    return s


def mask_token_obj(o):
    """鍵が tokenValue の値を伏せる（再帰）"""
    if isinstance(o, dict):
        return {k: (mask_token(v) if k == "tokenValue" and not str(v).startswith("***(") else mask_token_obj(v))
                for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [mask_token_obj(v) for v in o]
    return o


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


class Scrubber:
    """ログイン情報の文字を伏せる。出力（標準出力・標準エラー・ファイル）の手前で必ず通す。

    obj() は JSON にする前の文字の値そのものを伏せる（引用符・\\ を含むパスワードも、JSON の逃がしの前に消える）。
    text() は、そのままの形に加え、JSON で逃がした形・HTML で逃がした形も伏せる。
    """

    def __init__(self, secrets=()):
        forms = set()
        for s in secrets:
            if not s or len(s) < 3:
                continue
            forms.add(s)
            forms.add(json.dumps(s, ensure_ascii=False)[1:-1])
            forms.add(json.dumps(s)[1:-1])
            forms.add(_html.escape(s, quote=True))
        self._secrets = sorted(forms, key=len, reverse=True)

    def text(self, s: str) -> str:
        for sec in self._secrets:
            s = s.replace(sec, "***")
        return s

    def obj(self, o):
        if isinstance(o, str):
            return self.text(o)
        if isinstance(o, dict):
            return {(self.text(k) if isinstance(k, str) else k): self.obj(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [self.obj(v) for v in o]
        if o is None or isinstance(o, (bool, int, float)):
            return o
        return self.text(str(o))


class _ScrubStream:
    def __init__(self, stream, scrubber: Scrubber):
        self._s, self._sc = stream, scrubber

    def write(self, s):
        return self._s.write(self._sc.text(s))

    def flush(self):
        return self._s.flush()


_PATIENT_KEYS = {"user", "user_name", "patient", "userName", "userSurname", "user_surname"}


def drop_patient_keys(o):
    """患者様のお名前の入る鍵を除く（再帰）"""
    if isinstance(o, dict):
        return {k: drop_patient_keys(v) for k, v in o.items() if k not in _PATIENT_KEYS}
    if isinstance(o, list):
        return [drop_patient_keys(v) for v in o]
    return o


# =============================================================================
# 小さな HTML の木（標準ライブラリだけ。form の持ち主はブラウザと同じく「開いている form」）
# =============================================================================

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
    raise StopProbe("accompany_flag_unknown", {"type": type(v).__name__})


def _is_unset(v) -> bool:
    return js_val(v) in ("", "-999")


def staff_fields(monthly: dict, insurance_radio: str, overrides=None) -> list:
    """担当の欄（§2-3）。overrides = {(行番号 1 始まり, k): 職員ID}（職種は listCareHelper の defaultJobDivision）

    元の値が入っている（空・-999 でない）のに選択肢（listCareHelper・jobDivisionList）に無いときは、
    黙って -999 にせずに止める（staff_not_in_list・job_division_not_in_list）。
    """
    overrides = overrides or {}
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
                raise StopProbe("staff_not_in_list", {"row": i, "k": k})
            if idv != "" and helper_values:
                if new_id is not None:
                    val = js_val(new_id)
                    if val not in helper_values:
                        raise StopProbe("staff_not_in_list", {"row": i, "k": k, "override": True})
                else:
                    val = "-999" if _is_unset(idv) else js_val(idv)
                out.append((f"chargeStaff{k}Id{i}", val))
            jv = dto.get(f"chargeStaff{k}JobDivision")
            if new_id is not None:
                # 職種は明示（new_job）が先。無ければ職員の既定（defaultJobDivision）
                # 12/4 の実地：既定が -999（未設定）の職員がいる。今の RPA も氏名→職種の表で入れている
                jv = new_job if new_job else defaults.get(js_val(new_id), jv)
            if job_enabled and not _is_unset(jv) and js_val(jv) not in jobs:
                raise StopProbe("job_division_not_in_list", {"row": i, "k": k})
            if job_enabled and jv != "" and jobs:
                out.append((f"chargeStaff{k}JobDivision{i}", "-999" if _is_unset(jv) else js_val(jv)))
            if k in (2, 3):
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
                     staff_overrides=None, sticky=None) -> list:
    """doEditPopup・doInitPopup などの返り（R=result, M=monthly）から、画面が送る #formPopup の本文を作る。

    決まった 48 項目を並べるのではなく、R/M にある値をすべて仕様の規則で写し、指定の欄だけ替える。
    estimates = {番号(1 始まり): 値} / times = {'start': 'HH:MM', 'end': 'HH:MM'} /
    staff_overrides = {(行, k): 職員ID} / sticky = 画面に残る状態（inPopupDiscount）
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
        pairs += staff_fields(M, radio_insurance, staff_overrides)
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

def is_login_page(text: str, url: str = "") -> bool:
    """ログインの画面か（ログインの欄 form:corporation_id がある・URL がログインの画面）。

    訪問看護の画面は隠し欄 #urlLogin に COM020102 の URL を持つので、その文字だけでは決めない。
    """
    u = (url or "").lower()
    return "corporation_id" in (text or "") or "/biztop" in u or "/login/com020102" in u


def check_list_html(html: str) -> None:
    if 'id="monthlyShiftsForm"' not in (html or "") and "id='monthlyShiftsForm'" not in (html or ""):
        raise StopProbe("list_form_missing")


def check_display_helper(j: dict) -> None:
    if not isinstance(j, dict) or js_val(j.get("error")) != "0":
        jd = j if isinstance(j, dict) else {}
        raise StopProbe("display_helper_error", {"error": jd.get("error"), "msg": msg_summary(jd.get("msg"))})
    if not ((j.get("monthly") or {}).get("lsActDateDto") or []):
        raise StopProbe("display_helper_no_rows")


def check_display_helper_one_row(monthly: dict, lday: str) -> None:
    """編集の doDisplayHelper の返りは 1 日 1 行だけ。listDay があれば、行の日と同じであること"""
    n = len((monthly or {}).get("lsActDateDto") or [])
    if n != 1:
        raise StopProbe("display_helper_rows_not_one", n)
    if (monthly or {}).get("listDay") not in (None, [], ""):
        got = list_day_str(monthly, lday[:4] + lday[5:7] if len(lday) >= 7 else None)
        if got != lday:
            raise StopProbe("display_helper_list_day_unexpected", {"want": lday, "got": got})


def check_validate(j: dict) -> None:
    msg = (j or {}).get("msg") if isinstance(j, dict) else None
    if not isinstance(msg, list) or msg:
        raise StopProbe("validate_rejected", {**msg_summary(msg),
                                              "focus": (j or {}).get("focus") if isinstance(j, dict) else None})


def check_popup_open(j: dict, what: str) -> None:
    if not isinstance(j, dict) or js_val(j.get("error")) == "1" or not isinstance(j.get("result"), dict):
        raise StopProbe("popup_open_failed", {"what": what,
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
        raise StopProbe("list_day_unexpected", {"raw": (monthly or {}).get("listDay"), "formatted": got})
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


def csv_summary(body: bytes) -> dict:
    text = body.decode("cp932", errors="replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return {"rows": max(0, len(lines) - 1), "bytes": len(body),
            "sha256_16": hashlib.sha256(body).hexdigest()[:16]}


# =============================================================================
# plan の検査
# =============================================================================

_OPS = ("heartbeat", "export", "users", "list", "edit", "add", "delete", "care_record", "event_add", "event_delete")
_WRITE_OPS = ("edit", "add", "delete", "care_record", "event_add", "event_delete")


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _bad(cond, msg, errs):
    if cond:
        errs.append(msg)


def validate_step(st) -> list:
    errs = []
    if not isinstance(st, dict) or st.get("op") not in _OPS:
        return [f"op は {list(_OPS)} のどれか"]
    op = st["op"]
    digits = lambda v: isinstance(v, str) and re.fullmatch(r"\d+", v) is not None  # noqa: E731
    ym_ok = lambda v: isinstance(v, str) and re.fullmatch(r"\d{4}(0[1-9]|1[0-2])", v) is not None  # noqa: E731
    day_ok = lambda v: isinstance(v, int) and 1 <= v <= 31  # noqa: E731
    if op == "export":
        _bad(not (isinstance(st.get("month"), str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", st["month"])),
             "month は YYYY-MM", errs)
        _bad(st.get("division") not in ("plan", "actual"), "division は plan|actual", errs)
    if op == "list":
        _bad(not ym_ok(st.get("ym")), "ym は YYYYMM", errs)
        _bad(not (digits(st.get("user_id")) or str(st.get("user_name") or "").strip()),
             "user_id（数字）か user_name が要る", errs)
    if op in ("edit", "add", "delete"):
        _bad(not ym_ok(st.get("ym")), "ym は YYYYMM", errs)
        _bad(not digits(st.get("user_id")), "user_id は数字", errs)
    if op in ("edit", "delete"):
        _bad(st.get("division") not in ("01", "02"), "division は 01|02", errs)
        _bad(not (digits(st.get("id_detail")) or st.get("id_detail") == "$last_added"),
             "id_detail は数字か $last_added", errs)
        _bad(not day_ok(st.get("day")), "day は 1〜31 の数", errs)
        if st.get("expect") == "$current" and op == "edit":
            # 確かめだけ（書き込まない）のときに限り、今の値をそのまま使う
            _bad(st.get("commit") is True, "expect $current は確かめだけ（commit なし）のとき", errs)
        else:
            ex = _d(st.get("expect"))
            _bad(not (normalize_hhmm(ex.get("start")) and normalize_hhmm(ex.get("end"))
                      and digits(ex.get("staff1_id"))),
                 "expect {start, end, staff1_id} が要る", errs)
    if op == "delete":
        _bad(st.get("division") != "01", "削除は予定（01）だけ", errs)
    if op == "edit":
        s = st.get("set")
        if not isinstance(s, dict):
            return errs + ["set は {start?, end?, staff1_id?}"]
        _bad(not (set(s) & {"start", "end", "staff1_id"}), "set に start/end/staff1_id", errs)
        _bad(set(s) - {"start", "end", "staff1_id", "job_division"}, "set に知らない鍵", errs)
        _bad("job_division" in s and s.get("job_division") not in ("03", "07"), "set.job_division は 03|07", errs)
        _bad("job_division" in s and "staff1_id" not in s, "set.job_division は staff1_id と一緒に", errs)
        for k in ("start", "end"):
            _bad(k in s and not normalize_hhmm(s[k]), f"set.{k} は HH:MM", errs)
        _bad("staff1_id" in s and not digits(s.get("staff1_id")), "set.staff1_id は数字", errs)
    if op == "add":
        _bad(not day_ok(st.get("day")), "day は 1〜31 の数", errs)
        _bad(not (normalize_hhmm(st.get("start")) and normalize_hhmm(st.get("end"))), "start/end は HH:MM", errs)
        _bad(not digits(st.get("staff1_id")), "staff1_id は数字", errs)
        _bad("job_division" in st and st.get("job_division") not in ("03", "07"), "job_division は 03|07", errs)
        if "service_type" in st:
            _bad(not (isinstance(st.get("service_type"), str) and st["service_type"].strip()),
                 "service_type は空でない文字", errs)
        else:
            cf = _d(st.get("copy_from"))
            _bad(not (digits(cf.get("id_detail")) and day_ok(cf.get("day"))),
                 "service_type か copy_from {id_detail, day} が要る", errs)
        _bad(st.get("insurance", "88") != "88", "追加は医療保険（88）だけ", errs)
        if st.get("commit") is True:
            _bad(not isinstance(_d(st.get("expect")).get("day_count"), int), "commit には expect.day_count が要る",
                 errs)
    if op == "care_record":
        _bad(not (isinstance(st.get("month"), str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", st["month"])),
             "month は YYYY-MM", errs)
        _bad(not isinstance(st.get("items"), list) or not st.get("items"), "items が要る", errs)
        _bad(st.get("commit") is True and len(st.get("items") or []) != 1, "commit の care_record は 1 件だけ", errs)
    if op in ("event_add", "event_delete"):
        _bad(not (isinstance(st.get("date"), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", st["date"])),
             "date は YYYY-MM-DD", errs)
        _bad(not digits(st.get("staff_id")), "staff_id は数字", errs)
    if op == "event_add":
        _bad(not (normalize_hhmm(st.get("start")) and normalize_hhmm(st.get("end"))), "start/end は HH:MM", errs)
        _bad(not str(st.get("title") or "").strip(), "title が要る", errs)
    if op == "event_delete":
        _bad(not digits(st.get("task_id")), "task_id（個別業務ID）は数字", errs)
        ex = _d(st.get("expect"))
        _bad(not (normalize_hhmm(ex.get("start")) and normalize_hhmm(ex.get("end")) and str(ex.get("title") or "").strip()),
             "expect {start, end, title} が要る", errs)
    return errs


def load_plan(path: str) -> list:
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    if isinstance(plan, dict):
        plan = plan.get("steps")
    if not isinstance(plan, list) or not plan:
        raise ValueError("plan は step の配列（または {\"steps\": [...]}）")
    return plan


def read_credentials(stream) -> dict:
    raw = stream.read()
    try:
        data = json.loads(raw)
    except Exception:
        raise ValueError("標準入力が JSON ではありません") from None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data.get(k) for k in CRED_KEYS):
        raise ValueError("標準入力の JSON に corp_id・user_id・password が要ります")
    return {k: data[k] for k in CRED_KEYS}


# =============================================================================
# RPA の状態（排他の代わり）
# =============================================================================

def rpa_busy_reason(status_json):
    """RPA が動いていれば理由、空いていれば None"""
    if not isinstance(status_json, dict):
        return "rpa_status_unreadable"
    ct = status_json.get("current_task") or {}
    if ct.get("running"):
        return "rpa_running"
    if (status_json.get("job") or {}).get("state") == "running":
        return "rpa_job_running"
    return None


def fetch_rpa_status(timeout: float = 5.0):
    token = os.environ.get("KAIPOKE_API_TOKEN", "")
    req = urllib.request.Request(RPA_STATUS_URL, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310（127.0.0.1 の固定の URL）
        return json.loads(r.read().decode("utf-8"))


def rpa_preflight(fetch=None) -> None:
    fetch = fetch or fetch_rpa_status
    try:
        st = fetch()
    except Exception as e:
        raise StopProbe("rpa_status_unreachable", type(e).__name__) from None
    why = rpa_busy_reason(st)
    if why:
        raise StopProbe(why, {"command": ((st or {}).get("current_task") or {}).get("command")})


# =============================================================================
# 実行の本体
# =============================================================================

@contextlib.contextmanager
def _creds_in_env(creds: dict):
    """ログインの間だけ環境変数に置く。終わったら必ず消す。"""
    for env, key in zip(CRED_ENV, CRED_KEYS):
        os.environ[env] = creds[key]
    try:
        yield
    finally:
        for env in CRED_ENV:
            os.environ.pop(env, None)


@contextlib.contextmanager
def _cwd(path: Path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


class Probe:
    def __init__(self, context, page, creds, *, cli_commit: bool, out_dir: Path, scrubber: Scrubber,
                 emit, log_stream, rpa_check=rpa_preflight, sleep=time.sleep, clock=time.monotonic,
                 login_fn=None):
        self.context, self.page = context, page
        self._creds = creds
        self.cli_commit = cli_commit
        self.out = out_dir
        self.sc = scrubber
        self.emit = emit
        self.log = log_stream
        self.rpa_check = rpa_check
        self.sleep, self.clock = sleep, clock
        self.login_fn = login_fn
        self._last = None
        self.token = ""
        self.popup_ctrls = None
        self.popup_static = {}
        self._last_list_html = None
        self.last_added = None
        self.staff_schedule_url = ""
        self.timings = []
        self.write_allowed_now = False
        self.write_allowed_paths = set()  # 画面（page）の通信で、その時だけ許す書き込みの区切りの名前
        self.write_attempted = False      # この step で書き込みを送りかけたか（run_step のはじめに戻す）
        self.blocked = []                 # context.route で止めた通信のパス
        self._tokens = set()              # 受け取った tokenValue（記録に書く前に伏せる）
        self._fail_n = 0

    # ---- 画面の通信の守り -----------------------------------------------------

    def route_handler(self, route):
        """context.route("**/*") の受け手。書き込みの送り先は、許された時のほかは止める"""
        req = route.request
        try:
            pd = req.post_data
        except Exception:  # 本文が文字でないとき
            pd = None
        allowed = self.write_allowed_paths if self.write_allowed_now else ()
        why = route_block_reason(req.url, req.method, pd, allowed)
        if why:
            path = urlsplit(req.url).path
            self.blocked.append(path)
            self.emit({"event": "route_blocked", "path": path, "reason": why})
            route.abort()
        else:
            route.continue_()

    def install_route_guard(self):
        self.context.route("**/*", self.route_handler)

    # ---- 送信 -----------------------------------------------------------------

    def _throttle(self):
        if self._last is not None:
            wait = THROTTLE_SEC - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)

    def request(self, method: str, url: str, *, pairs=None, raw: str = None, kind: str = "ajax",
                write: bool = False, what: str = ""):
        """カイポケへ 1 本送る。許可の一覧・書き込みの門・間隔・200 の確かめ・ログインの画面の見分け。"""
        full = check_allowed(method, url)
        if is_write_url(full):
            if not write:
                raise EndpointNotAllowed(f"書き込みの送り先を読み取りとして呼んだ: {urlsplit(full).path}")
            if not self.write_allowed_now:
                raise StopProbe("write_not_allowed", urlsplit(full).path)
            self.rpa_check()
        elif write:
            raise EndpointNotAllowed("書き込みでない送り先に write=True")
        body = None
        if method.upper() == "POST":
            body = raw if raw is not None else urlencode(pairs or [])
        if re.fullmatch(LIST_SEARCH_PATH.rstrip("/") + "/?", urlsplit(full).path):
            sent = _form_values(urlsplit(full).query) + _form_values(body)
            if not is_delete_ok(sent):
                raise StopProbe("search_is_delete_not_zero")
        headers = {}
        if method.upper() == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
            headers["Referer"] = BASE + LISTP
            if kind == "ajax":
                headers["X-Requested-With"] = "XMLHttpRequest"
        self._throttle()
        t0 = self.clock()
        if write:
            # ここから先で何が起きても（時間切れ・例外・書いた後の確かめの失敗）、結果は「分からない」として扱う
            self.write_attempted = True
        try:
            resp = self.context.request.fetch(full, method=method.upper(), data=body, headers=headers,
                                              timeout=REQUEST_TIMEOUT_MS)
        finally:
            self._last = self.clock()
        elapsed = round(self._last - t0, 3)
        self.timings.append({"what": what or urlsplit(full).path, "sec": elapsed})
        status = resp.status
        text = resp.text() if kind != "binary" else ""
        if status != 200:
            raise StopProbe("http_status", {"what": what or urlsplit(full).path, "status": status}, sent_write=write)
        if kind != "binary" and is_login_page(text, getattr(resp, "url", "")):
            if write:
                raise StopProbe("session_expired_after_send", what, sent_write=True)
            raise SessionLost(what)
        return resp, text, elapsed

    def ajax_json(self, path: str, pairs=None, raw=None, what=""):
        _, text, _ = self.request("POST", path, pairs=pairs, raw=raw, kind="ajax", what=what or path)
        try:
            return json.loads(text)
        except ValueError:
            if is_login_page(text):
                raise SessionLost(what) from None
            raise StopProbe("json_unreadable", what or path) from None

    def relogin(self):
        if self.login_fn is None:
            raise StopProbe("session_lost_no_relogin")
        self.rpa_check()
        self.login_fn(self)

    def read_with_relogin(self, fn):
        """読み取りを 1 回だけ、ログインし直して送り直す"""
        try:
            return fn()
        except SessionLost:
            self.emit({"event": "relogin"})
            self.relogin()
            try:
                return fn()
            except SessionLost:
                raise StopProbe("login_page_returned") from None

    # ---- 記録 -----------------------------------------------------------------

    def remember_token(self, tok):
        if tok:
            self._tokens.add(str(tok))

    def save(self, name: str, obj) -> str:
        """記録の置き場に書く。ログイン情報と tokenValue は伏せる"""
        p = self.out / name
        known = self._tokens | ({self.token} if self.token else set())
        if isinstance(obj, (bytes, bytearray)):
            p.write_bytes(obj)
        elif isinstance(obj, str):
            p.write_text(mask_token_text(self.sc.text(obj), known), encoding="utf-8")
        else:
            text = json.dumps(self.sc.obj(mask_token_obj(obj)), ensure_ascii=False, indent=1)
            p.write_text(mask_token_text(text, known), encoding="utf-8")
        return p.name

    def save_failure(self, what: str, obj) -> str:
        self._fail_n += 1
        return self.save(f"fail_{self._fail_n:02d}_{what}.json", obj)

    # ---- 一覧 -----------------------------------------------------------------

    def _absorb_list(self, html: str):
        root = parse_html(html)
        check_list_html(html)
        msf = form_defaults(root, "monthlyShiftsForm") or {}
        self.popup_ctrls = form_controls(root, "formPopup")
        if self.popup_ctrls is None:
            raise StopProbe("popup_form_missing")
        self.popup_static = dict(serialize_controls(self.popup_ctrls))
        self.token = msf.get("tokenValue") or self.popup_static.get("tokenValue") or self.token
        self.remember_token(msf.get("tokenValue"))
        self.remember_token(self.popup_static.get("tokenValue"))
        return root, msf

    def load_list(self, ym: str, user_id: str) -> list:
        """一覧を利用者・年月で取り直す（#monthlyShiftsForm の値は直前に受け取った一覧の HTML から読む）"""
        def go():
            html = self._last_list_html
            if not html:
                _, html, _ = self.request("GET", LIST_ENTRY_URL, kind="page", what="list_entry")
                self._absorb_list(html)
            base = form_controls(parse_html(html), "monthlyShiftsForm")
            if base is None:
                raise StopProbe("list_form_missing")
            body = compose_static(base, {"serviceOfferYm": ym, "serviceStringOfferYmd": ym, "userId": user_id,
                                         "tokenValue": self.token, "isDelete": "0"})
            _, html2, _ = self.request("POST", LIST_SEARCH_PATH, pairs=body, kind="page",
                                       what="searchMonthlyShiftsList")
            return html2
        html = self.read_with_relogin(go)
        return self.accept_list_html(html, ym, user_id)

    def accept_list_html(self, html: str, ym: str, user_id: str) -> list:
        root, msf = self._absorb_list(html)
        self._last_list_html = html
        if msf.get("serviceOfferYm") != ym or msf.get("userId") != user_id:
            raise StopProbe("list_not_target", {"ym": msf.get("serviceOfferYm"), "user_matches": msf.get("userId") == user_id})
        return [r for r in parse_list_rows(root) if r["ym"] == ym and r["user_id"] == user_id]

    def forget_list(self):
        """画面（page）で操作した後・ログインし直した後は、一覧と token を読み直させる（設計 §4-3）"""
        self._last_list_html = None
        self.popup_ctrls = None

    # ---- 窓 -------------------------------------------------------------------

    def open_edit(self, row: dict):
        pairs = compose_static(self.popup_ctrls, {
            "tokenValue": self.token, "inPopupPopupMode": "edit", "inPopupServiceOfferYm": row["ym"],
            "inPopupMonthlyOrWeekly": "1", "inPopupIsFirst": "1", "inPopupUserInternalId": row["user_id"],
            "inPopupInsuranceDivision": row["insurance"], "inPopupPlanAchievementsDivision": row["division"],
            "nameScreen": row["screen"], "idMonthlyDetails": row["id_detail"], "daySelected": str(row["day"]),
        })
        j = self.ajax_json(POPUP + "doEditPopup/", pairs, what="doEditPopup")
        try:
            check_popup_open(j, "doEditPopup")
        except StopProbe:
            self.save_failure("doEditPopup", j)
            raise
        return j

    def checked_validate(self, body, tag):
        """validateMonthlyService を送り、返りの全文は記録へ、標準出力には件数と Error No だけ"""
        v = self.ajax_json(POPUP + "validateMonthlyService/", body, what="validateMonthlyService")
        self.save(f"{tag}_validate.json", v)
        check_validate(v)
        return v

    def checked_display_helper(self, body, tag):
        dh = self.ajax_json(POPUP + "doDisplayHelper/", body, what="doDisplayHelper")
        self.save(f"{tag}_doDisplayHelper.json", dh)
        check_display_helper(dh)
        return dh

    def edit_base_body(self, row, R, M, **kw):
        radio = js_val(R.get("insuranceDivision")) or row["insurance"]
        return build_popup_body(self.popup_static, R, M, mode="edit", ym=row["ym"], user_id=row["user_id"],
                                radio_insurance=radio, token=self.token, name_screen=row["screen"],
                                id_detail=row["id_detail"], day_selected=str(row["day"]), **kw)

    # ---- step: heartbeat ------------------------------------------------------

    def step_heartbeat(self, st):
        def go():
            _, text, sec = self.request("POST", HEARTBEAT_URL, pairs=[("function", "session_heart_beat")],
                                        kind="ajax", what="heartbeat")
            try:
                json.loads(text or "{}")
            except ValueError:
                raise StopProbe("heartbeat_not_json") from None
            return {"sec": sec, "body_len": len(text or "")}
        return {"ok": True, **self.read_with_relogin(go)}

    # ---- step: export ---------------------------------------------------------

    def step_export(self, st):
        from commands.export import EXPORT_CSV_URL, try_direct_export
        check_allowed("POST", EXPORT_CSV_URL)
        out_file = self.out / f"export_{st['month']}_{st['division']}.csv"

        def go():
            self._throttle()
            t0 = self.clock()
            ok, reason = try_direct_export(self.context, st["month"], st["division"], out_file)
            self._last = self.clock()
            if not ok:
                if reason and "HTML" in reason:
                    raise SessionLost("export")
                raise StopProbe("export_failed", reason)
            return round(self._last - t0, 3)
        sec = self.read_with_relogin(go)
        return {"ok": True, "export_mode": "direct", "sec": sec, **csv_summary(out_file.read_bytes()),
                "file": out_file.name}

    # ---- step: users ----------------------------------------------------------

    def load_users(self) -> list:
        """一覧の画面の利用者の選び（div#user_search select）から {id, name} を読む（読み取りだけ）"""
        if getattr(self, "_users", None) is not None:
            return self._users
        def go():
            _, html, _ = self.request("GET", LIST_ENTRY_URL, kind="page", what="list_entry")
            return html
        html = self.read_with_relogin(go)
        root = parse_html(html)
        box = next((n for n in root.iter() if n.attrs.get("id") == "user_search"), None)
        sel = box.find_all(tag="select")[0] if box is not None and box.find_all(tag="select") else None
        if sel is None:
            raise StopProbe("user_select_missing")
        users = [{"id": o["value"], "name": o["text"].strip()} for o in _option_list(sel)
                 if re.fullmatch(r"\d+", str(o["value"] or ""))]
        if not users:
            raise StopProbe("user_select_empty")
        self._users = users
        return users

    def resolve_user(self, name: str) -> str:
        key = normalize_user_name(name)
        hits = [u for u in self.load_users() if normalize_user_name(u["name"]) == key]
        if len(hits) != 1:
            raise StopProbe("user_not_unique", {"hits": len(hits)})
        return hits[0]["id"]

    def step_users(self, st):
        users = self.load_users()
        fp = self.save("users.json", users)
        return {"ok": True, "count": len(users), "file": fp}

    # ---- step: list -----------------------------------------------------------

    def step_list(self, st):
        if not st.get("user_id"):
            st = {**st, "user_id": self.resolve_user(st["user_name"])}
        rows = self.load_list(st["ym"], st["user_id"])
        fp = self.save(f"list_{st['ym']}.json", {"popup_static": mask_pairs(self.popup_static.items()),
                                                 "rows": summarize_rows(rows)})
        return {"ok": True, "rows": summarize_rows(rows), "count": len(rows), "token": mask_token(self.token),
                "popup_static_names": sorted(self.popup_static), "file": fp}

    # ---- step: edit -----------------------------------------------------------

    def _find_row(self, rows, division, id_detail, day):
        hits = [r for r in rows if r["division"] == division and r["id_detail"] == id_detail and r["day"] == day]
        if len(hits) != 1:
            raise StopProbe("row_not_unique", {"hits": len(hits), "id_detail": id_detail, "day": day})
        return hits[0]

    def step_edit(self, st, tag):
        commit = commit_allowed(self.cli_commit, st)
        ym, uid, div, day = st["ym"], st["user_id"], st["division"], st["day"]
        idd = self.last_added if st["id_detail"] == "$last_added" else st["id_detail"]
        if not idd:
            raise StopProbe("no_last_added")
        rows = self.load_list(ym, uid)
        row = self._find_row(rows, div, idd, day)
        if row["insurance"] != "88":
            raise StopProbe("insurance_not_supported", row["insurance"])
        before_day = len(rows_on_day(rows, div, day))
        j = self.open_edit(row)
        R, M = j["result"], j.get("monthly") or {}
        self.save(f"{tag}_doEditPopup.json", j)
        cur = current_from_popup(R, M)
        if st["expect"] == "$current":
            if commit:
                raise StopProbe("expect_current_with_commit")
            mism = []
        else:
            mism = expect_mismatch(st["expect"], cur)
        if mism:
            raise StopProbe("expect_mismatch", {"fields": mism, "current": cur})
        if cur["division"] != div:
            raise StopProbe("division_mismatch", cur["division"])
        if js_val(R.get("fixedFormMedical")) == "1":
            raise StopProbe("fixed_form_medical")
        if cur["rows"] != 1:
            raise StopProbe("popup_rows_not_one", cur["rows"])
        # 編集の本文の listDayStr は、doEditPopup の listDay（行の日 1 日だけ）を全部の本文で使う
        lday = check_list_day(M, ym, day)
        raw_before = raw_staff_snapshot(M)

        want = {"start": normalize_hhmm(st["set"].get("start")) or cur["start"],
                "end": normalize_hhmm(st["set"].get("end")) or cur["end"],
                "staff1_id": js_val(st["set"].get("staff1_id")) or cur["staff1_id"]}
        no_change = (want["start"], want["end"], want["staff1_id"]) == (cur["start"], cur["end"], cur["staff1_id"])
        base = self.edit_base_body(row, R, M, list_day=lday)
        before_snap = staff_snapshot(base)
        overrides = {}
        if want["staff1_id"] != cur["staff1_id"]:
            if helper_entry(M, want["staff1_id"]) is None:
                raise StopProbe("staff_not_in_listCareHelper", "doEditPopup")
            overrides[(1, 1)] = (want["staff1_id"], st["set"].get("job_division"))
        if want["start"] != cur["start"]:
            # 画面は開始を変えると populateEstimationEndTime を呼び、返りで欄を描き直す
            body0 = self.edit_base_body(row, R, M, times={"start": want["start"]}, list_day=lday)
            j2 = self.ajax_json(COMMON + "populateEstimationEndTime/", body0, what="populateEstimationEndTime")
            if not isinstance(j2, dict) or not isinstance(j2.get("result"), dict):
                raise StopProbe("populate_end_time_failed")
            self.save(f"{tag}_populateEstimationEndTime.json", j2)
            # 画面はこの返りで終了の時刻の欄だけを上書きする（仕様 §2 の 5）。ほかは元のまま
            # （12/4 の実地：まるごと置き換えると inPopupOneCompany・planAchievementDivision が空になり 500、
            #  重ねると曜日の印が全部 false に変わった）
            R = merge_popup_result(R, {k: j2["result"].get(k) for k in _END_TIME_KEYS})
        times = {"start": want["start"], "end": want["end"]}
        body1 = self.edit_base_body(row, R, M, times=times, staff_overrides=overrides, list_day=lday)
        self.save(f"{tag}_body_displayHelper.json", mask_pairs(body1))
        dh = self.checked_display_helper(body1, tag)
        M2 = dh["monthly"]
        check_display_helper_one_row(M2, lday)
        if overrides and helper_entry(M2, want["staff1_id"]) is None:
            raise StopProbe("staff_not_in_listCareHelper", "doDisplayHelper")
        body2 = self.edit_base_body(row, R, M2, times=times, staff_overrides=overrides, list_day=lday)
        got = dict(body2)
        if got.get("chargeStaff1Id1") != want["staff1_id"]:
            raise StopProbe("staff1_not_kept", {"want": want["staff1_id"], "got": got.get("chargeStaff1Id1")})
        # 本文全体を元（doEditPopup から組んだもの）と比べる。変えてよいのは時刻 6 つ・tokenValue・
        # （担当を変えるときだけ）担当 1 の職員と職種
        allowed = set(_TIME_FIELDS) | {"tokenValue"}
        if overrides:
            allowed |= {"chargeStaff1Id1", "chargeStaff1JobDivision1"}
        diff = body_diff_outside(base, body2, allowed)
        if diff:
            raise StopProbe("body_changed_outside_edit", diff)
        want_job = None
        if overrides and "chargeStaff1JobDivision1" in got:
            want_job = st["set"].get("job_division") or js_val(helper_entry(M2, want["staff1_id"]).get("defaultJobDivision"))
            if want_job in ("", "-999"):
                raise StopProbe("job_division_unset", {"hint": "set.job_division を 03|07 で"})
            if got["chargeStaff1JobDivision1"] != want_job:
                raise StopProbe("job_division_not_default", {"got": got["chargeStaff1JobDivision1"], "want": want_job})
        self.checked_validate(body2, tag)
        body_file = self.save(f"{tag}_body_final.json", mask_pairs(body2))
        result = {"ok": True, "row": summarize_rows([row])[0], "before": cur, "after_want": want,
                  "fields": len(body2), "names": [k for k, _ in body2], "staff_snapshot": before_snap,
                  "no_change": no_change, "body_file": body_file}
        if not commit:
            return {**result, "verdict": "check_ok_stopped_before_write"}

        self.write_allowed_now = True
        try:
            body2 = [(k, self.token if k == "tokenValue" else val) for k, val in body2]
            _, html, sec = self.request("POST", LISTP + "regisMonthlyShiftsFromPopup/", pairs=body2, kind="form",
                                        write=True, what="regisMonthlyShiftsFromPopup")
        finally:
            self.write_allowed_now = False
        self.save(f"{tag}_regis_response.html", html)
        signals = self._check_write_response(html)
        try:
            after_rows = self.accept_list_html(html, ym, uid)
        except StopProbe as e:
            raise StopProbe(e.reason, {"after_write": True, "signals": signals}, sent_write=True) from None
        res = self._verify_edit(after_rows, div, day, before_day, cur, want, raw_before, overrides, want_job,
                                tag, signals)
        if no_change:
            # 送った値が今の値と同じなので、書けたかどうかを返りから見分けられない（T4 用）
            res["verdict"] = "committed_unverifiable_no_change"
            res["advice"] = "値が変わらない編集のため、書き込みの成否は CSV（予定/実績の出力）で確かめる"
        return {**result, **res, "regis_sec": sec}

    def _check_write_response(self, html: str) -> dict:
        """登録・削除の返りの失敗の印を見る。あれば止める（送った後なので sent_write）"""
        signals = response_messages(html)
        markers = rejection_markers(signals)
        if markers:
            raise StopProbe("write_rejected_by_server", {"markers": markers, "signals": signals}, sent_write=True)
        return signals

    def _verify_edit(self, after_rows, div, day, before_day, cur, want, raw_before, overrides, want_job, tag,
                     signals):
        def fail(reason, detail):
            raise StopProbe(reason, {"detail": detail, "signals": signals}, sent_write=True)
        day_rows = rows_on_day(after_rows, div, day)
        if len(day_rows) != before_day:
            fail("day_count_mismatch", {"before": before_day, "after": len(day_rows)})
        hits = [r for r in day_rows if (r["start"], r["end"]) == (want["start"], want["end"])
                and (not r["staff"] or r["staff"][0]["id"] in ("", want["staff1_id"]))]
        if len(hits) != 1:
            fail("new_row_not_unique", {"hits": len(hits), "day_rows": summarize_rows(day_rows)})
        changed = (cur["start"], cur["end"], cur["staff1_id"]) != (want["start"], want["end"], want["staff1_id"])
        if changed:
            olds = [r for r in day_rows if (r["start"], r["end"]) == (cur["start"], cur["end"])
                    and r["staff"] and r["staff"][0]["id"] == cur["staff1_id"] and r is not hits[0]]
            if olds:
                fail("old_row_remains", summarize_rows(olds))
        # 書いた後の行を開き直し、時刻・担当 1 と、2・3 人目・同行・職種の元の値（doEditPopup の値そのもの）を比べる
        new_row = hits[0]
        j = self.open_edit(new_row)
        self.save(f"{tag}_after_doEditPopup.json", j)
        Ma = j.get("monthly") or {}
        now = current_from_popup(j["result"], Ma)
        if (now["start"], now["end"], now["staff1_id"]) != (want["start"], want["end"], want["staff1_id"]):
            fail("after_values_mismatch", now)
        diff = snapshot_diff(
            {k: v for k, v in raw_before.items() if not (overrides and k in ("chargeStaff1Id", "chargeStaff1JobDivision"))},
            raw_staff_snapshot(Ma, exclude_staff1=bool(overrides)))
        if diff:
            fail("staff_fields_changed_after_write", diff)
        if overrides and want_job is not None and raw_staff_snapshot(Ma)["chargeStaff1JobDivision"] != want_job:
            fail("job_division_after_write", {"want": want_job,
                                              "got": raw_staff_snapshot(Ma)["chargeStaff1JobDivision"]})
        return {"verdict": "committed_verified", "after": now, "id_detail_after": new_row["id_detail"],
                "signals": signals}

    # ---- step: add ------------------------------------------------------------

    # 職員の defaultJobDivision → 区分 3（職員資格）。03=看護師 → 01=看護師等、07=准看護師 → 03=准看護師
    _JOB_TO_ESTIMATE3 = {"03": "01", "07": "03"}

    def step_add(self, st, tag):
        """予定を 1 件足す。区分（inPopupEstimate1〜3）は service_type があればそれで決め（本番の設計）、
        無いときだけ copy_from の行から写す（写したときは区分 3 と新しい担当の職種が合うか確かめる）。"""
        commit = commit_allowed(self.cli_commit, st)
        ym, uid, day = st["ym"], st["user_id"], st["day"]
        start, end, staff = normalize_hhmm(st["start"]), normalize_hhmm(st["end"]), st["staff1_id"]
        rows = self.load_list(ym, uid)
        before = rows_on_day(rows, "01", day)
        if commit and st["expect"]["day_count"] != len(before):
            raise StopProbe("expect_mismatch", {"day_count": len(before)})
        service_type = (st.get("service_type") or "").strip()
        if service_type:
            from commands.auto_apply import resolve_medical_selects
            sel = resolve_medical_selects(service_type)
            estimates = [sel["estimate1"], sel["estimate2"], sel["estimate3"]]
            estimates_from = "service_type"
        else:
            cf = st["copy_from"]
            src = self._find_row(rows, "01", cf["id_detail"], cf["day"])
            if src["insurance"] != "88":
                raise StopProbe("insurance_not_supported", src["insurance"])
            js = self.open_edit(src)
            self.save(f"{tag}_copy_from_doEditPopup.json", js)
            estimates = [js_val((d or {}).get("estimationSelected")) for d in js["result"].get("estimationDtoList") or []]
            estimates_from = "copy_from"
        if not estimates or estimates[0] in ("", "-999"):
            raise StopProbe("copy_from_no_estimation", estimates)

        common = dict(ym=ym, user_id=uid, name_screen=self.popup_static.get("nameScreen", ""), id_detail="0",
                      day_selected=self.popup_static.get("daySelected", ""))
        init_pairs = compose_static(self.popup_ctrls, {
            "tokenValue": self.token, "inPopupPopupMode": "add", "inPopupServiceOfferYm": ym,
            "inPopupMonthlyOrWeekly": "1", "inPopupIsFirst": "1", "inPopupUserInternalId": uid,
            "inPopupInsuranceDivision": "01", "idMonthlyDetails": "0"})
        j0 = self.ajax_json(POPUP + "doInitPopup/", init_pairs, what="doInitPopup")
        try:
            check_popup_open(j0, "doInitPopup")
        except StopProbe:
            self.save_failure("doInitPopup", j0)
            raise
        self.save(f"{tag}_doInitPopup.json", j0)
        R, M = j0["result"], j0.get("monthly")
        sticky = {}
        plan_radio = "01"

        def body(**kw):
            kw.setdefault("staff_overrides", None)
            return build_popup_body(self.popup_static, R, kw.pop("M", M), mode="add", radio_insurance="88",
                                    token=self.token, plan_radio=plan_radio, sticky=sticky, **common, **kw)

        # 保険を医療に：changeDivision は区分を先頭に戻す → populateInsurance
        first_est = {i + 1: (_opt_values((d or {}).get("lsEstimationDivision")) or ["-999"])[0]
                     for i, d in enumerate(R.get("estimationDtoList") or [])}
        j1 = self.ajax_json(COMMON + "populateInsurance/", body(estimates=first_est, list_day=""),
                            what="populateInsurance")
        if not isinstance(j1, dict) or not isinstance(j1.get("result"), dict):
            raise StopProbe("populate_insurance_failed")
        # 返りに無い欄（oneCompanyPlant・planAchievementsDivision・popupMode など）は doInitPopup の値のまま（12/4 の実地）
        R = merge_popup_result(R, j1["result"])
        self.save(f"{tag}_populateInsurance.json", j1)
        if js_val(R.get("insuranceDivision")) not in ("88", ""):
            raise StopProbe("insurance_not_medical_after_populate", js_val(R.get("insuranceDivision")))
        # doClearHelper の順番：仕様 §3 の 3 では populateInsurance の直後、付録 D の観察では changeEstimation の後。
        # いまは §3 の順のまま。どちらが正しいかは T3 で確かめる。
        jc = self.ajax_json(POPUP + "doClearHelper/", raw="", what="doClearHelper")
        M = (jc or {}).get("monthly") if isinstance(jc, dict) else None
        chosen = {}
        for i, val in enumerate(estimates, start=1):
            if i > len(R.get("estimationDtoList") or []):
                raise StopProbe("estimation_slots_differ", {"copy": len(estimates), "now": len(R.get("estimationDtoList") or [])})
            opts = _opt_values((R["estimationDtoList"][i - 1] or {}).get("lsEstimationDivision"))
            if val not in opts:
                raise StopProbe("estimation_value_not_offered", {"slot": i, "value": val, "options": opts})
            chosen[i] = val
            b = [(k, "" if k == "inPopupAmplifierCount" else v) for k, v in body(estimates=dict(chosen), list_day="")]
            jj = self.ajax_json(COMMON + "changeEstimation/", b, what=f"changeEstimation{i}")
            if not isinstance(jj, dict) or not isinstance(jj.get("result"), dict):
                raise StopProbe("change_estimation_failed", i)
            R = merge_popup_result(R, jj["result"])
            got = js_val(((R.get("estimationDtoList") or [{}] * i)[i - 1] or {}).get("estimationSelected"))
            if got != val:
                raise StopProbe("estimation_not_kept", {"slot": i, "want": val, "got": got})
        self.save(f"{tag}_after_estimation.json", {"result": R})
        je = self.ajax_json(COMMON + "populateEstimationEndTime/", body(times={"start": start}, list_day=""),
                            what="populateEstimationEndTime")
        if not isinstance(je, dict) or not isinstance(je.get("result"), dict):
            raise StopProbe("populate_end_time_failed")
        self.save(f"{tag}_populateEstimationEndTime.json", je)
        R = merge_popup_result(R, {k: je["result"].get(k) for k in _END_TIME_KEYS})
        lday = ymd_slash(ym, day)
        base_flags = {f"inPopup{d}PlanFlag": js_val(R.get(k)) for d, k in zip(_DAYS, _FLAG_KEYS)}
        flags = week_flags_for_days(ym, [day], base_flags)
        times = {"start": start, "end": end}
        b1 = body(times=times, list_day=lday, flags=flags)
        self.save(f"{tag}_body_displayHelper.json", mask_pairs(b1))
        dh = self.checked_display_helper(b1, tag)
        M2 = dh["monthly"]
        check_display_helper_one_row(M2, lday)
        h = helper_entry(M2, staff)
        if h is None:
            raise StopProbe("staff_not_in_listCareHelper", "doDisplayHelper")
        want_job = js_val(h.get("defaultJobDivision"))
        if estimates_from == "copy_from":
            # 写した区分 3（職員資格）が、新しい担当の職種と合うか
            want_e3 = self._JOB_TO_ESTIMATE3.get(want_job)
            if want_e3 is None:
                raise StopProbe("job_division_mapping_unknown", want_job)
            if len(estimates) < 3 or estimates[2] != want_e3:
                raise StopProbe("copy_from_grade_mismatch", {"estimate3": estimates[2] if len(estimates) >= 3 else None,
                                                             "staff_job": want_job, "want_estimate3": want_e3})
        if st.get("job_division"):
            want_job = st["job_division"]
        final = body(M=M2, times=times, list_day=lday, flags=flags,
                     staff_overrides={(1, 1): (staff, st.get("job_division"))})
        got = dict(final)
        if got.get("chargeStaff1Id1") != staff:
            raise StopProbe("staff1_not_set", got.get("chargeStaff1Id1"))
        if "chargeStaff1JobDivision1" in got and got["chargeStaff1JobDivision1"] in ("", "-999"):
            raise StopProbe("job_division_unset", {"hint": "job_division を 03|07 で"})
        others = {k: v for k, v in staff_snapshot(final, exclude_staff1=True).items() if "Id" in k}
        if any(v != "-999" for v in others.values()):
            raise StopProbe("staff23_not_empty", others)
        self.checked_validate(final, tag)
        body_file = self.save(f"{tag}_body_final.json", mask_pairs(final))
        result = {"ok": True, "day_count_before": len(before), "estimates": estimates,
                  "estimates_from": estimates_from, "fields": len(final),
                  "names": [k for k, _ in final], "job_division": got.get("chargeStaff1JobDivision1"),
                  "body_file": body_file}
        if not commit:
            return {**result, "verdict": "check_ok_stopped_before_write"}
        self.write_allowed_now = True
        try:
            final = [(k, self.token if k == "tokenValue" else val) for k, val in final]
            _, html, sec = self.request("POST", LISTP + "regisMonthlyShiftsFromPopup/", pairs=final, kind="form",
                                        write=True, what="regisMonthlyShiftsFromPopup")
        finally:
            self.write_allowed_now = False
        self.save(f"{tag}_regis_response.html", html)
        signals = self._check_write_response(html)
        try:
            after = rows_on_day(self.accept_list_html(html, ym, uid), "01", day)
        except StopProbe as e:
            raise StopProbe(e.reason, {"after_write": True, "signals": signals}, sent_write=True) from None
        old_ids = {r["id_detail"] for r in before}
        new = [r for r in after if r["id_detail"] not in old_ids]
        if len(after) != len(before) + 1 or len(new) != 1:
            raise StopProbe("day_count_mismatch", {"before": len(before), "after": len(after), "new": len(new),
                                                   "signals": signals}, sent_write=True)
        n = new[0]
        if (n["start"], n["end"]) != (start, end) or (n["staff"] and n["staff"][0]["id"] not in ("", staff)):
            raise StopProbe("new_row_mismatch", summarize_rows([n]), sent_write=True)
        self.last_added = n["id_detail"]
        # 足した行を開き直し、区分・保険・時刻・担当 1（職員と職種）・2・3 人目が空かを確かめる
        ja = self.open_edit(n)
        self.save(f"{tag}_after_doEditPopup.json", ja)
        Ra, Ma = ja["result"], ja.get("monthly") or {}
        now = current_from_popup(Ra, Ma)
        raw = raw_staff_snapshot(Ma)
        got_est = [js_val((d or {}).get("estimationSelected")) for d in Ra.get("estimationDtoList") or []]
        problems = []
        if (now["start"], now["end"]) != (start, end):
            problems.append("time")
        if now["insurance"] != "88":
            problems.append("insurance")
        if got_est[:len(estimates)] != list(estimates):
            problems.append("estimates")
        if raw["chargeStaff1Id"] != js_val(staff):
            problems.append("staff1_id")
        if raw["chargeStaff1JobDivision"] != want_job:
            problems.append("staff1_job_division")
        if raw["chargeStaff2Id"] != "-999" or raw["chargeStaff3Id"] != "-999":
            problems.append("staff23_not_empty")
        if problems:
            raise StopProbe("after_add_mismatch", {"fields": problems, "estimates": got_est,
                                                   "insurance": now["insurance"]}, sent_write=True)
        return {**result, "verdict": "committed_verified", "new_row": summarize_rows([n])[0], "regis_sec": sec,
                "signals": signals}

    # ---- step: delete ---------------------------------------------------------

    def step_delete(self, st, tag):
        commit = commit_allowed(self.cli_commit, st)
        ym, uid, day = st["ym"], st["user_id"], st["day"]
        idd = self.last_added if st["id_detail"] == "$last_added" else st["id_detail"]
        if not idd:
            raise StopProbe("no_last_added")
        rows = self.load_list(ym, uid)
        row = self._find_row(rows, "01", idd, day)
        if row["insurance"] != "88":
            raise StopProbe("insurance_not_supported", row["insurance"])
        before_day = len(rows_on_day(rows, "01", day))
        j = self.open_edit(row)
        self.save(f"{tag}_doEditPopup.json", j)
        R, M = j["result"], j.get("monthly") or {}
        cur = current_from_popup(R, M)
        mism = expect_mismatch(st["expect"], cur)
        if mism:
            raise StopProbe("expect_mismatch", {"fields": mism, "current": cur})
        if cur["division"] != "01":
            raise StopProbe("division_mismatch", cur["division"])
        if cur["rows"] != 1:
            raise StopProbe("popup_rows_not_one", cur["rows"])
        check_list_day(M, ym, day)
        rel =self.ajax_json(LISTP + "ajaxCheckHasRelationHelpers/", raw=f"idMonthlyDetails={idd}&daySelected={day}",
                             what="ajaxCheckHasRelationHelpers")
        if not isinstance(rel, dict) or js_val(rel.get("result")) != "0":
            raise StopProbe("has_relation_helpers", {"result": (rel or {}).get("result") if isinstance(rel, dict) else None})
        body = self.edit_base_body(row, R, M)
        chk = self.ajax_json(LISTP + "checkDeleteMonthlyShiftsFromPopup/", body, what="checkDeleteMonthlyShiftsFromPopup")
        self.save(f"{tag}_checkDelete.json", chk)
        if not isinstance(chk, dict) or chk.get("result") is not False:
            raise StopProbe("delete_check_rejected", {"result": (chk or {}).get("result") if isinstance(chk, dict) else None,
                                                      "msg": msg_summary(chk.get("msg") if isinstance(chk, dict) else None)})
        body_file = self.save(f"{tag}_body_final.json", mask_pairs(body))
        result = {"ok": True, "row": summarize_rows([row])[0], "before": cur, "day_count_before": before_day,
                  "fields": len(body), "body_file": body_file}
        if not commit:
            return {**result, "verdict": "check_ok_stopped_before_write"}
        self.write_allowed_now = True
        try:
            body = [(k, self.token if k == "tokenValue" else val) for k, val in body]
            _, html, sec = self.request("POST", LISTP + "dellMonthlyShiftsFromPopup/", pairs=body, kind="form",
                                        write=True, what="dellMonthlyShiftsFromPopup")
        finally:
            self.write_allowed_now = False
        self.save(f"{tag}_dell_response.html", html)
        signals = self._check_write_response(html)
        try:
            after = rows_on_day(self.accept_list_html(html, ym, uid), "01", day)
        except StopProbe as e:
            raise StopProbe(e.reason, {"after_write": True, "signals": signals}, sent_write=True) from None
        if any(r["id_detail"] == idd for r in after):
            raise StopProbe("row_still_present", {"signals": signals}, sent_write=True)
        if len(after) != before_day - 1:
            raise StopProbe("day_count_mismatch", {"before": before_day, "after": len(after), "signals": signals},
                            sent_write=True)
        if self.last_added == idd:
            self.last_added = None
        return {**result, "verdict": "committed_verified", "day_count_after": len(after), "dell_sec": sec,
                "signals": signals}

    # ---- step: care_record（画面を使う。commands/care_record_time_edit.py を使い回す）------

    def step_care_record(self, st, tag):
        from commands import care_record_time_edit as crt
        from commands.auto_apply import select_user
        from lib.common import goto_monthly_schedule, set_service_month, verify_service_month

        commit = commit_allowed(self.cli_commit, st)
        items, errors = crt.validate_request(st["month"], st["items"])
        if errors:
            raise StopProbe("care_record_items_invalid", [e.split(":")[0] for e in errors])
        logp = self.out / f"{tag}_care_record.log"
        details = []
        try:
            with open(logp, "a", encoding="utf-8") as lf, contextlib.redirect_stdout(_ScrubStream(lf, self.sc)):
                page = self.page
                if page.locator("#user_search").count() == 0:
                    goto_monthly_schedule(page)
                set_service_month(page, st["month"])
                page.wait_for_timeout(1000)
                verify_service_month(page, st["month"])
                for it in items:
                    user = it["user_name"]
                    if not select_user(page, user):
                        raise StopProbe("care_record_user_not_found")
                    if commit:
                        self.rpa_check()
                        # 画面の保存（updateCareRecordForm）だけを、この間だけ context.route で通す
                        self.write_attempted = True
                        self.write_allowed_paths = {"updateCareRecordForm"}
                        self.write_allowed_now = True
                    try:
                        d = crt.edit_care_record_time(page, user, it, st["month"], dry_run=not commit)
                    finally:
                        self.write_allowed_now = False
                        self.write_allowed_paths = set()
                    details.append(drop_patient_keys(d))
        except StopProbe:
            raise
        except Exception as e:
            # 例外の文には患者様のお名前が入りうるので、型だけを出す（全文は log_file）
            with open(logp, "a", encoding="utf-8") as lf:
                lf.write(self.sc.text(f"exception: {type(e).__name__}: {e}") + "\n")
            raise StopProbe("care_record_exception", {"type": type(e).__name__, "log_file": logp.name,
                                                      "details": details}, sent_write=commit) from None
        finally:
            # 画面で操作した後は、Python 側の token が古い。次の一覧で読み直す（設計 §4-3）
            self.forget_list()
        bad = [d for d in details if d.get("status") not in ("success", "dry_run_ok")]
        out = {"ok": not bad, "mode_dry_run": not commit, "details": details, "log_file": logp.name}
        if bad:
            raise StopProbe("care_record_not_ok", out, sent_write=commit)
        out["verdict"] = "committed_verified" if commit else "check_ok_stopped_before_write"
        return out

    # ---- step: event_add / event_delete ---------------------------------------

    def _week_html(self, date_str: str, tag: str) -> str:
        """職員スケジュールの週を画面で読む（commands/individual_tasks.py の手順を使い回す）。

        staffScheduleForm の submitDate の中身（送る欄）は未観察のため、週の切り替えは画面に任せる。
        """
        from commands.individual_tasks import _select_all_staff, _set_week
        from lib.individual_tasks_parser import parse_header_dates
        page = self.page
        logp = self.out / f"{tag}_week.log"
        with open(logp, "a", encoding="utf-8") as lf, contextlib.redirect_stdout(_ScrubStream(lf, self.sc)):
            if page.locator("#staffSelected").count() == 0:
                if not self.staff_schedule_url:
                    raise StopProbe("staff_schedule_url_unknown")
                check_allowed("GET", self.staff_schedule_url)
                page.goto(self.staff_schedule_url, timeout=REQUEST_TIMEOUT_MS)
                page.wait_for_load_state("domcontentloaded")
            _select_all_staff(page)
            _set_week(page, date_str)
            _select_all_staff(page)
            html = page.content()
        if is_login_page(html, page.url):
            raise SessionLost("week")
        dates = [d.isoformat() for d in parse_header_dates(html)]
        if date_str not in dates:
            raise StopProbe("week_not_target", dates)
        self.forget_list()
        return html

    @staticmethod
    def _event_args(html: str, task_id: str, staff_id: str, day: int):
        """週の HTML から showIndividualEdit(ym, '区分', 個別業務ID, 日, 職員ID) の引数"""
        pat = re.compile(r"showIndividualEdit\(\s*(\d+)\s*,\s*'(\d+)'\s*,\s*(%s)\s*,\s*(%d)\s*,\s*(%s)\s*\)"
                         % (re.escape(task_id), day, re.escape(staff_id)))
        hits = sorted(set(pat.findall(html)))
        return hits

    @staticmethod
    def _fill_candidates(controls, values: dict) -> tuple:
        """欄の名前の候補に値を入れる（見つかった名前を返す）。form の中身は未観察のため候補で当てる"""
        names = {c.get("name") for c in controls or []}
        ov, used = {}, {}
        for key, (cands, val) in values.items():
            for n in cands:
                if n in names:
                    ov[n] = val
                    used[key] = n
                    break
        return ov, used

    @staticmethod
    def _select_value(controls, name, number: int):
        for c in controls or []:
            if c.get("name") == name and c["tag"] == "select":
                for o in c.get("options") or []:
                    if re.fullmatch(r"\d+", o["value"] or "") and int(o["value"]) == number:
                        return o["value"]
        return None

    def _minute_names(self, controls, prefix):
        """分の 2 つの select のどちらが 10 分の位か（選択肢が 0〜5 だけの方）"""
        def maxv(n):
            vals = [int(o["value"]) for c in controls if c.get("name") == n and c["tag"] == "select"
                    for o in c.get("options") or [] if re.fullmatch(r"\d+", o["value"] or "")]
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

    def step_event_add(self, st, tag):
        from lib.individual_tasks_parser import parse_individual_tasks
        commit = commit_allowed(self.cli_commit, st)
        date_str, staff = st["date"], st["staff_id"]
        start, end, title = normalize_hhmm(st["start"]), normalize_hhmm(st["end"]), str(st["title"]).strip()
        ym, day = date_str[:7].replace("-", ""), int(date_str[8:])
        html = self.read_with_relogin(lambda: self._week_html(date_str, tag))
        tasks = parse_individual_tasks(html)
        same = [t for t in tasks if t["staff_kaipoke_id"] == staff and t["date"] == date_str
                and t["start"] == start and t["end"] == end and t["title"] == title]
        if same:
            raise StopProbe("event_already_exists", [t["external_key"] for t in same])
        root = parse_html(html)
        init_ctrls = form_controls(root, "initPopupIndividualAdd")
        if init_ctrls is None:
            raise StopProbe("init_form_not_found", "initPopupIndividualAdd（未観察）")
        ov, used = self._fill_candidates(init_ctrls, {
            "ym": (("serviceOfferYm", "serviceOfferYmPopup", "ym"), ym),
            "day": (("enforcementDay", "serviceOfferDay", "day", "actDay", "dayPopup"), str(day)),
            "staff": (("staffMemberInternalId", "staffId", "staffMemberInternalIdPopup"), staff)})
        if set(used) != {"ym", "day", "staff"}:
            raise StopProbe("init_form_fields_unknown", {"found": used, "names": [c.get("name") for c in init_ctrls]})
        tok = form_defaults(root, "initPopupIndividualAdd").get("tokenValue")
        if tok is not None:
            ov["tokenValue"] = tok
            self.remember_token(tok)
        # 画面の showIndividualAdd が入れる値。serviceDate・currentDate などは週の画面の値のまま
        names = {c.get("name") for c in init_ctrls}
        for k, v in (("showPopupIndividual", "1"), ("type", "0"), ("isShowPopup", "1")):
            if k in names:
                ov[k] = v
        init_body = compose_static(init_ctrls, ov)
        # 12/5 の画面の観察：窓は staffSchedule/initIndividualPopup/ で開く（staffScheduleDaily は 12/4 に 500）
        _, popup_html, _ = self.request("POST", EVENT_INIT_PATH, pairs=init_body, kind="ajax",
                                        what="initIndividualPopup")
        self.save(f"{tag}_initIndividualPopup.html", popup_html)
        proot = parse_html(popup_html)
        ctrls = form_controls(proot, "formIndividualMonthlyShiftAssignPopup")
        if ctrls is None:
            raise StopProbe("popup_form_not_found")
        defaults = dict(serialize_controls(ctrls))
        masters = [o for c in ctrls if c.get("name") == "popupIndividualInternalId" for o in c.get("options") or []
                   if o["text"].strip() == title and o["value"] not in ("", "0")]
        ov = {"popupIndividualPlanActDivision": "01"}
        if masters:
            ov.update({"popupSelectedIndividual": "1", "popupIndividualInternalId": masters[0]["value"]})
        else:
            ov.update({"popupSelectedIndividual": "2", "popupIndividualName": title})
        sh, sm = int(start[:2]), int(start[3:])
        eh, em = int(end[:2]), int(end[3:])
        for prefix, h, m in (("popupIndividualStart", sh, sm), ("popupIndividualEnd", eh, em)):
            hv = self._select_value(ctrls, f"{prefix}Hour", h)
            mn = self._minute_names(ctrls, prefix)
            if hv is None or mn is None:
                raise StopProbe("event_time_select_unknown", prefix)
            tv, ovv = self._select_value(ctrls, mn[0], m // 10), self._select_value(ctrls, mn[1], m % 10)
            if tv is None or ovv is None:
                raise StopProbe("event_time_select_unknown", prefix)
            ov.update({f"{prefix}Hour": hv, mn[0]: tv, mn[1]: ovv})
        if not defaults.get("actDate"):
            raise StopProbe("act_date_empty", "actDate の形（未観察）が分からないので送らない")
        # 窓の form に入っている actDate（サーバーが決めた日）が、頼んだ日と同じか（同じ形 YYYY/MM/DD に直して比べる）。
        # 12/5 の観察：actDate は日をカンマでつなぐ（"2026/12/27,"）。1 日だけのときだけ送る
        act_parts = [x.strip() for x in str(defaults.get("actDate")).split(",") if x.strip()]
        if len(act_parts) > 1:
            raise StopProbe("act_date_mismatch", {"days": len(act_parts)})
        act = format_list_day(act_parts[0]) if act_parts else ""
        if not act:
            raise StopProbe("act_date_unrecognized", {"len": len(str(defaults.get("actDate")))})
        if act != date_str.replace("-", "/"):
            raise StopProbe("act_date_mismatch", {"popup": act, "want": date_str.replace("-", "/")})
        if defaults.get("staffMemberInternalId") not in (staff,):
            raise StopProbe("popup_staff_mismatch", defaults.get("staffMemberInternalId"))
        # 「新しく登録」のときは名前の欄が disabled のまま（画面は JS で使えるようにする）
        ctrls2 = [dict(c, disabled=False) if c.get("name") == "popupIndividualName" and not masters else c
                  for c in ctrls]
        body = compose_static(ctrls2, ov)
        body_file = self.save(f"{tag}_body_final.json", mask_pairs(body))
        result = {"ok": True, "master": bool(masters), "act_date": defaults.get("actDate"), "fields": len(body),
                  "names": [k for k, _ in body], "init_fields_used": used, "body_file": body_file}
        if not commit:
            return {**result, "verdict": "check_ok_stopped_before_write"}
        self.write_allowed_now = True
        try:
            _, resp_html, sec = self.request("POST", "/bizhnc/staffSchedule/addIndividualMonthlyShiftAssign/",
                                             pairs=body, kind="ajax", write=True, what="addIndividualMonthlyShiftAssign")
        finally:
            self.write_allowed_now = False
        self.save(f"{tag}_add_response.html", resp_html)
        flag = parse_html(resp_html).find(id="isErrorPopup")
        if flag is None:
            raise StopProbe("event_add_response_unknown", "#isErrorPopup が無い", sent_write=True)
        if (flag.attrs.get("value") or flag.text()).strip() == "true":
            raise StopProbe("event_add_error_popup", sent_write=True)
        html2 = self._week_html(date_str, tag)
        after = [t for t in parse_individual_tasks(html2) if t["staff_kaipoke_id"] == staff
                 and t["date"] == date_str and t["start"] == start and t["end"] == end and t["title"] == title]
        if len(after) != 1:
            raise StopProbe("event_not_found_after_add", len(after), sent_write=True)
        return {**result, "verdict": "committed_verified", "external_key": after[0]["external_key"],
                "task_id": after[0]["kaipoke_task_id"], "add_sec": sec}

    def step_event_delete(self, st, tag):
        from lib.individual_tasks_parser import parse_individual_tasks
        commit = commit_allowed(self.cli_commit, st)
        date_str, staff, task_id = st["date"], st["staff_id"], st["task_id"]
        ex = st["expect"]
        day = int(date_str[8:])
        html = self.read_with_relogin(lambda: self._week_html(date_str, tag))
        hits = [t for t in parse_individual_tasks(html) if t["kaipoke_task_id"] == task_id
                and t["staff_kaipoke_id"] == staff and t["date"] == date_str]
        if len(hits) != 1:
            raise StopProbe("event_not_unique", len(hits))
        t = hits[0]
        if (t["start"], t["end"], t["title"]) != (normalize_hhmm(ex["start"]), normalize_hhmm(ex["end"]),
                                                   str(ex["title"]).strip()):
            raise StopProbe("expect_mismatch", {"start": t["start"], "end": t["end"]})
        args = self._event_args(html, task_id, staff, day)
        if len(args) != 1:
            raise StopProbe("event_args_not_unique", len(args))
        a_ym, _div, a_id, a_day, a_staff = args[0]
        root = parse_html(html)
        init_ctrls = form_controls(root, "initPopupIndividual")
        if init_ctrls is None:
            raise StopProbe("init_form_not_found", "initPopupIndividual（未観察）")
        # 週の画面の showIndividualEdit(ym, 区分, 個別業務ID, 日, 職員ID) が入れる値（区分は使わない）。
        # 編集の窓は実地で未観察：欄が 1 つでも無ければ送らない（立ち会いの試しで確かめる）
        ov, used = self._fill_candidates(init_ctrls, {
            "ym": (("serviceOfferYm",), a_ym),
            "id": (("bizhncMonthlyServiceDetailsInternalId",), a_id),
            "day": (("enforcementDay",), a_day),
            "staff": (("staffMemberInternalId",), a_staff),
            "show": (("showPopupIndividual",), "3"),
            "is_show": (("isShowPopup",), "1")})
        if set(used) != {"ym", "id", "day", "staff", "show", "is_show"}:
            raise StopProbe("init_form_fields_unknown", {"found": used, "names": [c.get("name") for c in init_ctrls]})
        if "type" in {c.get("name") for c in init_ctrls}:
            ov["type"] = "0"
        init_body = compose_static(init_ctrls, ov)
        _, popup_html, _ = self.request("POST", EVENT_INIT_PATH, pairs=init_body, kind="ajax",
                                        what="initIndividualPopup")
        self.save(f"{tag}_initIndividualPopup.html", popup_html)
        proot = parse_html(popup_html)
        ctrls = form_controls(proot, "formIndividualMonthlyShiftAssignPopup")
        if ctrls is None:
            raise StopProbe("popup_form_not_found")
        link = proot.find(id="linkDeleteIndividual")
        if link is None or not link.attrs.get("value"):
            raise StopProbe("delete_link_not_found")
        # 画面の値は「…/deleteIndividualMonthlyShiftAssign;jsessionid=…」（週の画面の HTML）。;jsessionid は外す
        del_url = check_allowed("POST", re.sub(r";jsessionid=[^/?#]*", "", link.attrs["value"], flags=re.I))
        if not _EVENT_DELETE_PATH.fullmatch(urlsplit(del_url).path):
            raise StopProbe("delete_link_unexpected", urlsplit(del_url).path)
        vals = dict(serialize_controls(ctrls))
        empty = [n for n in ("bizhncMonthlyServiceDetailsInternalId", "bizhncMonthlyServiceActDateInternalId",
                             "individualPlanAchievementDivisionUpdate", "updateDateAndTimeDb", "actDate",
                             "staffMemberInternalId", "tokenValue") if not (vals.get(n) or "").strip()]
        if empty:
            raise StopProbe("delete_popup_field_missing", empty)
        if (vals["bizhncMonthlyServiceDetailsInternalId"], vals["staffMemberInternalId"]) != (task_id, staff):
            raise StopProbe("delete_popup_mismatch")
        shown = join_hhmm(vals.get("popupIndividualStartHour"), *self._split_minute(ctrls, vals, "popupIndividualStart"))
        shown_end = join_hhmm(vals.get("popupIndividualEndHour"), *self._split_minute(ctrls, vals, "popupIndividualEnd"))
        if (shown, shown_end) != (t["start"], t["end"]):
            raise StopProbe("popup_time_mismatch", {"popup": [shown, shown_end]})
        body = serialize_controls(ctrls)
        body_file = self.save(f"{tag}_body_final.json", mask_pairs(body))
        result = {"ok": True, "delete_path": urlsplit(del_url).path, "fields": len(body),
                  "names": [k for k, _ in body], "init_fields_used": used, "body_file": body_file}
        if not commit:
            return {**result, "verdict": "check_ok_stopped_before_write"}
        self.write_allowed_now = True
        try:
            _, resp_html, sec = self.request("POST", del_url, pairs=body, kind="form", write=True,
                                             what="deleteIndividualMonthlyShiftAssign")
        finally:
            self.write_allowed_now = False
        self.save(f"{tag}_delete_response.html", resp_html)
        html2 = self._week_html(date_str, tag)
        left = [x for x in parse_individual_tasks(html2) if x["external_key"] == t["external_key"]]
        if left:
            raise StopProbe("event_still_present", sent_write=True)
        return {**result, "verdict": "committed_verified", "delete_sec": sec}

    def _split_minute(self, ctrls, vals, prefix):
        mn = self._minute_names(ctrls, prefix)
        if mn is None:
            return ("", "")
        return vals.get(mn[0]), vals.get(mn[1])

    # ---- 全体 -----------------------------------------------------------------

    def run_step(self, idx: int, st: dict) -> dict:
        op = st["op"]
        tag = f"s{idx:02d}_{op}"
        fn = getattr(self, f"step_{op}")
        self.write_attempted = False
        self.write_allowed_now = False
        self.write_allowed_paths = set()
        n_blocked = len(self.blocked)
        res = fn(st) if op in ("heartbeat", "export", "users", "list") else fn(st, tag)
        if len(self.blocked) > n_blocked:
            # 画面が書き込みを送ろうとして止めた。step は成功に見えても、そのまま進めない
            raise StopProbe("route_blocked_write", self.blocked[n_blocked:])
        return res


def _default_out() -> Path:
    return Path("artifacts") / "http_probe" / _dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def browser_login(probe: Probe) -> None:
    """lib.common.setup_yoriyori_page でログインする。state.json は一時フォルダーに書かせて消す（RPA の state.json に触れない）。"""
    from lib.common import setup_yoriyori_page
    with tempfile.TemporaryDirectory() as tmp, _cwd(Path(tmp)), \
            contextlib.redirect_stdout(_ScrubStream(probe.log, probe.sc)), _creds_in_env(probe._creds):
        setup_yoriyori_page(probe.page, probe.context)
    if "/bizhnc/" not in (probe.page.url or ""):
        raise StopProbe("login_failed", {"path": urlsplit(probe.page.url or "").path})
    probe.staff_schedule_url = probe.page.url if "/bizhnc/staffSchedule" in (probe.page.url or "") else \
        probe.staff_schedule_url
    probe.forget_list()


@contextlib.contextmanager
def playwright_launcher():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.firefox.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        try:
            yield context, page
        finally:
            context.close()
            browser.close()


def step_failure_event(e: BaseException, write_attempted: bool) -> tuple:
    """step が止まったときの 1 行と終わりのコード。書き込みを送りかけた後なら、理由を問わず UNKNOWN"""
    if isinstance(e, StopProbe):
        ev, code = {"stop": e.reason, "detail": drop_patient_keys(e.detail)}, EXIT_STOPPED
        sent = bool(e.sent_write) or write_attempted
    elif isinstance(e, SessionLost):
        ev, code = {"stop": "login_page_returned", "detail": str(e)}, EXIT_STOPPED
        sent = write_attempted
    elif isinstance(e, EndpointNotAllowed):
        ev, code = {"stop": "endpoint_not_allowed", "detail": str(e)}, EXIT_STOPPED
        sent = write_attempted
    else:  # 想定外（時間切れなど）：型と文の頭だけ（ログイン情報は Scrubber が伏せる）
        ev, code = {"stop": "exception", "detail": {"type": type(e).__name__, "message": str(e)[:300]}}, EXIT_ERROR
        sent = write_attempted
    ev["write_sent"] = sent
    ev["verdict"] = "UNKNOWN_check_kaipoke" if sent else "stopped_nothing_written"
    if sent:
        ev["advice"] = "書き込みを送った後に止まった。カイポケの画面か CSV で、書けたかどうかを確かめる"
    return ev, code


def main(argv=None, stdin=None, launcher=None, login=None, rpa_check=None) -> int:
    ap = argparse.ArgumentParser(description="カイポケの直接の送信の試し（既定は確かめだけ）")
    ap.add_argument("--plan", required=True, help="step の配列の JSON ファイル")
    ap.add_argument("--commit", action="store_true", help="\"commit\": true の step だけ書き込む")
    ap.add_argument("--out", default=None, help="記録の置き場（既定 artifacts/http_probe/<日時>/）")
    args = ap.parse_args(argv)
    old_umask = os.umask(0o077)  # 記録（実在の患者様の情報を含む）は本人だけが読める形で作る
    try:
        return _main(args, stdin, launcher, login, rpa_check)
    finally:
        os.umask(old_umask)


def _main(args, stdin, launcher, login, rpa_check) -> int:
    out_stream = sys.stdout
    stdin = stdin if stdin is not None else sys.stdin
    sc = Scrubber()

    def emit(obj):
        # 文字の値を JSON にする前に伏せ（引用符・\ を含むパスワード）、できた文字も念のため伏せる
        out_stream.write(sc.text(json.dumps(sc.obj(obj), ensure_ascii=False, default=str)) + "\n")
        out_stream.flush()

    try:
        creds = read_credentials(stdin)
    except ValueError as e:
        emit({"event": "usage_error", "error": str(e)})
        return EXIT_USAGE
    sc = Scrubber(creds.values())
    try:
        plan = load_plan(args.plan)
    except (OSError, ValueError) as e:
        emit({"event": "usage_error", "error": f"plan を読めません: {type(e).__name__}: {e}"})
        return EXIT_USAGE
    problems = {i: validate_step(st) for i, st in enumerate(plan)}
    problems = {i: p for i, p in problems.items() if p}
    if problems:
        emit({"event": "usage_error", "plan_errors": problems})
        return EXIT_USAGE

    out_dir = Path(args.out) if args.out else _default_out()
    out_dir.mkdir(parents=True, exist_ok=True)
    rpa_check = rpa_check or rpa_preflight
    launcher = launcher or playwright_launcher
    login = login or browser_login
    log_stream = _ScrubStream(sys.stderr, sc)
    modes = ["commit" if commit_allowed(args.commit, st) and st["op"] in _WRITE_OPS else "check" for st in plan]
    emit({"event": "start", "steps": len(plan), "cli_commit": args.commit, "modes": modes, "out": str(out_dir)})

    code = EXIT_OK
    try:
        rpa_check()
    except StopProbe as e:
        emit({"event": "stop", "step": None, "reason": e.reason, "detail": e.detail})
        return EXIT_STOPPED
    probe = None
    try:
        with contextlib.redirect_stdout(log_stream), launcher() as (context, page):
            probe = Probe(context, page, creds, cli_commit=args.commit, out_dir=out_dir, scrubber=sc, emit=emit,
                          log_stream=log_stream, rpa_check=rpa_check, login_fn=login)
            probe.install_route_guard()
            t0 = time.monotonic()
            try:
                login(probe)
            except StopProbe as e:
                emit({"event": "stop", "step": None, "reason": e.reason, "detail": e.detail,
                      "verdict": "stopped_nothing_written"})
                return EXIT_STOPPED
            emit({"event": "login", "sec": round(time.monotonic() - t0, 1)})
            for i, st in enumerate(plan):
                t1 = time.monotonic()
                probe.timings = []
                try:
                    res = probe.run_step(i, st)
                except (Exception, KeyboardInterrupt) as e:
                    ev, code = step_failure_event(e, probe.write_attempted)
                    emit({"step": i, "op": st["op"], "mode": modes[i], "ok": False, **ev, "timings": probe.timings})
                    break
                emit({"step": i, "op": st["op"], "mode": modes[i], "sec": round(time.monotonic() - t1, 2),
                      **drop_patient_keys(res), "timings": probe.timings})
    except Exception as e:  # 想定外：理由の型と文だけ（ログイン情報は Scrubber が伏せる）
        ev = {"event": "error", "type": type(e).__name__, "message": str(e)[:300]}
        if probe is not None and probe.write_attempted:
            ev.update({"write_sent": True, "verdict": "UNKNOWN_check_kaipoke"})
        emit(ev)
        return EXIT_ERROR
    finally:
        for env in CRED_ENV:
            os.environ.pop(env, None)
    emit({"event": "end", "exit": code})
    return code


if __name__ == "__main__":
    sys.exit(main())
