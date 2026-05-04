# Mail.app 自动更新设置说明

## 目标

收到销售系统相关邮件后，Mail.app 自动把附件保存到本地收件箱目录：

- `/Users/renkehuai/LocalData/sales-dashboard/mail-inbox`

后台服务每 5 分钟会自动检查一次该目录，并执行：

- `销售结算明细查询...` -> 转入 `daily`
- `底价销售发票决策分析报表...` -> 转入 `reference`
- 然后自动执行日更

## 已准备好的脚本

Mail 规则中请选择这个 AppleScript：

- `/Users/renkehuai/Library/Application Scripts/com.apple.mail/销售系统保存附件.scpt`

## 推荐规则

建议在 `Mail -> 设置 -> 规则` 中新建一条规则：

- 名称：`销售系统附件入库`

### 条件

推荐先用最稳的一组条件：

满足以下任意条件：

- 发件人包含你自己的发件邮箱
- 主题包含 `销售更新`
- 主题包含 `销售明细`
- 主题包含 `底价表`

如果你只会从一个固定邮箱发送，最简单的是：

- 发件人是你的固定邮箱

### 动作

选择：

- `运行 AppleScript`

脚本选：

- `销售系统保存附件.scpt`

## 附件命名要求

后台自动识别目前按附件文件名判断：

- 销售明细：
  - 文件名包含 `销售结算明细查询`
- 底价表：
  - 文件名包含 `底价销售发票决策分析报表`

如果附件文件名不包含这些关键词，附件会保留在：

- `/Users/renkehuai/LocalData/sales-dashboard/mail-inbox`

不会自动导入。

## 自动处理结果

处理完成后：

- 原附件会移到：
  - `/Users/renkehuai/LocalData/sales-dashboard/mail-archive`
- 销售明细会复制到：
  - `/Users/renkehuai/LocalData/sales-dashboard/input/daily`
- 底价表会复制到：
  - `/Users/renkehuai/LocalData/sales-dashboard/input/reference`

## 后台服务

后台自动更新服务每 5 分钟执行一次。

### 启用脚本

- `/Users/renkehuai/Projects/sales-dashboard/sales_system/install_mail_auto_update.command`

### 关闭脚本

- `/Users/renkehuai/Projects/sales-dashboard/sales_system/uninstall_mail_auto_update.command`

### 日志

- `/Users/renkehuai/LocalData/sales-dashboard/state/mail_auto_update.log`

## 首次测试建议

建议第一次先发一封测试邮件，附件带：

- 一个 `销售结算明细查询...xlsx`
- 一个 `底价销售发票决策分析报表...xlsx`

观察顺序：

1. 附件是否出现在 `mail-inbox`
2. 5 分钟内是否被移到 `mail-archive`
3. 对应文件是否进入 `daily/reference`
4. 看板是否完成更新
