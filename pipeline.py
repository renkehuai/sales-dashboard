from __future__ import annotations

import shutil
import sqlite3
import warnings
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from sales_system.config import (
    ANALYSIS_XLSX,
    ARCHIVE_DIR,
    DAILY_DIR,
    DASHBOARD_HTML,
    DETAIL_TABLE,
    HISTORY_DIR,
    IMPORT_LOG_TABLE,
    MART_DASHBOARD_TABLE,
    MASTER_DATA_RULES_CSV,
    NUMERIC_COLS,
    REFERENCE_DIR,
    REFERENCE_TABLE,
    SUMMARY_MD,
    TEXT_FILL_COLS,
    UPDATE_LOG_CSV,
    USE_COLS,
)
from sales_system.storage import get_conn, init_db


OPENPYXL_DEFAULT_STYLE_WARNING = "Workbook contains no default style"


@dataclass
class ImportResult:
    batch_id: str
    source_type: str
    file_count: int
    row_count: int
    inserted_count: int


DEPARTMENT_UNIT_MAP = {
    "医院一部(省直)": "医疗业务一部",
    "特药一部": "医疗业务一部",
    "医院二部(市直)": "医疗业务二部",
    "特药二部": "医疗业务二部",
    "医院三部(市外)": "医疗业务三部",
    "特药三部": "医疗业务三部",
}


def _clean_dim_value(value: object) -> str:
    if pd.isna(value):
        return ""
    text = str(value).strip().replace("（", "(").replace("）", ")")
    return "" if text in {"", "未填写", "nan", "None"} else text


def apply_business_dimensions(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    raw_department = df["业务部门"].apply(_clean_dim_value) if "业务部门" in df.columns else pd.Series("", index=df.index)
    unit = df["河南业务单元"].apply(_clean_dim_value) if "河南业务单元" in df.columns else pd.Series("", index=df.index)
    merged_department = unit.map(DEPARTMENT_UNIT_MAP)
    merged_department = merged_department.fillna("")
    merged_department = merged_department.where(merged_department.ne(""), raw_department)
    df["原业务部门"] = raw_department
    df["业务单元"] = unit.where(unit.ne(""), raw_department)
    df["业务部门"] = merged_department
    return df


def load_master_data_rules() -> dict[str, dict[str, str]]:
    supported_fields = {"客户", "业务员", "业务部门", "河南业务单元", "生产厂家"}
    if not MASTER_DATA_RULES_CSV.exists():
        return {}
    rules_df = pd.read_csv(MASTER_DATA_RULES_CSV).fillna("")
    required_cols = {"字段", "原值", "新值"}
    if not required_cols.issubset(rules_df.columns):
        raise ValueError(f"主数据映射文件缺少必要列: {sorted(required_cols)}")
    if "启用" in rules_df.columns:
        enabled_values = {"1", "true", "yes", "y", "是"}
        enabled_mask = rules_df["启用"].astype(str).str.strip().str.lower().isin(enabled_values)
        rules_df = rules_df[enabled_mask]
    mappings: dict[str, dict[str, str]] = {}
    for _, row in rules_df.iterrows():
        field = str(row["字段"]).strip()
        old_value = str(row["原值"]).strip()
        new_value = str(row["新值"]).strip()
        if field not in supported_fields or not old_value or not new_value:
            continue
        mappings.setdefault(field, {})[old_value] = new_value
    return mappings


def apply_master_data_rules(df: pd.DataFrame, mappings: dict[str, dict[str, str]]) -> pd.DataFrame:
    if not mappings:
        return df
    df = df.copy()
    for field, mapping in mappings.items():
        if field in df.columns and mapping:
            df[field] = df[field].replace(mapping)
    return df


def load_reference_rows(path: Path) -> pd.DataFrame:
    usecols = ["结算细单ID", "毛利(底价无税)", "毛利率(底价无税)"]
    if path.suffix.lower() == ".csv":
        df = pd.read_csv(path, usecols=lambda c: c in usecols)
    else:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=f".*{OPENPYXL_DEFAULT_STYLE_WARNING}.*", category=UserWarning)
            df = pd.read_excel(path, usecols=usecols)
    df = df.rename(
        columns={
            "毛利(底价无税)": "毛利（底价无税）",
            "毛利率(底价无税)": "毛利率（底价无税）",
        }
    ).copy()
    df["结算细单ID"] = pd.to_numeric(df["结算细单ID"], errors="coerce")
    df = df.dropna(subset=["结算细单ID"])
    df["结算细单ID"] = df["结算细单ID"].astype("int64").astype(str)
    for col in ["毛利（底价无税）", "毛利率（底价无税）"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["detail_id"] = df["结算细单ID"]
    df["source_file"] = path.name
    df["created_at"] = datetime.now().isoformat(timespec="seconds")
    return df[["detail_id", "结算细单ID", "毛利（底价无税）", "毛利率（底价无税）", "source_file", "created_at"]]


def refresh_reference_table() -> int:
    init_db()
    files = list_reference_files()
    if not files:
        with get_conn() as conn:
            conn.execute(f"DELETE FROM {REFERENCE_TABLE}")
            conn.commit()
        return 0

    # 先在内存中完成读取和去重，再通过临时表原子替换正式表，
    # 避免中途失败把 reference 表留成空表。
    ref_df = pd.concat([load_reference_rows(path) for path in files], ignore_index=True)
    ref_df = ref_df.drop_duplicates(subset=["detail_id"], keep="last")
    staging_table = f"{REFERENCE_TABLE}__staging"
    with get_conn() as conn:
        conn.execute(f"DROP TABLE IF EXISTS {staging_table}")
        ref_df.to_sql(staging_table, conn, if_exists="replace", index=False)
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(f"DELETE FROM {REFERENCE_TABLE}")
            conn.execute(
                f"""
                INSERT INTO {REFERENCE_TABLE} (
                    detail_id,
                    "结算细单ID",
                    "毛利（底价无税）",
                    "毛利率（底价无税）",
                    source_file,
                    created_at
                )
                SELECT
                    detail_id,
                    "结算细单ID",
                    "毛利（底价无税）",
                    "毛利率（底价无税）",
                    source_file,
                    created_at
                FROM {staging_table}
                """
            )
            conn.execute(f"DROP TABLE IF EXISTS {staging_table}")
            conn.commit()
        except Exception:
            conn.rollback()
            conn.execute(f"DROP TABLE IF EXISTS {staging_table}")
            conn.commit()
            raise
        return len(ref_df)


def refresh_dashboard_mart() -> int:
    init_db()
    with get_conn() as conn:
        mart_df = pd.read_sql_query(
            f"""
            SELECT
                d.detail_key,
                CAST(CAST(d."结算细单ID" AS INTEGER) AS TEXT) AS "结算细单ID",
                d.业务日期,
                d.年月,
                d.客户,
                d.业务员,
                d."业务部门" AS 原业务部门,
                d."河南业务单元" AS "河南业务单元",
                d.产品名称,
                d.规格,
                d.生产厂家,
                d."客户分类（终端）" AS 客户分类终端,
                d."客户分类（性质）" AS 客户分类性质,
                d.客户类型,
                d.集采类型,
                d.基本单位数量,
                COALESCE(d."价额", d."实际含税金额") AS 实际含税金额,
                d."实际含税金额" AS 含税销售额,
                COALESCE(d."价额", d."实际无税金额", d."实际含税金额") AS 实际无税金额,
                d."实际无税毛利" AS 原实际无税毛利,
                r."毛利（底价无税）" AS 参考毛利,
                r."毛利率（底价无税）" AS 参考毛利率,
                d.累计收款金额,
                d.未收款金额,
                d.回款周期,
                d.source_file
            FROM {DETAIL_TABLE} d
            LEFT JOIN {REFERENCE_TABLE} r
                ON CAST(CAST(d."结算细单ID" AS INTEGER) AS TEXT) = r."结算细单ID"
            WHERE d.is_operational_sale = 1
            """,
            conn,
        )
        if mart_df.empty:
            conn.execute(f"DELETE FROM {MART_DASHBOARD_TABLE}")
            conn.commit()
            return 0

        mart_df = apply_business_dimensions(
            mart_df.rename(columns={"原业务部门": "业务部门"})
        )
        mart_df["实际无税毛利"] = mart_df["参考毛利"].where(mart_df["参考毛利"].notna(), mart_df["原实际无税毛利"])
        computed_rate = mart_df["实际无税毛利"] / mart_df["实际无税金额"].replace(0, pd.NA)
        mart_df["毛利率"] = mart_df["参考毛利率"].where(mart_df["参考毛利率"].notna(), computed_rate)
        mart_df = mart_df[
            [
                "detail_key",
                "结算细单ID",
                "业务日期",
                "年月",
                "客户",
                "业务员",
                "原业务部门",
                "河南业务单元",
                "业务部门",
                "业务单元",
                "产品名称",
                "规格",
                "生产厂家",
                "客户分类终端",
                "客户分类性质",
                "客户类型",
                "集采类型",
                "基本单位数量",
                "实际含税金额",
                "含税销售额",
                "实际无税金额",
                "实际无税毛利",
                "毛利率",
                "累计收款金额",
                "未收款金额",
                "回款周期",
                "source_file",
            ]
        ].copy()
        conn.execute(f"DELETE FROM {MART_DASHBOARD_TABLE}")
        mart_df.to_sql(MART_DASHBOARD_TABLE, conn, if_exists="append", index=False)
        conn.commit()
        return len(mart_df)


def list_input_files(mode: str) -> list[Path]:
    if mode == "init":
        base = HISTORY_DIR
    elif mode == "daily":
        base = DAILY_DIR
    elif mode == "rebuild":
        archive_files = sorted(
            p
            for p in ARCHIVE_DIR.rglob("*")
            if p.is_file() and p.suffix.lower() in {".xlsx", ".xls", ".csv"} and not p.name.startswith("~$")
        )
        return sorted(HISTORY_DIR.glob("*")) + sorted(DAILY_DIR.glob("*")) + archive_files
    else:
        raise ValueError(f"unsupported mode: {mode}")
    return sorted(
        p
        for p in base.glob("*")
        if p.suffix.lower() in {".xlsx", ".xls", ".csv"} and not p.name.startswith("~$")
    )


def list_reference_files() -> list[Path]:
    return sorted(
        p
        for p in REFERENCE_DIR.glob("*")
        if p.suffix.lower() in {".xlsx", ".xls", ".csv"} and not p.name.startswith("~$")
    )


def normalize_frame(
    df: pd.DataFrame,
    source_file: Path,
    source_type: str,
    batch_id: str,
    mappings: dict[str, dict[str, str]] | None = None,
) -> pd.DataFrame:
    df = df.copy()
    df["业务日期"] = pd.to_datetime(df["业务日期"], errors="coerce")
    detail_id_numeric = pd.to_numeric(df["结算细单ID"], errors="coerce")
    # 明细导入时明确过滤掉无业务日期或无结算细单ID的汇总/合计行，
    # 避免源表最后一行合计金额进入销售口径。
    df = df[df["业务日期"].notna() & detail_id_numeric.notna() & detail_id_numeric.ne(0)].copy()
    df["结算细单ID"] = detail_id_numeric.loc[df.index].astype("int64")
    for col in NUMERIC_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    for col in TEXT_FILL_COLS:
        df[col] = df[col].fillna("未填写").astype(str).str.strip()
    df = apply_master_data_rules(df, mappings or {})
    df["产品名称"] = df["通用名"].where(df["通用名"].ne("未填写"), df["商品名"])
    df["年月"] = df["业务日期"].dt.strftime("%Y-%m").fillna("未知")
    df["is_operational_sale"] = (
        (df["单据类型"] == "销售")
        & (df["产品名称"] != "虚拟商品")
        & (df["实际含税金额"] > 0)
        & (df["作废标志"] != "已作废")
    ).astype(int)
    df["source_file"] = source_file.name
    df["import_batch"] = batch_id
    df["source_type"] = source_type
    df["created_at"] = datetime.now().isoformat(timespec="seconds")
    detail_id = df["结算细单ID"].astype(int).astype(str)
    fallback = (
        df["结算单ID"].fillna(0).astype(int).astype(str)
        + "|"
        + df["业务日期"].astype(str)
        + "|"
        + df["客户"].astype(str)
        + "|"
        + df["产品名称"].astype(str)
        + "|"
        + df["实际含税金额"].round(2).astype(str)
    )
    df["detail_key"] = detail_id.where(detail_id.ne("0"), fallback)
    df["业务日期"] = df["业务日期"].dt.strftime("%Y-%m-%d %H:%M:%S")
    return df


def read_file(path: Path, source_type: str, batch_id: str, mappings: dict[str, dict[str, str]]) -> pd.DataFrame:
    if path.suffix.lower() == ".csv":
        df = pd.read_csv(path, usecols=lambda c: c in USE_COLS)
    else:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=f".*{OPENPYXL_DEFAULT_STYLE_WARNING}.*", category=UserWarning)
            df = pd.read_excel(path, usecols=USE_COLS)
    return normalize_frame(df, path, source_type, batch_id, mappings=mappings)


def delete_detail_rows(conn: sqlite3.Connection, detail_keys: list[str]) -> None:
    if not detail_keys:
        return
    chunk_size = 500
    for i in range(0, len(detail_keys), chunk_size):
        chunk = detail_keys[i:i + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        conn.execute(f"DELETE FROM {DETAIL_TABLE} WHERE detail_key IN ({placeholders})", chunk)


def import_files(files: list[Path], run_mode: str, source_type: str) -> ImportResult:
    init_db()
    refresh_reference_table()
    batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    mappings = load_master_data_rules()
    if not files:
        result = ImportResult(batch_id=batch_id, source_type=source_type, file_count=0, row_count=0, inserted_count=0)
        record_import_log(result, run_mode)
        return result

    frames = [read_file(path, source_type, batch_id, mappings) for path in files]
    all_rows = pd.concat(frames, ignore_index=True)
    all_rows = all_rows.drop_duplicates(subset=["detail_key"], keep="last").copy()
    row_count = len(all_rows)

    with get_conn() as conn:
        if run_mode == "daily":
            # 日增文件允许同键覆盖，确保修正版销售明细能以最新文件为准。
            detail_keys = all_rows["detail_key"].tolist()
            delete_detail_rows(conn, detail_keys)
            insert_df = all_rows
            inserted_count = len(insert_df)
            if inserted_count:
                insert_df.to_sql(DETAIL_TABLE, conn, if_exists="append", index=False)
        else:
            existing = pd.read_sql_query(f"SELECT detail_key FROM {DETAIL_TABLE}", conn)
            existing_keys = set(existing["detail_key"]) if not existing.empty else set()
            insert_df = all_rows.loc[~all_rows["detail_key"].isin(existing_keys)].copy()
            inserted_count = len(insert_df)
            if inserted_count:
                insert_df.to_sql(DETAIL_TABLE, conn, if_exists="append", index=False)
        conn.commit()

    result = ImportResult(
        batch_id=batch_id,
        source_type=source_type,
        file_count=len(files),
        row_count=row_count,
        inserted_count=inserted_count,
    )
    refresh_dashboard_mart()
    record_import_log(result, run_mode)
    if run_mode == "daily" and files:
        archive_daily_files(files, batch_id)
    return result


def record_import_log(result: ImportResult, run_mode: str) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    row = pd.DataFrame(
        [
            {
                "batch_id": result.batch_id,
                "run_mode": run_mode,
                "source_type": result.source_type,
                "file_count": result.file_count,
                "row_count": result.row_count,
                "inserted_count": result.inserted_count,
                "created_at": now,
            }
        ]
    )
    with get_conn() as conn:
        row.to_sql(IMPORT_LOG_TABLE, conn, if_exists="append", index=False)
        conn.commit()
        log_df = pd.read_sql_query(f"SELECT * FROM {IMPORT_LOG_TABLE} ORDER BY created_at DESC", conn)
    log_df.to_csv(UPDATE_LOG_CSV, index=False)


def archive_daily_files(files: list[Path], batch_id: str) -> None:
    target_dir = ARCHIVE_DIR / batch_id
    target_dir.mkdir(parents=True, exist_ok=True)
    for path in files:
        shutil.move(str(path), str(target_dir / path.name))


def query_table(sql: str) -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql_query(sql, conn)


def build_analysis_tables() -> dict[str, pd.DataFrame]:
    sales = query_table(
        f"""
        SELECT
            d.*,
            COALESCE(d."价额", d."实际含税金额") AS 统计销售额,
            COALESCE(r."毛利（底价无税）", d."实际无税毛利") AS 统计毛利,
            COALESCE(
                r."毛利率（底价无税）",
                COALESCE(r."毛利（底价无税）", d."实际无税毛利") / NULLIF(COALESCE(d."价额", d."实际无税金额", d."实际含税金额"), 0)
            ) AS 统计毛利率
        FROM {DETAIL_TABLE} d
        LEFT JOIN {REFERENCE_TABLE} r
            ON CAST(d."结算细单ID" AS INTEGER) = CAST(r."结算细单ID" AS INTEGER)
        WHERE d.is_operational_sale = 1
        """
    )
    if sales.empty:
        empty = pd.DataFrame()
        return {
            "经营总览": empty,
            "月度汇总": empty,
            "客户Top20": empty,
            "产品Top20": empty,
            "业务员汇总": empty,
            "未收款Top20": empty,
            "低毛利预警": empty,
        }

    sales["实际含税金额"] = pd.to_numeric(sales["实际含税金额"], errors="coerce").fillna(0)
    sales["实际无税金额"] = pd.to_numeric(sales["实际无税金额"], errors="coerce").fillna(0)
    sales["实际无税毛利"] = pd.to_numeric(sales["实际无税毛利"], errors="coerce").fillna(0)
    sales["统计销售额"] = pd.to_numeric(sales["统计销售额"], errors="coerce").fillna(0)
    sales["统计毛利"] = pd.to_numeric(sales["统计毛利"], errors="coerce").fillna(0)
    sales["统计毛利率"] = pd.to_numeric(sales["统计毛利率"], errors="coerce")
    sales["基本单位数量"] = pd.to_numeric(sales["基本单位数量"], errors="coerce").fillna(0)
    sales["未收款金额"] = pd.to_numeric(sales["未收款金额"], errors="coerce").fillna(0)
    sales["回款周期"] = pd.to_numeric(sales["回款周期"], errors="coerce").fillna(0)
    sales = apply_business_dimensions(sales)

    overview = pd.DataFrame(
        [
            {
                "销售额": sales["统计销售额"].sum(),
                "无税销售额": sales["实际无税金额"].sum(),
                "无税毛利": sales["统计毛利"].sum(),
                "毛利率": sales["统计毛利"].sum() / sales["统计销售额"].sum() if sales["统计销售额"].sum() else 0,
                "未收款总额": sales["未收款金额"].sum(),
                "客户数": sales["客户"].nunique(),
                "产品数": sales["产品名称"].nunique(),
                "业务员数": sales["业务员"].nunique(),
                "最近更新": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        ]
    )

    monthly = (
        sales.groupby("年月")
        .agg(
            销售额=("统计销售额", "sum"),
            无税销售额=("实际无税金额", "sum"),
            无税毛利=("统计毛利", "sum"),
            未收款金额=("未收款金额", "sum"),
            订单行数=("detail_key", "count"),
            客户数=("客户", "nunique"),
        )
        .reset_index()
        .sort_values("年月")
    )
    monthly["毛利率"] = monthly["无税毛利"] / monthly["无税销售额"].replace(0, pd.NA)

    customer = (
        sales.groupby("客户")
        .agg(
            销售额=("统计销售额", "sum"),
            无税毛利=("统计毛利", "sum"),
            未收款金额=("未收款金额", "sum"),
            订单行数=("detail_key", "count"),
            业务员数=("业务员", "nunique"),
        )
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(20)
    )
    customer["毛利率"] = customer["无税毛利"] / customer["销售额"].replace(0, pd.NA)

    product = (
        sales.groupby(["产品名称", "规格", "生产厂家"])
        .agg(
            销售额=("统计销售额", "sum"),
            无税毛利=("统计毛利", "sum"),
            销量=("基本单位数量", "sum"),
            客户数=("客户", "nunique"),
        )
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(20)
    )
    product["毛利率"] = product["无税毛利"] / product["销售额"].replace(0, pd.NA)

    salesperson = (
        sales.groupby(["业务员", "业务部门"])
        .agg(
            销售额=("统计销售额", "sum"),
            无税毛利=("统计毛利", "sum"),
            客户数=("客户", "nunique"),
            产品数=("产品名称", "nunique"),
            未收款金额=("未收款金额", "sum"),
        )
        .reset_index()
        .sort_values("销售额", ascending=False)
    )
    salesperson["毛利率"] = salesperson["无税毛利"] / salesperson["销售额"].replace(0, pd.NA)

    receivable = (
        sales[sales["未收款金额"] > 0]
        .groupby("客户")
        .agg(
            未收款金额=("未收款金额", "sum"),
            销售额=("统计销售额", "sum"),
            平均回款周期=("回款周期", "mean"),
        )
        .reset_index()
        .sort_values("未收款金额", ascending=False)
        .head(20)
    )

    low_margin = sales[sales["统计销售额"] > 0].copy()
    low_margin["毛利率"] = low_margin["统计毛利率"].fillna(low_margin["统计毛利"] / low_margin["统计销售额"].replace(0, pd.NA))
    low_margin = low_margin.loc[low_margin["毛利率"] < 0.02, [
        "业务日期",
        "客户",
        "业务员",
        "产品名称",
        "规格",
        "统计销售额",
        "实际无税金额",
        "统计毛利",
        "毛利率",
        "未收款金额",
    ]].rename(columns={"统计销售额": "实际含税金额", "统计毛利": "实际无税毛利"}).sort_values("毛利率").head(100)

    return {
        "经营总览": overview,
        "月度汇总": monthly,
        "客户Top20": customer,
        "产品Top20": product,
        "业务员汇总": salesperson,
        "未收款Top20": receivable,
        "低毛利预警": low_margin,
    }


def export_analysis(tables: dict[str, pd.DataFrame]) -> None:
    with pd.ExcelWriter(ANALYSIS_XLSX, engine="openpyxl") as writer:
        for sheet_name, df in tables.items():
            df.to_excel(writer, index=False, sheet_name=sheet_name[:31])
    write_summary(tables)
    write_dashboard(tables)


def _fmt_money(value: float) -> str:
    if pd.isna(value):
        return "-"
    return f"{value:,.2f}"


def _fmt_pct(value: float) -> str:
    if pd.isna(value):
        return "-"
    return f"{value:.2%}"


def write_summary(tables: dict[str, pd.DataFrame]) -> None:
    overview = tables["经营总览"]
    monthly = tables["月度汇总"]
    customer = tables["客户Top20"]
    receivable = tables["未收款Top20"]
    product = tables["产品Top20"]
    lines = ["# 销售分析系统日报", ""]
    if overview.empty:
        lines.append("暂无可分析的销售数据。")
    else:
        row = overview.iloc[0]
        lines.extend(
            [
                "## 总览",
                f"- 销售金额（价额）: {_fmt_money(row['销售额'])}",
                f"- 毛利（底价无税）: {_fmt_money(row['无税毛利'])}",
                f"- 毛利率（底价无税）: {_fmt_pct(row['毛利率'])}",
                f"- 未收款总额: {_fmt_money(row['未收款总额'])}",
                f"- 客户数 / 产品数 / 业务员数: {int(row['客户数'])} / {int(row['产品数'])} / {int(row['业务员数'])}",
                "",
            ]
        )
        if not monthly.empty:
            top_month = monthly.sort_values("销售额", ascending=False).iloc[0]
            lines.extend(
                [
                    "## 月度观察",
                    f"- 销售金额最高月份: {top_month['年月']}，销售金额 {_fmt_money(top_month['销售额'])}，毛利率 {_fmt_pct(top_month['毛利率'])}",
                    "",
                ]
            )
        if not customer.empty:
            top_customer = customer.iloc[0]
            lines.extend(
                [
                    "## 客户观察",
                    f"- 第一大客户: {top_customer['客户']}，销售金额 {_fmt_money(top_customer['销售额'])}，未收款 {_fmt_money(top_customer['未收款金额'])}",
                    "",
                ]
            )
        if not product.empty:
            top_product = product.iloc[0]
            lines.extend(
                [
                    "## 产品观察",
                    f"- 第一大产品: {top_product['产品名称']} {top_product['规格']}，销售金额 {_fmt_money(top_product['销售额'])}",
                    "",
                ]
            )
        if not receivable.empty:
            top_recv = receivable.iloc[0]
            lines.extend(
                [
                    "## 回款风险",
                    f"- 未收款最高客户: {top_recv['客户']}，未收款金额 {_fmt_money(top_recv['未收款金额'])}",
                    "",
                ]
            )
    SUMMARY_MD.write_text("\n".join(lines), encoding="utf-8")


def _bar_svg(items: pd.DataFrame, label_col: str, value_col: str, color: str) -> str:
    if items.empty:
        return "<p>暂无数据</p>"
    width = 560
    bar_h = 26
    max_value = max(items[value_col].tolist()) or 1
    height = len(items) * 40 + 12
    parts = [f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">']
    y = 10
    for _, row in items.iterrows():
        label = str(row[label_col])[:18]
        value = float(row[value_col])
        bar_w = 250 * value / max_value
        parts.append(f'<text x="0" y="{y + 17}" fill="#102a43" font-size="13">{label}</text>')
        parts.append(f'<rect x="200" y="{y}" width="250" height="{bar_h}" rx="8" fill="#e6edf5"/>')
        parts.append(f'<rect x="200" y="{y}" width="{bar_w:.1f}" height="{bar_h}" rx="8" fill="{color}"/>')
        parts.append(f'<text x="462" y="{y + 17}" fill="#334e68" font-size="12">{_fmt_money(value)}</text>')
        y += 40
    parts.append("</svg>")
    return "".join(parts)


def _line_svg(monthly: pd.DataFrame) -> str:
    if monthly.empty:
        return "<p>暂无数据</p>"
    width, height = 800, 270
    left, top, chart_w, chart_h = 54, 26, 650, 180
    sales_vals = monthly["销售额"].tolist()
    rate_vals = monthly["毛利率"].fillna(0).tolist()
    max_sales = max(sales_vals) or 1
    max_rate = max(rate_vals) or 1
    sales_points, rate_points = [], []
    for idx, (_, row) in enumerate(monthly.iterrows()):
        x = left + chart_w * (idx / max(len(monthly) - 1, 1))
        sales_y = top + chart_h - chart_h * float(row["销售额"]) / max_sales
        rate_y = top + chart_h - chart_h * float(row["毛利率"] or 0) / max_rate if max_rate else top + chart_h
        sales_points.append((x, sales_y, row["年月"], row["销售额"]))
        rate_points.append((x, rate_y, row["毛利率"]))
    parts = [f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">']
    for i in range(5):
        y = top + i * chart_h / 4
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + chart_w}" y2="{y:.1f}" stroke="#d9e2ec"/>')
    parts.append(
        '<polyline fill="none" stroke="#0f766e" stroke-width="4" points="' +
        " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in sales_points) +
        '"/>'
    )
    parts.append(
        '<polyline fill="none" stroke="#f97316" stroke-width="3" stroke-dasharray="6 5" points="' +
        " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in rate_points) +
        '"/>'
    )
    for x, y, label, value in sales_points:
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="#0f766e"/>')
        parts.append(f'<text x="{x:.1f}" y="{top + chart_h + 26}" text-anchor="middle" fill="#627d98" font-size="12">{label}</text>')
        parts.append(f'<text x="{x:.1f}" y="{y - 8:.1f}" text-anchor="middle" fill="#0f766e" font-size="11">{value / 10000:.0f}万</text>')
    for x, y, rate in rate_points:
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="#f97316"/>')
        parts.append(f'<text x="{x + 8:.1f}" y="{y - 6:.1f}" fill="#f97316" font-size="11">{_fmt_pct(rate)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def write_dashboard(tables: dict[str, pd.DataFrame]) -> None:
    overview = tables["经营总览"]
    monthly = tables["月度汇总"]
    customer = tables["客户Top20"].head(8)
    product = tables["产品Top20"].head(8)
    salesperson = tables["业务员汇总"].head(10)
    low_margin = tables["低毛利预警"].head(10)

    if overview.empty:
        html = "<html><body><h1>暂无可展示的销售数据</h1></body></html>"
        DASHBOARD_HTML.write_text(html, encoding="utf-8")
        return

    row = overview.iloc[0]
    cards = {
        "销售金额（价额）": _fmt_money(row["销售额"]),
        "毛利（底价无税）": _fmt_money(row["无税毛利"]),
        "毛利率（底价无税）": _fmt_pct(row["毛利率"]),
        "未收款": _fmt_money(row["未收款总额"]),
        "客户数": int(row["客户数"]),
        "产品数": int(row["产品数"]),
    }
    customer_svg = _bar_svg(customer, "客户", "销售额", "#2563eb")
    product_svg = _bar_svg(product, "产品名称", "销售额", "#7c3aed")
    salesperson_rows = "".join(
        f"<tr><td>{r['业务员']}</td><td>{r['业务部门']}</td><td>{_fmt_money(r['销售额'])}</td><td>{_fmt_pct(r['毛利率'])}</td></tr>"
        for _, r in salesperson.iterrows()
    )
    low_margin_rows = "".join(
        f"<tr><td>{str(r['业务日期'])[:10]}</td><td>{r['客户']}</td><td>{r['产品名称']}</td><td>{_fmt_pct(r['毛利率'])}</td></tr>"
        for _, r in low_margin.iterrows()
    )
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>销售分析看板</title>
  <style>
    :root {{
      --bg: #f4f7fb; --panel: #fff; --ink: #102a43; --muted: #627d98; --line: #d9e2ec;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: var(--bg); color: var(--ink); }}
    .wrap {{ max-width: 1380px; margin: 0 auto; padding: 28px; }}
    .hero {{ display:flex; justify-content:space-between; gap:16px; align-items:flex-end; margin-bottom:18px; }}
    h1 {{ margin: 0; font-size: 34px; }}
    .sub {{ color: var(--muted); margin-top: 8px; }}
    .tag {{ background:#e6fffb; color:#0f766e; padding:10px 14px; border-radius:999px; font-size:13px; font-weight:700; }}
    .cards {{ display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:14px; margin-bottom:18px; }}
    .card,.panel {{ background:var(--panel); border:1px solid rgba(16,42,67,.08); border-radius:18px; box-shadow:0 12px 30px rgba(16,42,67,.06); }}
    .card {{ padding:18px; }}
    .k {{ color:var(--muted); font-size:13px; margin-bottom:10px; }}
    .v {{ font-size:28px; font-weight:800; }}
    .grid {{ display:grid; grid-template-columns:1.35fr 1fr; gap:18px; margin-bottom:18px; }}
    .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; margin-bottom:18px; }}
    .panel {{ padding:18px 20px; }}
    .panel h2 {{ margin:0 0 12px; font-size:18px; }}
    table {{ width:100%; border-collapse:collapse; font-size:13px; }}
    th,td {{ text-align:left; padding:10px 0; border-bottom:1px solid var(--line); }}
    th {{ color:var(--muted); font-weight:600; }}
    .note {{ margin-top:14px; padding:14px 16px; background:#f8fafc; border-radius:14px; color:var(--muted); line-height:1.5; }}
    @media (max-width:1100px) {{ .cards,.grid,.grid2 {{ grid-template-columns:1fr; }} }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div>
        <h1>销售分析看板</h1>
        <div class="sub">本地历史底座 + 每日增量导入自动更新</div>
      </div>
      <div class="tag">最近更新: {row['最近更新']}</div>
    </div>

    <div class="cards">
      {''.join(f'<div class="card"><div class="k">{k}</div><div class="v">{v}</div></div>' for k, v in cards.items())}
    </div>

    <div class="grid">
      <div class="panel">
        <h2>月度销售金额（价额）与毛利率</h2>
        {_line_svg(monthly)}
      </div>
      <div class="panel">
        <h2>业务员销售汇总</h2>
        <table>
          <tr><th>业务员</th><th>部门</th><th>销售金额</th><th>毛利率</th></tr>
          {salesperson_rows}
        </table>
      </div>
    </div>

    <div class="grid2">
      <div class="panel">
        <h2>客户销售金额 Top8</h2>
        {customer_svg}
      </div>
      <div class="panel">
        <h2>产品销售金额 Top8</h2>
        {product_svg}
      </div>
    </div>

    <div class="grid">
      <div class="panel">
        <h2>低毛利预警 Top10</h2>
        <table>
          <tr><th>日期</th><th>客户</th><th>产品</th><th>毛利率</th></tr>
          {low_margin_rows}
        </table>
      </div>
      <div class="panel">
        <h2>说明</h2>
        <div class="note">
          本看板当前口径为：销售金额按价额，毛利与毛利率按底价无税口径；默认排除折扣、虚拟商品和作废记录。
          每天把新 Excel 放入 <code>raw/daily</code> 后运行更新脚本，即可自动刷新数据库、分析表和看板。
        </div>
      </div>
    </div>
  </div>
</body>
</html>"""
    DASHBOARD_HTML.write_text(html, encoding="utf-8")


def rebuild_all() -> ImportResult:
    init_db()
    with get_conn() as conn:
        conn.execute(f"DELETE FROM {DETAIL_TABLE}")
        conn.execute(f"DELETE FROM {IMPORT_LOG_TABLE}")
        conn.execute(f"DELETE FROM {MART_DASHBOARD_TABLE}")
        conn.commit()
    files = list_input_files("rebuild")
    return import_files(files, run_mode="rebuild", source_type="history+daily")
