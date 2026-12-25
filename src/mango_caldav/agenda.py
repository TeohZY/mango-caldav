import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

import recurring_ical_events as rec
from defusedxml import ElementTree as ET
from icalendar import Alarm, Calendar, Event

from . import places
from .backend import dav, home, root

Z = ZoneInfo("Asia/Shanghai")
UTC = UTC
now = lambda: datetime.now(Z)
helptext = "用法：/cal 今天（明天、本周、YYYY-MM-DD）｜/cal 加 明天下午三点 开会｜/cal 加 2027-01-10 15:00-16:00 开会 提前30分钟｜/cal 改 编号 明天 16:00 开会｜/cal 删 编号｜/cal 回收站｜/cal 恢复 编号｜/cal 待确认｜/cal 确认 确认码｜/cal 取消 确认码。默认时长60分钟，提前30分钟提醒，北京时间。"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def dt(v):
    return (
        (v.astimezone(Z) if v.tzinfo else v.replace(tzinfo=Z))
        if isinstance(v, datetime)
        else datetime.combine(v, datetime.min.time(), Z)
    )


def events(a, b, details=None):
    stamp = lambda d: d.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    body = f'<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:"><D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"><C:time-range start="{stamp(a)}" end="{stamp(b)}"/></C:comp-filter></C:comp-filter></C:filter></C:calendar-query>'
    rows = []
    for r in ET.fromstring(
        dav("REPORT", root, body.encode(), {"Depth": "1"})[0]
    ).findall("{DAV:}response"):
        raw = r.findtext(".//{urn:ietf:params:xml:ns:caldav}calendar-data")
        tag = r.findtext(".//{DAV:}getetag")
        path = urlsplit(r.findtext("{DAV:}href")).path
        check(
            raw
            and tag
            and unquote(path).startswith(root)
            and "/" not in unquote(path)[len(root) :]
            and ".." not in unquote(path),
            "无法安全识别日历条目",
        )
        cal = Calendar.from_ical(raw)
        key = hashlib.sha256(path.encode()).hexdigest()[:10]
        for e in rec.of(cal).between(a, b):
            if str(e.get("STATUS", "")).upper() == "CANCELLED":
                continue
            s = dt(e.start)
            end = dt(e.end)
            end = max(end, s + timedelta(minutes=1))
            title = " ".join(str(e.get("SUMMARY", "未命名")).split())[:160]
            if details is not None:
                details[(path, s)] = places.short(e) or (
                    "已填地点" if e.get("LOCATION") else ""
                )
            if s < b and end > a:
                rows.append(
                    (
                        s,
                        end,
                        title,
                        key,
                        path,
                        tag,
                        str(e.get("TRANSP", "")).upper() == "TRANSPARENT",
                    )
                )
    return sorted(rows)


def day(s):
    t = now().date()
    ds = ["今天", "明天", "后天", "大后天"]
    if s in ds:
        return t + timedelta(days=ds.index(s))
    m = re.fullmatch("(下|本|这)?(?:周|星期)([一二三四五六日天])", s)
    if m:
        n = "一二三四五六日天".index(m[2])
        d = min(n, 6) - t.weekday()
        return t + timedelta(
            days=d + (7 if m[1] == "下" or (not m[1] and d < 0) else 0)
        )
    return date.fromisoformat(s)


def parse(s):
    s, extra = places.split(s, load)
    s = s.replace("：", ":").strip()
    m = re.fullmatch(
        r"(\d{4}-\d\d-\d\d|大?后天|今天|明天|[本下这]?(?:周|星期)[一二三四五六日天])\s*(上午|中午|下午|晚上|早上)?\s*(\d{1,2}|十一|十二|[一二两三四五六七八九十])(?::(\d\d)|点(半|\d{1,2}分?)?)\s*(?:[-至](\d{1,2}):(\d\d))?[ ，,]+(.+)",
        s,
    )
    check(m, "时间或标题不明确。" + helptext)
    d, part, h, mi, cn, eh, em, title = m.groups()
    d = day(d)
    h = (
        int(h)
        if h.isdigit()
        else "零一二三四五六七八九十".find(h.replace("两", "二"))
        if len(h) == 1
        else {"十一": 11, "十二": 12}[h]
    )
    check(not part or 1 <= h <= 12, "请使用24小时制")
    check(part != "中午" or h in (11, 12, 1, 2), "请明确中午时间")
    check(
        not (part in ("上午", "早上", "晚上") and h == 12), "请明确是 00:00 还是 12:00"
    )
    h += (
        12
        if (part in ("下午", "晚上") and h < 12) or (part == "中午" and h <= 2)
        else 0
    )
    start = dt(d).replace(
        hour=h, minute=int(mi or ("30" if cn == "半" else (cn or "0").rstrip("分")))
    )
    end = (
        start.replace(hour=int(eh), minute=int(em))
        if eh
        else start + timedelta(hours=1)
    )
    check(end > start, "结束时间须晚于开始时间，跨日请分开处理。")
    alarm = 30
    r = re.search(r"\s+提前(\d{1,5})(分钟|小时|天)(?:提醒)?$", title)
    if r:
        alarm = int(r[1]) * {"分钟": 1, "小时": 60, "天": 1440}[r[2]]
        title = title[: r.start()]
    check(
        0 <= alarm <= 43200
        and 0 < len(title.strip()) <= 120
        and not re.search(
            r"提前|[\r\n]|每周|每天|每月|每年|每星期|\d{1,2}:\d\d|[\x00-\x1f]", title
        ),
        "请只提供一条日程，使用明确时间和提醒格式。",
    )
    return [start.isoformat(), end.isoformat(), title.strip(), alarm] + (
        [extra] if extra else []
    )


def desc(x):
    a, b, t, n = x[:4]
    return f"{a[:10]} {a[11:16]}–{b[11:16]} {t}（🔔 提前{n}分钟提醒）"


def load(k):
    return json.loads((home / k).read_text()) if (home / k).exists() else {}


def save(k, v):
    p = home / (k + ".tmp")
    with p.open("w") as f:
        json.dump(v, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    p.replace(home / k)
    fd = os.open(home, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


STATE = "safety.json"
MONTH = 30 * 86400


def clean():
    st = load(STATE)
    ts = time.time()
    dirty = False
    for name in ["pending", "used", "trash"]:
        group = st.setdefault(name, {})
        for k, v in list(group.items()):
            if (v if name == "used" else v["exp"]) <= ts:
                del group[k]
                dirty = True
    if dirty:
        save(STATE, st)
    return st


def view(t):
    return datetime.fromtimestamp(t, Z).strftime("%m-%d %H:%M")


def execute(cmd, channel, source):
    check(source in ("direct", "tool"), "无效入口")
    st = clean()
    q = st["pending"]
    trash = st["trash"]
    used = st["used"]
    cmd = cmd.strip()
    idx = {k: v for k, v in load("refs.json").items() if v[2] > time.time()}
    confirm = None
    target = None
    op = "加"
    x = None
    rid = None
    num = None
    if cmd.startswith("地点 存 "):
        check(source == "direct", "地点保存仅限本人终端。")
    if cmd == "地点" or cmd.startswith(("地点 ", "导航 ", "详情 ")):
        return places.handle(sys.modules[__name__], cmd, idx)
    if cmd in ("", "帮助", "help"):
        return helptext
    elif cmd == "待确认":
        return (
            "\n\n".join(
                "⏳ " + v["label"] + "\n🔑 确认码：" + k + " · 截止 " + view(v["exp"])
                for k, v in q.items()
                if v["channel"] == channel
            )
            or "✅ 当前渠道没有待确认项。"
        )
    elif cmd == "回收站":
        return (
            "\n\n".join(
                "🗑️ "
                + k
                + " · "
                + v["label"]
                + "\n保留至 "
                + view(v["exp"])
                + ("（删除结果待核实）" if v.get("uncertain") else "")
                for k, v in trash.items()
            )
            or "🗑️ 回收站为空。"
        )
    elif cmd.startswith("恢复 "):
        rid = cmd[3:].strip()
        check(rid in trash, "回收站编号无效或已过期。")
        op = "恢复"
    elif cmd.startswith(("确认", "取消")):
        check(
            source == "direct",
            "请本人在终端执行 /cal 确认 四位码 或 /cal 取消 四位码。",
        )
        check(
            re.fullmatch(r"(确认|取消) +[0-9]{4}", cmd),
            "请使用四位确认码，发送 /cal 待确认 查看。",
        )
        confirm = cmd.split()[-1]
        check(
            confirm in q and q[confirm]["channel"] == channel,
            "确认码无效、已过期或不属于此渠道。",
        )
        v = q.pop(confirm)
        save(STATE, st)
        if cmd.startswith("取消"):
            return "↩️ 已撤销提议，未更改日历。"
        op, x, target, rid, num = v["op"], v["x"], v["target"], v["rid"], v["num"]
    elif cmd.startswith(("加 ", "添加 ", "创建 ")):
        x = parse(cmd.split(maxsplit=1)[1])
    elif cmd.startswith(("改 ", "删 ")):
        args = cmd.split(maxsplit=2)
        op = args[0]
        check(
            len(args) == (2 if op == "删" else 3) and args[1] in idx,
            "请先查询日历，使用结果中的编号。",
        )
        target = idx[args[1]]
        num = load("numbers.json").get(
            hashlib.sha256(target[0].encode()).hexdigest(), args[1]
        )
        x = parse(args[2]) if op == "改" else None
    else:
        s = re.sub(r"^查(?:询)?\s*", "", cmd) or "今天"
        week = s in ("本周", "下周")
        a = dt(day(s + "一" if week else s))
        details = {}
        rows = events(a, a + timedelta(days=7 if week else 1), details)
        lines = []
        ids = load("numbers.json")
        nextnum = max(ids.values(), default=0) + 1
        last = None
        for start, end, t, key, p, tag, _ in rows:
            digest = hashlib.sha256(p.encode()).hexdigest()
            if digest not in ids:
                ids[digest] = nextnum
                nextnum += 1
            num = str(ids[digest])
            ref = [p, tag, time.time() + 86400, t, start.isoformat()]
            idx[num] = ref
            if key in idx and idx[key][0] == p:
                idx[key] = ref
            if start.date() != last:
                last = start.date()
                lines.append(
                    ("\n" if lines else "")
                    + f"📅 {start:%Y年%m月%d日} 周"
                    + "一二三四五六日"[start.weekday()]
                )
            stop = end.strftime(
                "%H:%M" if start.date() == end.date() else "%m月%d日 %H:%M"
            )
            where = details.get((p, start))
            lines.append(
                f"🕒 {start:%H:%M}–{stop}  {t}\n🔢 编号：{num}"
                + (" · 📍 " + where if where else "")
            )
        save("numbers.json", ids)
        save("refs.json", idx)
        return "\n".join(lines) or "📅 " + s + " 无日程。"

    if target:
        path, tag, _, old, _when = target
        raw, current = dav("GET", path)
        check(tag == current, "原日程已变化，请重新查询。")
        cal = Calendar.from_ical(raw)
        es = cal.walk("VEVENT")
        check(
            len(es) == 1
            and not any(
                k in es[0]
                for k in ["RRULE", "RDATE", "RECURRENCE-ID", "ORGANIZER", "ATTENDEE"]
            )
            and isinstance(es[0].start, datetime),
            "重复、全天或会议邀请请在原生日历修改。",
        )
        ev = es[0]
    clashes = []
    resource = None
    if target:
        resource = path
        start = dt(ev.start)
        end = dt(ev.end)
        stop = end.strftime("%H:%M" if start.date() == end.date() else "%Y-%m-%d %H:%M")
        oldlabel = f"{old} · {start:%Y-%m-%d %H:%M}–{stop}"
        label = ("🗑️ 删除" if op == "删" else "✏️ 修改") + f" 日程 {num}\n📝 " + oldlabel
        if op == "改":
            nxt = desc(x)
            if not re.search(
                r"提前\d+", re.split(r"\s+(?:地点|备注|地址|链接|地图)[=＝]", cmd)[0]
            ):
                nxt = nxt.rsplit("（", 1)[0] + "（保留原提醒）"
            label += "\n➡️ " + nxt
    elif rid:
        check(rid in trash, "该记录已恢复或已过期。")
        item = trash[rid]
        resource = path = item["path"]
        raw = base64.b64decode(item["data"])
        ev = Calendar.from_ical(raw).walk("VEVENT")[0]
        label = "♻️ 恢复 " + item["label"]
        for s, end, title, key, p, etag, transparent in events(
            dt(ev.start), max(dt(ev.end), dt(ev.start) + timedelta(minutes=1))
        ):
            check(
                p != path
                and not (s == dt(ev.start) and title == str(ev.get("summary", ""))),
                "日程已存在，未覆盖。",
            )
            if not transparent:
                clashes.append([key, etag, title])
    else:
        label = "➕ " + desc(x)
    extra = x[4] if x and len(x) > 4 else {}
    if extra:
        label += places.summary(extra)
    if confirm:
        label = v["label"]
    if x:
        a, b = map(datetime.fromisoformat, x[:2])
        check(a > now(), "开始时间已过，请核对日期。")
        t = x[2]
        for s, end, title, key, p, etag, transparent in events(a, b):
            if target and path == p:
                continue
            check(not (s == a and title == t), "已存在相同日程，未重复写入。")
            if not transparent:
                clashes.append([key, etag, title])
    if confirm:
        check(clashes == v["clashes"], "冲突状态已变化，请重新提议。")
    else:
        pool = [
            str(i) for i in range(1000, 10000) if str(i) not in used and str(i) not in q
        ]
        check(pool, "暂无可用确认码，请稍后再试。")
        k = secrets.choice(pool)
        ts = time.time()
        used[k] = ts + MONTH
        if resource:
            for code, prev in list(q.items()):
                if prev["resource"] == resource:
                    del q[code]
        ttl = 600
        duration = "10 分钟"
        if clashes:
            label += "\n⚠️ 时间冲突：" + "、".join(c[2] for c in clashes)
        q[k] = {
            "channel": channel,
            "exp": ts + ttl,
            "op": op,
            "x": x,
            "target": target,
            "label": label,
            "clashes": clashes,
            "alarm": bool(
                re.search(
                    r"提前\d+",
                    re.split(r"\s+(?:地点|备注|地址|链接|地图)[=＝]", cmd)[0],
                )
            ),
            "resource": resource,
            "rid": rid,
            "num": num,
        }
        save(STATE, st)
        return (
            "⏳ 待确认："
            + label
            + ("\n⚠️ 删除将同步到所有设备，回收站保留 30 天。" if op == "删" else "")
            + f"\n请在本人终端 {duration}内回复：\n✅ /cal 确认 {k}\n↩️ /cal 取消 {k}"
        )
    if op == "删":
        st["serial"] = st.get("serial", 0) + 1
        key = str(st["serial"])
        trash[key] = {
            "path": path,
            "label": oldlabel,
            "data": base64.b64encode(raw).decode(),
            "exp": time.time() + MONTH,
            "uncertain": True,
        }
        save(STATE, st)
        dav("DELETE", path, headers={"If-Match": tag})
        trash[key]["uncertain"] = False
        save(STATE, st)
        return f"🗑️ 已删除：{oldlabel}\n30 天内可用 /cal 恢复 {key} 发起恢复。"
    elif rid:
        dav(
            "PUT",
            path,
            raw,
            {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"},
        )
        back = Calendar.from_ical(dav("GET", path)[0]).walk("VEVENT")[0]
        check(
            str(back["UID"]) == str(ev["UID"]) and dt(back.start) == dt(ev.start),
            "恢复结果需核对，请重新查询。",
        )
        del trash[rid]
        save(STATE, st)
        return "♻️ 已恢复：" + item["label"]
    else:
        if not target:
            uid = str(uuid.uuid4())
            path = root + uid + ".ics"
            cal = Calendar()
            cal.add("version", "2.0")
            cal.add("prodid", "-//Mango//CalDAV//CN")
            ev = Event()
            ev.add("uid", uid)
            cal.add_component(ev)
        places.put(ev, extra)
        for key in [
            "SUMMARY",
            "DTSTART",
            "DTEND",
            "DURATION",
            "DTSTAMP",
            "LAST-MODIFIED",
        ]:
            ev.pop(key, None)
        for k, vv in [
            ("summary", t),
            ("dtstart", a.astimezone(UTC)),
            ("dtend", b.astimezone(UTC)),
            ("dtstamp", now().astimezone(UTC)),
        ]:
            ev.add(k, vv)
        if (
            not target
            or re.search(
                r"提前\d+", re.split(r"\s+(?:地点|备注|地址|链接|地图)[=＝]", cmd)[0]
            )
            or (confirm and v.get("alarm", False))
        ):
            ev.subcomponents = [c for c in ev.subcomponents if c.name != "VALARM"]
            al = Alarm()
            al.add("action", "DISPLAY")
            al.add("description", t)
            al.add("trigger", -timedelta(minutes=x[3]))
            ev.add_component(al)
        dav(
            "PUT",
            path,
            cal.to_ical(),
            {
                "Content-Type": "text/calendar; charset=utf-8",
                **({"If-Match": tag} if target else {"If-None-Match": "*"}),
            },
        )
        back = Calendar.from_ical(dav("GET", path)[0]).walk("VEVENT")[0]
        check(
            places.read(back) == places.read(ev)
            and dt(back.start) == a
            and dt(back.end) == b
            and str(back["SUMMARY"]) == t,
            "已提交但回读不符，请检查日历。",
        )
    return (
        {"加": "✅ 已创建", "删": "🗑️ 已删除", "改": "✏️ 已修改"}[op]
        + "："
        + desc(x).rsplit("（🔔", 1)[0]
        + (
            "（保留原提醒）"
            if op == "改" and not v["alarm"]
            else f"（🔔 提前{x[3]}分钟提醒）"
        )
        + (
            "；提醒时间已过"
            if x and op == "加" and a - timedelta(minutes=x[3]) <= now()
            else ""
        )
        + places.summary(extra)
    )
