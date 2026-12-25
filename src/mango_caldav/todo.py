import re
import secrets
import time

from . import planning as p
from .planning import Calendar, a, check, datetime, dt, timedelta

HELP = """✅ /todo 待办用法（北京时间）
/todo 列表 · 今天 · 明天 · 本周 · 逾期 · 已完成
/todo 加 买洗衣液
/todo 加 明天 18:00 整理照片 提前30分钟
/todo 加 周日 挑选作品
/todo 完成 1
/todo 延期 1 3天
/todo 待确认 · 确认 四位码 · 取消 四位码
先查编号。新增、完成、延期需本人在终端确认。默认不设提醒，删除及复杂重复任务请在客户端操作。"""
STATE = "todo-v1.json"
DATE = r"(?:今天|明天|大?后天|[本下这]?(?:周|星期)[一二三四五六日天]|\d{4}-\d\d-\d\d)"


def parse(text):
    m = re.fullmatch(r"(" + DATE + r")(?:\s+([0-9]{1,2}):([0-9]{2}))?\s+(.+)", text)
    due = None
    minutes = None
    if m:
        due = a.day(m[1])
        text = m[4]
        if m[2]:
            due = dt(due).replace(hour=int(m[2]), minute=int(m[3]))
    else:
        check(
            not re.match(DATE, text), "请在日期后留空格，例如：加 明天 18:00 整理照片"
        )
    alarm = re.search(r"\s+提前(\d{1,5})分钟(?:提醒)?$", text)
    if alarm:
        minutes = int(alarm[1])
        text = text[: alarm.start()]
        check(
            isinstance(due, datetime) and due - timedelta(minutes=minutes) > a.now(),
            "请指定准确截止时间，提醒时间须在未来",
        )
    check(
        not due
        or (due > a.now() if isinstance(due, datetime) else due >= a.now().date()),
        "截止时间已过",
    )
    check(
        text.strip()
        and not re.search(
            r"提前|每[天周年月]|[上下]午|晚上|\d+[:：点]|提醒我|\d+月\d+日", text
        ),
        "时间或重复规则不明确，请使用标准格式。",
    )
    return text.strip(), due, minutes


def label(t):
    return (
        t.strftime("%Y-%m-%d %H:%M" if isinstance(t, datetime) else "%Y-%m-%d")
        if t
        else "无截止时间"
    )


def execute(cmd, channel, source):
    check(source in ("direct", "tool"), "仅限本人私聊")
    check(len(cmd) <= 300 and not re.search(r"[\x00-\x1f]", cmd), "一次一行")
    cmd = cmd.strip().replace("：", ":")
    now = time.time()
    today = a.now().date()
    if cmd in ("", "帮助", "help"):
        return HELP
    state = a.load(STATE)
    numbers = state.setdefault("numbers", {})
    q = state["pending"] = {
        k: v for k, v in state.get("pending", {}).items() if v["expires"] > now
    }
    refs = state.setdefault("refs", {}).setdefault(channel, {})
    if cmd == "待确认":
        return (
            "\n".join(
                v["label"] + " · " + k for k, v in q.items() if v["channel"] == channel
            )
            or "暂无待确认操作。"
        )
    adding = None
    m = re.fullmatch(r"(确认|取消) +(\d{4})", cmd)
    if m:
        check(source == "direct", "请本人在终端执行 /todo 确认 或 取消 加四位码。")
        v = q.get(m[2])
        check(v and v["channel"] == channel, "确认码无效、已过期或不属于此渠道。")
        del q[m[2]]
        a.save(STATE, state)
        if m[1] == "取消":
            return "已取消操作，待办未变。"
        if v["op"] == "加":
            adding = v["data"]
        else:
            raw, tag = a.dav("GET", v["path"])
            check(tag and tag == v["tag"], "任务已更改，请重新查询。")
            new = p.change(
                raw,
                v["op"],
                (
                    p.value(Calendar.from_ical(raw).walk("VTODO")[0], "DUE")
                    + timedelta(days=v["days"])
                    if v["days"]
                    else None
                ),
            )
            a.dav(
                "PUT",
                v["path"],
                new,
                {"Content-Type": "text/calendar", "If-Match": tag},
            )
            back = Calendar.from_ical(a.dav("GET", v["path"])[0]).walk("VTODO")[0]
            expected = Calendar.from_ical(new).walk("VTODO")[0]
            check(
                all(
                    back.get(k) == expected.get(k) for k in ("UID", "STATUS", "SUMMARY")
                )
                and p.value(back, "DUE") == p.value(expected, "DUE"),
                "已提交但回读不符，请查询。",
            )
            return "✅ 已" + v["label"]
    rows = list(p.fetch(a.dav, a.root, "VTODO", None, None))
    items = {}
    for r in rows:
        n = numbers.setdefault(r["id"], str(len(numbers) + 1))
        check(n not in items, "存在多实例待办，请在客户端处理")
        items[n] = r
    if adding or cmd.startswith("加 "):
        if adding:
            title, when, mins = adding
            due = (
                (
                    datetime.fromisoformat(when)
                    if "T" in when
                    else p.date.fromisoformat(when)
                )
                if when
                else None
            )
            check(not isinstance(due, datetime) or due > a.now(), "截止时间已过。")
        else:
            title, due, mins = parse(cmd[2:].strip())
        check(
            not any(
                not r["closed"]
                and r["title"] == title
                and r["end"] == (dt(due) if due else None)
                for r in rows
            ),
            "已有同名同截止待办，未重复添加。",
        )
        if not adding:
            shared = a.clean()
            pool = [
                str(i)
                for i in range(1000, 10000)
                if str(i) not in shared["used"] and str(i) not in q
            ]
            check(pool, "暂无可用确认码")
            k = secrets.choice(pool)
            shared["used"][k] = now + a.MONTH
            a.save(a.STATE, shared)
            desc = (
                "新增 "
                + title
                + " · "
                + label(due)
                + (f" · 提前{mins}分钟" if mins is not None else "")
            )
            q[k] = {
                "channel": channel,
                "expires": now + 600,
                "label": desc,
                "op": "加",
                "data": [title, due.isoformat() if due else "", mins],
            }
            a.save(STATE, state)
            return desc + f"\n尚未写入。10 分钟内 /todo 确认 {k} 或 /todo 取消 {k}"
        uid, raw = p.task_bytes(title, due, mins)
        path = a.root + uid + ".ics"
        a.dav("PUT", path, raw, {"Content-Type": "text/calendar", "If-None-Match": "*"})
        x = Calendar.from_ical(a.dav("GET", path)[0]).walk("VTODO")[0]
        check(
            str(x["UID"]) == uid
            and str(x["SUMMARY"]) == title
            and p.value(x, "DUE") == due
            and (
                mins is None
                or p.value(x.walk("VALARM")[0], "TRIGGER") == -timedelta(minutes=mins)
            ),
            "已提交但回读不符，请查询。",
        )
        num = numbers.setdefault(p.key(a.root, uid, None), str(len(numbers) + 1))
        a.save(STATE, state)
        return (
            "✅ 已添加：["
            + num
            + "] "
            + title
            + " · "
            + label(due)
            + (f" · 🔔 提前{mins}分钟" if mins is not None else "")
        )
    m = re.fullmatch(r"(完成|延期) +(\d+)(?: +(\d{1,3})天)?", cmd)
    if m:
        op, n, days = m[1], m[2], int(m[3] or 0)
        check((op == "延期" and days > 0) or (op == "完成" and m[3] is None), HELP)
        r = items.get(n)
        check(
            r
            and not r["closed"]
            and n in refs
            and refs[n][:2] == [r["path"], r["tag"]]
            and now - refs[n][2] < 86400,
            "请在本渠道重新查询待办编号和最新状态。",
        )
        raw, tag = a.dav("GET", r["path"])
        check(tag and tag == r["tag"], "任务已变更，请重查")
        due = p.value(Calendar.from_ical(raw).walk("VTODO")[0], "DUE")
        check(not days or due, "无截止时间不能延期。")
        new = due + timedelta(days=days) if days else None
        p.change(raw, op, new)
        desc = (
            op
            + " ["
            + n
            + "] "
            + r["title"]
            + " · "
            + label(dt(due) if isinstance(due, datetime) else due)
            + (
                " → " + label(dt(new) if isinstance(new, datetime) else new)
                if days
                else ""
            )
        )
        for k in list(q):
            if q[k].get("path") == r["path"]:
                del q[k]
        shared = a.clean()
        pool = [
            str(i)
            for i in range(1000, 10000)
            if str(i) not in shared["used"]
            and str(i) not in shared["pending"]
            and str(i) not in q
        ]
        check(pool, "暂无可用确认码")
        k = secrets.choice(pool)
        shared["used"][k] = now + a.MONTH
        a.save(a.STATE, shared)
        q[k] = {
            "channel": channel,
            "expires": now + 600,
            "label": desc,
            "path": r["path"],
            "tag": tag,
            "op": op,
            "days": days,
        }
        a.save(STATE, state)
        return desc + f"\n10 分钟内本人终端执行 /todo 确认 {k} 或 /todo 取消 {k}"
    check(cmd in ("列表", "今天", "明天", "本周", "逾期", "已完成"), HELP)
    out = []
    for n, r in sorted(
        items.items(), key=lambda kv: kv[1]["end"] or datetime.max.replace(tzinfo=a.Z)
    ):
        t = r["end"]
        d = t.date() if t else None
        late = t and (d < today if r["all_day"] else t < a.now())
        if (
            r["closed"] != (cmd == "已完成")
            or not {
                "列表": True,
                "已完成": True,
                "今天": d == today,
                "明天": d == today + timedelta(days=1),
                "本周": d and d.isocalendar()[:2] == today.isocalendar()[:2],
                "逾期": late,
            }[cmd]
        ):
            continue
        if len(out) >= 40:
            out.append("仅显示前 40 项，请按日期查询或查看客户端。")
            break
        refs[n] = [r["path"], r["tag"], now]
        out.append(
            ("✅" if r["closed"] else "🔴" if late else "▫️")
            + f" [{n}] "
            + r["title"]
            + " · "
            + label(d if r["all_day"] else t)
        )
    a.save(STATE, state)
    return "\n".join(out) or "没有匹配的待办。"
