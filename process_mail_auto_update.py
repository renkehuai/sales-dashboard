from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sales_system.config import APP_STATE_DIR, PROJECT_ROOT
from sales_system.process_mail_inbox import process_mail_inbox

LOG_PATH = APP_STATE_DIR / "mail_auto_update.log"
RUN_DAILY = PROJECT_ROOT / "sales_system" / "run_daily.py"
BUSY_PATTERNS = [
    f"{PROJECT_ROOT}/sales_system/run_daily.py --mode",
    f"{PROJECT_ROOT}/sales_system/update_and_open.command",
    f"{PROJECT_ROOT}/sales_system/rebuild_and_open.command",
]


def log(message: str) -> None:
    APP_STATE_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"[{timestamp}] {message}\n")


def is_busy() -> bool:
    for pattern in BUSY_PATTERNS:
        result = subprocess.run(
            ["pgrep", "-f", pattern],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0 and result.stdout.strip():
            return True
    return False


def main() -> int:
    if is_busy():
        log("检测到销售系统正在更新或重建，本轮跳过邮件自动处理。")
        return 0

    result = process_mail_inbox()
    log(
        "邮件附件处理完成："
        f"扫描 {result.scanned_count}，"
        f"销售明细 {result.sales_count}，"
        f"底价表 {result.reference_count}，"
        f"未识别 {result.skipped_count}"
    )
    if result.sales_count == 0 and result.reference_count == 0:
        return 0

    run = subprocess.run(
        [sys.executable, str(RUN_DAILY), "--mode", "daily"],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.stdout:
        for line in run.stdout.strip().splitlines():
            log(line)
    if run.stderr:
        for line in run.stderr.strip().splitlines():
            log(f"STDERR: {line}")
    if run.returncode != 0:
        log(f"邮件自动更新失败，退出码 {run.returncode}")
        return run.returncode

    log("邮件自动更新完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
