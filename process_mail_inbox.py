from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sales_system.config import DAILY_DIR, MAIL_ARCHIVE_DIR, MAIL_INBOX_DIR, REFERENCE_DIR

SUPPORTED_SUFFIXES = {".xlsx", ".xls", ".csv"}
SALES_KEYWORDS = ("销售结算明细查询",)
REFERENCE_KEYWORDS = ("底价销售发票决策分析报表",)


@dataclass
class MailProcessResult:
    scanned_count: int
    sales_count: int
    reference_count: int
    skipped_count: int


def list_mail_attachments(base_dir: Path | None = None) -> list[Path]:
    inbox = base_dir or MAIL_INBOX_DIR
    if not inbox.exists():
        return []
    return sorted(
        path for path in inbox.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES and not path.name.startswith("~$")
    )


def classify_attachment(path: Path) -> str | None:
    name = path.name
    if any(keyword in name for keyword in SALES_KEYWORDS):
        return "daily"
    if any(keyword in name for keyword in REFERENCE_KEYWORDS):
        return "reference"
    return None


def copy_to_target(path: Path, target_dir: Path) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / path.name
    shutil.copy2(path, target_path)
    return target_path


def archive_attachment(path: Path, archive_root: Path, batch_id: str) -> Path:
    archive_dir = archive_root / batch_id
    archive_dir.mkdir(parents=True, exist_ok=True)
    target = archive_dir / path.name
    if target.exists():
        target = archive_dir / f"{path.stem}_{datetime.now().strftime('%H%M%S')}{path.suffix}"
    shutil.move(str(path), str(target))
    return target


def process_mail_inbox(
    inbox_dir: Path | None = None,
    daily_dir: Path | None = None,
    reference_dir: Path | None = None,
    archive_dir: Path | None = None,
) -> MailProcessResult:
    inbox = inbox_dir or MAIL_INBOX_DIR
    daily_target = daily_dir or DAILY_DIR
    reference_target = reference_dir or REFERENCE_DIR
    archive_root = archive_dir or MAIL_ARCHIVE_DIR

    files = list_mail_attachments(inbox)
    batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    sales_count = 0
    reference_count = 0
    skipped_count = 0

    for path in files:
        category = classify_attachment(path)
        if category == "daily":
            copy_to_target(path, daily_target)
            archive_attachment(path, archive_root, batch_id)
            sales_count += 1
        elif category == "reference":
            copy_to_target(path, reference_target)
            archive_attachment(path, archive_root, batch_id)
            reference_count += 1
        else:
            skipped_count += 1

    return MailProcessResult(
        scanned_count=len(files),
        sales_count=sales_count,
        reference_count=reference_count,
        skipped_count=skipped_count,
    )


def main() -> None:
    result = process_mail_inbox()
    print("邮件附件处理完成")
    print(f"扫描附件数: {result.scanned_count}")
    print(f"销售明细转入 daily: {result.sales_count}")
    print(f"底价表转入 reference: {result.reference_count}")
    print(f"未识别保留收件箱: {result.skipped_count}")


if __name__ == "__main__":
    main()
