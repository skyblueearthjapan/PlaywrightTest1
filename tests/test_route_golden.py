# -*- coding: utf-8 -*-
"""route()（12/5 の振り分け）が、前の classify（7fcb639）と同じ行の種類を返すことを網の目で留める（12/5 レビュー L4）

新しいケースの旗（HTTP_OBSERVED）がどれも False・PSYCHIATRIC_30MIN_DIVISION が None の間は、route は前の
classify と同じ種類を返し、要る旗はその種類の旗 1 つだけ（ケースの旗を足さない）。答えは前の classify で
作った tests/route_golden_7fcb639.b64（網の目の 1 行を CODE の 1 文字にし、grid() の順に並べて zlib・base64 にしたもの）。

    python -m pytest tests/test_route_golden.py -q
"""

import base64
import itertools
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import lib.kaipoke_apply as kap  # noqa: E402
from lib.diff_engine import Correction  # noqa: E402

GOLDEN = Path(__file__).parent / "route_golden_7fcb639.b64"

CODE = {None: ".", "apply_edit_staff": "s", "apply_edit_time": "t", "apply_delete": "d", "apply_add": "a",
        "apply_date_change": "m", "apply_two_staff": "w", "apply_grade_change": "g"}

# 振り分けの分かれ道に効く値だけ（日・時刻・職員の有無と未割当・2 人目・区分・精神の 30 分の境）
GRID = dict(
    business_type=["医療保険", "介護保険"],
    action=["add", "delete", "edit", "date_change"],
    date_from=["5", ""], date_to=["5", "6"],
    start_time_from=["09:00", ""], end_time_from=["09:30", "10:00"],
    start_time_to=["09:00", "10:00"], end_time_to=["09:30", "10:30"],
    staff1_from=["田中", "未割当"], staff1_to=["田中", "鈴木", "-"],
    staff2_from=["", "高岡", "未割当"], staff2_to=["", "熊澤"],
    service_type=["精神基本療養費Ⅰ・正看", "訪問看護基本療養費Ⅰ・准看", ""],
    service_type_from=["", "精神基本療養費Ⅰ・准看"], grade_change=[False, True],
)


def grid():
    keys = list(GRID)
    for combo in itertools.product(*GRID.values()):
        kw = dict(zip(keys, combo))
        yield Correction(user_name="青栁あい", **kw)


@pytest.fixture(autouse=True)
def _unobserved(monkeypatch):
    monkeypatch.setattr(kap, "HTTP_OBSERVED", {k: False for k in kap.HTTP_OBSERVED})
    monkeypatch.setattr(kap, "PSYCHIATRIC_30MIN_DIVISION", None)


def test_route_matches_old_classify_on_grid():
    want = zlib.decompress(base64.b64decode(GOLDEN.read_text(encoding="utf-8").replace("\n", ""))).decode()
    diffs, n = [], 0
    for i, c in enumerate(grid()):
        n += 1
        r = kap.route(c)
        got = CODE[r[0] if r else None]
        if got != want[i] or (r and r[1] != (r[0],)):
            diffs.append((c, want[i], r))
    assert n == len(want)
    assert not diffs, f"{len(diffs)} 件が前の classify と違う。最初: {diffs[:3]}"
    assert set(want) == set(CODE.values())  # 網の目がどの種類にも当たっている
