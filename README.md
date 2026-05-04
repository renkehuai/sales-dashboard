# 销售分析系统

本项目用于在 macOS 本地维护一个可日更的销售分析系统。

## 功能

- 导入历史销售 Excel，建立本地数据底座
- 每天将新增 Excel 放入 `daily` 目录后自动增量更新
- 自动生成汇总分析表
- 自动生成本地 HTML 可视化看板
- 自动生成可筛选、可联动的交互式看板

## 数据目录

- 数据根目录：`/Users/renkehuai/Documents/sales_system_data`
- 历史数据：`/Users/renkehuai/Documents/sales_system_data/raw/history`
- 日增数据：`/Users/renkehuai/Documents/sales_system_data/raw/daily`
- 已处理归档：`/Users/renkehuai/Documents/New project/.sales_system_state/archive`
- 输出目录：`/Users/renkehuai/Documents/sales_system_data/output`
- 主数据映射规则：`/Users/renkehuai/Documents/New project/sales_system/master_data_mapping.csv`
- 目标文件目录：`/Users/renkehuai/Documents/sales_system_data/raw/targets`

## 使用方式

首次初始化：

```bash
python3 sales_system/run_daily.py --mode init
```

日常更新：

```bash
python3 sales_system/run_daily.py --mode daily
```

重建全部底座：

```bash
python3 sales_system/run_daily.py --mode rebuild
```

## 输出结果

- 数据库：`/Users/renkehuai/Documents/New project/.sales_system_state/sales_system.db`
- 汇总 Excel：`/Users/renkehuai/Documents/New project/.sales_system_state/sales_analysis_tables.xlsx`
- 静态看板：`/Users/renkehuai/Documents/New project/.sales_system_state/dashboard.html`
- 日志：`/Users/renkehuai/Documents/New project/.sales_system_state/update_log.csv`
- Streamlit 看板入口：`/Users/renkehuai/Documents/New project/sales_system/dashboard_app.py`

## 主数据映射修正

如果历史数据里有客户名称、业务员、业务部门、河南业务单元写法不统一，不需要逐个改原始 Excel，可以直接维护映射规则：

1. 打开 `sales_system/master_data_mapping.csv`
2. 按行填写：
   - `字段`：支持 `客户`、`业务员`、`业务部门`、`河南业务单元`
   - `原值`：原始名称，必须精确匹配
   - `新值`：希望统一成的名称
   - `启用`：填 `是`
3. 保存后执行重建：

```bash
python3 sales_system/run_daily.py --mode rebuild
```

说明：

- 映射规则在导入时自动生效，`init`、`daily`、`rebuild` 都会读取
- 已经入库的历史数据如果想整体改名，必须执行一次 `rebuild`
- 同一字段如果配置多行，以文件里最后一条为准

## 目标管理

目标文件统一放在：

- `/Users/renkehuai/Documents/sales_system_data/raw/targets`

支持的目标周期：

- `周`
- `月`
- `年`

支持的目标对象类型：

- `部门`
- `业务员`
- `客户`
- `产品`
- `厂家`

说明：

- 看板中的 `业务部门` 使用合并后的管理口径
- 当前映射规则为：
  - `医院一部（省直）/医院一部(省直)`、`特药一部` -> `医疗业务一部`
  - `医院二部（市直）/医院二部(市直)`、`特药二部` -> `医疗业务二部`
  - `医院三部（市外）/医院三部(市外)`、`特药三部` -> `医疗业务三部`
- 看板中的 `业务单元` 仍保留销售明细里的 `河南业务单元`，用于单独查看医院/特药拆分表现
- 如果某条记录没有 `河南业务单元`，会回退使用原始 `业务部门`
- 目标模板里的 `部门` 目标对象，按合并后的 `业务部门` 口径统计

建议字段：

- `目标周期`
- `周期值`
- `目标对象类型`
- `目标对象名称`
- `销售金额目标`
- `毛利目标`
- `回款目标`
- `启用`
- `备注`

周期值格式建议：

- 周：`2026-W11`
- 月：`2026-03`
- 年：`2026`

目标更新后，直接运行桌面快捷方式“销售更新并打开看板”即可自动读取。

## 当前技术方案

- `sqlite3`：本地数据底座
- `pandas`：数据处理与分析汇总
- `openpyxl`：Excel 读写
- `Streamlit + Plotly`：交互式看板
- 原生 `HTML/CSS/SVG`：静态看板输出

## 双击启动

- 直接打开看板：`/Users/renkehuai/Documents/New project/sales_system/start_dashboard.command`
- 先更新再打开：`/Users/renkehuai/Documents/New project/sales_system/update_and_open.command`
