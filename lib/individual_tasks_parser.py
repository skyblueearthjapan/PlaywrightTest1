# -*- coding: utf-8 -*-
"""職員スケジュール画面 (staffSchedule) HTML から個別業務(イベント)を抽出する純パーサ.

CareFlow「イベント取り込み」(kaipoke-event-inbound-design.md E-0) の心臓部。
Playwright に依存せず HTML 文字列だけで動く (フィクスチャテスト可能)。

抽出対象:
  * ヘッダ:  #weeklyShifts thead の <a href="...day=YYYYMMDD">  → 列⇔日付対応
  * 本体:    #scheduleShifts の <tr ... staff-id="...">
             各 td 内の <a ... onclick="showIndividualEdit(
               yyyymm, '区分', 個別業務ID, 日, 職員内部ID)">
               <span class="targetTime ...">HH:MM～HH:MM</span>
               <span class="targetPerson ...">タイトル</span>
             class は見ない。ふつうは "tw-leading-relaxed btnIndividual"（時刻は color01）だが、
             同じ職員の患者様の訪問と時間が重なるイベントは btnIndividual が付かず、
             時刻と名前が color05 になる（2026-12-07 本番で確認）。onclick で見分ける。

冪等キー external_key = "{個別業務ID}:{職員内部ID}:{YYYY-MM-DD}"。
個別業務IDは週パターン由来の予定だと複数日で同一になるため (2026-07-25 実測)、
単独では一意にならない。複合キーで一意 (実データ23件で検証済み)。

患者訪問 (showHNC097807Edit 系アンカー)・記録書Ⅱのアイコン (ico-records2.png) は
onclick が showIndividualEdit ではないため混入しない。
"""

from __future__ import annotations

import re
from datetime import date as Date

# ヘッダの日付リンク (列順)
_RE_HEADER_DAY = re.compile(r'day=(\d{8})')
# 職員行の開始
_RE_ROW_SPLIT = re.compile(r'<tr[^>]*\bstaff-id="(\d+)"[^>]*>')
# th 内の表示 span (display:none の読み仮名 span は除外)
_RE_HIDDEN_SPAN = re.compile(r'<span style="display: none;">.*?</span>', re.S)
_RE_SPAN_TEXT = re.compile(r'<span>([^<]*)</span>')
# td 境界
_RE_TD_SPLIT = re.compile(r'<td\b')
# 本体の表 (#scheduleShifts)。パーサと 0 件の守りが同じ範囲を見るよう 1 つにまとめる
_RE_SCHEDULE_TABLE = re.compile(r'id="scheduleShifts".*?</table>', re.S)
# onclick の値 (二重引用符か単引用符)。本番は二重引用符 (引数に '01' を含むため)
_ONCLICK_SHOW_EDIT = r'''\bonclick=(?:"[^"]*|'[^']*)\bshowIndividualEdit\('''
# 個別業務アンカー (onclick が showIndividualEdit( の <a> 全体・属性込み)。class は見ない：
# 患者様の訪問と時間が重なるイベントは btnIndividual が付かない (2026-12-07 本番)
# 開きタグの中は「引用符で囲んだ値」か「> と引用符以外の文字」だけ (title="a>b" の > で切らない)
_ATTRS = r'''(?:[^>"']|"[^"]*"|'[^']*')*'''
_RE_INDIVIDUAL_FULL = re.compile(
    r'<a\b(?=' + _ATTRS + r'?' + _ONCLICK_SHOW_EDIT + r')' + _ATTRS + r'>.*?</a>',
    re.S,
)
# 個別業務のアンカーがあるか (0 件の守り用。<script> の関数定義には当たらない)。
# 本体の表だけで使う (schedule_has_individual)
RE_INDIVIDUAL_ONCLICK = re.compile(_ONCLICK_SHOW_EDIT)
_RE_EDIT_ARGS = re.compile(
    r"""showIndividualEdit\(\s*(\d+)\s*,\s*['"](\d+)['"]\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)""",
    re.S,
)
_RE_TIME = re.compile(
    r'class="targetTime[^"]*"\s*>\s*(\d{1,2}:\d{2})\s*～\s*(\d{1,2}:\d{2})', re.S
)
_RE_TITLE = re.compile(r'class="targetPerson[^"]*"[^>]*>\s*(.*?)\s*</span>', re.S)


def _clean_text(raw: str) -> str:
    """タグ除去 + 空白正規化 (タイトル用)。"""
    text = re.sub(r'<[^>]+>', '', raw)
    return re.sub(r'\s+', ' ', text).strip()


def _fmt_hhmm(value: str) -> str:
    hh, mm = value.split(':')
    return f"{int(hh):02d}:{mm}"


def parse_header_dates(html: str) -> list[Date]:
    """#weeklyShifts のヘッダから列順の日付リストを返す。"""
    m = re.search(r'id="weeklyShifts".*?</table>', html, re.S)
    if not m:
        raise ValueError("weeklyShifts header table not found")
    days = _RE_HEADER_DAY.findall(m.group(0))
    if not days:
        raise ValueError("no date columns in weeklyShifts header")
    return [Date(int(d[:4]), int(d[4:6]), int(d[6:8])) for d in days]


def _row_staff_name(row_html: str) -> str:
    """職員名: th 内の表示 span を結合 (姓 + 全角空白 + 名 = CareFlow マスタと同形式)"""
    th_end = row_html.find('</th>')
    th_html = row_html[:th_end] if th_end >= 0 else row_html
    th_visible = _RE_HIDDEN_SPAN.sub('', th_html)
    ul_pos = th_visible.find('<ul')
    name_zone = th_visible[:ul_pos] if ul_pos >= 0 else th_visible
    name_parts = [s.strip() for s in _RE_SPAN_TEXT.findall(name_zone) if s.strip()]
    return '　'.join(name_parts)


def parse_staff_rows(html: str) -> list[dict]:
    """全職員表示の週の画面の職員の行 [{staff_kaipoke_id, staff_name}]（段階 5：名前から職員の内部 ID を引く）"""
    m = _RE_SCHEDULE_TABLE.search(html)
    if not m:
        raise ValueError("scheduleShifts table not found")
    parts = _RE_ROW_SPLIT.split(m.group(0))
    return [{'staff_kaipoke_id': parts[i], 'staff_name': _row_staff_name(parts[i + 1])}
            for i in range(1, len(parts) - 1, 2)]


def schedule_has_individual(html: str) -> bool:
    """本体の表 (#scheduleShifts) に個別業務のアンカーがあるか (0 件の守り用)。

    パーサと同じ表だけを見る。表の外の <script> が文字列でアンカーを組み立てていても当たらない。
    """
    m = _RE_SCHEDULE_TABLE.search(html)
    if not m:
        return False
    body = m.group(0)
    return "btnIndividual" in body or RE_INDIVIDUAL_ONCLICK.search(body) is not None


def parse_individual_tasks(html: str) -> list[dict]:
    """HTML 全体から個別業務レコードを抽出する。

    Returns:
        [{staff_kaipoke_id, staff_name, date, start, end, title,
          kaipoke_task_id, external_key}]

    Raises:
        ValueError: 画面構造が想定と異なる場合 (無言の空振り/ズレ取り込み防止)。
            - ヘッダ/本体テーブルが見つからない
            - onclick 引数の day と列日付が食い違う (列⇔日付対応のパース事故検知)
            - showIndividualEdit の引数の形が読めない (画面構造の変更。task_id なしで足さない)
    """
    dates = parse_header_dates(html)

    m = _RE_SCHEDULE_TABLE.search(html)
    if not m:
        raise ValueError("scheduleShifts table not found")
    body = m.group(0)

    tasks: list[dict] = []
    # staff-id で行分割 → [prefix, staff_id1, row1, staff_id2, row2, ...]
    parts = _RE_ROW_SPLIT.split(body)
    for idx in range(1, len(parts) - 1, 2):
        staff_id = parts[idx]
        row_html = parts[idx + 1]

        staff_name = _row_staff_name(row_html)
        th_end = row_html.find('</th>')

        rest = row_html[th_end + len('</th>'):] if th_end >= 0 else row_html
        cells = _RE_TD_SPLIT.split(rest)[1:]
        for col, cell in enumerate(cells):
            if col >= len(dates):
                break
            col_date = dates[col]
            for a_html in _RE_INDIVIDUAL_FULL.findall(cell):
                args = _RE_EDIT_ARGS.search(a_html)
                t = _RE_TIME.search(a_html)
                title_m = _RE_TITLE.search(a_html)
                title = _clean_text(title_m.group(1)) if title_m else ''
                if args is None:
                    raise ValueError(
                        f"showIndividualEdit arguments changed (page structure change?): "
                        f"column {col_date} (staff={staff_name} title={title})"
                    )
                day_from_args = int(args.group(4))
                if day_from_args != col_date.day:
                    raise ValueError(
                        f"day mismatch: onclick day={day_from_args} vs column {col_date} "
                        f"(staff={staff_name} title={title})"
                    )
                task_id = args.group(3)
                tasks.append({
                    'staff_kaipoke_id': staff_id,
                    'staff_name': staff_name,
                    'date': col_date.isoformat(),
                    'start': _fmt_hhmm(t.group(1)) if t else None,
                    'end': _fmt_hhmm(t.group(2)) if t else None,
                    'title': title,
                    'kaipoke_task_id': task_id,
                    'external_key': f"{task_id}:{staff_id}:{col_date.isoformat()}",
                })
    return tasks
