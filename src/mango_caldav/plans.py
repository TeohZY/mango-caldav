from concurrent.futures import ThreadPoolExecutor
import copy
import re
import secrets
import time
import uuid

from . import planning as p
from .backend import MissingResource
from .verification import matches
from .planning import Calendar, a, check, datetime, dt
from .planning import timedelta as D

STATE = "plans-v1.json"
HELP = """🗓 /plan 计划（北京时间，预览不会写日历）
/plan 预览 名称 | 日程 YYYY-MM-DD 14:00-15:00 标题 提前30分钟 共4周 | 待办 YYYY-MM-DD 18:00 标题
日程默认提前30分钟，可写“不提醒”；待办需截止时刻，默认不提醒。“共4周”指每隔7天一次，共4次（含首次）。最多48项，未来一年内。
日程末尾可填 地点=@别名 或 地点=名称 地址=街道 备注=事项 链接=https://… 地图=https://…
/plan 列表 · 详情 1 · 待确认 · 核查 1（中断后仅读取，余项重新确认）
/plan 延期 1 7天 · 撤销 1 · 恢复 1
仅处理未来未完成项；撤销标记取消，不删除。跨端改动会阻止整组操作。
本人终端10分钟内 /plan 确认 四位码 或 /plan 取消 四位码。"""


def when(x):
    return datetime.fromisoformat(x["at"])


def path(x):
    return a.root + x["uid"] + ".ics"


def label(x):
    t = when(x)
    return (
        ("📅" if x["dur"] else "📌待办截止")
        + t.strftime("%Y-%m-%d %H:%M")
        + (("-" + (t + D(minutes=x["dur"])).strftime("%H:%M")) if x["dur"] else "")
        + " "
        + x["title"]
        + (" 不提醒" if x["alarm"] is None else f" 提前{x['alarm']}分钟")
        + a.places.summary(x.get("extra", {}))
    )


def parse(text):
    name, *parts = map(str.strip, re.split("[|｜]", text))
    check(0 < len(name) <= 32 and parts, HELP)
    items = []
    for part in parts:
        part, extra = a.places.split(part, a.load)
        m = re.fullmatch(
            r"(日程|待办) (\d{4}-\d\d-\d\d) (\d\d:\d\d)(?:-(\d\d:\d\d))? (.{1,60}?)(?: (不提醒|提前\d{1,5}分钟))?(?: 共(\d+)周)?",
            part,
        )
        check(m, HELP)
        kind, day, start, end, title, alarm, weeks = m.groups()
        ev = kind == "日程"
        check(ev or not extra, "地点字段仅支持日程。")
        check(ev == bool(end), "日程需要起止，待办只需截止时刻。")
        check(
            title.strip()
            and not re.search("提前|不提醒|每周|共\\d+周|每[天月]|提醒我", title),
            "请检查标题或重复规则。",
        )
        t = dt(datetime.fromisoformat(day + "T" + start))
        dur = (
            int((dt(datetime.fromisoformat(day + "T" + end)) - t).total_seconds() / 60)
            if ev
            else 0
        )
        check(not ev or dur > 0, "仅支持同日结束。")
        mins = (
            int(alarm[2:-2])
            if alarm and alarm.startswith("提前")
            else 30
            if ev and not alarm
            else None
        )
        n = int(weeks or 1)
        check(
            1 <= n <= 48 - len(items) and (mins or 0) <= 43200,
            "每组最多48项，最多提前30天。",
        )
        for j in range(n):
            items.append(
                {
                    "uid": str(uuid.uuid4()),
                    "at": (t + D(weeks=j)).isoformat(),
                    "dur": dur,
                    "extra": extra,
                    "title": title.strip(),
                    "alarm": mins,
                    "off": False,
                    "tag": None,
                }
            )
    return {"name": name, "items": sorted(items, key=when)}


def current(x):
    raw, tag = a.dav("GET", path(x))
    cal = Calendar.from_ical(raw)
    v = cal.walk("VEVENT" if x["dur"] else "VTODO")
    check(len(v) == 1 and tag and str(v[0]["UID"]) == x["uid"], "资源不一致，请核查。")
    return cal, v[0], tag


def render(x):
    t = when(x)
    uid = x["uid"]
    c = Calendar()
    c.add("VERSION", "2.0")
    c.add("PRODID", "-//Mango//Plan//CN")
    v = a.Event() if x["dur"] else p.Todo()
    c.add_component(v)
    v.add("UID", uid)
    v.add("SUMMARY", x["title"])
    v.add("DTSTAMP", a.now().astimezone(a.UTC))
    v.add("SEQUENCE", x.get("seq", 0))
    v.add(
        "STATUS",
        "CANCELLED" if x["off"] else "CONFIRMED" if x["dur"] else "NEEDS-ACTION",
    )
    if x["dur"]:
        v.add("DTSTART", t.astimezone(a.UTC))
        v.add("DTEND", (t + D(minutes=x["dur"])).astimezone(a.UTC))
    else:
        v.add("DUE", t.astimezone(a.UTC))
    if x["alarm"] is not None and not x["off"]:
        al = p.Alarm()
        al.add("ACTION", "DISPLAY")
        al.add("DESCRIPTION", x["title"])
        al.add(
            "TRIGGER",
            -D(minutes=x["alarm"]),
            parameters={"RELATED": "START" if x["dur"] else "END"},
        )
        v.add_component(al)
    a.places.put(v, x.get("extra", {}))
    return c.to_ical()


def prepare(g, op, days):
    new = copy.deepcopy(g)
    selected = []
    now = a.now()
    for j, x in enumerate(new["items"]):
        if when(x) <= now or x["off"] != (op == "恢复"):
            continue
        if op != "创建":
            _, v, tag = current(x)
            if not x["dur"] and (
                "COMPLETED" in v or str(v.get("STATUS")) == "COMPLETED"
            ):
                continue
            check(tag == x["tag"], f"第{j + 1}项在其他端有改动，整组停止。")
            x["seq"] = x.get("seq", 0) + 1
        x["off"] = op == "撤销"
        x["at"] = (when(x) + D(days=days)).isoformat()
        selected.append(j)
    check(
        selected and (op != "创建" or len(selected) == len(g["items"])),
        "没有可操作的未来项目，或创建时间已过。",
    )
    validate_subset(new, selected, op)
    return new, selected


def validate_subset(new, selected, op):
    now = a.now()
    subset = [new["items"][j] for j in selected]
    check(
        all(
            now < when(x) <= now + D(days=366)
            and (x["off"] or when(x) - D(minutes=x["alarm"] or 0) > now)
            for x in subset
        ),
        "需在未来一年内，且提醒尚未触发。",
    )
    if op != "撤销":
        lo = min(map(when, subset)).date()
        hi = max(map(when, subset)).date()
        ignore = {path(x) for x in subset}
        rows = [
            r
            for r in p.snapshot(lo, (hi - lo).days + 1, a.dav, a.root)
            if r["path"] not in ignore and not r["closed"]
        ]
        tasks = {
            (r["title"], r["end"]) for r in rows if not r["event"] and not r["all_day"]
        }
        busy = [(r["start"], r["end"]) for r in rows if r["event"] and r["busy"]]
        bad = []
        for j in selected:
            x = new["items"][j]
            t = when(x)
            end = t + D(minutes=x["dur"])
            k = (x["title"], t)
            if x["dur"]:
                if any(t < b and end > u for u, b in busy):
                    bad.append(label(x))
                busy.append((t, end))
            else:
                if k in tasks:
                    bad.append(label(x))
                tasks.add(k)
        check(not bad, "⚠️ 时间冲突或重复，未生成确认码：\n" + "\n".join(bad))


def equivalent(cal, item):
    return matches(Calendar.from_ical(render(item)), cal)


def audit(track):
    # Workers only read. The caller retains the lock and consumes in plan order.
    with ThreadPoolExecutor(max_workers=4) as pool:
        return _audit(track, pool)


def _audit(track, pool):
    journal = track["journal"]
    target = copy.deepcopy(journal["target"])
    existing = {item["uid"]: item for item in track["items"]}
    remaining = []
    lines = []
    blocked = False
    reads = {j: pool.submit(current, target["items"][j]) for j in journal["selected"]}
    for j, read in reads.items():
        x = target["items"][j]
        old = existing.get(x["uid"])
        done = j in journal["done"]
        attempted = journal.get("attempt") == j
        verdict = "其他端已改或状态不符"
        try:
            cal, _, tag = read.result()
        except MissingResource:
            if journal["op"] == "创建" and not done:
                remaining.append(j)
                verdict = "尚未写入"
            else:
                blocked = True
                verdict = "原资源缺失"
        except Exception:
            blocked = True
            verdict = "读取失败，结果未知"
        else:
            if (
                (done or attempted)
                and equivalent(cal, x)
                and (not done or tag == old["tag"])
            ):
                x["tag"] = tag
                verdict = "已核实"
            elif not done and old and old["tag"] == tag and equivalent(cal, old):
                remaining.append(j)
                verdict = "尚未变更"
            else:
                blocked = True
        lines.append(f"{j + 1}. {verdict} · " + label(x))
    return target, remaining, blocked, "\n".join(lines)


def checkpoint(track, target, done):
    # Keep the original item until its replacement is verified. A creation
    # can have holes after timeouts, so use original indices rather than append.
    journal = track["journal"]
    journal["done"] = sorted(done)
    journal["target"] = copy.deepcopy(target)
    old = {x["uid"]: x for x in track["items"]}
    track["items"] = [
        x if j in done else old[x["uid"]]
        for j, x in enumerate(target["items"])
        if j in done or x["uid"] in old
    ]
    track.pop("inflight", None)
    journal.pop("attempt", None)
    track["status"] = f"中断待核查 {len(done)}/{len(journal['selected'])}"


def finish(track):
    journal = track.pop("journal")
    track.pop("inflight", None)
    track["items"] = journal["target"]["items"]
    track["status"] = f"最近{journal['op']} {len(journal['selected'])} 项"


def apply_items(st, key, track, target, sel):
    journal = track["journal"]
    done = set(journal["selected"]) - set(sel)
    checkpoint(track, target, done)
    try:
        for j in sel:
            x = target["items"][j]
            journal["attempt"] = j
            track["inflight"] = x
            a.save(STATE, st)
            a.dav(
                "PUT",
                path(x),
                render(x),
                {
                    "Content-Type": "text/calendar",
                    **({"If-Match": x["tag"]} if x["tag"] else {"If-None-Match": "*"}),
                },
            )
            cal, _, tag = current(x)
            check(equivalent(cal, x), "读回不符")
            x["tag"] = tag
            done.add(j)
            checkpoint(track, target, done)
            a.save(STATE, st)
    except Exception:
        total = len(journal["selected"])
        verified = len(done) - (total - len(sel))
        return (
            f"⚠️ 计划 [{key}] 本次已核实 {verified}/{len(sel)}，整组累计 {len(done)}/{total}。"
            f"余项未核实或未执行。请先 /plan 核查 {key}，不要重试。"
        )
    finish(track)
    a.save(STATE, st)
    return f"✅ 计划 [{key}] {journal['op']} {len(sel)} 项，已逐项回读。"


def execute(cmd, channel, source):
    check(source in ("direct", "tool"), "仅限本人私聊")
    check(
        len(cmd) <= 6000
        and not re.search(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", cmd),
        "只接受单行计划。",
    )
    cmd = cmd.strip()
    if cmd in ("", "帮助", "help"):
        return HELP
    st = a.load(STATE)
    groups = st.setdefault("groups", {})
    ts = time.time()
    q = st["pending"] = {
        k: v for k, v in st.get("pending", {}).items() if v["exp"] > ts
    }
    used = st["used"] = {k: v for k, v in st.get("used", {}).items() if v > ts}
    if cmd == "列表":
        return (
            "\n".join(
                f"[{k}] " + g["name"] + " · " + g["status"] for k, g in groups.items()
            )
            or "暂无已提交计划。"
        )
    if cmd == "待确认":
        return (
            "\n".join(
                v["preview"] + "\n/plan 确认 " + k
                for k, v in q.items()
                if v["channel"] == channel
            )
            or "当前渠道暂无待确认计划。"
        )
    m = re.fullmatch(r"(确认|取消) +(\d{4})", cmd)
    if m:
        check(source == "direct", "请本人在终端执行 /plan 确认 或取消加四位码。")
        v = q.get(m[2])
        check(v and v["channel"] == channel, "确认码无效、过期或渠道不符。")
        del q[m[2]]
        a.save(STATE, st)
        if m[1] == "取消":
            return "已取消提议，没有改动日历。"
        key = v["key"]
        op = v["op"]
        g = v["base"]
        check(not key or g == groups.get(key), "计划已变动，重新预览。")
        if op == "核查":
            track = groups[key]
            new, sel, blocked, _ = audit(track)
            check(
                not blocked and sel == v["sel"] and new == v["next"],
                "远端状态变化，请重新核查。",
            )
            validate_subset(new, sel, track["journal"]["op"])
        else:
            new, sel = prepare(g, op, v["days"])
            check(sel == v["sel"] and new == v["next"], "范围变化，请重新预览。")
            key = key or str(len(groups) + 1)
            track = groups.setdefault(key, {"name": g["name"], "items": []})
            track["journal"] = {"op": op, "selected": sel}
        return apply_items(st, key, track, new, sel)
    if cmd.startswith("预览 "):
        g = parse(cmd[3:])
        op = "创建"
        key = ""
        days = 0
    else:
        m = re.fullmatch(r"(详情|延期|撤销|恢复|核查) +(\d+)(?: +(\d{1,3})天)?", cmd)
        check(m and (m[1] == "延期") == bool(m[3]), HELP)
        op, key = m[1], m[2]
        days = int(m[3] or 0)
        check(
            key in groups and (op != "延期" or days > 0), "请先查列表，延期须为正天数。"
        )
        g = groups[key]
        if op == "详情":
            out = [g["name"] + " · " + g["status"] + "（计划快照）"]
            for x in g["items"]:
                try:
                    _, v, tag = current(x)
                    note = (
                        "已完成"
                        if "COMPLETED" in v or str(v.get("STATUS")) == "COMPLETED"
                        else "其他端已改"
                        if tag != x["tag"]
                        else "已撤销"
                        if x["off"]
                        else "已过时间"
                        if when(x) <= a.now()
                        else "待执行"
                    )
                except Exception:
                    note = "待核查"
                out.append(note + " " + label(x))
            if "inflight" in g:
                out.append("结果未知 " + label(g["inflight"]))
            return "\n".join(out)
        if op != "核查":
            check(
                "核查" not in g["status"] and "journal" not in g,
                "中断的计划须先人工核查。",
            )
    if op == "核查":
        check(
            "journal" in g,
            "没有可续作的执行日志。旧版中断记录请逐项核对客户端，不可强制解锁。",
        )
        new, sel, blocked, report = audit(g)
        if blocked:
            return report + "\n存在不明状态，停止续作，不覆盖其他端。"
        if not sel:
            checkpoint(g, new, set(g["journal"]["selected"]))
            finish(g)
            a.save(STATE, st)
            return report + "\n✅ 全部已核实，仅恢复本机记录，未写入远端。"
        validate_subset(new, sel, g["journal"]["op"])
        preview = (
            report
            + f"\n📋 续作 [{key}] "
            + g["journal"]["op"]
            + f"，仅以下 {len(sel)} 项，尚未写入：\n"
            + "\n".join(label(new["items"][j]) for j in sel)
        )
    else:
        new, sel = prepare(g, op, days)
        preview = (
            f"📋 {op} "
            + g["name"]
            + (f" [{key}]" if key else "")
            + (f" +{days}天" if days else "")
            + f" · {len(sel)}项，北京时间，未写入\n"
            + "\n".join(label(new["items"][j]) for j in sel)
            + f"\n跳过 {len(g['items']) - len(sel)} 项。撤销仅标记取消，不删除。"
        )
    pool = [str(n) for n in range(1000, 10000) if str(n) not in used]
    check(pool, "暂无可用确认码。")
    code = secrets.choice(pool)
    used[code] = ts + 30 * 86400
    for k, v in list(q.items()):
        if (key and key == v["key"]) or (
            not key
            and not v["key"]
            and v["base"]["name"] == g["name"]
            and v["channel"] == channel
        ):
            del q[k]
    q[code] = {
        "key": key,
        "op": op,
        "base": g,
        "days": days,
        "next": new,
        "sel": sel,
        "preview": preview,
        "channel": channel,
        "exp": ts + 600,
    }
    a.save(STATE, st)
    return preview + f"\n本人终端10分钟内：/plan 确认 {code} 或 /plan 取消 {code}"
