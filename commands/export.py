"""
Block 2: CSV出力 (export コマンド)

月間スケジュールをCSV形式でエクスポートします。

使い方:
    python main.py export --month 2026-04 --out data/current_202604.csv
    python main.py export --month 2026-04 --out data/current_202604.csv --headed
    python main.py export --month 2026-04 --division actual   # 実績CSV

ナビゲーションフロー:
    1. ログイン
    2. レセプト
    3. 訪問看護/1260192047
    4. 上部ナビゲーション「各種情報出力▼」→「出力対象選択」
    5. 「スケジュール表」をクリック
    6. サービス提供年月を設定（令和8年4月）
    7. 予定/実績ラジオを選択（division="actual" のときのみ実績を選ぶ）
    8. CSV出力ボタンをクリック

予定と実績はファイルを分ける（実績が予定ファイルを上書きしない）:
    予定: data/current_202604.csv
    実績: data/current_202604_actual.csv
"""

import sys
from pathlib import Path

# プロジェクトルートをパスに追加
sys.path.insert(0, str(Path(__file__).parent.parent))

from playwright.sync_api import sync_playwright
from lib.common import (
    create_browser_context,
    setup_yoriyori_page,
    goto_export_page,
    parse_month,
    to_reiwa,
    save_artifacts,
)


# 予定/実績ラジオ（input[name=planAchievementsDivision]）
PLAN_RADIO_SELECTOR = "#planAchievementsDivision01"    # 予定（既定）
ACTUAL_RADIO_SELECTOR = "#planAchievementsDivision02"  # 実績

VALID_DIVISIONS = ("plan", "actual")

ACTUAL_RADIO_ERROR = "実績ラジオが見つかりません/選択できません"

# 実績ラジオの操作タイムアウト（既定の30秒は同期exportの予算を超えるため短縮）
ACTUAL_RADIO_TIMEOUT_MS = 10000

# 「スケジュール表」クリックのタイムアウト（既定の30秒は同期exportの予算を超える）
SCHEDULE_LINK_TIMEOUT_MS = 10000

# ダウンロード一時置き場（data/ 直下に落として既存CSVを踏むのを防ぐ）
DOWNLOAD_SUBDIR = ".download"

# =============================================================================
# 直接の POST（2026-12-01）
#   ログインの後、画面の「CSV出力」と同じ form を 1 回 POST して CSV を受け取る。
#   tokenValue は無い。うまくいかなければ今までの画面の操作に戻る。
#   設計: CareFlow02 docs/plans/kaipoke-export-direct-design-2026-12-01.md
# =============================================================================
EXPORT_CSV_URL = "https://r.kaipoke.biz/bizhnc/visitingScheduleExport/exportCsv/"
# KAIPOKE_EXPORT_DIRECT=0 で直接の POST を使わない（既定は使う）
EXPORT_DIRECT_ENV = "KAIPOKE_EXPORT_DIRECT"
EXPORT_DIRECT_TIMEOUT_MS = 30000
# 令和（カイポケの dateEraKing の値）
REIWA_ERA_CODE = "5"
DIVISION_CODES = {"plan": "01", "actual": "02"}
# 担当職員情報：月間スケジュールから取得（画面の既定と同じ）
ASSIGNED_STAFF_FROM_MONTHLY = "01"
# 見出しの行に必ずある列・実績だけにある列
CSV_REQUIRED_HEADERS = ("職員名１", "利用者", "開始時間")
CSV_ACTUAL_ONLY_HEADER = "記録Ⅱ開始時間"


def direct_export_enabled() -> bool:
    """環境変数 KAIPOKE_EXPORT_DIRECT が "0" / "false" / "no" / "off" なら使わない。"""
    import os

    value = os.environ.get(EXPORT_DIRECT_ENV, "1").strip().lower()
    return value not in ("0", "false", "no", "off")


def build_export_form(month: str, division: str) -> dict:
    """画面の「CSV出力」と同じ値の form を返す（純粋関数・単体テスト対象）。"""
    validate_division(division)
    year, month_num = parse_month(month)
    return {
        "dateEraKing": REIWA_ERA_CODE,
        "dateYearKing": str(to_reiwa(year)),
        "dateMonthKing": str(month_num),
        "dateDayKing": "1",
        "dateSelect": f"{year:04d}/{month_num:02d}/01",
        "planAchievementsDivision": DIVISION_CODES[division],
        "assignedStaffInformation": ASSIGNED_STAFF_FROM_MONTHLY,
    }


def validate_export_response(
    status: int,
    headers: dict,
    body: bytes,
    month: str,
    division: str,
) -> str | None:
    """直接の POST の返りを確かめる（純粋関数・単体テスト対象）。

    Returns:
        None: 使ってよい
        str: 使えない理由（画面の操作に戻る）
    """
    from urllib.parse import unquote

    validate_division(division)
    if status != 200:
        return f"status={status}"

    lower = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    disposition = unquote(lower.get("content-disposition", ""))
    year, month_num = parse_month(month)
    want_suffix = f"_{year:04d}{month_num:02d}.csv"
    if want_suffix not in disposition:
        return "ファイル名の年月が合わない"

    if not body:
        return "本文が空"
    try:
        text = body.decode("cp932")
    except UnicodeDecodeError:
        return "Shift_JIS で読めない"
    head = text.lstrip()[:200].lower()
    if head.startswith("<") or "<html" in head:
        return "HTML が返った"

    first_line = text.split("\n", 1)[0].rstrip("\r")
    missing = [h for h in CSV_REQUIRED_HEADERS if h not in first_line]
    if missing:
        return "見出しに無い列: " + ",".join(missing)

    has_actual = CSV_ACTUAL_ONLY_HEADER in first_line
    if division == "actual" and not has_actual:
        return "実績の見出しでない（予定の CSV のおそれ）"
    if division == "plan" and has_actual:
        return "予定の見出しでない（実績の CSV のおそれ）"
    return None


def try_direct_export(context, month: str, division: str, out_file: Path) -> tuple[bool, str | None]:
    """ログイン済みの context で直接 POST し、確かめてから out_file に書く。

    Returns:
        (True, None): 書いた
        (False, 理由): 書いていない（画面の操作に戻る）
    """
    import time

    started = time.monotonic()
    try:
        form = build_export_form(month, division)
        response = context.request.post(
            EXPORT_CSV_URL,
            form=form,
            timeout=EXPORT_DIRECT_TIMEOUT_MS,
            max_redirects=0,
        )
        status = response.status
        headers = response.headers
        body = response.body()
    except Exception as e:  # 送る値の組み立て・通信の失敗は画面の操作に戻る
        return False, f"通信の失敗: {type(e).__name__}"

    reason = validate_export_response(status, headers, body, month, division)
    if reason is not None:
        return False, reason

    tmp = out_file.with_name(out_file.name + ".direct.tmp")
    try:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(body)
        tmp.replace(out_file)
    except Exception as e:  # 書き込めなければ画面の操作に戻る
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False, f"書き込みの失敗: {type(e).__name__}"
    elapsed = time.monotonic() - started
    print(f"CSV出力（直接）完了 division={division} bytes={len(body)} {elapsed:.1f}s path={out_file}")
    return True, None


def _save_artifacts_quietly(page, name: str) -> None:
    """スクショ保存は失敗しても本処理を止めない"""
    try:
        save_artifacts(page, Path("artifacts"), name)
    except Exception:
        pass


def validate_division(division: str) -> str:
    """division が "plan" / "actual" のいずれかであることを検証する。

    Raises:
        ValueError: 不正な値のとき
    """
    if division not in VALID_DIVISIONS:
        raise ValueError(
            f"division は {' または '.join(VALID_DIVISIONS)} を指定してください (received={division!r})"
        )
    return division


def default_export_path(month: str, division: str = "plan") -> Path:
    """出力先の既定パスを返す（純粋関数・単体テスト対象）。

    予定: data/current_{YYYYMM}.csv
    実績: data/current_{YYYYMM}_actual.csv
    """
    validate_division(division)
    month_str = month.replace("-", "")
    suffix = "_actual" if division == "actual" else ""
    return Path("data") / f"current_{month_str}{suffix}.csv"


def drive_filename(month: str, division: str = "plan") -> str:
    """Google Drive 上のファイル名を返す（純粋関数・単体テスト対象）。"""
    validate_division(division)
    month_str = month.replace("-", "")
    suffix = "_actual" if division == "actual" else ""
    return f"current_{month_str}{suffix}.csv"


def select_division_radio(page, division: str) -> bool:
    """予定/実績ラジオを選択する。

    division="actual" のときは実績ラジオを check し、実際に選択されたことを検証する。
    検証できない場合は False を返す（呼び出し側は CSV出力ボタンを押してはならない）。
    division="plan" のときは画面に一切触れない（画面既定が予定のため。従来と同じ挙動）。
    """
    validate_division(division)

    # 予定（既定）: 画面は既定で予定が選択済み。触らない＝待ち時間ゼロで従来どおり。
    if division != "actual":
        return True

    print("予定/実績: 実績を選択しています...")
    try:
        page.check(ACTUAL_RADIO_SELECTOR, timeout=ACTUAL_RADIO_TIMEOUT_MS)
        checked = page.is_checked(ACTUAL_RADIO_SELECTOR)
    except Exception as e:
        print(f"実績ラジオの選択に失敗: {e}")
        _save_artifacts_quietly(page, "export_division_error")
        return False

    if not checked:
        print("実績ラジオが選択状態になりませんでした")
        _save_artifacts_quietly(page, "export_division_error")
        return False

    print("予定/実績: 実績を選択しました")
    return True


def is_division_selected(page, division: str) -> bool:
    """CSV出力ボタンを押す直前の再確認。

    実績のときだけ検査する（予定は画面既定なので検査対象外）。
    postback などでラジオが戻っていた場合に予定データを実績名で保存するのを防ぐ。
    """
    if division != "actual":
        return True

    try:
        return bool(page.is_checked(ACTUAL_RADIO_SELECTOR))
    except Exception as e:
        print(f"実績ラジオの再確認に失敗: {e}")
        return False


def _page_title_quietly(page) -> str:
    """診断ログ用。タイトルが取れなくても本処理を止めない。"""
    try:
        return page.title()
    except Exception:
        return "(タイトル取得不可)"


def is_on_schedule_settings_page(page) -> bool:
    """訪問看護スケジュール表の「出力条件 設定」画面に居るかどうか。

    2回連続 export（予定→実績）では、カイポケがこの設定画面へ直接着地することがある。
    その状態で「スケジュール表」を押そうとすると、見出しテキストにマッチして
    クリックが 30 秒タイムアウトする（従来の約50%の失敗の正体）。
    """
    try:
        if page.locator('input[name="planAchievementsDivision"]').count() > 0:
            return True
        return page.locator("text=出力条件").count() > 0
    except Exception:
        return False


def click_schedule_table(page) -> bool:
    """
    出力対象選択画面で「スケジュール表」をクリック

    すでに設定画面に居る場合はクリックしない（見出しテキストを掴んで
    タイムアウトするのを防ぐ）。

    Returns:
        bool: 設定画面に到達したかどうか
    """
    # すでに設定画面に着地している（2回目のexportで起きる）
    if is_on_schedule_settings_page(page):
        print("スケジュール表の設定画面は表示済み（クリック不要）")
        return True

    print("スケジュール表をクリックしています...")

    clicked = False
    # リンクに限定して掴む（bare text だと見出しにマッチする）
    try:
        page.get_by_role("link", name="スケジュール表").first.click(
            timeout=SCHEDULE_LINK_TIMEOUT_MS
        )
        clicked = True
    except Exception as e:
        print(f"スケジュール表リンク(role=link)のクリックに失敗: {e}")

    if not clicked:
        try:
            page.click(
                "a:has-text('スケジュール表')", timeout=SCHEDULE_LINK_TIMEOUT_MS
            )
            clicked = True
        except Exception as e:
            print(f"スケジュール表リンク(a:has-text)のクリックに失敗: {e}")

    if not clicked:
        print(f"スケジュール表のクリックに失敗: title={_page_title_quietly(page)}")
        return False

    try:
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1000)
    except Exception as e:
        print(f"スケジュール表クリック後の待機に失敗: {e}")

    if not is_on_schedule_settings_page(page):
        print(
            "スケジュール表の設定画面に到達できませんでした: "
            f"title={_page_title_quietly(page)}"
        )
        return False

    print("スケジュール表の設定画面を表示しました")
    return True


def set_export_month(page, month: str) -> bool:
    """
    訪問看護スケジュール表の設定画面でサービス提供年月を設定

    Args:
        page: Playwrightのページオブジェクト
        month: 対象月（"2026-04" 形式）

    Returns:
        bool: 成功したかどうか
    """
    year, month_num = parse_month(month)
    reiwa_year = to_reiwa(year)

    print(f"サービス提供年月を設定: 令和{reiwa_year}年{month_num}月")

    try:
        # サービス提供年月は3つのセレクトボックス（令和、年、月）
        # DevToolsから見ると、年のセレクタは dateMonthKing 付近にある

        # 年のプルダウンを探して設定
        # 「8」を選択（令和8年）
        year_selects = page.locator("select").all()
        year_set = False
        month_set = False

        for select in year_selects:
            try:
                # オプションの内容を確認
                options = select.locator("option").all_text_contents()

                # 年のセレクトボックス（1〜数値が並んでいる）
                if str(reiwa_year) in options and not year_set:
                    select.select_option(value=str(reiwa_year))
                    print(f"  年を選択: {reiwa_year}")
                    year_set = True
                    page.wait_for_timeout(300)
                    continue

                # 月のセレクトボックス（1〜12が並んでいる）
                if str(month_num) in options and "1" in options and "12" in options and not month_set:
                    select.select_option(value=str(month_num))
                    print(f"  月を選択: {month_num}")
                    month_set = True
                    page.wait_for_timeout(300)
                    continue

            except Exception:
                continue

        if year_set and month_set:
            print(f"サービス提供年月の設定完了: 令和{reiwa_year}年{month_num}月")
            return True
        else:
            print(f"警告: 年月の設定が不完全（年: {year_set}, 月: {month_set}）")
            save_artifacts(page, Path("artifacts"), "export_month_select")
            return False

    except Exception as e:
        print(f"年月設定でエラー: {e}")
        save_artifacts(page, Path("artifacts"), "export_month_error")
        return False


def click_csv_export_button(page, download_dir: Path, timeout: int = 30000) -> Path | None:
    """
    CSV出力ボタンをクリックしてダウンロードを待機

    Args:
        page: Playwrightのページオブジェクト
        download_dir: ダウンロード先ディレクトリ
        timeout: タイムアウト（ミリ秒）

    Returns:
        Path: ダウンロードされたファイルのパス、または None
    """
    download_dir.mkdir(parents=True, exist_ok=True)

    print("CSV出力ボタンをクリックしています...")

    try:
        with page.expect_download(timeout=timeout) as download_info:
            # CSV出力ボタンをクリック
            # DevToolsから見ると a.btn.btn-sms.ie_btn.pull-right で onclick="exportCsv();"
            csv_button = page.locator("text=CSV出力").first
            if csv_button.is_visible():
                csv_button.click()
            else:
                # 別のセレクタを試す
                page.click("a:has-text('CSV出力')")

        download = download_info.value
        # ダウンロード先に保存
        downloaded_path = download_dir / download.suggested_filename
        download.save_as(str(downloaded_path))

        print(f"CSVダウンロード完了: {downloaded_path}")
        return downloaded_path

    except Exception as e:
        print(f"CSVダウンロードに失敗: {e}")
        save_artifacts(page, Path("artifacts"), "export_download_error")
        return None


def _upload_to_drive_if_asked(
    result: dict,
    out_file: Path,
    month: str,
    division: str,
    upload_to_drive: bool,
    drive_folder_id: str | None,
) -> None:
    """頼まれていれば Google Drive に上げる（画面の操作でも直接でも同じ）。"""
    if not (upload_to_drive and drive_folder_id):
        return
    print(f"\nGoogle Driveにアップロード中...")
    try:
        from lib.google_drive import upload_to_drive as drive_upload
        drive_name = drive_filename(month, division)
        file_id = drive_upload(
            str(out_file),
            drive_folder_id,
            filename=drive_name
        )
        if file_id:
            result["drive_file_id"] = file_id
            print(f"Driveアップロード完了: {drive_name}")
        else:
            print("Driveアップロードに失敗しました")
    except Exception as e:
        print(f"Driveアップロードエラー: {e}")


def run_export(
    month: str = "2026-04",
    out_path: str = None,
    headless: bool = True,
    upload_to_drive: bool = False,
    drive_folder_id: str = None,
    division: str = "plan",
) -> dict:
    """
    Block 2: 月間スケジュールをCSVでエクスポート

    Args:
        month: 対象月（"2026-04" 形式）
        out_path: 出力ファイルパス（省略時は自動生成）
        headless: ヘッドレスモードで実行するか
        upload_to_drive: Google Driveにアップロードするか
        drive_folder_id: アップロード先のDriveフォルダID
        division: "plan"（予定・既定）または "actual"（実績）

    Returns:
        dict: 実行結果 {success: bool, file_path: str, drive_file_id: str, division: str}

    Raises:
        ValueError: division が不正なとき
    """
    validate_division(division)

    if out_path is None:
        out_path = str(default_export_path(month, division))

    out_file = Path(out_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)

    result = {
        "success": False,
        "file_path": str(out_file),
        "drive_file_id": None,
        "division": division,
    }

    with sync_playwright() as p:
        browser, context, page = create_browser_context(p, headless=headless)

        try:
            # ログイン → レセプト → 訪問看護（検証・リトライ付き）
            setup_yoriyori_page(page, context)

            # まず直接の POST（画面の「CSV出力」と同じ form）。だめなら下の画面の操作へ
            result["export_mode"] = "ui"
            if direct_export_enabled():
                ok, reason = try_direct_export(context, month, division, out_file)
                if ok:
                    result["success"] = True
                    result["export_mode"] = "direct"
                    _upload_to_drive_if_asked(
                        result, out_file, month, division, upload_to_drive, drive_folder_id
                    )
                    print(f"\n=== Block 2: 完了（直接） ===")
                    return result
                result["direct_fallback_reason"] = reason
                print(f"直接の CSV 出力は使えませんでした（{reason}）。画面の操作で出力します")

            # 出力対象選択画面に遷移（上部ナビゲーションの各種情報出力▼→出力対象選択）
            goto_export_page(page)

            # スケジュール表をクリック（失敗したら出力対象選択からやり直して1回だけ再試行）
            if not click_schedule_table(page):
                print("スケジュール表の選択に失敗しました。1回だけ再試行します...")
                goto_export_page(page)
                if not click_schedule_table(page):
                    print("スケジュール表の選択に失敗しました（再試行も失敗）")
                    print(f"現在のページタイトル: {_page_title_quietly(page)}")
                    save_artifacts(page, Path("artifacts"), "export_schedule_error")
                    return result

            # サービス提供年月を設定（令和8年4月）
            if not set_export_month(page, month):
                print("年月の設定に失敗しましたが、続行します")

            page.wait_for_timeout(1000)

            # 予定/実績ラジオを選択（年月設定のpostback後に行う）
            # 実績が選べない場合は CSV出力ボタンを押さない
            if not select_division_radio(page, division):
                print(f"CSV出力を中止しました: {ACTUAL_RADIO_ERROR}")
                result["error"] = ACTUAL_RADIO_ERROR
                return result

            print(f"\n=== Block 2: CSV出力開始 ===")
            print(f"対象月: {month}")
            print(f"division: {division}")
            print(f"出力先: {out_path}")
            print("")

            # ダウンロード直前の再確認（遅れて来たpostbackで予定に戻っていないか）
            if not is_division_selected(page, division):
                print(f"CSV出力を中止しました: {ACTUAL_RADIO_ERROR}")
                _save_artifacts_quietly(page, "export_division_error")
                result["error"] = ACTUAL_RADIO_ERROR
                return result

            # CSV出力ボタンをクリック（一時ディレクトリに受けてから本来の名前へ移動）
            download_dir = out_file.parent / DOWNLOAD_SUBDIR
            downloaded_file = click_csv_export_button(page, download_dir)

            if downloaded_file:
                # ダウンロードしたファイルを指定のパスに移動/リネーム
                if downloaded_file != out_file:
                    import shutil
                    shutil.move(str(downloaded_file), str(out_file))
                    try:
                        download_dir.rmdir()  # 空のときだけ消える
                    except OSError:
                        pass

                result["success"] = True
                print(f"CSV出力完了 division={division} path={out_file}")

                _upload_to_drive_if_asked(
                    result, out_file, month, division, upload_to_drive, drive_folder_id
                )
            else:
                print("CSV出力に失敗しました")
                save_artifacts(page, Path("artifacts"), "export_error")

            print(f"\n=== Block 2: 完了 ===")

        except Exception as e:
            print(f"エラーが発生しました: {e}")
            save_artifacts(page, Path("artifacts"), "export_error")
            raise

        finally:
            context.close()
            browser.close()

    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Block 2: CSV出力")
    parser.add_argument("--month", default="2026-04", help="対象月 (デフォルト: 2026-04)")
    parser.add_argument("--out", default=None, help="出力ファイルパス")
    parser.add_argument("--headed", action="store_true", help="ブラウザを表示")
    parser.add_argument(
        "--division",
        default="plan",
        choices=list(VALID_DIVISIONS),
        help="予定(plan・既定) / 実績(actual)",
    )
    args = parser.parse_args()

    # 4月以外は警告
    if not args.month.endswith("-04"):
        print("警告: 4月以外の月が指定されています！")
        confirm = input("続行しますか？ (y/N): ")
        if confirm.lower() != "y":
            print("キャンセルしました")
            sys.exit(0)

    run_export(
        month=args.month,
        out_path=args.out,
        headless=not args.headed,
        division=args.division,
    )
