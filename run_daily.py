from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sales_system.pipeline import build_analysis_tables, export_analysis, import_files, list_input_files, rebuild_all


def main() -> None:
    parser = argparse.ArgumentParser(description="销售分析系统日更入口")
    parser.add_argument("--mode", choices=["init", "daily", "rebuild"], default="daily")
    args = parser.parse_args()

    if args.mode == "rebuild":
        result = rebuild_all()
    else:
        files = list_input_files(args.mode)
        source_type = "history" if args.mode == "init" else "daily"
        result = import_files(files, run_mode=args.mode, source_type=source_type)

    if args.mode == "init":
        tables = build_analysis_tables()
        export_analysis(tables)

    print("更新完成")
    print(f"模式: {args.mode}")
    print(f"处理文件数: {result.file_count}")
    print(f"读取行数: {result.row_count}")
    print(f"写入/覆盖行数: {result.inserted_count}")
    if args.mode == "daily":
        print("静态分析文件导出: 已跳过（日更仅刷新数据库和看板底表）")
    if args.mode == "rebuild":
        print("静态分析文件导出: 已跳过（重建优先恢复数据库和看板）")


if __name__ == "__main__":
    main()
