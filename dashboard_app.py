from __future__ import annotations

import sqlite3
import sys
import math
from datetime import date
from io import BytesIO
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sales_system.config import DB_PATH, DETAIL_TABLE, MART_DASHBOARD_TABLE, SUMMARY_MD, TARGET_DIR  # noqa: E402
from sales_system.pipeline import refresh_dashboard_mart  # noqa: E402
from sales_system.storage import migrate_legacy_outputs  # noqa: E402


st.set_page_config(page_title="销售分析看板", page_icon=":bar_chart:", layout="wide", initial_sidebar_state="expanded")

CUSTOM_CSS = """
<style>
  .main > div {
    padding-top: 1rem;
  }
  .block-container {
    max-width: 1560px;
    padding-left: 2rem;
    padding-right: 2rem;
  }
  [data-testid="stSidebar"] {
    min-width: 255px;
    max-width: 255px;
  }
  .stMetric {
    background: linear-gradient(180deg, #fff8ee 0%, #fff1dc 100%);
    border: 1px solid rgba(180, 83, 9, 0.12);
    border-radius: 20px;
    padding: 16px 18px;
    box-shadow: 0 12px 28px rgba(120, 53, 15, 0.10);
    min-height: 132px;
  }
  div[data-testid="column"]:nth-of-type(1) [data-testid="stMetric"] {
    background: linear-gradient(180deg, #fff7ed 0%, #ffedd5 100%);
    border-color: rgba(234, 88, 12, 0.18);
  }
  div[data-testid="column"]:nth-of-type(2) [data-testid="stMetric"] {
    background: linear-gradient(180deg, #eff6ff 0%, #dbeafe 100%);
    border-color: rgba(37, 99, 235, 0.18);
  }
  div[data-testid="column"]:nth-of-type(3) [data-testid="stMetric"] {
    background: linear-gradient(180deg, #f0fdf4 0%, #dcfce7 100%);
    border-color: rgba(22, 163, 74, 0.18);
  }
  div[data-testid="column"]:nth-of-type(4) [data-testid="stMetric"] {
    background: linear-gradient(180deg, #fdf4ff 0%, #f5d0fe 100%);
    border-color: rgba(192, 38, 211, 0.18);
  }
  div[data-testid="column"]:nth-of-type(5) [data-testid="stMetric"] {
    background: linear-gradient(180deg, #fef2f2 0%, #fee2e2 100%);
    border-color: rgba(220, 38, 38, 0.18);
  }
  div[data-testid="column"]:nth-of-type(6) [data-testid="stMetric"] {
    background: linear-gradient(180deg, #f8fafc 0%, #e2e8f0 100%);
    border-color: rgba(71, 85, 105, 0.18);
  }
  [data-testid="stMetric"] label,
  [data-testid="stMetric"] [data-testid="stMetricLabel"] {
    color: #627d98 !important;
    font-size: 1.05rem !important;
    line-height: 1.35 !important;
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
  }
  [data-testid="stMetric"] [data-testid="stMetricValue"] {
    color: #102a43 !important;
    font-size: clamp(1.55rem, 1.8vw, 2.25rem) !important;
    line-height: 1.2 !important;
    white-space: normal !important;
    overflow: visible !important;
    text-overflow: clip !important;
    word-break: normal !important;
    overflow-wrap: anywhere !important;
  }
  [data-testid="stMetric"] [data-testid="stMetricDelta"] {
    color: #0f766e !important;
  }
  .block-title {
    font-size: 1.35rem;
    font-weight: 700;
    color: #102a43;
    margin: 0.25rem 0 0.75rem 0;
  }
  .section-note {
    color: #627d98;
    font-size: 0.95rem;
    margin-bottom: 0.75rem;
  }
  .leader-card {
    background: linear-gradient(135deg, #0f766e 0%, #164e63 100%);
    color: white;
    border-radius: 22px;
    padding: 20px 22px;
    box-shadow: 0 16px 36px rgba(15, 118, 110, 0.18);
    margin-bottom: 1rem;
  }
  .leader-card h3 {
    margin: 0 0 8px 0;
    font-size: 1.2rem;
  }
  .leader-card p {
    margin: 0;
    line-height: 1.5;
    color: rgba(255,255,255,.9);
  }
</style>
"""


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
    raw_department = df["原业务部门"].apply(_clean_dim_value) if "原业务部门" in df.columns else pd.Series("", index=df.index)
    unit = df["河南业务单元"].apply(_clean_dim_value) if "河南业务单元" in df.columns else pd.Series("", index=df.index)
    merged_department = unit.map(DEPARTMENT_UNIT_MAP)
    merged_department = merged_department.fillna("")
    merged_department = merged_department.where(merged_department.ne(""), raw_department)
    fallback_unit = unit.where(unit.ne(""), raw_department)
    df["原业务部门"] = raw_department
    df["业务单元"] = fallback_unit
    df["业务部门"] = merged_department
    return df


def _sanitize_selection(options: list[str], selected: list[str] | None) -> list[str]:
    if not selected:
        return []
    option_set = set(options)
    return [item for item in selected if item in option_set]


@st.cache_data(ttl=300)
def load_sales(db_signature: float | None) -> pd.DataFrame:
    migrate_legacy_outputs()
    if not DB_PATH.exists():
        return pd.DataFrame()
    db_uri = f"file:{DB_PATH}?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True)
    try:
        df = pd.read_sql_query(
            f"""
            SELECT
                detail_key, "结算细单ID", 业务日期, 年月, 客户, 业务员,
                原业务部门, "河南业务单元", 业务部门, 业务单元,
                产品名称, 规格, 生产厂家,
                客户分类终端, 客户分类性质,
                客户类型, 集采类型, 基本单位数量,
                实际含税金额, 含税销售额, 实际无税金额, 实际无税毛利, 毛利率,
                累计收款金额, 未收款金额, 回款周期, source_file
            FROM {MART_DASHBOARD_TABLE}
            """,
            conn,
        )
    finally:
        conn.close()
    if df.empty:
        return df
    df["业务日期"] = pd.to_datetime(df["业务日期"], errors="coerce")
    for col in ["基本单位数量", "实际含税金额", "含税销售额", "实际无税金额", "实际无税毛利", "毛利率", "累计收款金额", "未收款金额", "回款周期"]:
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    iso = df["业务日期"].dt.isocalendar()
    df["年份"] = df["业务日期"].dt.year
    df["季度"] = df["业务日期"].dt.year.astype(str) + "-Q" + df["业务日期"].dt.quarter.astype(str)
    df["周序"] = iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
    df["日期"] = df["业务日期"].dt.strftime("%Y-%m-%d")
    return df


@st.cache_data(ttl=120)
def load_targets() -> pd.DataFrame:
    if not TARGET_DIR.exists():
        return pd.DataFrame()
    files = sorted(
        p
        for p in TARGET_DIR.glob("*")
        if p.suffix.lower() in {".xlsx", ".xls", ".csv"} and not p.name.startswith("~$")
    )
    if not files:
        return pd.DataFrame()
    required_cols = [
        "目标周期",
        "周期值",
        "目标对象类型",
        "目标对象名称",
        "销售金额目标",
        "毛利目标",
        "回款目标",
    ]
    frames: list[pd.DataFrame] = []
    for path in files:
        if path.suffix.lower() == ".csv":
            df = pd.read_csv(path)
        else:
            df = pd.read_excel(path)
        missing = [col for col in required_cols if col not in df.columns]
        if missing:
            continue
        df = df.copy()
        if "启用" in df.columns:
            enabled_values = {"1", "true", "yes", "y", "是"}
            df = df[df["启用"].astype(str).str.strip().str.lower().isin(enabled_values)]
        for col in ["目标周期", "周期值", "目标对象类型", "目标对象名称"]:
            df[col] = df[col].fillna("").astype(str).str.strip()
        for col in ["销售金额目标", "毛利目标", "回款目标"]:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
        df["source_file"] = path.name
        frames.append(df)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


@st.cache_data(ttl=120)
def load_latest_import(db_signature: float | None) -> pd.DataFrame:
    migrate_legacy_outputs()
    if not DB_PATH.exists():
        return pd.DataFrame()
    db_uri = f"file:{DB_PATH}?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True)
    try:
        df = pd.read_sql_query(
            """
            SELECT batch_id, run_mode, source_type, file_count, row_count, inserted_count, created_at
            FROM import_log
            ORDER BY created_at DESC
            LIMIT 1
            """,
            conn,
        )
    finally:
        conn.close()
    return df


def fmt_money(value: float) -> str:
    if pd.isna(value):
        return "-"
    return f"{value:,.2f} 元"


def fmt_pct(value: float) -> str:
    if pd.isna(value):
        return "-"
    return f"{value:.2%}"


def _format_period_delta(delta: float, base: float, kind: str = "money") -> str:
    if pd.isna(delta):
        return "-"
    if kind == "money":
        amount_text = f"{delta:+,.2f} 元"
    elif kind == "pct":
        amount_text = f"{delta:+.2%}"
    else:
        amount_text = f"{delta:+,.2f}"

    if pd.isna(base) or base == 0:
        return amount_text

    relative = delta / base
    return f"{amount_text}（{relative:+.2%}）"


def ensure_time_grain_columns(df: pd.DataFrame) -> pd.DataFrame:
    result = df.copy()
    if "业务日期" in result.columns:
        result["业务日期"] = pd.to_datetime(result["业务日期"], errors="coerce")
    if "季度" not in result.columns:
        result["季度"] = result["业务日期"].dt.year.astype("Int64").astype(str) + "-Q" + result["业务日期"].dt.quarter.astype("Int64").astype(str)
    if "年月" not in result.columns:
        result["年月"] = result["业务日期"].dt.strftime("%Y-%m")
    if "周序" not in result.columns:
        iso = result["业务日期"].dt.isocalendar()
        result["周序"] = iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
    if "日期" not in result.columns:
        result["日期"] = result["业务日期"].dt.strftime("%Y-%m-%d")
    return result


def get_db_signature() -> float | None:
    migrate_legacy_outputs()
    if not DB_PATH.exists():
        return None
    return DB_PATH.stat().st_mtime


def has_operational_detail_rows() -> bool:
    migrate_legacy_outputs()
    if not DB_PATH.exists():
        return False
    db_uri = f"file:{DB_PATH}?mode=ro"
    conn = sqlite3.connect(db_uri, uri=True)
    try:
        row = conn.execute(
            f"SELECT COUNT(*) FROM {DETAIL_TABLE} WHERE is_operational_sale = 1"
        ).fetchone()
        return bool(row and row[0])
    finally:
        conn.close()


def fmt_axis_value(value: float) -> str:
    if pd.isna(value):
        return "-"
    abs_value = abs(value)
    if abs_value >= 1e8:
        return f"{value / 1e8:.1f}亿"
    if abs_value >= 1e4:
        return f"{value / 1e4:.0f}万"
    if abs_value >= 1e3:
        return f"{value / 1e3:.0f}千"
    return f"{value:.0f}"


def _build_axis_ticks(values: list[float]) -> tuple[list[float], list[str]] | None:
    clean: list[float] = []
    for value in values:
        if pd.isna(value):
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(numeric):
            clean.append(numeric)
    if not clean:
        return None
    min_v = min(clean)
    max_v = max(clean)
    if max(abs(min_v), abs(max_v)) < 1000:
        return None
    if min_v >= 0:
        start, end = 0.0, max_v
    else:
        bound = max(abs(min_v), abs(max_v))
        start, end = -bound, bound
    if start == end:
        ticks = [start]
    else:
        step = (end - start) / 4
        ticks = [start + step * i for i in range(5)]
    return ticks, [fmt_axis_value(tick) for tick in ticks]


def apply_chinese_number_axes(fig) -> None:
    axis_values: dict[str, list[float]] = {"x": [], "y": [], "y2": []}
    for trace in fig.data:
        xaxis_ref = getattr(trace, "xaxis", None) or "x"
        yaxis_ref = getattr(trace, "yaxis", None) or "y"
        x_values = getattr(trace, "x", None)
        y_values = getattr(trace, "y", None)
        if x_values is not None:
            axis_values["x"].extend(list(x_values))
        target_y = "y2" if yaxis_ref == "y2" else "y"
        if y_values is not None:
            axis_values[target_y].extend(list(y_values))

    for axis_name, values in axis_values.items():
        axis_layout_name = {"x": "xaxis", "y": "yaxis", "y2": "yaxis2"}[axis_name]
        axis_obj = getattr(fig.layout, axis_layout_name, None)
        if axis_obj and getattr(axis_obj, "tickformat", None) and "%" in str(axis_obj.tickformat):
            continue
        ticks = _build_axis_ticks(values)
        if not ticks:
            continue
        tickvals, ticktext = ticks
        update = {
            axis_layout_name: dict(
                tickmode="array",
                tickvals=tickvals,
                ticktext=ticktext,
            )
        }
        fig.update_layout(**update)


def show_plotly(fig) -> None:
    apply_chinese_number_axes(fig)
    st.plotly_chart(fig, use_container_width=True)


def render_chart_download(fig, filename: str, key: str) -> None:
    try:
        export_fig = go.Figure(fig)
        export_fig.update_layout(
            template="plotly_white",
            paper_bgcolor="white",
            plot_bgcolor="white",
            font=dict(color="#102a43"),
            colorway=["#0f766e", "#2563eb", "#7c3aed", "#f97316", "#dc2626"],
        )
        image_bytes = export_fig.to_image(format="png", scale=2)
        st.download_button(
            "下载图表 PNG",
            data=image_bytes,
            file_name=filename,
            mime="image/png",
            key=key,
            use_container_width=True,
        )
    except Exception as exc:
        st.caption(f"图表截图导出暂不可用：{exc}")


def build_filters(df: pd.DataFrame) -> pd.DataFrame:
    st.sidebar.header("筛选条件")
    st.sidebar.caption("多选框默认留空表示“不筛选”；手动选了哪个，就只按你选中的值筛。")
    preset = st.sidebar.selectbox(
        "快捷方案",
        ["全部数据", "重点回款风险", "低毛利排查", "本月经营", "近90天"],
        index=0,
        key="sidebar_preset",
    )
    min_date = df["业务日期"].min().date()
    max_date = df["业务日期"].max().date()
    default_start, default_end = min_date, max_date
    if preset == "本月经营":
        default_start = max_date.replace(day=1)
    elif preset == "近90天":
        recent_start = max_date - pd.Timedelta(days=89)
        default_start = max(recent_start, min_date)
    date_range = st.sidebar.date_input(
        "业务日期",
        (default_start, default_end),
        min_value=min_date,
        max_value=max_date,
        key="sidebar_date_range",
    )
    if isinstance(date_range, (tuple, list)) and len(date_range) == 2:
        start_date, end_date = date_range[0], date_range[1]
    else:
        start_date, end_date = min_date, max_date

    base = df[df["业务日期"].dt.date.between(start_date, end_date)].copy()

    departments = sorted([x for x in base["业务部门"].dropna().unique().tolist() if x])
    quick_department = st.sidebar.selectbox(
        "单个业务部门快速定位",
        ["不按业务部门筛选"] + departments,
        index=0,
        key="sidebar_quick_department",
    )
    department_defaults = [quick_department] if quick_department != "不按业务部门筛选" else _sanitize_selection(departments, st.session_state.get("sidebar_departments", []))
    selected_departments = st.sidebar.multiselect(
        "业务部门",
        departments,
        default=department_defaults,
        key="sidebar_departments",
        disabled=(quick_department != "不按业务部门筛选"),
    )
    if quick_department != "不按业务部门筛选":
        base = base[base["业务部门"] == quick_department]
    elif selected_departments:
        base = base[base["业务部门"].isin(selected_departments)]

    units = sorted([x for x in base["业务单元"].dropna().unique().tolist() if x])
    quick_unit = st.sidebar.selectbox(
        "单个业务单元快速定位",
        ["不按业务单元筛选"] + units,
        index=0,
        key="sidebar_quick_unit",
    )
    unit_defaults = [quick_unit] if quick_unit != "不按业务单元筛选" else _sanitize_selection(units, st.session_state.get("sidebar_units", []))
    selected_units = st.sidebar.multiselect(
        "业务单元",
        units,
        default=unit_defaults,
        key="sidebar_units",
        disabled=(quick_unit != "不按业务单元筛选"),
    )
    if quick_unit != "不按业务单元筛选":
        base = base[base["业务单元"] == quick_unit]
    elif selected_units:
        base = base[base["业务单元"].isin(selected_units)]

    salespeople = sorted([x for x in base["业务员"].dropna().unique().tolist() if x])
    quick_salesperson = st.sidebar.selectbox(
        "单个业务员快速定位",
        ["不按业务员筛选"] + salespeople,
        index=0,
        key="sidebar_quick_salesperson",
    )
    salesperson_defaults = [quick_salesperson] if quick_salesperson != "不按业务员筛选" else _sanitize_selection(salespeople, st.session_state.get("sidebar_salespeople", []))
    selected_salespeople = st.sidebar.multiselect(
        "业务员",
        salespeople,
        default=salesperson_defaults,
        key="sidebar_salespeople",
        disabled=(quick_salesperson != "不按业务员筛选"),
    )
    if quick_salesperson != "不按业务员筛选":
        base = base[base["业务员"] == quick_salesperson]
    elif selected_salespeople:
        base = base[base["业务员"].isin(selected_salespeople)]

    # 医院选项需要联动后面的产品/厂家筛选。这里提前读取已有 widget 状态，
    # 避免用户先选产品/厂家后，医院列表仍显示全量医院。
    customer_option_base = base.copy()
    saved_quick_product = st.session_state.get("sidebar_quick_product", "不按产品筛选")
    if saved_quick_product != "不按产品筛选" and saved_quick_product in set(customer_option_base["产品名称"].dropna()):
        customer_option_base = customer_option_base[customer_option_base["产品名称"] == saved_quick_product]
    else:
        saved_products = _sanitize_selection(
            customer_option_base["产品名称"].dropna().unique().tolist(),
            st.session_state.get("sidebar_products", []),
        )
        if saved_products:
            customer_option_base = customer_option_base[customer_option_base["产品名称"].isin(saved_products)]
    saved_manufacturers = _sanitize_selection(
        customer_option_base["生产厂家"].dropna().unique().tolist(),
        st.session_state.get("sidebar_manufacturers", []),
    )
    if saved_manufacturers:
        customer_option_base = customer_option_base[customer_option_base["生产厂家"].isin(saved_manufacturers)]

    customers = sorted([x for x in customer_option_base["客户"].dropna().unique().tolist() if x])
    if st.session_state.get("sidebar_quick_customer") not in [None, "不按医院筛选"] + customers:
        st.session_state["sidebar_quick_customer"] = "不按医院筛选"
    quick_customer = st.sidebar.selectbox(
        "单家医院快速定位",
        ["不按医院筛选"] + customers,
        index=0,
        key="sidebar_quick_customer",
    )
    customer_defaults = [quick_customer] if quick_customer != "不按医院筛选" else _sanitize_selection(customers, st.session_state.get("sidebar_customers", []))
    selected_customers = st.sidebar.multiselect(
        "医院/客户",
        customers,
        default=customer_defaults,
        key="sidebar_customers",
        disabled=(quick_customer != "不按医院筛选"),
    )
    if quick_customer != "不按医院筛选":
        base = base[base["客户"] == quick_customer]
    elif selected_customers:
        base = base[base["客户"].isin(selected_customers)]

    products = sorted([x for x in base["产品名称"].dropna().unique().tolist() if x])
    quick_product = st.sidebar.selectbox(
        "单个产品快速定位",
        ["不按产品筛选"] + products,
        index=0,
        key="sidebar_quick_product",
    )
    product_defaults = [quick_product] if quick_product != "不按产品筛选" else _sanitize_selection(products, st.session_state.get("sidebar_products", []))
    selected_products = st.sidebar.multiselect(
        "产品",
        products,
        default=product_defaults,
        key="sidebar_products",
        disabled=(quick_product != "不按产品筛选"),
    )
    if quick_product != "不按产品筛选":
        base = base[base["产品名称"] == quick_product]
    elif selected_products:
        base = base[base["产品名称"].isin(selected_products)]

    manufacturers = sorted([x for x in base["生产厂家"].dropna().unique().tolist() if x])
    manufacturer_defaults = _sanitize_selection(manufacturers, st.session_state.get("sidebar_manufacturers", []))
    selected_manufacturers = st.sidebar.multiselect("生产厂家", manufacturers, default=manufacturer_defaults, key="sidebar_manufacturers")
    if selected_manufacturers:
        base = base[base["生产厂家"].isin(selected_manufacturers)]

    specs = sorted([x for x in base["规格"].dropna().unique().tolist() if x])
    spec_defaults = _sanitize_selection(specs, st.session_state.get("sidebar_specs", []))
    selected_specs = st.sidebar.multiselect("规格", specs, default=spec_defaults, key="sidebar_specs")

    customer_types = sorted([x for x in df["客户分类性质"].fillna("未填写").unique().tolist() if x])
    customer_type_defaults = _sanitize_selection(customer_types, st.session_state.get("sidebar_customer_types", []))
    selected_customer_types = st.sidebar.multiselect("客户分类（性质）", customer_types, default=customer_type_defaults, key="sidebar_customer_types")

    terminal_types = sorted([x for x in df["客户分类终端"].fillna("未填写").unique().tolist() if x])
    terminal_type_defaults = _sanitize_selection(terminal_types, st.session_state.get("sidebar_terminal_types", []))
    selected_terminal_types = st.sidebar.multiselect("客户分类（终端）", terminal_types, default=terminal_type_defaults, key="sidebar_terminal_types")

    collect_types = sorted([x for x in df["集采类型"].fillna("未填写").unique().tolist() if x])
    collect_type_defaults = _sanitize_selection(collect_types, st.session_state.get("sidebar_collect_types", []))
    selected_collect_types = st.sidebar.multiselect("集采类型", collect_types, default=collect_type_defaults, key="sidebar_collect_types")

    only_receivable_default = preset == "重点回款风险"
    only_receivable = st.sidebar.checkbox("只看有未收款", value=only_receivable_default, key="sidebar_only_receivable")
    low_margin_threshold = st.sidebar.slider(
        "低毛利阈值",
        min_value=0.0,
        max_value=10.0,
        value=2.0,
        step=0.5,
        key="sidebar_low_margin_threshold",
    ) / 100
    only_low_margin = st.sidebar.checkbox(
        f"只看低毛利(<{low_margin_threshold:.1%})",
        value=(preset == "低毛利排查"),
        key="sidebar_only_low_margin",
    )

    keyword = st.sidebar.text_input("客户/产品关键词", key="sidebar_keyword")

    filtered = base[
        base["规格"].isin(selected_specs or specs)
        & base["客户分类性质"].fillna("未填写").isin(selected_customer_types or customer_types)
        & base["客户分类终端"].fillna("未填写").isin(selected_terminal_types or terminal_types)
        & base["集采类型"].fillna("未填写").isin(selected_collect_types or collect_types)
    ].copy()
    if only_receivable:
        filtered = filtered[filtered["未收款金额"] > 0]
    if only_low_margin:
        filtered = filtered[(filtered["实际无税金额"] > 0) & ((filtered["实际无税毛利"] / filtered["实际无税金额"]) < low_margin_threshold)]
    if keyword:
        filtered = filtered[
            filtered["客户"].str.contains(keyword, case=False, na=False)
            | filtered["产品名称"].str.contains(keyword, case=False, na=False)
        ]
    focus_parts = []
    if quick_department != "不按业务部门筛选":
        focus_parts.append(quick_department)
    if quick_unit != "不按业务单元筛选":
        focus_parts.append(quick_unit)
    if quick_salesperson != "不按业务员筛选":
        focus_parts.append(quick_salesperson)
    if quick_customer != "不按医院筛选":
        focus_parts.append(quick_customer)
    if quick_product != "不按产品筛选":
        focus_parts.append(quick_product)
    focus_label = " / ".join(focus_parts) if focus_parts else f"多客户（{filtered['客户'].nunique()}家）"
    st.sidebar.caption(
        f"当前筛选结果：{len(filtered):,} 行 / {focus_label} / {filtered['产品名称'].nunique()} 个产品"
    )
    filtered.attrs["start_date"] = start_date
    filtered.attrs["end_date"] = end_date
    filtered.attrs["focus_label"] = focus_label
    filtered.attrs["selected_departments"] = [quick_department] if quick_department != "不按业务部门筛选" else selected_departments
    filtered.attrs["low_margin_threshold"] = low_margin_threshold
    filtered.attrs["preset"] = preset
    filtered.attrs["filter_state"] = {
        "selected_departments": [quick_department] if quick_department != "不按业务部门筛选" else selected_departments,
        "selected_units": [quick_unit] if quick_unit != "不按业务单元筛选" else selected_units,
        "selected_salespeople": [quick_salesperson] if quick_salesperson != "不按业务员筛选" else selected_salespeople,
        "selected_customers": [quick_customer] if quick_customer != "不按医院筛选" else selected_customers,
        "selected_products": [quick_product] if quick_product != "不按产品筛选" else selected_products,
        "selected_manufacturers": selected_manufacturers,
        "selected_specs": selected_specs,
        "selected_customer_types": selected_customer_types,
        "selected_terminal_types": selected_terminal_types,
        "selected_collect_types": selected_collect_types,
        "only_receivable": only_receivable,
        "only_low_margin": only_low_margin,
        "low_margin_threshold": low_margin_threshold,
        "keyword": keyword,
    }
    return filtered


def render_quick_views(df: pd.DataFrame) -> None:
    st.subheader("常用视图快捷入口")
    threshold = df.attrs.get("low_margin_threshold", 0.02)
    views = {
        "高销售客户": df.groupby("客户")["实际含税金额"].sum().sort_values(ascending=False).head(10).reset_index(name="销售额"),
        "高未收款客户": df.groupby("客户")["未收款金额"].sum().sort_values(ascending=False).head(10).reset_index(name="未收款金额"),
        "低毛利记录": df[(df["实际无税金额"] > 0) & ((df["实际无税毛利"] / df["实际无税金额"]) < threshold)][["业务日期", "客户", "产品名称", "实际含税金额", "实际无税毛利"]].head(20),
        "高销售产品": df.groupby("产品名称")["实际含税金额"].sum().sort_values(ascending=False).head(10).reset_index(name="销售额"),
    }
    selected_view = st.radio(
        "快捷视图",
        list(views.keys()),
        horizontal=True,
        key="quick_view_mode",
    )
    st.dataframe(views[selected_view], use_container_width=True, hide_index=True)


def section_title(title: str, note: str | None = None) -> None:
    st.markdown(f"<div class='block-title'>{title}</div>", unsafe_allow_html=True)
    if note:
        st.markdown(f"<div class='section-note'>{note}</div>", unsafe_allow_html=True)


def render_metrics(df: pd.DataFrame) -> None:
    sales = df["实际含税金额"].sum()
    gross_sales = df["含税销售额"].sum()
    margin = df["实际无税毛利"].sum()
    receivable = df["未收款金额"].sum()
    metrics = [
        ("销售金额（价额）", fmt_money(sales)),
        ("含税销售额", fmt_money(gross_sales)),
        ("毛利（底价无税）", fmt_money(margin)),
        ("毛利率（底价无税）", fmt_pct(margin / sales if sales else 0)),
        ("未收款", fmt_money(receivable)),
        ("客户 / 产品数", f"{df['客户'].nunique()} / {df['产品名称'].nunique()}"),
    ]
    first_row = st.columns(3)
    second_row = st.columns(3)
    for col, (label, value) in zip(first_row + second_row, metrics, strict=False):
        col.metric(label, value)


def render_alerts(df: pd.DataFrame) -> None:
    st.subheader("异常预警")
    sales = df["实际含税金额"].sum()
    receivable = df["未收款金额"].sum()
    receivable_ratio = receivable / sales if sales else 0
    low_margin_count = 0
    if (df["实际无税金额"] > 0).any():
        low_margin_count = int(((df["实际无税金额"] > 0) & ((df["实际无税毛利"] / df["实际无税金额"]) < df.attrs.get("low_margin_threshold", 0.02))).sum())
    negative_margin_count = int(((df["实际无税金额"] > 0) & ((df["实际无税毛利"] / df["实际无税金额"]) < 0)).sum())

    def level(value: str, state: str) -> str:
        color = {"green": "#15803d", "yellow": "#ca8a04", "red": "#dc2626"}[state]
        bg = {"green": "#f0fdf4", "yellow": "#fefce8", "red": "#fef2f2"}[state]
        return f"<div style='padding:14px 16px;border-radius:14px;background:{bg};border:1px solid {color}22'><div style='font-size:12px;color:#627d98'>{value.split('|')[0]}</div><div style='font-size:26px;font-weight:800;color:{color};margin-top:6px'>{value.split('|')[1]}</div><div style='font-size:12px;color:#334e68;margin-top:6px'>{value.split('|')[2]}</div></div>"

    recv_state = "green" if receivable_ratio < 0.2 else "yellow" if receivable_ratio < 0.4 else "red"
    low_state = "green" if low_margin_count < 20 else "yellow" if low_margin_count < 100 else "red"
    neg_state = "green" if negative_margin_count == 0 else "yellow" if negative_margin_count < 10 else "red"
    c1, c2, c3 = st.columns(3)
    c1.markdown(level(f"未收款占比|{receivable_ratio:.1%}|未收款/销售额", recv_state), unsafe_allow_html=True)
    c2.markdown(level(f"低毛利记录|{low_margin_count}|低于当前阈值", low_state), unsafe_allow_html=True)
    c3.markdown(level(f"负毛利记录|{negative_margin_count}|优先排查异常订单", neg_state), unsafe_allow_html=True)


def render_import_status() -> None:
    st.subheader("最近导入状态")
    latest = load_latest_import(get_db_signature())
    if latest.empty:
        st.info("暂无导入日志。")
        return
    row = latest.iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("最近模式", row["run_mode"])
    c2.metric("处理文件数", int(row["file_count"]))
    c3.metric("读取行数", int(row["row_count"]))
    c4.metric("新增入库行数", int(row["inserted_count"]))
    st.caption(f"最近更新时间：{row['created_at']} | 来源类型：{row['source_type']} | 批次：{row['batch_id']}")


def render_target_progress(df: pd.DataFrame) -> None:
    st.subheader("目标达成")
    targets = load_targets()
    if targets.empty:
        st.info("暂无目标数据，请在 raw/targets 中放入目标模板。")
        return

    df = df.copy()
    df["年目标周期"] = df["业务日期"].dt.year.astype(str)
    iso = df["业务日期"].dt.isocalendar()
    df["周目标周期"] = iso["year"].astype(str) + "-W" + iso["week"].astype(str).str.zfill(2)
    df["月目标周期"] = df["业务日期"].dt.strftime("%Y-%m")
    period_map = {
        "年": "年目标周期",
        "月": "月目标周期",
        "周": "周目标周期",
    }
    object_map = {
        "部门": "业务部门",
        "业务员": "业务员",
        "客户": "客户",
        "产品": "产品名称",
        "厂家": "生产厂家",
    }

    available_periods = [p for p in ["周", "月", "年"] if p in targets["目标周期"].unique().tolist()]
    if not available_periods:
        st.info("目标表中暂无可识别的目标周期。")
        return
    col1, col2 = st.columns([1, 1.2])
    with col1:
        target_period = st.selectbox("目标周期", available_periods, index=0)
    target_scope_options = [x for x in ["部门", "业务员", "客户", "产品", "厂家"] if x in targets["目标对象类型"].unique().tolist()]
    with col2:
        target_scope = st.selectbox("目标对象", target_scope_options, index=0 if target_scope_options else None)
    if not target_scope:
        st.info("目标表中暂无可识别的目标对象类型。")
        return

    target_subset = targets[(targets["目标周期"] == target_period) & (targets["目标对象类型"] == target_scope)].copy()
    if target_subset.empty:
        st.info("当前目标周期和目标对象下没有配置目标。")
        return
    cycle_values = sorted(target_subset["周期值"].unique().tolist())
    default_cycle = cycle_values[-1]
    selected_cycle = st.selectbox("目标周期值", cycle_values, index=len(cycle_values) - 1)
    target_subset = target_subset[target_subset["周期值"] == selected_cycle].copy()

    actual_col = object_map[target_scope]
    actual_subset = df[df[period_map[target_period]] == selected_cycle].copy()
    actual = (
        actual_subset.groupby(actual_col)
        .agg(
            实际销售金额=("实际含税金额", "sum"),
            实际毛利=("实际无税毛利", "sum"),
            实际回款=("累计收款金额", "sum"),
        )
        .reset_index()
        .rename(columns={actual_col: "目标对象名称"})
    )
    merged = target_subset.merge(actual, on="目标对象名称", how="left")
    for col in ["实际销售金额", "实际毛利", "实际回款"]:
        merged[col] = merged[col].fillna(0)
    merged["销售达成率"] = merged["实际销售金额"] / merged["销售金额目标"].replace(0, pd.NA)
    merged["毛利达成率"] = merged["实际毛利"] / merged["毛利目标"].replace(0, pd.NA)
    merged["回款达成率"] = merged["实际回款"] / merged["回款目标"].replace(0, pd.NA)
    merged = merged.sort_values(["销售达成率", "实际销售金额"], ascending=[False, False])

    summary = {
        "销售目标": merged["销售金额目标"].sum(),
        "实际销售": merged["实际销售金额"].sum(),
        "毛利目标": merged["毛利目标"].sum(),
        "实际毛利": merged["实际毛利"].sum(),
        "回款目标": merged["回款目标"].sum(),
        "实际回款": merged["实际回款"].sum(),
    }
    a, b, c = st.columns(3)
    a.metric("销售达成", fmt_money(summary["实际销售"]), fmt_pct(summary["实际销售"] / summary["销售目标"] - 1) if summary["销售目标"] else "—")
    b.metric("毛利达成", fmt_money(summary["实际毛利"]), fmt_pct(summary["实际毛利"] / summary["毛利目标"] - 1) if summary["毛利目标"] else "—")
    c.metric("回款达成", fmt_money(summary["实际回款"]), fmt_pct(summary["实际回款"] / summary["回款目标"] - 1) if summary["回款目标"] else "—")

    display = merged[
        [
            "目标对象名称",
            "销售金额目标",
            "实际销售金额",
            "销售达成率",
            "毛利目标",
            "实际毛利",
            "毛利达成率",
            "回款目标",
            "实际回款",
            "回款达成率",
        ]
    ].copy()
    for col in ["销售达成率", "毛利达成率", "回款达成率"]:
        display[col] = display[col].apply(lambda x: "-" if pd.isna(x) else f"{x:.1%}")
    st.dataframe(display, use_container_width=True, hide_index=True)


def compute_period_summary(df: pd.DataFrame, time_grain: str) -> pd.DataFrame:
    df = ensure_time_grain_columns(df)
    grain_col = {"按季度": "季度", "按月": "年月", "按周": "周序", "按日": "日期"}[time_grain]
    summary = (
        df.groupby(grain_col)
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"), 订单行数=("detail_key", "count"))
        .reset_index()
        .sort_values(grain_col)
    )
    summary["毛利率"] = summary["无税毛利"] / summary["销售额"].replace(0, pd.NA)
    return summary


def render_comparison_cards(summary: pd.DataFrame, time_grain: str) -> None:
    st.subheader(f"{time_grain}环比")
    if len(summary) < 2:
        st.info("当前筛选范围内不足两个周期，无法计算环比。")
        return
    grain_col = {"按季度": "季度", "按月": "年月", "按周": "周序", "按日": "日期"}[time_grain]
    current = summary.iloc[-1]
    previous = summary.iloc[-2]
    sales_delta = current["销售额"] - previous["销售额"]
    margin_delta = current["无税毛利"] - previous["无税毛利"]
    rate_delta = (current["毛利率"] or 0) - (previous["毛利率"] or 0)
    st.caption(f"环比基准：当前 {current[grain_col]} vs 上期 {previous[grain_col]}")
    c1, c2, c3 = st.columns(3)
    c1.metric("当前周期销售额", fmt_money(current["销售额"]), delta=_format_period_delta(sales_delta, previous["销售额"], kind="money"))
    c2.metric("当前周期毛利", fmt_money(current["无税毛利"]), delta=_format_period_delta(margin_delta, previous["无税毛利"], kind="money"))
    c3.metric("当前周期毛利率", fmt_pct(current["毛利率"]), delta=_format_period_delta(rate_delta, previous["毛利率"], kind="pct"))


def _apply_filter_state(
    df: pd.DataFrame,
    filter_state: dict[str, object],
    start_date: date | None = None,
    end_date: date | None = None,
) -> pd.DataFrame:
    result = ensure_time_grain_columns(df)
    if start_date and end_date:
        result = result[result["业务日期"].dt.date.between(start_date, end_date)].copy()
    if departments := filter_state.get("selected_departments"):
        result = result[result["业务部门"].isin(departments)]
    if units := filter_state.get("selected_units"):
        result = result[result["业务单元"].isin(units)]
    if salespeople := filter_state.get("selected_salespeople"):
        result = result[result["业务员"].isin(salespeople)]
    if customers := filter_state.get("selected_customers"):
        result = result[result["客户"].isin(customers)]
    if products := filter_state.get("selected_products"):
        result = result[result["产品名称"].isin(products)]
    if manufacturers := filter_state.get("selected_manufacturers"):
        result = result[result["生产厂家"].isin(manufacturers)]
    if specs := filter_state.get("selected_specs"):
        result = result[result["规格"].isin(specs)]
    if customer_types := filter_state.get("selected_customer_types"):
        result = result[result["客户分类性质"].fillna("未填写").isin(customer_types)]
    if terminal_types := filter_state.get("selected_terminal_types"):
        result = result[result["客户分类终端"].fillna("未填写").isin(terminal_types)]
    if collect_types := filter_state.get("selected_collect_types"):
        result = result[result["集采类型"].fillna("未填写").isin(collect_types)]
    if filter_state.get("only_receivable"):
        result = result[result["未收款金额"] > 0]
    if filter_state.get("only_low_margin"):
        threshold = float(filter_state.get("low_margin_threshold", 0.02))
        result = result[(result["实际无税金额"] > 0) & ((result["实际无税毛利"] / result["实际无税金额"]) < threshold)]
    if keyword := str(filter_state.get("keyword", "")).strip():
        result = result[
            result["客户"].str.contains(keyword, case=False, na=False)
            | result["产品名称"].str.contains(keyword, case=False, na=False)
        ]
    return result


def render_yoy_cards(all_df: pd.DataFrame, filtered_df: pd.DataFrame, time_grain: str) -> None:
    all_df = ensure_time_grain_columns(all_df)
    filtered_df = ensure_time_grain_columns(filtered_df)
    st.subheader("同比观察")
    filter_state = filtered_df.attrs.get("filter_state", {})
    if filtered_df.empty:
        st.info("当前筛选范围内没有数据，暂无同比。")
        return
    latest_date = filtered_df["业务日期"].max()
    scoped_all = _apply_filter_state(all_df, filter_state)
    if scoped_all.empty:
        st.info("当前筛选条件下没有可用于同比的历史数据。")
        return

    if time_grain == "按季度":
        current_quarter = int(latest_date.quarter)
        current_year = int(latest_date.year)
        prev_year = current_year - 1
        current_label = f"{current_year}-Q{current_quarter}"
        prev_label = f"{prev_year}-Q{current_quarter}"
        current_df = filtered_df[filtered_df["季度"] == current_label]
        prev_df = scoped_all[scoped_all["季度"] == prev_label]
    elif time_grain == "按月":
        current_label = latest_date.strftime("%Y-%m")
        prev_label = (latest_date - pd.DateOffset(years=1)).strftime("%Y-%m")
        current_df = filtered_df[filtered_df["年月"] == current_label]
        prev_df = scoped_all[scoped_all["年月"] == prev_label]
    elif time_grain == "按周":
        current_label = latest_date.isocalendar()
        prev_anchor = latest_date - pd.DateOffset(years=1)
        prev_label = prev_anchor.isocalendar()
        current_key = f"{int(current_label.year)}-W{int(current_label.week):02d}"
        prev_key = f"{int(prev_label.year)}-W{int(prev_label.week):02d}"
        current_df = filtered_df[filtered_df["周序"] == current_key]
        prev_df = scoped_all[scoped_all["周序"] == prev_key]
        current_label = current_key
        prev_label = prev_key
    else:
        current_label = latest_date.strftime("%Y-%m-%d")
        prev_label = (latest_date - pd.DateOffset(years=1)).strftime("%Y-%m-%d")
        current_df = filtered_df[filtered_df["日期"] == current_label]
        prev_df = scoped_all[scoped_all["日期"] == prev_label]

    if prev_df.empty:
        st.info("去年同期同周期在当前筛选条件下没有数据，暂无同比。")
        return
    current_sales = current_df["实际含税金额"].sum()
    prev_sales = prev_df["实际含税金额"].sum()
    current_margin = current_df["实际无税毛利"].sum()
    prev_margin = prev_df["实际无税毛利"].sum()
    sales_delta = current_sales - prev_sales
    margin_delta = current_margin - prev_margin
    st.caption(f"同比基准：当前 {current_label} vs 去年同期 {prev_label}")
    c1, c2, c3 = st.columns(3)
    c1.metric("当前区间销售额", fmt_money(current_sales), delta=_format_period_delta(sales_delta, prev_sales, kind="money"))
    c2.metric("当前区间毛利", fmt_money(current_margin), delta=_format_period_delta(margin_delta, prev_margin, kind="money"))
    c3.metric("去年同期周期", prev_label, delta="同比基准")


def render_trend(summary: pd.DataFrame, time_grain: str) -> pd.DataFrame:
    grain_col = {"按季度": "季度", "按月": "年月", "按周": "周序", "按日": "日期"}[time_grain]
    fig = px.bar(summary, x=grain_col, y="销售额", color_discrete_sequence=["#0f766e"], title=f"{time_grain}销售额与毛利率")
    line = px.line(summary, x=grain_col, y="毛利率", markers=True, color_discrete_sequence=["#f97316"])
    line.update_traces(yaxis="y2")
    fig.add_traces(line.data)
    fig.update_layout(
        height=360,
        margin=dict(l=10, r=10, t=48, b=12),
        yaxis=dict(title="销售额"),
        yaxis2=dict(title="毛利率", overlaying="y", side="right", tickformat=".1%"),
        showlegend=False,
    )
    show_plotly(fig)
    render_chart_download(fig, f"trend_{time_grain}.png", f"dl_trend_{time_grain}")
    return summary


def render_top_customers(df: pd.DataFrame, top_n: int) -> pd.DataFrame:
    customer = (
        df.groupby("客户")
        .agg(销售额=("实际含税金额", "sum"), 未收款=("未收款金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    chart_type = df.attrs.get("rank_chart_type", "柱状图")
    if chart_type == "饼图":
        fig = px.pie(
            customer,
            names="客户",
            values="销售额",
            title=f"客户销售额 Top{top_n}",
            hole=0.35,
        )
        fig.update_traces(textposition="inside", textinfo="percent+label", hovertemplate="%{label}<br>销售额: %{value:,.2f}<br>占比: %{percent}<extra></extra>")
        fig.update_layout(height=460, margin=dict(l=10, r=10, t=48, b=12), legend_title_text="客户")
    else:
        fig = px.bar(customer, x="销售额", y="客户", orientation="h", color="未收款", color_continuous_scale="Tealgrn", title=f"客户销售额 Top{top_n}")
        fig.update_layout(height=460, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, f"top_customers_{top_n}.png", f"dl_top_customers_{top_n}")
    return customer


def render_top_products(df: pd.DataFrame, top_n: int) -> pd.DataFrame:
    product = (
        df.groupby(["产品名称", "规格"])
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    product["显示名称"] = product["产品名称"].str.slice(0, 22) + " " + product["规格"].fillna("").str.slice(0, 12)
    chart_type = df.attrs.get("rank_chart_type", "柱状图")
    if chart_type == "饼图":
        fig = px.pie(
            product,
            names="显示名称",
            values="销售额",
            title=f"产品销售额 Top{top_n}",
            hole=0.35,
        )
        fig.update_traces(textposition="inside", textinfo="percent+label", hovertemplate="%{label}<br>销售额: %{value:,.2f}<br>占比: %{percent}<extra></extra>")
        fig.update_layout(height=460, margin=dict(l=10, r=10, t=48, b=12), legend_title_text="产品")
    else:
        fig = px.bar(product, x="销售额", y="显示名称", orientation="h", color="无税毛利", color_continuous_scale="Purp", title=f"产品销售额 Top{top_n}")
        fig.update_layout(height=460, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, f"top_products_{top_n}.png", f"dl_top_products_{top_n}")
    return product


def render_top_salespeople(df: pd.DataFrame, top_n: int) -> pd.DataFrame:
    salesperson = (
        df.groupby(["业务员", "业务部门"])
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"), 未收款=("未收款金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    salesperson["显示名称"] = salesperson["业务员"] + " | " + salesperson["业务部门"]
    chart_type = df.attrs.get("rank_chart_type", "柱状图")
    if chart_type == "饼图":
        fig = px.pie(
            salesperson,
            names="显示名称",
            values="销售额",
            title=f"业务员销售额 Top{top_n}",
            hole=0.35,
        )
        fig.update_traces(textposition="inside", textinfo="percent+label", hovertemplate="%{label}<br>销售额: %{value:,.2f}<br>占比: %{percent}<extra></extra>")
        fig.update_layout(height=460, margin=dict(l=10, r=10, t=48, b=12), legend_title_text="业务员")
    else:
        fig = px.bar(
            salesperson,
            x="销售额",
            y="显示名称",
            orientation="h",
            color="无税毛利",
            color_continuous_scale="Blues",
            title=f"业务员销售额 Top{top_n}",
        )
        fig.update_layout(height=460, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, f"top_salespeople_{top_n}.png", f"dl_top_salespeople_{top_n}")
    return salesperson


def render_sales_share_analysis(df: pd.DataFrame) -> pd.DataFrame:
    st.subheader("销售额占比分析")
    total_sales = df["实际含税金额"].sum()
    if total_sales <= 0:
        st.info("当前筛选条件下没有可用于占比分析的销售额。")
        return pd.DataFrame()

    control1, control2 = st.columns([1, 1])
    with control1:
        dimension = st.radio(
            "占比维度",
            ["产品", "厂家", "医院"],
            horizontal=True,
            key="sales_share_dimension",
        )
    with control2:
        top_label = st.radio(
            "占比 TopN",
            ["Top10", "Top20"],
            horizontal=True,
            key="sales_share_topn",
        )
    top_n = 10 if top_label == "Top10" else 20

    if dimension == "产品":
        share = (
            df.groupby(["产品名称", "规格"])
            .agg(销售额=("实际含税金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(top_n)
        )
        share["名称"] = share["产品名称"].str.slice(0, 22) + " " + share["规格"].fillna("").str.slice(0, 12)
    elif dimension == "厂家":
        share = (
            df.groupby("生产厂家")
            .agg(销售额=("实际含税金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(top_n)
        )
        share["名称"] = share["生产厂家"]
    else:
        share = (
            df.groupby("客户")
            .agg(销售额=("实际含税金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(top_n)
        )
        share["名称"] = share["客户"]

    share["销售额占比"] = share["销售额"] / total_sales
    top_share = share["销售额占比"].sum()
    summary_left, summary_right = st.columns([1, 1])
    summary_left.metric(f"{dimension}{top_label}占比", fmt_pct(top_share))
    summary_right.metric(f"{dimension}Top1占比", fmt_pct(share["销售额占比"].iloc[0]))

    chart_type = df.attrs.get("rank_chart_type", "柱状图")
    left, right = st.columns([1.05, 0.95])
    with left:
        if chart_type == "饼图":
            fig = px.pie(
                share,
                names="名称",
                values="销售额",
                title=f"{dimension}销售额占比 {top_label}",
                hole=0.35,
            )
            fig.update_traces(
                textposition="inside",
                textinfo="percent+label",
                hovertemplate="%{label}<br>销售额: %{value:,.2f}<br>占比: %{percent}<extra></extra>",
            )
            fig.update_layout(height=480, margin=dict(l=10, r=10, t=48, b=12), legend_title_text=dimension)
        else:
            fig = px.bar(
                share,
                x="销售额占比",
                y="名称",
                orientation="h",
                text="销售额占比",
                title=f"{dimension}销售额占比 {top_label}",
                color="销售额",
                color_continuous_scale="Tealgrn",
            )
            fig.update_traces(texttemplate="%{text:.1%}", textposition="outside")
            fig.update_layout(
                height=480,
                yaxis={"categoryorder": "total ascending"},
                xaxis_tickformat=".0%",
                margin=dict(l=10, r=10, t=48, b=12),
            )
        show_plotly(fig)
        render_chart_download(fig, f"sales_share_{dimension}_{top_n}.png", f"dl_sales_share_{dimension}_{top_n}")
    with right:
        display = share[["名称", "销售额", "销售额占比"]].copy()
        display["销售额"] = display["销售额"].map(fmt_money)
        display["销售额占比"] = display["销售额占比"].map(fmt_pct)
        st.dataframe(display, use_container_width=True, hide_index=True)
    return share


def render_department_overview(df: pd.DataFrame) -> None:
    st.subheader("业务部门对比")
    department = (
        df.groupby("业务部门")
        .agg(
            销售额=("实际含税金额", "sum"),
            无税毛利=("实际无税毛利", "sum"),
            未收款=("未收款金额", "sum"),
            客户数=("客户", "nunique"),
        )
        .reset_index()
        .sort_values("销售额", ascending=False)
    )
    if department.empty:
        st.info("当前筛选条件下没有业务部门数据。")
        return
    department["毛利率"] = department["无税毛利"] / department["销售额"].replace(0, pd.NA)
    left, right = st.columns([1.2, 1])
    with left:
        fig = px.bar(
            department,
            x="业务部门",
            y=["销售额", "未收款"],
            barmode="group",
            title="业务部门销售额与未收款对比",
            color_discrete_sequence=["#0f766e", "#f97316"],
        )
        fig.update_layout(height=380, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, "department_overview.png", "dl_department_overview")
    with right:
        st.dataframe(department, use_container_width=True, hide_index=True)


def render_manufacturer_analysis(df: pd.DataFrame, top_n: int) -> None:
    st.subheader("生产厂家分析")
    manufacturer = (
        df.groupby("生产厂家")
        .agg(
            销售额=("实际含税金额", "sum"),
            无税毛利=("实际无税毛利", "sum"),
            未收款=("未收款金额", "sum"),
            产品数=("产品名称", "nunique"),
        )
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    fig = px.scatter(
        manufacturer,
        x="销售额",
        y="无税毛利",
        size="产品数",
        color="未收款",
        hover_name="生产厂家",
        color_continuous_scale="Viridis",
        title=f"生产厂家销售额/毛利/未收款 Top{top_n}",
    )
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=48, b=12))
    left, right = st.columns([1.2, 1])
    with left:
        show_plotly(fig)
        render_chart_download(fig, f"manufacturer_analysis_top_{top_n}.png", f"dl_manufacturer_analysis_{top_n}")
    with right:
        st.dataframe(manufacturer, use_container_width=True, hide_index=True)


def render_customer_contribution(df: pd.DataFrame) -> None:
    st.subheader("客户贡献累计曲线")
    customer = (
        df.groupby("客户")
        .agg(销售额=("实际含税金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
    )
    if customer.empty:
        st.info("暂无客户数据。")
        return
    customer["客户占比序号"] = range(1, len(customer) + 1)
    customer["销售额累计占比"] = customer["销售额"].cumsum() / customer["销售额"].sum()
    customer["客户累计占比"] = customer["客户占比序号"] / len(customer)
    fig = px.line(
        customer,
        x="客户累计占比",
        y="销售额累计占比",
        title="客户累计占比 vs 销售额累计占比",
        markers=True,
    )
    fig.update_xaxes(tickformat=".0%")
    fig.update_yaxes(tickformat=".0%")
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, "customer_contribution_curve.png", "dl_customer_contribution")


def render_product_contribution(df: pd.DataFrame) -> None:
    st.subheader("产品贡献累计曲线")
    product = (
        df.groupby(["产品名称", "规格"], dropna=False)
        .agg(销售额=("实际含税金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
    )
    if product.empty:
        st.info("暂无产品数据。")
        return
    product["产品显示名"] = product["产品名称"].fillna("未填写") + " " + product["规格"].fillna("")
    product["产品占比序号"] = range(1, len(product) + 1)
    product["销售额累计占比"] = product["销售额"].cumsum() / product["销售额"].sum()
    product["产品累计占比"] = product["产品占比序号"] / len(product)
    fig = px.line(
        product,
        x="产品累计占比",
        y="销售额累计占比",
        title="产品累计占比 vs 销售额累计占比",
        markers=True,
        hover_name="产品显示名",
    )
    fig.update_xaxes(tickformat=".0%")
    fig.update_yaxes(tickformat=".0%")
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, "product_contribution_curve.png", "dl_product_contribution")


def render_product_segmentation(df: pd.DataFrame) -> None:
    st.subheader("产品分层")
    product = (
        df.groupby(["产品名称", "规格", "生产厂家"], dropna=False)
        .agg(
            销售额=("实际含税金额", "sum"),
            无税毛利=("实际无税毛利", "sum"),
            未收款=("未收款金额", "sum"),
            覆盖客户数=("客户", "nunique"),
            业务员数=("业务员", "nunique"),
        )
        .reset_index()
    )
    if product.empty:
        st.info("暂无产品数据。")
        return
    product["产品名称"] = product["产品名称"].fillna("未填写")
    product["规格"] = product["规格"].fillna("")
    product["生产厂家"] = product["生产厂家"].fillna("未填写")
    product["产品显示名"] = product["产品名称"] + " | " + product["规格"] + " | " + product["生产厂家"]
    ranks = product["销售额"].rank(method="first", ascending=False, pct=True)
    product["产品层级"] = pd.cut(
        ranks,
        bins=[0, 0.1, 0.3, 0.6, 1.0],
        labels=["S", "A", "B", "C"],
        include_lowest=True,
    )
    summary = (
        product.groupby("产品层级", observed=False)
        .agg(产品数=("产品显示名", "count"), 销售额=("销售额", "sum"), 无税毛利=("无税毛利", "sum"), 未收款=("未收款", "sum"))
        .reset_index()
    )
    fig = px.bar(
        summary,
        x="产品层级",
        y="销售额",
        color="未收款",
        color_continuous_scale="Tealgrn",
        title="产品层级销售额与未收款",
    )
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
    left, right = st.columns([1, 1.2])
    with left:
        show_plotly(fig)
    with right:
        st.dataframe(
            summary.assign(
                销售额=summary["销售额"].round(2),
                无税毛利=summary["无税毛利"].round(2),
                未收款=summary["未收款"].round(2),
            ),
            use_container_width=True,
            hide_index=True,
        )

    product_detail = product.sort_values(["产品层级", "销售额"], ascending=[True, False]).copy()
    filter_col, export_col = st.columns([1, 1.2])
    with filter_col:
        selected_level = st.selectbox("查看产品层级名单", ["全部", "S", "A", "B", "C"], index=0)
    if selected_level != "全部":
        product_detail = product_detail[product_detail["产品层级"].astype(str) == selected_level].copy()
    product_detail = product_detail[
        ["产品层级", "产品名称", "规格", "生产厂家", "销售额", "无税毛利", "未收款", "覆盖客户数", "业务员数"]
    ]
    with export_col:
        st.download_button(
            "导出产品分层名单 Excel",
            data=make_excel_bytes(product_detail),
            file_name=f"product_segmentation_{selected_level}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    st.dataframe(product_detail, use_container_width=True, hide_index=True)


def render_customer_segmentation(df: pd.DataFrame) -> None:
    st.subheader("客户分层")
    customer = (
        df.groupby("客户")
        .agg(
            销售额=("实际含税金额", "sum"),
            无税毛利=("实际无税毛利", "sum"),
            未收款=("未收款金额", "sum"),
            产品数=("产品名称", "nunique"),
            业务员数=("业务员", "nunique"),
        )
        .reset_index()
    )
    if customer.empty:
        st.info("暂无客户数据。")
        return
    ranks = customer["销售额"].rank(method="first", ascending=False, pct=True)
    customer["客户层级"] = pd.cut(
        ranks,
        bins=[0, 0.1, 0.3, 0.6, 1.0],
        labels=["S", "A", "B", "C"],
        include_lowest=True,
    )
    summary = (
        customer.groupby("客户层级", observed=False)
        .agg(客户数=("客户", "count"), 销售额=("销售额", "sum"), 无税毛利=("无税毛利", "sum"), 未收款=("未收款", "sum"))
        .reset_index()
    )
    fig = px.bar(
        summary,
        x="客户层级",
        y="销售额",
        color="未收款",
        color_continuous_scale="Sunset",
        title="客户层级销售额与未收款",
    )
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
    left, right = st.columns([1, 1.2])
    with left:
        show_plotly(fig)
    with right:
        st.dataframe(
            summary.assign(
                销售额=summary["销售额"].round(2),
                无税毛利=summary["无税毛利"].round(2),
                未收款=summary["未收款"].round(2),
            ),
            use_container_width=True,
            hide_index=True,
        )

    customer_detail = customer.sort_values(["客户层级", "销售额"], ascending=[True, False]).copy()
    filter_col, export_col = st.columns([1, 1.2])
    with filter_col:
        selected_level = st.selectbox("查看层级名单", ["全部", "S", "A", "B", "C"], index=0)
    if selected_level != "全部":
        customer_detail = customer_detail[customer_detail["客户层级"].astype(str) == selected_level].copy()
    customer_detail = customer_detail.rename(columns={"客户": "医院/客户"})
    customer_detail = customer_detail[
        ["客户层级", "医院/客户", "销售额", "无税毛利", "未收款", "产品数", "业务员数"]
    ]
    with export_col:
        st.download_button(
            "导出客户分层名单 Excel",
            data=make_excel_bytes(customer_detail),
            file_name=f"customer_segmentation_{selected_level}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    st.dataframe(customer_detail, use_container_width=True, hide_index=True)


def render_receivable_tracking(df: pd.DataFrame) -> None:
    st.subheader("重点客户回款跟踪")
    receivable = (
        df[df["未收款金额"] > 0]
        .groupby("客户")
        .agg(
            未收款金额=("未收款金额", "sum"),
            销售额=("实际含税金额", "sum"),
            最近业务日期=("业务日期", "max"),
            业务员数=("业务员", "nunique"),
        )
        .reset_index()
        .sort_values("未收款金额", ascending=False)
    )
    if receivable.empty:
        st.info("当前筛选条件下没有未收款客户。")
        return
    receivable["未收款占销售比"] = receivable["未收款金额"] / receivable["销售额"].replace(0, pd.NA)
    top_customers = receivable["客户"].head(30).tolist()
    selected = st.selectbox("选择重点客户", top_customers, index=0)
    current = receivable[receivable["客户"] == selected].iloc[0]
    detail = df[(df["客户"] == selected) & (df["未收款金额"] > 0)].copy()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("未收款金额", fmt_money(current["未收款金额"]))
    c2.metric("销售额", fmt_money(current["销售额"]))
    c3.metric("未收款占比", fmt_pct(current["未收款占销售比"]))
    c4.metric("最近业务日期", current["最近业务日期"][:10] if isinstance(current["最近业务日期"], str) else current["最近业务日期"].strftime("%Y-%m-%d"))
    top_risk_product = (
        detail.groupby("产品名称")["未收款金额"].sum().sort_values(ascending=False).head(1)
    )
    if not top_risk_product.empty:
        st.caption(f"该客户未收款最高产品：{top_risk_product.index[0]}，余额 {fmt_money(top_risk_product.iloc[0])}")
    timeline = (
        detail.groupby("日期")
        .agg(未收款金额=("未收款金额", "sum"), 销售额=("实际含税金额", "sum"))
        .reset_index()
        .sort_values("日期")
    )
    left, right = st.columns([1.2, 1])
    with left:
        fig = px.line(timeline, x="日期", y=["未收款金额", "销售额"], markers=True, title=f"{selected} 销售与未收款时间走势")
        fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"receivable_tracking_{selected}.png", f"dl_receivable_tracking_{selected}")
    with right:
        st.dataframe(
            detail[["业务日期", "业务员", "产品名称", "规格", "实际含税金额", "未收款金额"]].sort_values("业务日期", ascending=False),
            use_container_width=True,
            hide_index=True,
        )


def render_management_summary(df: pd.DataFrame, period_summary: pd.DataFrame, time_grain: str) -> None:
    st.subheader("管理摘要")
    sales = df["实际含税金额"].sum()
    margin = df["实际无税毛利"].sum()
    receivable = df["未收款金额"].sum()
    top_customer = (
        df.groupby("客户")["实际含税金额"].sum().sort_values(ascending=False).head(1)
    )
    top_product = (
        df.groupby("产品名称")["实际含税金额"].sum().sort_values(ascending=False).head(1)
    )
    top_risk_customer = (
        df.groupby("客户")["未收款金额"].sum().sort_values(ascending=False).head(1)
    )
    top_customer_text = f"{top_customer.index[0]} {fmt_money(top_customer.iloc[0])}" if not top_customer.empty else "暂无"
    top_product_text = f"{top_product.index[0]} {fmt_money(top_product.iloc[0])}" if not top_product.empty else "暂无"
    risk_customer_text = f"{top_risk_customer.index[0]} {fmt_money(top_risk_customer.iloc[0])}" if not top_risk_customer.empty else "暂无"
    trend_note = "暂无环比"
    if len(period_summary) >= 2:
        current = period_summary.iloc[-1]
        previous = period_summary.iloc[-2]
        delta = (current["销售额"] - previous["销售额"]) / previous["销售额"] if previous["销售额"] else pd.NA
        if not pd.isna(delta):
            trend_note = f"{time_grain}销售额环比 {delta:.2%}"
    summary_text = (
        f"当前筛选范围内销售额 {fmt_money(sales)}，无税毛利 {fmt_money(margin)}，未收款 {fmt_money(receivable)}。"
        f" 第一大客户为 {top_customer_text}，第一大产品为 {top_product_text}。"
        f" 未收款最高客户为 {risk_customer_text}。"
        f" {trend_note}。"
    )
    st.text_area("自动生成摘要", value=summary_text, height=120)
    st.download_button(
        "下载管理摘要 Markdown",
        data=summary_text.encode("utf-8"),
        file_name="management_summary.md",
        mime="text/markdown",
        use_container_width=True,
    )


def render_salespeople(df: pd.DataFrame) -> None:
    salesperson = (
        df.groupby(["业务员", "业务部门", "业务单元"])
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"), 客户数=("客户", "nunique"), 未收款=("未收款金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
    )
    salesperson["毛利率"] = salesperson["无税毛利"] / salesperson["销售额"].replace(0, pd.NA)
    st.dataframe(salesperson, use_container_width=True, hide_index=True)


def render_risks(df: pd.DataFrame) -> None:
    risk_mode = st.radio(
        "风险视图",
        ["未收款风险", "账龄分析", "低毛利预警", "销售明细"],
        horizontal=True,
        key="risk_view_mode",
    )
    if risk_mode == "未收款风险":
        recv = (
            df[df["未收款金额"] > 0]
            .groupby("客户")
            .agg(未收款金额=("未收款金额", "sum"), 销售额=("实际含税金额", "sum"), 平均回款周期=("回款周期", "mean"))
            .reset_index()
            .sort_values("未收款金额", ascending=False)
        )
        st.dataframe(recv.head(30), use_container_width=True, hide_index=True)
    elif risk_mode == "账龄分析":
        receivable = df[df["未收款金额"] > 0].copy()
        if receivable.empty:
            st.info("当前筛选条件下没有未收款记录。")
        else:
            receivable["未收款天数"] = (pd.Timestamp.today().normalize() - receivable["业务日期"].dt.normalize()).dt.days
            receivable["账龄分组"] = pd.cut(
                receivable["未收款天数"],
                bins=[-1, 30, 60, 90, 180, 365, 10_000],
                labels=["0-30天", "31-60天", "61-90天", "91-180天", "181-365天", "365天以上"],
            )
            aging = (
                receivable.groupby("账龄分组", observed=False)
                .agg(未收款金额=("未收款金额", "sum"), 客户数=("客户", "nunique"), 记录数=("detail_key", "count"))
                .reset_index()
            )
            fig = px.bar(aging, x="账龄分组", y="未收款金额", text_auto=".2s", color="客户数", color_continuous_scale="OrRd", title="未收款账龄分布")
            fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
            show_plotly(fig)
            st.dataframe(aging, use_container_width=True, hide_index=True)
    elif risk_mode == "低毛利预警":
        low = df[df["实际无税金额"] > 0].copy()
        low["毛利率"] = low["实际无税毛利"] / low["实际无税金额"]
        threshold = df.attrs.get("low_margin_threshold", 0.02)
        low = low[low["毛利率"] < threshold].sort_values("毛利率")
        st.dataframe(low[["业务日期", "客户", "业务员", "产品名称", "规格", "实际含税金额", "实际无税毛利", "毛利率", "未收款金额"]].head(100), use_container_width=True, hide_index=True)
    else:
        st.dataframe(
            df[["业务日期", "客户", "业务员", "业务部门", "业务单元", "产品名称", "规格", "实际含税金额", "实际无税毛利", "未收款金额", "source_file"]].sort_values("业务日期", ascending=False),
            use_container_width=True,
            hide_index=True,
        )


def render_drilldown(df: pd.DataFrame) -> None:
    st.subheader("客户下钻")
    customers = sorted(df["客户"].dropna().unique().tolist())
    selected_customer = st.selectbox("选择一个医院/客户查看明细", options=customers, index=0 if customers else None)
    if not selected_customer:
        return
    detail = df[df["客户"] == selected_customer].copy()
    d1, d2, d3 = st.columns(3)
    d1.metric("客户销售额", fmt_money(detail["实际含税金额"].sum()))
    d2.metric("客户毛利", fmt_money(detail["实际无税毛利"].sum()))
    d3.metric("客户未收款", fmt_money(detail["未收款金额"].sum()))
    product_rank = (
        detail.groupby("产品名称")
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(20)
    )
    fig = px.bar(product_rank, x="销售额", y="产品名称", orientation="h", title=f"{selected_customer} 产品销售额 Top20", color="无税毛利", color_continuous_scale="Mint")
    fig.update_layout(height=500, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, f"customer_drilldown_{selected_customer}.png", f"dl_customer_drilldown_{selected_customer}")
    st.dataframe(
        detail[["业务日期", "业务员", "产品名称", "规格", "实际含税金额", "实际无税毛利", "未收款金额"]].sort_values("业务日期", ascending=False),
        use_container_width=True,
        hide_index=True,
    )
    st.markdown("**该客户单品视角**")
    sku_rank = (
        detail.groupby(["产品名称", "规格"])
        .agg(
            销售额=("实际含税金额", "sum"),
            无税毛利=("实际无税毛利", "sum"),
            未收款=("未收款金额", "sum"),
        )
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(30)
    )
    st.dataframe(sku_rank, use_container_width=True, hide_index=True)


def render_salesperson_drilldown(df: pd.DataFrame) -> None:
    st.subheader("业务员下钻")
    salespeople = sorted(df["业务员"].dropna().unique().tolist())
    selected_salesperson = st.selectbox("选择一个业务员查看客户与产品结构", options=salespeople, index=0 if salespeople else None)
    if not selected_salesperson:
        return
    detail = df[df["业务员"] == selected_salesperson].copy()
    d1, d2, d3 = st.columns(3)
    d1.metric("业务员销售额", fmt_money(detail["实际含税金额"].sum()))
    d2.metric("业务员毛利", fmt_money(detail["实际无税毛利"].sum()))
    d3.metric("业务员未收款", fmt_money(detail["未收款金额"].sum()))
    left, right = st.columns(2)
    with left:
        customer_rank = (
            detail.groupby("客户")
            .agg(销售额=("实际含税金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(15)
        )
        fig = px.bar(customer_rank, x="销售额", y="客户", orientation="h", title=f"{selected_salesperson} 客户销售额 Top15")
        fig.update_layout(height=440, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"salesperson_customer_{selected_salesperson}.png", f"dl_salesperson_customer_{selected_salesperson}")
    with right:
        product_rank = (
            detail.groupby("产品名称")
            .agg(销售额=("实际含税金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(15)
        )
        fig = px.bar(product_rank, x="销售额", y="产品名称", orientation="h", title=f"{selected_salesperson} 产品销售额 Top15")
        fig.update_layout(height=440, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"salesperson_product_{selected_salesperson}.png", f"dl_salesperson_product_{selected_salesperson}")


def render_product_drilldown(df: pd.DataFrame) -> None:
    st.subheader("产品下钻")
    product_options = (
        df[["产品名称", "规格"]]
        .drop_duplicates()
        .assign(显示名称=lambda x: x["产品名称"].astype(str) + " | " + x["规格"].fillna("").astype(str))
        .sort_values("显示名称")
    )
    options = product_options["显示名称"].tolist()
    selected = st.selectbox("选择一个产品查看客户与厂家结构", options=options, index=0 if options else None)
    if not selected:
        return
    selected_row = product_options.loc[product_options["显示名称"] == selected].iloc[0]
    detail = df[(df["产品名称"] == selected_row["产品名称"]) & (df["规格"] == selected_row["规格"])].copy()
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("产品销售额", fmt_money(detail["实际含税金额"].sum()))
    d2.metric("产品毛利", fmt_money(detail["实际无税毛利"].sum()))
    d3.metric("产品未收款", fmt_money(detail["未收款金额"].sum()))
    d4.metric("覆盖客户数", int(detail["客户"].nunique()))
    left, right = st.columns(2)
    with left:
        customer_rank = (
            detail.groupby("客户")
            .agg(销售额=("实际含税金额", "sum"), 未收款=("未收款金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(20)
        )
        fig = px.bar(
            customer_rank,
            x="销售额",
            y="客户",
            orientation="h",
            color="未收款",
            color_continuous_scale="Tealgrn",
            title=f"{selected} 客户销售额 Top20",
        )
        fig.update_layout(height=500, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"product_customer_{selected}.png", f"dl_product_customer_{selected}")
    with right:
        manufacturer_rank = (
            detail.groupby("生产厂家")
            .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
        )
        fig = px.bar(
            manufacturer_rank,
            x="销售额",
            y="生产厂家",
            orientation="h",
            color="无税毛利",
            color_continuous_scale="Viridis",
            title=f"{selected} 厂家分布",
        )
        fig.update_layout(height=500, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"product_manufacturer_{selected}.png", f"dl_product_manufacturer_{selected}")
    trend = (
        detail.groupby("周序")
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
        .reset_index()
        .sort_values("周序")
    )
    if not trend.empty:
        trend["毛利率"] = trend["无税毛利"] / trend["销售额"].replace(0, pd.NA)
        fig = px.line(trend, x="周序", y=["销售额", "无税毛利"], markers=True, title=f"{selected} 周趋势")
        fig.update_layout(height=360, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"product_trend_{selected}.png", f"dl_product_trend_{selected}")
    st.dataframe(
        detail[["业务日期", "客户", "业务员", "生产厂家", "实际含税金额", "实际无税毛利", "未收款金额"]].sort_values("业务日期", ascending=False),
        use_container_width=True,
        hide_index=True,
    )


def render_manufacturer_drilldown(df: pd.DataFrame) -> None:
    st.subheader("生产厂家下钻")
    manufacturers = sorted(df["生产厂家"].dropna().unique().tolist())
    selected_manufacturer = st.selectbox("选择一个生产厂家查看客户与产品结构", options=manufacturers, index=0 if manufacturers else None)
    if not selected_manufacturer:
        return
    detail = df[df["生产厂家"] == selected_manufacturer].copy()
    d1, d2, d3, d4 = st.columns(4)
    d1.metric("厂家销售额", fmt_money(detail["实际含税金额"].sum()))
    d2.metric("厂家毛利", fmt_money(detail["实际无税毛利"].sum()))
    d3.metric("厂家未收款", fmt_money(detail["未收款金额"].sum()))
    d4.metric("覆盖客户数", int(detail["客户"].nunique()))
    left, right = st.columns(2)
    with left:
        customer_rank = (
            detail.groupby("客户")
            .agg(销售额=("实际含税金额", "sum"), 未收款=("未收款金额", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(15)
        )
        fig = px.bar(
            customer_rank,
            x="销售额",
            y="客户",
            orientation="h",
            color="未收款",
            color_continuous_scale="Teal",
            title=f"{selected_manufacturer} 客户销售额 Top15",
        )
        fig.update_layout(height=440, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"manufacturer_customer_{selected_manufacturer}.png", f"dl_manufacturer_customer_{selected_manufacturer}")
    with right:
        product_rank = (
            detail.groupby(["产品名称", "规格"])
            .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
            .reset_index()
            .sort_values("销售额", ascending=False)
            .head(15)
        )
        product_rank["显示名称"] = product_rank["产品名称"].str.slice(0, 20) + " " + product_rank["规格"].fillna("").str.slice(0, 10)
        fig = px.bar(
            product_rank,
            x="销售额",
            y="显示名称",
            orientation="h",
            color="无税毛利",
            color_continuous_scale="Viridis",
            title=f"{selected_manufacturer} 产品销售额 Top15",
        )
        fig.update_layout(height=440, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, f"manufacturer_product_{selected_manufacturer}.png", f"dl_manufacturer_product_{selected_manufacturer}")
    hospital_rank = (
        detail.groupby("客户")
        .agg(销售额=("实际含税金额", "sum"), 未收款=("未收款金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(20)
    )
    fig = px.bar(
        hospital_rank,
        x="销售额",
        y="客户",
        orientation="h",
        color="未收款",
        color_continuous_scale="Tealrose",
        title=f"{selected_manufacturer} 医院销售额 Top20",
    )
    fig.update_layout(height=520, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
    show_plotly(fig)
    render_chart_download(fig, f"manufacturer_hospital_{selected_manufacturer}.png", f"dl_manufacturer_hospital_{selected_manufacturer}")
    st.dataframe(
        detail[["业务日期", "客户", "业务员", "产品名称", "规格", "实际含税金额", "实际无税毛利", "未收款金额"]].sort_values("业务日期", ascending=False),
        use_container_width=True,
        hide_index=True,
    )


def render_manufacturer_low_margin(df: pd.DataFrame) -> None:
    st.subheader("厂家维度低毛利预警")
    threshold = df.attrs.get("low_margin_threshold", 0.02)
    low = df[df["实际无税金额"] > 0].copy()
    low["毛利率"] = low["实际无税毛利"] / low["实际无税金额"]
    low = low[low["毛利率"] < threshold]
    if low.empty:
        st.info("当前筛选条件下没有低毛利厂家记录。")
        return
    manufacturer_low = (
        low.groupby("生产厂家")
        .agg(
            低毛利销售额=("实际含税金额", "sum"),
            低毛利毛利=("实际无税毛利", "sum"),
            低毛利记录数=("detail_key", "count"),
            涉及产品数=("产品名称", "nunique"),
        )
        .reset_index()
        .sort_values(["低毛利记录数", "低毛利销售额"], ascending=False)
        .head(30)
    )
    left, right = st.columns([1.1, 1])
    with left:
        fig = px.bar(
            manufacturer_low,
            x="低毛利记录数",
            y="生产厂家",
            orientation="h",
            color="低毛利销售额",
            color_continuous_scale="OrRd",
            title=f"低毛利厂家预警（阈值 {threshold:.1%}）",
        )
        fig.update_layout(height=560, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, "manufacturer_low_margin_warning.png", "dl_manufacturer_low_margin")
    with right:
        st.dataframe(manufacturer_low, use_container_width=True, hide_index=True)


def render_product_receivable_warning(df: pd.DataFrame) -> None:
    st.subheader("产品维度未收款预警")
    receivable = (
        df[df["未收款金额"] > 0]
        .groupby(["产品名称", "规格"])
        .agg(未收款金额=("未收款金额", "sum"), 销售额=("实际含税金额", "sum"), 客户数=("客户", "nunique"))
        .reset_index()
        .sort_values("未收款金额", ascending=False)
        .head(30)
    )
    if receivable.empty:
        st.info("当前筛选条件下没有产品未收款记录。")
        return
    receivable["未收款占比"] = receivable["未收款金额"] / receivable["销售额"].replace(0, pd.NA)
    left, right = st.columns([1.1, 1])
    with left:
        fig = px.bar(
            receivable,
            x="未收款金额",
            y="产品名称",
            orientation="h",
            color="未收款占比",
            color_continuous_scale="OrRd",
            title="产品未收款 Top30",
        )
        fig.update_layout(height=620, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, "product_receivable_warning.png", "dl_product_receivable")
    with right:
        st.dataframe(receivable, use_container_width=True, hide_index=True)


def render_product_low_margin_warning(df: pd.DataFrame) -> None:
    st.subheader("产品维度低毛利预警")
    threshold = df.attrs.get("low_margin_threshold", 0.02)
    low = df[df["实际无税金额"] > 0].copy()
    low["毛利率"] = low["实际无税毛利"] / low["实际无税金额"]
    low = low[low["毛利率"] < threshold]
    if low.empty:
        st.info("当前筛选条件下没有低毛利产品记录。")
        return
    product_low = (
        low.groupby(["产品名称", "规格", "生产厂家"], dropna=False)
        .agg(
            低毛利销售额=("实际含税金额", "sum"),
            低毛利毛利=("实际无税毛利", "sum"),
            低毛利记录数=("detail_key", "count"),
            毛利率=("毛利率", "mean"),
            涉及客户数=("客户", "nunique"),
        )
        .reset_index()
        .sort_values(["低毛利记录数", "低毛利销售额"], ascending=False)
        .head(30)
    )
    product_low["显示名称"] = (
        product_low["产品名称"].astype(str).str.slice(0, 24)
        + " | "
        + product_low["规格"].fillna("").astype(str).str.slice(0, 12)
    )
    left, right = st.columns([1.1, 1])
    with left:
        fig = px.bar(
            product_low,
            x="低毛利记录数",
            y="显示名称",
            orientation="h",
            color="低毛利销售额",
            color_continuous_scale="OrRd",
            title=f"低毛利产品预警（阈值 {threshold:.1%}）",
            hover_data={
                "产品名称": True,
                "规格": True,
                "生产厂家": True,
                "低毛利销售额": ":,.2f",
                "低毛利毛利": ":,.2f",
                "毛利率": ":.2%",
                "涉及客户数": True,
            },
        )
        fig.update_layout(height=620, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, "product_low_margin_warning.png", "dl_product_low_margin")
    with right:
        st.dataframe(
            product_low[["产品名称", "规格", "生产厂家", "低毛利销售额", "低毛利毛利", "毛利率", "低毛利记录数", "涉及客户数"]],
            use_container_width=True,
            hide_index=True,
        )


def render_product_sales_watch(df: pd.DataFrame) -> None:
    st.subheader("产品销量异常监测")
    watch = df.copy()
    watch["月份"] = watch["业务日期"].dt.to_period("M").astype(str)
    monthly = (
        watch.groupby(["产品名称", "规格", "生产厂家", "月份"], dropna=False)
        .agg(月销量=("基本单位数量", "sum"), 月销售额=("实际含税金额", "sum"))
        .reset_index()
    )
    if monthly.empty:
        st.info("当前筛选条件下没有可监测的产品销量数据。")
        return

    month_range = pd.period_range(
        watch["业务日期"].min().to_period("M"),
        watch["业务日期"].max().to_period("M"),
        freq="M",
    ).astype(str).tolist()
    if len(month_range) < 3:
        st.info("当前筛选范围不足 3 个月，暂不生成销量连续预警。")
        return

    qty_matrix = (
        monthly.pivot_table(
            index=["产品名称", "规格", "生产厂家"],
            columns="月份",
            values="月销量",
            aggfunc="sum",
            fill_value=0,
        )
        .reindex(columns=month_range, fill_value=0)
        .sort_index(axis=1)
    )
    amount_matrix = (
        monthly.pivot_table(
            index=["产品名称", "规格", "生产厂家"],
            columns="月份",
            values="月销售额",
            aggfunc="sum",
            fill_value=0,
        )
        .reindex(columns=month_range, fill_value=0)
        .sort_index(axis=1)
    )

    alerts: list[dict[str, object]] = []
    recent_months_list = month_range[-3:]
    recent_months = " / ".join(recent_months_list)
    for product_key, qty_row in qty_matrix.iterrows():
        amount_row = amount_matrix.loc[product_key]
        qty = qty_row.iloc[-3:].tolist()
        amount = amount_row.iloc[-3:].tolist()
        latest_month = recent_months_list[-1]
        recent_qty = " / ".join(f"{x:,.0f}" for x in qty)
        recent_amount = " / ".join(f"{x:,.0f}" for x in amount)
        product_name, spec, manufacturer = product_key

        if qty[0] > qty[1] > qty[2]:
            alerts.append(
                {
                    "预警类型": "连续3个月销量下滑",
                    "产品名称": product_name,
                    "规格": spec,
                    "生产厂家": manufacturer,
                    "最近观察月份": recent_months,
                    "最近3个月销量": recent_qty,
                    "最近3个月销售额": recent_amount,
                    "最新销售月份": latest_month,
                    "第1月销量": qty[0],
                    "第2月销量": qty[1],
                    "第3月销量": qty[2],
                    "第1月销售额": amount[0],
                    "第2月销售额": amount[1],
                    "第3月销售额": amount[2],
                    "销量变化值": qty[2] - qty[0],
                }
            )

        if qty[0] == 0 and qty[1] == 0 and qty[2] == 0:
            prev_positive = qty_row.iloc[:-3]
            positive_months = prev_positive[prev_positive > 0]
            if not positive_months.empty:
                last_sale_month = str(positive_months.index[-1])
                alerts.append(
                    {
                        "预警类型": "连续3个月未销售",
                        "产品名称": product_name,
                        "规格": spec,
                        "生产厂家": manufacturer,
                        "最近观察月份": recent_months,
                        "最近3个月销量": recent_qty,
                        "最近3个月销售额": recent_amount,
                        "最新销售月份": last_sale_month,
                        "第1月销量": qty[0],
                        "第2月销量": qty[1],
                        "第3月销量": qty[2],
                        "第1月销售额": amount[0],
                        "第2月销售额": amount[1],
                        "第3月销售额": amount[2],
                        "销量变化值": qty[2] - qty[0],
                    }
                )

    if not alerts:
        st.info("当前筛选条件下没有触发“连续3个月下滑/未销售”的产品。")
        return

    alert_df = pd.DataFrame(alerts).sort_values(["预警类型", "产品名称", "规格"])
    type_options = ["全部"] + alert_df["预警类型"].drop_duplicates().tolist()
    selected_type = st.selectbox("异常类型", type_options, index=0, key="product_watch_type")
    if selected_type != "全部":
        alert_df = alert_df[alert_df["预警类型"] == selected_type].copy()

    c1, c2, c3 = st.columns(3)
    c1.metric("预警产品数", int(len(alert_df)))
    c2.metric("连续下滑数", int((alert_df["预警类型"] == "连续3个月销量下滑").sum()))
    c3.metric("连续未销数", int((alert_df["预警类型"] == "连续3个月未销售").sum()))

    summary = (
        alert_df.groupby("预警类型")
        .agg(产品数=("产品名称", "count"))
        .reset_index()
        .sort_values("产品数", ascending=False)
    )
    left, right = st.columns([0.8, 1.2])
    with left:
        fig = px.bar(
            summary,
            x="预警类型",
            y="产品数",
            text="产品数",
            color="产品数",
            color_continuous_scale="Sunset",
            title="预警类型分布",
        )
        fig.update_layout(height=320, margin=dict(l=10, r=10, t=48, b=12), coloraxis_showscale=False)
        show_plotly(fig)

    with right:
        falling = alert_df[alert_df["预警类型"] == "连续3个月销量下滑"].copy()
        if not falling.empty:
            falling["显示名称"] = falling["产品名称"].astype(str).str.slice(0, 24) + " | " + falling["规格"].fillna("").astype(str).str.slice(0, 12)
            falling["降幅"] = falling["第1月销量"] - falling["第3月销量"]
            falling = falling.sort_values(["降幅", "第1月销量"], ascending=False).head(12)
            fig = px.bar(
                falling,
                x="降幅",
                y="显示名称",
                orientation="h",
                color="第3月销量",
                color_continuous_scale="OrRd",
                title=f"最近三个月销量降幅 Top{min(len(falling), 12)}",
                hover_data={
                    "产品名称": True,
                    "规格": True,
                    "生产厂家": True,
                    "第1月销量": ":,.0f",
                    "第2月销量": ":,.0f",
                    "第3月销量": ":,.0f",
                    "降幅": ":,.0f",
                },
            )
            fig.update_layout(height=320, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
            show_plotly(fig)
        else:
            st.info("当前筛选结果里没有“连续3个月销量下滑”的产品。")

    st.download_button(
        "导出产品销量异常清单 Excel",
        data=make_excel_bytes(alert_df),
        file_name=f"product_sales_watch_{selected_type}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    display_df = alert_df[
        [
            "预警类型",
            "产品名称",
            "规格",
            "生产厂家",
            "最近观察月份",
            "最近3个月销量",
            "最近3个月销售额",
            "最新销售月份",
        ]
    ].copy()
    st.dataframe(display_df, use_container_width=True, hide_index=True)


def render_hospital_low_margin_warning(df: pd.DataFrame) -> None:
    st.subheader("医院维度低毛利预警")
    threshold = df.attrs.get("low_margin_threshold", 0.02)
    low = df[df["实际无税金额"] > 0].copy()
    low["毛利率"] = low["实际无税毛利"] / low["实际无税金额"]
    low = low[low["毛利率"] < threshold]
    if low.empty:
        st.info("当前筛选条件下没有医院低毛利记录。")
        return
    hospital_low = (
        low.groupby("客户")
        .agg(低毛利销售额=("实际含税金额", "sum"), 低毛利毛利=("实际无税毛利", "sum"), 低毛利记录数=("detail_key", "count"), 涉及产品数=("产品名称", "nunique"))
        .reset_index()
        .sort_values(["低毛利记录数", "低毛利销售额"], ascending=False)
        .head(30)
    )
    left, right = st.columns([1.1, 1])
    with left:
        fig = px.bar(
            hospital_low,
            x="低毛利记录数",
            y="客户",
            orientation="h",
            color="低毛利销售额",
            color_continuous_scale="Sunset",
            title=f"医院低毛利预警（阈值 {threshold:.1%}）",
        )
        fig.update_layout(height=620, yaxis={"categoryorder": "total ascending"}, margin=dict(l=10, r=10, t=48, b=12))
        show_plotly(fig)
        render_chart_download(fig, "hospital_low_margin_warning.png", "dl_hospital_low_margin")
    with right:
        st.dataframe(hospital_low, use_container_width=True, hide_index=True)


def make_excel_bytes(df: pd.DataFrame) -> bytes:
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="筛选结果")
    return output.getvalue()


def make_analysis_pack(df: pd.DataFrame, period_summary: pd.DataFrame, top_n: int) -> bytes:
    output = BytesIO()
    customer = (
        df.groupby("客户")
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"), 未收款=("未收款金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    product = (
        df.groupby(["产品名称", "规格"])
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    salesperson = (
        df.groupby(["业务员", "业务部门"])
        .agg(销售额=("实际含税金额", "sum"), 无税毛利=("实际无税毛利", "sum"), 未收款=("未收款金额", "sum"))
        .reset_index()
        .sort_values("销售额", ascending=False)
        .head(top_n)
    )
    receivable = (
        df[df["未收款金额"] > 0]
        .groupby("客户")
        .agg(未收款金额=("未收款金额", "sum"), 销售额=("实际含税金额", "sum"))
        .reset_index()
        .sort_values("未收款金额", ascending=False)
        .head(top_n)
    )
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="筛选结果")
        period_summary.to_excel(writer, index=False, sheet_name="趋势汇总")
        customer.to_excel(writer, index=False, sheet_name="客户排行")
        product.to_excel(writer, index=False, sheet_name="产品排行")
        salesperson.to_excel(writer, index=False, sheet_name="业务员排行")
        receivable.to_excel(writer, index=False, sheet_name="未收款排行")
    return output.getvalue()


def build_export_name(df: pd.DataFrame, time_grain: str) -> str:
    start = df["业务日期"].min().strftime("%Y%m%d")
    end = df["业务日期"].max().strftime("%Y%m%d")
    dept = "多业务部门" if df["业务部门"].nunique() > 1 else str(df["业务部门"].iloc[0])
    return f"sales_export_{time_grain}_{dept}_{start}_{end}.xlsx"


def main() -> None:
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    st.title("销售分析交互看板")
    action_col, note_col = st.columns([0.22, 0.78])
    with action_col:
        if st.button("刷新最新数据", use_container_width=True):
            st.cache_data.clear()
            st.rerun()
    with note_col:
        st.caption("当前口径：销售金额按价额，毛利/毛利率按底价无税。导入新数据后可点一次“刷新最新数据”。")
    df = load_sales(get_db_signature())
    if df.empty:
        if has_operational_detail_rows():
            with st.spinner("正在恢复看板底表，请稍候..."):
                refresh_dashboard_mart()
                st.cache_data.clear()
            df = load_sales(get_db_signature())
        if df.empty:
            st.warning("暂无可用数据，请先运行初始化或日更脚本。")
            return
    filtered = build_filters(df)
    if filtered.empty:
        st.warning("当前筛选条件下没有数据，请放宽筛选范围。")
        return
    overall_max_date = df["业务日期"].max()
    filtered_max_date = filtered["业务日期"].max()
    st.caption(
        "当前生效筛选："
        f"日期 {filtered.attrs.get('start_date')} 至 {filtered.attrs.get('end_date')} | "
        f"重点范围 {filtered.attrs.get('focus_label', '全量')}"
    )
    st.caption(
        "数据日期确认："
        f"全库最大业务日期 {overall_max_date:%Y-%m-%d} | "
        f"当前筛选最大业务日期 {filtered_max_date:%Y-%m-%d}"
    )

    control1, control2, control3 = st.columns([1, 1, 1])
    with control1:
        time_grain = st.radio("趋势粒度", ["按季度", "按月", "按周", "按日"], horizontal=True)
    with control2:
        top_n = st.slider("排行显示 Top N", min_value=5, max_value=30, value=15, step=5)
    with control3:
        rank_chart_type = st.radio("关键排行图表", ["柱状图", "饼图"], horizontal=True)

    filtered.attrs["rank_chart_type"] = rank_chart_type

    render_metrics(filtered)
    active_view = st.radio(
        "查看模式",
        ["驾驶舱版", "分析明细版"],
        horizontal=True,
        key="dashboard_view_mode",
    )

    if active_view == "驾驶舱版":
        period_summary = compute_period_summary(filtered, time_grain)
        section_title("经营摘要", "把最重要的经营结果、风险和趋势集中在一屏。")
        render_alerts(filtered)
        summary_left, summary_right = st.columns([1.2, 1])
        with summary_left:
            st.markdown("<div class='leader-card'><h3>当前筛选范围</h3><p>"
                        f"时间范围 {filtered['业务日期'].min():%Y-%m-%d} 到 {filtered['业务日期'].max():%Y-%m-%d}，"
                        f"覆盖客户 {filtered['客户'].nunique()} 家、业务员 {filtered['业务员'].nunique()} 人、明细 {len(filtered):,} 行。"
                        "</p></div>", unsafe_allow_html=True)
            trend = render_trend(period_summary, time_grain)
        with summary_right:
            render_comparison_cards(period_summary, time_grain)
            render_yoy_cards(df, filtered, time_grain)
            render_management_summary(filtered, period_summary, time_grain)
            st.download_button(
                "导出当前筛选结果 Excel",
                data=make_excel_bytes(filtered),
                file_name=build_export_name(filtered, time_grain),
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
            st.download_button(
                "导出当前分析包 Excel",
                data=make_analysis_pack(filtered, period_summary, top_n),
                file_name=build_export_name(filtered, f"{time_grain}_分析包"),
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )

        section_title("关键排行", "优先看客户、产品、业务员三个关键贡献面。")
        c1, c2, c3 = st.columns(3)
        with c1:
            render_top_customers(filtered, top_n)
        with c2:
            render_top_products(filtered, top_n)
        with c3:
            render_top_salespeople(filtered, top_n)

        render_sales_share_analysis(filtered)

        section_title("结构与风险", "从业务部门、客户分层和回款风险三个角度看结构性问题。")
        render_department_overview(filtered)
        render_customer_segmentation(filtered)
        render_receivable_tracking(filtered)
        section_title("目标达成", "支持周、月、年目标，统一看业务部门、业务员、客户、产品和厂家达成进度。")
        render_target_progress(filtered)

        with st.expander("查看当前趋势汇总表"):
            st.dataframe(trend, use_container_width=True, hide_index=True)

    else:
        analysis_section = st.radio(
            "分析分区",
            ["快捷视图", "业务与贡献分析", "下钻分析", "专题预警", "风险与明细"],
            horizontal=True,
            key="analysis_section_mode",
        )
        if analysis_section == "快捷视图":
            section_title("快捷视图", "常用明细入口放在前面，适合快速定位问题。")
            render_quick_views(filtered)
        elif analysis_section == "业务与贡献分析":
            section_title("业务与贡献分析", "围绕业务员、客户贡献度和厂家表现展开。")
            render_salespeople(filtered)
            render_customer_contribution(filtered)
            render_product_contribution(filtered)
            render_product_segmentation(filtered)
            render_manufacturer_analysis(filtered, top_n)
        elif analysis_section == "下钻分析":
            section_title("下钻分析", "按客户、业务员、产品、厂家逐层深入。")
            drilldown_mode = st.radio(
                "下钻类型",
                ["客户下钻", "业务员下钻", "产品下钻", "厂家下钻"],
                horizontal=True,
                key="drilldown_mode",
            )
            if drilldown_mode == "客户下钻":
                render_drilldown(filtered)
            elif drilldown_mode == "业务员下钻":
                render_salesperson_drilldown(filtered)
            elif drilldown_mode == "产品下钻":
                render_product_drilldown(filtered)
            else:
                render_manufacturer_drilldown(filtered)
        elif analysis_section == "专题预警":
            section_title("专题预警", "把低毛利、未收款等专题风险单独拆开。")
            warning_section = st.radio(
                "预警类型",
                ["厂家维度低毛利预警", "产品维度低毛利预警", "产品未收款预警", "产品销量异常监测", "医院维度低毛利预警"],
                horizontal=True,
                key="warning_section_mode",
            )
            if warning_section == "厂家维度低毛利预警":
                render_manufacturer_low_margin(filtered)
            elif warning_section == "产品维度低毛利预警":
                render_product_low_margin_warning(filtered)
            elif warning_section == "产品未收款预警":
                render_product_receivable_warning(filtered)
            elif warning_section == "产品销量异常监测":
                render_product_sales_watch(filtered)
            else:
                render_hospital_low_margin_warning(filtered)
        else:
            section_title("风险与明细", "最后再落到记录层，便于复核。")
            render_risks(filtered)
            with st.expander("系统导入信息"):
                render_import_status()


if __name__ == "__main__":
    main()
