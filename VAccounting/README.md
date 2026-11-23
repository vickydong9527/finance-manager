# VAccounting — 面向美国中小企业的财务管理系统

全栈 Web 应用：前端页面 + 后端 REST API + SQLite 数据库 + 复式记账业务逻辑。
**零第三方依赖**：只需要 Python 3.9+（标准库），不需要 npm / pip install。

## 快速开始

```bash
python3 server.py                 # 打开 http://127.0.0.1:8000 ，首次进入会引导创建公司和管理员
python3 server.py --demo          # 或：自动创建演示公司（demo@vaccounting.local / demo12345）和示例数据
```

可选环境变量：`VACCOUNTING_DB`（数据库路径，默认 `data/vaccounting.db`）、`VACCOUNTING_HOST`、`VACCOUNTING_PORT`、
`VACCOUNTING_SECURE_COOKIE=1`（通过 HTTPS 反向代理部署时开启）。

## 功能

| 模块 | 内容 |
|---|---|
| 仪表盘 | 现金、应收/应付（含逾期）、本月/本财年净利润、12 个月收支图、费用排行、即将到期的发票和账单 |
| 销售 | 报价单（一键转发票）、客户、发票（多行明细、销售税、免税客户、账期自动算到期日）、收款（支持部分收款）、信用单/折扣/坏账冲减、定期发票、编辑/作废、打印/另存 PDF |
| 采购 | 供应商（含 1099 标记和 TIN）、账单（AP，可按商品收货入库）、付款（银行/信用卡）、日常费用、定期账单、收据/合同附件 |
| 成本核算 | 商品与库存（移动加权平均成本）、销售自动结转销货成本(COGS)、盘点/报损调整、低库存提醒、项目/工单成本（收入 vs 成品+账单+费用）、预算对比；报表：商品毛利、库存估值（与总账核对）、项目盈利 |
| 会计 | 美式科目表（可增删改）、手工日记账（借贷平衡校验）、冲销、总账明细（含滚动余额） |
| 银行对账 | CSV 导入（自动识别列/去重）+ 手动录入流水；自动匹配账本；一键为漏记的流水建账；月末勾对到差额为 $0.00 后完成对账；可撤销最近一次 |
| 报表 | 损益表、资产负债表、现金流量表、试算平衡表、应收/应付账龄、销售税汇总、1099 供应商付款、总账；全部可导出 CSV、可打印 |
| 税务与期末 | 销售税缴纳记录与冲销、可自维护的税率表（客户默认税率）、1099 报表含地址/TIN、**年度结账**（结转留存收益，可重开） |
| 数据迁移 | CSV 批量导入客户、供应商、科目表、期初余额（预览、查错、去重、可自动平衡到所有者权益） |
| 管理 | 公司设置、财年起始月、**锁账日期**、团队与角色、改密码、数据库备份下载 + 每日自动备份(保留14份)、操作审计日志 |

## 记账逻辑（所有数据以复式分录为准）

- 发票：借 应收账款 / 贷 收入科目（按行）+ 销售税应付
- 收款：借 银行 / 贷 应收账款
- 账单：借 费用科目（按行）/ 贷 应付账款；付款：借 应付账款 / 贷 银行或信用卡
- 费用：借 费用科目 / 贷 银行或信用卡
- 金额全部以**整数分**存储，杜绝浮点误差
- 作废、编辑、冲销一律通过**反向分录**完成，不删除历史；锁账日期之前的期间不允许任何改动
- 报表直接从分录汇总，因此试算表/资产负债表恒平衡（页面会在不平衡时报警）

## 角色与安全

- `admin` 全部权限；`accountant` 可录入/修改交易；`viewer` 只读
- PBKDF2-SHA256 密码哈希（20 万次迭代），HttpOnly + SameSite=Strict 会话 Cookie，会话令牌仅存哈希
- 所有写请求必须带自定义请求头（防 CSRF）；登录失败 5 次锁定 5 分钟；严格 CSP 与安全响应头
- 所有 SQL 使用参数化；前端所有动态内容经过转义

## 目录结构

```
server.py         后端：数据库结构、记账逻辑、REST API、静态文件服务
static/           前端（无需构建）：index.html, app.css, app.js(核心), sales.js, books.js, banking.js, cost.js, more.js, main.js
Dockerfile, docker-compose.yml
tests_api.py      接口端到端测试（60+ 断言，含账务平衡、权限、锁账、作废）
tests_ui.py       浏览器冒烟测试（需要 playwright）：所有页面和主要流程
```

运行测试：`python3 tests_api.py`，`python3 tests_ui.py`。

## 成本与库存怎么用

1. **Products & stock → New product**：类型分「服务」「库存商品」「非库存商品」。库存商品按**移动加权平均成本**核算。
2. **进货**：录入账单时选择该商品并填数量和金额 → 入库，借「库存」贷「应付账款」，此时不计入费用。
3. **销售**：发票里选商品自动带出价格/科目；开票时按当时平均成本自动记 借「销货成本」贷「库存」。库存不足会被拒绝（不允许负库存）。
4. **作废/修改**发票或账单会同步还原库存与成本；已被卖出的进货不能作废。
5. **盘点**：Adjust stock 可增减库存（期初库存、盘盈盘亏、报损），自动生成分录。
6. **项目**：发票、账单、费用都可归到项目；项目页显示收入、成本构成（商品成本/账单/费用）、利润、毛利率、预算使用进度。
7. 报表：Product Margins（各商品收入、成本、毛利率）、Inventory（库存估值并与总账库存科目核对，差额应为 0）、Projects。

## 银行对账怎么用

1. **Banking → 选账户 → Import CSV**：上传银行导出的 CSV（或粘贴文本）。系统自动识别日期/描述/金额（或"支出/收入"两列）列，可手动改列、翻转符号（信用卡对账单常见）。重复导入同一文件不会重复入库。
2. **自动匹配**：导入后（或点 Auto-match）按"金额完全相同、日期相差 ≤ 5 天"匹配账本里的收款/付款/费用。
3. **逐笔处理未匹配的**：Match（手动选账本记录）、Create entry（如银行手续费，一键建成费用/分录并自动匹配）、Ignore（忽略）、或手动 Add transaction 录入流水。
4. **Reconcile**：填写对账单截止日期与期末余额，勾选对账单上出现的账本交易（已匹配的自动勾选），差额为 $0.00 时 Finish。已对账的交易不可作废或修改；需要时可 Undo 最近一次对账。
5. 信用卡账户同样支持（余额按"欠款"口径）。

## 主要 API（均为 JSON，`/api` 前缀）

`GET /status` · `POST /auth/{setup,login,logout,password}` · `/users` · `/company` · `/accounts` · `/contacts` ·
`/invoices` `/bills`（`POST /:id/payments`、`POST /:id/void`）· `POST /payments/:id/void` · `/expenses` ·
`/journal`（`POST /:id/reverse`）· `/reports/{pnl,balance-sheet,cash-flow,trial-balance,ar-aging,ap-aging,sales-tax,1099,ledger}` ·
`/bank/*`（accounts、lines、import、auto-match、ledger、reconcile、history）· `/dashboard` · `/audit` · `/backup` · `POST /demo`

## Docker 部署

```bash
docker compose up -d --build     # http://localhost:8000 ，数据和自动备份在 volume vaccounting-data（/data）
```

## 上线前须知

1. 放在 Nginx/Caddy 等反向代理之后启用 HTTPS，并设置 `VACCOUNTING_SECURE_COOKIE=1`
2. 定期在「设置 → 数据」下载备份（或直接备份 `data/vaccounting.db`）
3. 当前为**单公司**模型（一个数据库一家公司）；多公司可部署多个实例
4. 销售税率由你自己维护（税率表），**不会按地址自动查税率**；自动查税需接入 Avalara/TaxJar 等服务
5. 库存的当前限制：单仓库、不支持批次/序列号、不支持负库存、退货不会自动入库（请用 Adjust stock 调整）
6. 暂未包含：邮件发送发票/账单（需要 SMTP 配置）、忘记密码自助重置（目前由管理员在 Team 里重置）、多公司、PostgreSQL
7. 本系统不能替代报税软件/会计师

## 后续可扩展

银行直连（Plaid 等自动拉取流水）、发票邮件发送与在线支付（Stripe）、工资单、多币种、
固定资产折旧、供应商信用单、客户预付款、多仓库与批次库存、多公司、PostgreSQL。
