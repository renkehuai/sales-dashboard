from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = Path("/Users/renkehuai/LocalData/sales-dashboard")
HISTORY_DIR = DATA_ROOT / "input" / "history"
DAILY_DIR = DATA_ROOT / "input" / "daily"
REFERENCE_DIR = DATA_ROOT / "input" / "reference"
TARGET_DIR = DATA_ROOT / "input" / "targets"
MAIL_INBOX_DIR = DATA_ROOT / "mail-inbox"
MAIL_ARCHIVE_DIR = DATA_ROOT / "mail-archive"
OUTPUT_DIR = DATA_ROOT / "output"
BACKUP_DIR = Path("/Users/renkehuai/Backups/sales-dashboard")
APP_STATE_DIR = DATA_ROOT / "state"
ARCHIVE_DIR = DATA_ROOT / "archive"
MASTER_DATA_RULES_CSV = PROJECT_ROOT / "sales_system" / "master_data_mapping.csv"

DB_PATH = APP_STATE_DIR / "sales_system.db"
ANALYSIS_XLSX = APP_STATE_DIR / "sales_analysis_tables.xlsx"
DASHBOARD_HTML = APP_STATE_DIR / "dashboard.html"
SUMMARY_MD = APP_STATE_DIR / "summary.md"
UPDATE_LOG_CSV = APP_STATE_DIR / "update_log.csv"

DETAIL_TABLE = "fact_sales_detail"
IMPORT_LOG_TABLE = "import_log"
REFERENCE_TABLE = "fact_bottom_price_reference"
MART_DASHBOARD_TABLE = "mart_dashboard_sales"

USE_COLS = [
    "结算单ID",
    "结算细单ID",
    "业务日期",
    "客户",
    "业务员",
    "业务部门",
    "河南业务单元",
    "通用名",
    "商品名",
    "规格",
    "生产厂家",
    "基本单位数量",
    "金额",
    "价额",
    "销售成本",
    "实际含税金额",
    "实际无税金额",
    "实际无税毛利",
    "累计收款金额",
    "未收款金额",
    "回款周期",
    "状态",
    "冲调标志",
    "作废标志",
    "单据类型",
    "客户类型",
    "客户分类（终端）",
    "客户分类（性质）",
    "集采类型",
    "财务年份",
    "财务月份",
]

NUMERIC_COLS = [
    "结算单ID",
    "结算细单ID",
    "基本单位数量",
    "金额",
    "价额",
    "销售成本",
    "实际含税金额",
    "实际无税金额",
    "实际无税毛利",
    "累计收款金额",
    "未收款金额",
    "回款周期",
    "财务年份",
    "财务月份",
]

TEXT_FILL_COLS = [
    "客户",
    "业务员",
    "业务部门",
    "河南业务单元",
    "通用名",
    "商品名",
    "规格",
    "生产厂家",
    "单据类型",
    "状态",
    "冲调标志",
    "作废标志",
    "客户类型",
    "客户分类（终端）",
    "客户分类（性质）",
    "集采类型",
]
