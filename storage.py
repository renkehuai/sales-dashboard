from __future__ import annotations

import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from sales_system.config import (
    ANALYSIS_XLSX,
    APP_STATE_DIR,
    DASHBOARD_HTML,
    DB_PATH,
    DETAIL_TABLE,
    IMPORT_LOG_TABLE,
    MART_DASHBOARD_TABLE,
    REFERENCE_TABLE,
    SUMMARY_MD,
    UPDATE_LOG_CSV,
)

LEGACY_APP_STATE_DIR = Path.home() / "Library" / "Application Support" / "sales_system"
LEGACY_OUTPUT_DIR = Path("/Users/renkehuai/Documents/sales_system_data/output")


def ensure_output_dirs() -> None:
    APP_STATE_DIR.mkdir(parents=True, exist_ok=True)


def migrate_legacy_outputs() -> None:
    ensure_output_dirs()
    db_candidates = [
        LEGACY_OUTPUT_DIR / "sales_system.db",
        LEGACY_APP_STATE_DIR / "sales_system.db",
    ]
    file_map = {
        LEGACY_APP_STATE_DIR / "sales_analysis_tables.xlsx": ANALYSIS_XLSX,
        LEGACY_APP_STATE_DIR / "dashboard.html": DASHBOARD_HTML,
        LEGACY_APP_STATE_DIR / "summary.md": SUMMARY_MD,
        LEGACY_APP_STATE_DIR / "update_log.csv": UPDATE_LOG_CSV,
    }
    for src in db_candidates:
        if src.exists() and (not DB_PATH.exists() or src.stat().st_mtime > DB_PATH.stat().st_mtime):
            shutil.copy2(src, DB_PATH)
    for src, dst in file_map.items():
        if src.exists() and (not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime):
            shutil.copy2(src, dst)
    legacy_output_map = {
        LEGACY_OUTPUT_DIR / "sales_analysis_tables.xlsx": ANALYSIS_XLSX,
        LEGACY_OUTPUT_DIR / "dashboard.html": DASHBOARD_HTML,
        LEGACY_OUTPUT_DIR / "summary.md": SUMMARY_MD,
        LEGACY_OUTPUT_DIR / "update_log.csv": UPDATE_LOG_CSV,
    }
    legacy_map = {**file_map, **legacy_output_map}
    for src, dst in legacy_map.items():
        if src.exists() and (not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime):
            shutil.copy2(src, dst)


@contextmanager
def get_conn():
    migrate_legacy_outputs()
    conn = sqlite3.connect(DB_PATH, timeout=30)
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {DETAIL_TABLE} (
                detail_key TEXT PRIMARY KEY,
                source_file TEXT,
                import_batch TEXT,
                source_type TEXT,
                结算单ID REAL,
                结算细单ID REAL,
                业务日期 TEXT,
                客户 TEXT,
                业务员 TEXT,
                业务部门 TEXT,
                "河南业务单元" TEXT,
                通用名 TEXT,
                商品名 TEXT,
                规格 TEXT,
                生产厂家 TEXT,
                基本单位数量 REAL,
                金额 REAL,
                价额 REAL,
                销售成本 REAL,
                实际含税金额 REAL,
                实际无税金额 REAL,
                实际无税毛利 REAL,
                累计收款金额 REAL,
                未收款金额 REAL,
                回款周期 REAL,
                状态 TEXT,
                冲调标志 TEXT,
                作废标志 TEXT,
                单据类型 TEXT,
                客户类型 TEXT,
                "客户分类（终端）" TEXT,
                "客户分类（性质）" TEXT,
                集采类型 TEXT,
                财务年份 REAL,
                财务月份 REAL,
                产品名称 TEXT,
                年月 TEXT,
                is_operational_sale INTEGER,
                created_at TEXT
            )
            """
        )
        existing_cols = {
            row[1]
            for row in conn.execute(f"PRAGMA table_info({DETAIL_TABLE})").fetchall()
        }
        if "价额" not in existing_cols:
            conn.execute(f'ALTER TABLE {DETAIL_TABLE} ADD COLUMN "价额" REAL')
        if "河南业务单元" not in existing_cols:
            conn.execute(f'ALTER TABLE {DETAIL_TABLE} ADD COLUMN "河南业务单元" TEXT')
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {IMPORT_LOG_TABLE} (
                batch_id TEXT PRIMARY KEY,
                run_mode TEXT,
                source_type TEXT,
                file_count INTEGER,
                row_count INTEGER,
                inserted_count INTEGER,
                created_at TEXT
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {REFERENCE_TABLE} (
                detail_id TEXT PRIMARY KEY,
                "结算细单ID" TEXT,
                "毛利（底价无税）" REAL,
                "毛利率（底价无税）" REAL,
                source_file TEXT,
                created_at TEXT
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {MART_DASHBOARD_TABLE} (
                detail_key TEXT PRIMARY KEY,
                "结算细单ID" TEXT,
                业务日期 TEXT,
                年月 TEXT,
                客户 TEXT,
                业务员 TEXT,
                原业务部门 TEXT,
                "河南业务单元" TEXT,
                业务部门 TEXT,
                业务单元 TEXT,
                产品名称 TEXT,
                规格 TEXT,
                生产厂家 TEXT,
                客户分类终端 TEXT,
                客户分类性质 TEXT,
                客户类型 TEXT,
                集采类型 TEXT,
                基本单位数量 REAL,
                实际含税金额 REAL,
                含税销售额 REAL,
                实际无税金额 REAL,
                实际无税毛利 REAL,
                毛利率 REAL,
                累计收款金额 REAL,
                未收款金额 REAL,
                回款周期 REAL,
                source_file TEXT
            )
            """
        )
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{DETAIL_TABLE}_operational ON {DETAIL_TABLE}(is_operational_sale)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{DETAIL_TABLE}_detail_id ON {DETAIL_TABLE}("结算细单ID")')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{REFERENCE_TABLE}_detail_id ON {REFERENCE_TABLE}("结算细单ID")')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{MART_DASHBOARD_TABLE}_date ON {MART_DASHBOARD_TABLE}(业务日期)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{MART_DASHBOARD_TABLE}_dept ON {MART_DASHBOARD_TABLE}(业务部门)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{MART_DASHBOARD_TABLE}_salesperson ON {MART_DASHBOARD_TABLE}(业务员)')
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{MART_DASHBOARD_TABLE}_customer ON {MART_DASHBOARD_TABLE}(客户)')
        conn.commit()
