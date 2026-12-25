# Mango CalDAV

把「接下来四周，每周六上午练习一小时，当晚整理笔记」变成一组可核对、可延期、可撤销的日程和待办。AI 负责理解需求，Mango 负责冲突检查、写入和回读。**先预览，由本人确认后才修改远程日历。**

A single-user CalDAV toolkit for AI assistants. Includes a Chinese CLI, a local stdio MCP server and an [agent skill](skills/mango-caldav/SKILL.md). No model API key required. [Agent setup →](AGENTS.md)

## 功能

- `/cal`：查日、周日程，新增、改期、删除、30 天内从本地回收站恢复；支持地点、备注、链接和显示提醒。
- `/todo`：按日期、逾期、完成状态查看；新增、完成、延期，支持无截止日或指定截止时刻。
- `/plan`：混合日程和待办，按周展开，最多 48 项。可整组延期、撤销和恢复。只调整未来未完成项；跨端修改、冲突或重复会阻止相应操作。

**适用环境**：单人、Linux、Python 3.11+，固定北京时间 `Asia/Shanghai`。已有一个同时允许 `VEVENT` 和 `VTODO` 的 CalDAV 集合，支持 Basic Auth、REPORT 和 ETag 条件写入。用 Radicale 3.x 测试，其他服务未验证。建议先新建测试日历。原生 Windows 请使用 WSL。提醒由同步客户端处理，不含独立推送、邮件、微信、复盘或笔记服务。

**可选独立扩展**：[Insights · 生活决策与经验复用](extensions/insights/) 支持本地比价、订阅价值、经验草稿和实际投入分析。单独安装，不连接 CalDAV，不改变上述功能。

## 1. 安装

```bash
git clone https://github.com/TeohZY/mango-caldav.git
cd mango-caldav
python3 -m venv .venv
source .venv/bin/activate
python -m pip install '.[mcp]'
mango-caldav /plan 帮助
```

只用 CLI 可将 `'.[mcp]'` 换成 `.`。若 Debian 缺少 venv，先安装对应 Python 版本的 `python3-venv`。也可使用 `uv venv --python 3.13` 和 `uv pip install '.[mcp]'`。

## 2. 本人配置账户

以下用 Bash。将示例 URL 换为服务端提供的**日历集合**地址，不是登录页、用户目录或 ICS 订阅地址。路径每段仅用英文、数字和 `._@+-`，末尾保留 `/`。远端只接受 HTTPS，回环测试可使用 HTTP。不会自动发现集合或跟随跳转。

```bash
export MANGO_CALDAV_URL='https://calendar.example.org/alice/personal/'
export MANGO_CALDAV_USER='alice'
export MANGO_PASSWORD_FILE="$HOME/.config/mango-caldav/password"
# 仅首次设置。请本人在终端操作，不要把密码发给 AI。
(umask 077; set -eC; mkdir -p "$(dirname "$MANGO_PASSWORD_FILE")"; read -rs -p 'CalDAV app password: ' pw; echo; printf '%s' "$pw" > "$MANGO_PASSWORD_FILE")
mango-caldav /cal 今天
mango-caldav /todo 列表
```

密码文件须归当前用户所有且权限为 `600`。已有文件不会覆盖；也支持由秘密管理器注入 `MANGO_CALDAV_PASSWORD`，文件优先。新终端须重新激活环境并配置上面三个 `export`。不要将密码放入仓库或命令参数。

## 3. 第一个计划

```bash
# 未来第 7 天，14:00 起；若冲突，换个时间
DAY=$(python -c 'from datetime import datetime,timedelta;from zoneinfo import ZoneInfo;print(datetime.now(ZoneInfo("Asia/Shanghai")).date()+timedelta(days=7))')
mango-caldav "/plan 预览 阅读 | 日程 $DAY 14:00-15:00 阅读 提前15分钟 共4周 | 待办 $DAY 19:00 整理笔记 共4周"
mango-caldav /plan 待确认
```

预览应列出 8 项，尚未写入远端。**本人**在同一主机、同一用户和相同配置的交互终端输入 `mango-caldav /plan 确认 NNNN`，将 `NNNN` 换成刚看到的四位码，再核对后输入 `yes`。不需要则用 `取消`。10 分钟后过期，确认码只用一次。日程和待办分别使用 `/cal`、`/todo` 确认。`/cal` 等是本程序的命令前缀，不会自动注册到聊天软件。

```bash
mango-caldav /plan 列表
mango-caldav /plan 详情 1
mango-caldav /plan 延期 1 7天
mango-caldav /cal 加 明天 15:00-16:00 讨论 地点=图书馆 备注=带笔记
mango-caldav /todo 加 明天 18:00 交材料 提前30分钟
```

编号以实际查询为准。日程默认 60 分钟、提前 30 分钟；待办默认不提醒。计划中日程须同日给出起止时间，可用 `不提醒`，待办须给截止时刻。`共4周` 含首次，每隔 7 天创建独立条目，不生成 RRULE。撤销计划标记取消，不删除。单项日程有冲突会列出冲突供确认；整组计划冲突则停止。重复、全天、受邀会议等复杂条目请在原生日历中编辑。

## 4. 连接 AI

看 [AI 安装与调用说明](AGENTS.md) 和 [SKILL.md](skills/mango-caldav/SKILL.md)。优先使用 MCP，仅提供查询和提议工具。中文命令由助手生成，不需要固定模型或 OpenClaw。AI 不能替用户确认。

## 计划中断后怎么办？（0.2 起）

核查最多并发读取 4 项，结果按计划顺序展示。核查不减少 GET 次数；写入仍在锁内逐项提交、回读并记录进度。

1. `mango-caldav /plan 核查 1`：换成实际编号。仅读取远端，逐项比较本次操作的目标、原版本和实际内容，不从标题猜测。全部成功时只补全本机记录。
2. 若有明确未执行项，核查会列出原操作和余项，重新检查时间与冲突，生成新预览。本人核对后在终端执行 `mango-caldav /plan 确认 NNNN`。确认时再次核查，已成功项不重写；续作再中断则重复核查。
3. 远端内容不一致、已有项目消失、网络故障或版本冲突时停止。仅创建操作收到确定的 404 才视为尚未创建；不要删除或重建已写入的资源。核查针对原操作选中的项目，不会重新选择已跳过的条目。旧版中断记录缺少完整目标清单，不能自动续作，请从客户端逐项核实。

日期型待办与同日 00:00 的定时待办不同。标题不超过 180 字，不含连续空白；预览和确认都检查截止日期与提醒。CalDAV 支持集合内路径或同源绝对 URL，需要强 ETag。

## 数据与排错

- 本地状态默认在 `~/.local/state/mango-caldav/`，可用 `MANGO_STATE_DIR` 指定父目录。按 URL 与用户隔离，包含计划关系、编号、确认、地点和回收站，**明文存储**。保留私有权限，备份时保护这些文件。清空本地状态不会清除远端记录，但会丢失计划管理与恢复信息。
- 日程新增、修改和恢复会回读比对字段及全部提醒；恢复核验通过才移除回收站备份。回读失败时远端可能已写入，先检查客户端，不要重复提交。日程和计划比较忽略事件与待办的 DTSTAMP、LAST-MODIFIED、属性顺序和同一时刻的等价时区表示，其他字段及 ETag 仍保守核验。
- 多次 PUT **不是事务**。中断时可能已写入部分项目；先查 `/plan 核查 编号`、`/plan 详情 编号` 和客户端，不要重放整组。跨端修改后重新查询编号、重新预览。收到 401/403 核对账户和权限，404/301 核对集合路径，412 代表版本冲突。客户端不显示待办时先检查集合和客户端的 VTODO 支持。
- MCP 连接的模型能看到查询结果；仅连接可信、私有的客户端。四位码和终端提示是防误操作措施，不是操作系统安全边界。有同用户 shell、伪终端或凭据读取权的代理可以绕过这些措施。请只授予 MCP 工具权限，不提供任意终端。导航链接点击后会把地点交给地图服务。
- 卸载：先移除客户端的 MCP 配置和 Skill，再卸载虚拟环境中的包。日历、密码文件和本机状态不会随之删除。

## 本地测试

```bash
python -m pip install -e '.[mcp,test]'
python -m pytest -q
```

测试启动临时 Radicale，监听随机回环端口，仅在临时目录写入虚构数据。不要把测试的无认证配置用于生产。测试覆盖 MCP 握手、拒绝代确认、日程恢复、待办、混合计划、跨端修改、重复确认和部分写入。请勿在 issue 中上传真实日历、状态文件或含凭据的日志。
