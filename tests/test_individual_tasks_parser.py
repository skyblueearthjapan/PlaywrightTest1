# -*- coding: utf-8 -*-
"""lib/individual_tasks_parser.py の単体テスト（作り物の週の画面だけ・名前は架空）

    python -m pytest tests/test_individual_tasks_parser.py -q

2026-12-07 本番：同じ職員の患者様の訪問と時間が重なるイベントは btnIndividual が付かず、
時刻と名前が color05 で描かれる。これも個別業務として読む。
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from lib.individual_tasks_parser import RE_INDIVIDUAL_ONCLICK, parse_individual_tasks  # noqa: E402

DATES = [f"202612{d:02d}" for d in range(7, 14)]

# ふつうのイベント（btnIndividual・color01）
NORMAL = (
    '<a href="javascript:void(0)" onclick="\n    beforeShowPopup();\n    showIndividualEdit(\n'
    "      202612,\n      '01',\n      823281800,\n      8,\n      4601519\n    );\n  \" "
    'class="tw-leading-relaxed btnIndividual">\n  <span class="targetTime color01">\n    9:00～9:15\n  </span>\n'
    '  <br>\n  <span class="targetPerson color01 tw-ml-2.5">朝会</span>\n</a>'
)
# 患者様の訪問と重なるイベント（12/7 本番の形・名前だけ替えた）
OVERLAP = (
    '<a href="javascript:void(0)" onclick="\n    beforeShowPopup();\n    showIndividualEdit(\n'
    "      202612,\n      '01',\n      823281824,\n      8,\n      4601519\n    );\n  \" "
    'class="tw-leading-relaxed ">\n  <span class="targetTime color05">\n    10:00～10:15\n  </span>\n'
    '  <br>\n  <span class="targetPerson color05 tw-ml-2.5">打ち合わせ</span>\n</a>'
)
# 患者様の訪問（同じ時間・color05）と記録書Ⅱのアイコン。どちらも個別業務ではない
VISIT = (
    '<a href="javascript:void(0)" onclick="showHNC097807Edit(\'202612\', \'11834626\', \'01\', \'622499927\', '
    '\'8\', \'1\', \'HNC097802\')" class="tw-leading-relaxed btnVisit">'
    '<span class="targetTime color05">10:00～10:30</span><br>'
    '<span class="targetPerson color05 tw-ml-2.5">山田　花子</span></a>'
    '<a href="javascript:void(0)" onclick="showRecords2(\'202612\', \'622499927\')" title="記録書Ⅱ作成">'
    '<img src="/img/ico-records2.png" alt=""></a>'
)


def week(cell_for_day8: str, script: str = "") -> str:
    head = ('<table id="weeklyShifts"><thead><tr><th></th>'
            + "".join(f'<th><a href="?day={d}">x</a></th>' for d in DATES) + "</tr></thead></table>")
    cells = "".join(f"<td>{cell_for_day8 if d.endswith('08') else ''}</td>" for d in DATES)
    row = f'<tr staff-id="4601519"><th><span>架空</span><span>一子</span></th>{cells}</tr>'
    return (f'<html><head><script>{script}</script></head><body>{head}'
            f'<table id="scheduleShifts"><tbody>{row}</tbody></table></body></html>')


def test_overlapping_event_without_btn_individual_is_parsed_with_normal_one():
    tasks = parse_individual_tasks(week(NORMAL + VISIT + OVERLAP))
    assert [(t["kaipoke_task_id"], t["date"], t["start"], t["end"], t["title"], t["external_key"])
            for t in tasks] == [
        ("823281800", "2026-12-08", "09:00", "09:15", "朝会", "823281800:4601519:2026-12-08"),
        ("823281824", "2026-12-08", "10:00", "10:15", "打ち合わせ", "823281824:4601519:2026-12-08"),
    ]
    assert {t["staff_kaipoke_id"] for t in tasks} == {"4601519"}
    assert {t["staff_name"] for t in tasks} == {"架空　一子"}


def test_visit_and_records2_icon_are_not_events():
    assert parse_individual_tasks(week(VISIT)) == []


def test_overlap_day_mismatch_is_still_detected():
    bad = OVERLAP.replace("      8,\n", "      9,\n")
    with pytest.raises(ValueError, match="day mismatch"):
        parse_individual_tasks(week(bad))


def test_zero_guard_regex_sees_overlap_anchor_but_not_script_definition():
    """commands/individual_tasks.py の 0 件の守り：onclick だけを見る（<script> の関数定義には当たらない）"""
    script = "function showIndividualEdit(ym, div, id, day, staff) { return 1; }"
    assert RE_INDIVIDUAL_ONCLICK.search(week(OVERLAP, script))
    assert not RE_INDIVIDUAL_ONCLICK.search(week(VISIT, script))
