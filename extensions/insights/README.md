# Insights · 私人助理的本地记录与分析

独立示例扩展，适合单人 Linux 环境。仅需 Python 3.11+ 标准库和系统时区数据（Asia/Shanghai）。不访问网络、日历、邮件或模型，不随主包安装，也不注册 MCP 工具。对话助手可以把本人提供的事实整理为 JSON，用返回的编号和证据解释建议。无需安装 CalDAV。

## 安装与试用

从仓库根目录执行。请在自己的账户下使用独立私有目录，不要在 Git 工作树或共享目录中保存真实记录。

```sh
APP="$HOME/.local/share/mango-insights"
install -d -m 700 "$APP"
install -m 600 extensions/insights/insights.py "$APP/insights.py"
python3 -B "$APP/insights.py" <<'JSON'
{"op":"列表","source":"webchat"}
JSON
```

每次从标准输入读一个 JSON 对象，成功返回 JSON，拒绝或错误退出码 2。下面的虚构案例只做临时分析，不新增记录：

```sh
python3 -B "$APP/insights.py" <<'JSON'
{"source":"webchat","op":"价值","name":"示例服务","start":"2025-01-01","end":"2025-01-31","preview":[{"type":"消费","name":"示例服务","day":"2025-01-03","evidence":"本人核对一月付款","kind":"付款","currency":"CNY","amount":"30"},{"type":"使用","name":"示例服务","start":"2025-01-01","day":"2025-01-31","uses":6,"evidence":"一月本人使用统计"}]}
JSON
```

预期为同期付款每次使用 5.00 元，不等于按服务期限摊销。退款、待核实交易、缺金额或疑似重复付款会阻止该比值。不同币种不相加。

## 助手接入约定

- 仅限已验证的本人私聊。`source` 只接受 `webchat` 或 `weixin`，是来源标签，不是登录认证。`explicit` 也是调用方声明，不是人工确认机制。由宿主实施身份和授权检查；不要开放给多人或不可信代理。用固定可执行文件和参数，JSON 走 stdin，不拼 shell。只读请求不建业务记录，明确要保存才写入。
- `列表` 可加 `type`、名称子串 `name`、`offset`，每页 15 条。`详情` 要 `id`。报告使用精确 `name`，可加 `start` 和 `end`（北京时间闭区间，不晚于今天）。可传 `preview` 数组（1–100 条下述 data），只分析临时数据，不混入台账，编号从 1 开始。先按来源去重；临时分析不做全部写入冲突检查。
- 写前读取 `rev`，核实同名记录。`新增` 用 `{"source":"webchat","op":"新增","explicit":true,"rev":0,"data":{...}}`（示意结构，版本用当前整数）。`更正` 另给原 `id` 和完整同类型 data，生成新编号。`撤销` 给原 `id` 不给 data，保留历史。核查回读结果；版本冲突、超时或不确定先查，不盲重试。
- data 公共字段 `type`、`name`（主题名，≤60 字）、`day`（事实日期 YYYY-MM-DD）、`evidence`（简短脱敏来源）。其他文本不超过 240 字。未知可选项省略，不能当零。金额用非负十进制字符串，`currency` 取 CNY、USD、EUR、HKD、GBP、JPY；日元整数，其他至多两位小数。

## 报告和数据类型

1. **保修** → `物品`：`model`、`state`（持有/候选/转出/未知）；可选 `bought`、`start`、`end`、`basis`、`mail`（本地来源整数编号，不读邮件）。日期范围不代表条款认可，收据也不能证明仍持有。
2. **比价** → `报价`：`model`、`spec`、`currency`、`compatible`（是/否/未知），可选 `price`、`extra`、`valid`。报告另给 `budget`、`currency`、`purpose`、`constraint`。助手先查兼容性及全部附加成本。未注明有效期只认采价日；按同规格比较，过期、冲突、成本缺项不排名。结合现有设备讨论不买的选择。
3. **价值** → `消费`：`kind`（付款/退款/续费预告/待核实）、`currency`，可选 `amount`、`mail`。`使用`：`start`、`uses`，`day` 为窗口末日。报告必须给起止日期；只取完全同窗的使用记录。疑似同日同额重复项另列，不自动冲账。
4. **回看** → `决策`：`need`、`options`、`choice`、`why`、`review`，可选 `result`。保留当时取舍和重评条件，不自动跟踪。
5. **复用 / 草稿** → `经验`：`symptom`、`action`、`test`、`scope`，已核实才填 `cause`。草稿另给经验 `id`。先核实结果与适用条件，内部初稿须人工脱敏、复核来源；不会自动发布。
6. **分析** → `活动`：`status`（计划/完成/延期/部分/取消/未知）；可选 `planned`、`actual`（整数分钟）、`reason`、`energy`（自评 1–5）、`outcome`、成组的 `metric`、`hit`、`total`。只有完成或部分可带实绩。只对配对记录计算时间差。趋势看最近三个有记录月份，各至少两个活动日；表现比较另需同指标每月两天且至少五个样本。缺月、重叠时段和条件变化需人工解释，不能由日程推断实际投入。

## 隐私与测试

脚本会在同目录创建明文 `insights.sqlite`，包括逻辑撤销前的历史。不要提交、同步或公开数据库及其临时文件。输入过滤不保证脱敏，不传凭证、原始日志、私人链接或完整身份信息。升级前停止写入并私下备份数据。扩展不执行交易、提醒或发布。

在项目测试环境中运行 `python -m pytest -q extensions/insights`。测试使用内存或临时目录，不需要私人数据。
