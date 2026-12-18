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
| 现金与每日销售 | 现金/刷卡/支票销售当场记为收入（销售税自动拆出）、现金抽屉账户（应有余额）、存款到银行（刷卡批次可扣手续费）、抽屉盘点（短款/溢款自动入账到 Cash Over/Short）、存款与银行对账单核对、异常提醒（作废的销售、对不上的存款、未盘点、短款）；报表：各支付方式收款（Money Received）、现金抽屉流水（Cash Drawer） |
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
static/           前端（无需构建）：index.html, app.css, app.js(核心), sales.js, books.js, banking.js, cost.js, more.js, cash.js, owner.js(老板首页), household.js(多账本+家庭版), main.js
Dockerfile, docker-compose.yml
tests_api.py      接口端到端测试（60+ 断言，含账务平衡、权限、锁账、作废）
tests_ui.py       浏览器冒烟测试（需要 playwright）：所有页面和主要流程
```

运行测试：`python3 tests_api.py`，`python3 tests_ui.py`。

## 多个账本：公司、另一家公司、家庭记账

一个登录可以管理**多套完全独立的账本**（每套有自己的科目、客户、分录、报表和权限）：

- 登录后，左侧菜单顶部的下拉框切换账本，或选 “＋ New books…” 新建。类型有两种：**Business（公司）** 和 **Family（家庭）**。
- **家庭账本**使用家庭科目（房租/房贷、水电、餐饮、交通、保险…），菜单与首页也换成家庭版：本月收入/支出/结余与储蓄率、支出去向、**月预算进度**、各账户余额与**净资产**、近期活动；页面有 Spending（支出）、Income（收入）、Transfers（账户间转账，如存钱、还信用卡）、Budget（月预算）、Accounts & net worth。家庭账本同样支持银行对账单导入与匹配。
- **每个账本单独授权**：同一个人可以在公司 A 是管理员、在公司 B 是只读、在家庭账本是管理员；邀请时若对方已有登录，直接授予该账本权限，不需要新密码。管理员只能重置“其所有账本都由你管理”的人的密码。
- 备份：每个账本一个数据库文件（`data/` 下，第一个账本是 `vaccounting.db`，其余在 `data/books/`），另有 `registry.db` 保存登录账号和账本目录；服务器每天为每个账本和 registry 各存一份到 `data/backups/`（各保留 14 份）。Settings → Data 可下载当前账本的备份，或“归档”（隐藏，不删除）不再用的账本。
- **从旧版本升级**：第一次启动时，原来的单账本数据库自动变成第一个账本，原有用户和角色原样带过去；升级后需要重新登录一次。
- `python3 server.py --demo` 会同时生成一个演示公司账本和一个演示家庭账本。

## 老板首页与菜单

系统默认就是给老板看账用的：

- **Home（首页）**：打开就能看到——本月的收款、销售、支出、工资、利润（各自和上月同期、去年同期对比涨跌）；手头有多少钱；收款是现金/刷卡/支票/转账各占多少；**需要你留意的事**（逾期发票和账单、对不上的现金/存款、被作废或修改的交易、异常大额支出、低库存、欠州政府的销售税等，点一下直接跳转）；谁欠你、你欠谁（逾期的排前面）；最近 6 个月走势；**最近谁改了什么**。可用 ‹ › 翻看以前的月份，手机上同样好用。
- **菜单**：按老板的思路分组（Sales & cash / Spending / Bank / Stock & jobs / Reports），会计才用的（科目表、日记账、定期项目）收进折叠的 “For your accountant”。
- **Reports**：先是一个用大白话描述的报表目录（“Did the business make money?”“Who owes you”…），点进去才是具体报表。

## 成本与库存怎么用

1. **Products & stock → New product**：类型分「服务」「库存商品」「非库存商品」。库存商品按**移动加权平均成本**核算。
2. **进货**：录入账单时选择该商品并填数量和金额 → 入库，借「库存」贷「应付账款」，此时不计入费用。
3. **销售**：发票里选商品自动带出价格/科目；开票时按当时平均成本自动记 借「销货成本」贷「库存」。库存不足会被拒绝（不允许负库存）。
4. **作废/修改**发票或账单会同步还原库存与成本；已被卖出的进货不能作废。
5. **盘点**：Adjust stock 可增减库存（期初库存、盘盈盘亏、报损），自动生成分录。
6. **项目**：发票、账单、费用都可归到项目；项目页显示收入、成本构成（商品成本/账单/费用）、利润、毛利率、预算使用进度。
6b. **工程单（接活先记账）**：项目升级成"一单一个账"——合同金额、起止日期、工地地址、保留金比例（客户扣的尾款，如 10%）；
   - **分期收款计划**：订金 / 进度款 / 尾款 / 保留金释放，每一步点 “Bill now” 才开发票、才记收入（签合同本身不入账，这是正规做法）；显示已开票、已收、还没开的、客户欠的、被扣的保留金；
   - **先干活后开票**：记录“完成了多少 %”，系统算出已完成但还没开票的金额，并在首页提醒；
   - **按单给工人付钱**：支票 / 转账 / 现金（现金从现金抽屉扣），记入这一单的成本，同时算进首页“工资”；作废后自动从成本中扣除；
   - 首页有“Jobs in progress”：每单合同、已开票、已收、成本；成本超预算会提醒。
   - 说明：这里只**记录**给工人的钱，不计算代扣税，也不申报 941 / W-2 / 1099；请交给会计或工资服务处理。
### 新增:工人 / 变更单 / 打印 / 手机 / 中文 / 年底打包

1. **工人和 1099**(菜单:开销 → Workers & 1099):每个工人一份档案(电话、地址、SSN/EIN、类型、W-9 是否已收和日期)。在工程单里按单给工人付钱(支票、转账、现金)时,系统自动归到这个人名下;每人每年的付款合计(现金单独列出)实时累计,到 $500 提醒,到 $600 标为“需要报 1099-NEC”,缺 W-9/税号时标红;公司类型(corporation)标为通常免报。信用卡付款不计入(由刷卡公司报)。1099 报表也带上 W-9 状态和现金部分。**只记录事实,不代为申报 1099 / W-2 / 941。**
2. **变更单**(工程单页):客户加活或减活就记一条(原因、金额、日期,金额可为负),已批准的自动调整合同总额并保留原合同金额;“等客户确认”的不影响合同,确认后一键生效;可同时加一个收款步骤。删除变更会退回合同金额(不会低于已开票金额)。
3. **打印/发给客户**:发票页的 Print / PDF 现在带公司抬头,并在发票下方附“工程摘要”(原合同、变更、合同总额、累计已开票、已收、还没开票、被扣保留金)。工程单页新增 **Job statement**:给客户的对账单(合同与变更、收款计划、已付、现在应付)。用浏览器“打印 → 另存为 PDF”即可。
4. **估价单一键转工程单**:估价单页 **Create job**,按报价金额建工程单并生成收款计划(30/40/30、50/50、三等分,或以后再加)。
5. **手机拍照记账**(菜单:Snap a receipt):拍收据、填金额、选类别/付款账户/工程单,几秒钟记完;照片自动压缩并附到这笔支出上。可“添加到手机主屏幕”(见 DEPLOY.md)。
6. **中文界面**:侧边栏底部 English / 中文 切换。菜单、按钮、表头、报表、提示、空状态都已翻译;你自己录的客户名、备注、科目自定义名称保持原样;少数服务器返回的英文报错不翻译。要补翻译,编辑 `static/i18n-zh.js` 里的 `"English": "中文"` 即可。
7. **手机和远程访问**:见 `DEPLOY.md`(Tailscale 或 Caddy 自动 HTTPS);新增环境变量 `VACCOUNTING_TRUST_PROXY=1`(在 HTTPS 代理后面使用真实访问 IP)。
8. **年底打包给会计**(Workers 页或 Reports 页):一个 Excel,含利润表、资产负债表、试算平衡表、应收/应付账龄、销售税、1099 名单、工人付款明细、各工程单汇总、全年日记账。

7. 报表：Product Margins（各商品收入、成本、毛利率）、Inventory（库存估值并与总账库存科目核对，差额应为 0）、Projects。

## 现金收入怎么记（老板查账用）

原则：**现金收入和刷卡一样，照常记为收入并计销售税**，不要不记。系统帮你做的是"防漏记、对得上"：

1. **Cash & daily sales → Record a sale**：按天记现金/刷卡/支票销售，自动拆出销售税；现金进入「Cash on Hand」，刷卡和支票先进「Undeposited Funds」。记录人会留痕，作废的销售会被标记。
2. **发票客户用现金付款**：收款时方式选 Cash，会自动选中现金抽屉账户。用现金付的账单/费用，付款账户也可选 Cash on Hand。
3. **存款**：Cash drawer & deposits → Make a deposit。存款金额不能超过账上记录的现金（超出说明有销售没记，要先补记）；刷卡批次可填手续费，只有净额进银行。
4. **与银行核对**：导入银行对账单（Banking）后，存款会自动匹配并显示 “On bank statement”；超过 5 天没匹配会提醒。
5. **盘点抽屉**：Count the drawer，先数钱再输入，系统对比账上应有金额，差额可一键计入 Cash Over/Short。
6. **看报表**：Reports → Money Received（每月现金/刷卡/支票/转账各收多少与占比）、Cash Drawer（抽屉每月进出，期末余额 = 应有现金）。

> 提示：现金收入在美国同样是应税收入，需如实申报；本系统不提供、也不支持"另一套"报税数字。具体申报口径请咨询你的会计师。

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
3. 多公司/家庭：用账本切换（见上）；每个账本是独立数据库文件，登录账号集中在 registry.db，一并备份
4. 销售税率由你自己维护（税率表），**不会按地址自动查税率**；自动查税需接入 Avalara/TaxJar 等服务
5. 库存的当前限制：单仓库、不支持批次/序列号、不支持负库存、退货不会自动入库（请用 Adjust stock 调整）
6. 暂未包含：邮件发送发票/账单（需要 SMTP 配置）、忘记密码自助重置（目前由账本管理员在 Team 里重置）、PostgreSQL、跨账本的合并报表
7. 本系统不能替代报税软件/会计师

## 后续可扩展

银行直连（Plaid 等自动拉取流水）、发票邮件发送与在线支付（Stripe）、工资单、多币种、
固定资产折旧、供应商信用单、客户预付款、多仓库与批次库存、多公司、PostgreSQL。

### Daily bookkeeping
Open **Daily bookkeeping** in either business or household books. Use Add expense, Add income, or Transfer to post into the existing ledger. Enter a memo/note in the existing entry form. Select Files on the saved entry to upload multiple receipts or documents (5 MB each). Existing expense, bill and invoice attachments are included in the unified list. Choose a date range (inclusive), current day/week/month/quarter/year or all records, source or search; Excel and ZIP export the same filtered journal without the legacy journal list's 300-entry limit. XLSX contains Summary, Transactions, Journal lines and Attachments sheets. ZIP also contains original attachment bytes indexed by attachment ID. Totals are net revenue/expense postings, including reversals and closing entries, not cash flow or tax-return totals. Exports operate on the selected book. No third-party runtime packages are required. For large books, exports are currently generated in memory. Files are downloaded rather than rendered inline. Run `python tests_bookkeeping.py` for the new API smoke test.
