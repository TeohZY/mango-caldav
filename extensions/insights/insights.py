import os, sys, json, re, sqlite3, unicodedata
from pathlib import Path
from datetime import date, datetime
from zoneinfo import ZoneInfo
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP

SC = {
    "物品": ("model state", "bought start end basis mail"),
    "报价": ("model spec currency compatible", "price extra valid"),
    "消费": ("kind currency", "amount mail"),
    "使用": ("start uses", ""),
    "决策": ("need options choice why review", "result"),
    "经验": ("symptom action test scope", "cause"),
    "活动": ("status", "planned actual reason energy metric hit total outcome"),
}
# day: evidence date for inventory, last covered day for use, actual event day otherwise


def check(v, msg="字段或范围有误"):
    if not v:
        raise ValueError(msg)


def text(x):
    check(type(x) == str and 0 < len(x.strip()) <= 240 and x.isprintable())
    x = unicodedata.normalize("NFKC", " ".join(x.split()))
    check(
        not re.search(
            r"(?i)https?://|@|/home/|/root/|\\\\|[a-z]:\\|\b(?:\d{1,3}\.){3}\d+\b|\d{11,}|密码|验证码|密钥|token|secret|bearer|api.?key|sk-|[a-z0-9_-]{28,}",
            x,
        ),
        "请先脱敏",
    )
    return x


def day(x):
    check(type(x) == str and date.fromisoformat(x).isoformat() == x)
    return x


def integer(x, lo=0, hi=10**9):
    check(type(x) == int and lo <= x <= hi)
    return x


def money(x, cur):
    check(
        type(x) == str
        and re.fullmatch(
            r"(0|[1-9]\d{0,9})" + ("" if cur == "JPY" else r"(\.\d{1,2})?"), x
        )
    )
    return str(Decimal(x).quantize(Decimal("1" if cur == "JPY" else ".01")))


def clean(a, t):
    check(type(a) == dict)
    k = a["type"]
    req, opt = SC[k]
    r = set(("type name day evidence " + req).split())
    check(r <= a.keys() <= r | set(opt.split()))
    d = {}
    for f, x in a.items():
        if f in ("price", "amount", "extra"):
            d[f] = money(x, a["currency"])
        elif f in ("day", "bought", "start", "end", "valid"):
            d[f] = day(x)
        elif f in ("mail", "uses", "actual", "planned", "hit", "total", "energy"):
            d[f] = integer(
                x,
                int(f in ("mail", "total", "energy")),
                {"energy": 5, "actual": 1440, "planned": 1440}.get(f, 10**9),
            )
        else:
            d[f] = text(x)
    b = d["day"]
    check(
        b <= t
        and len(d["name"]) <= 60
        and d["evidence"] not in ("未知", "无", "待核实", "不详")
    )
    for f, options in [
        ("state", "持有 候选 转出 未知"),
        ("currency", "CNY USD EUR HKD GBP JPY"),
        ("compatible", "是 否 未知"),
        ("kind", "付款 退款 续费预告 待核实"),
        ("status", "计划 完成 延期 部分 取消 未知"),
    ]:
        if f in d:
            check(d[f] in options.split())
    if k == "经验":
        for key in ["test", "cause", "action", "scope", "symptom"]:
            if key in d:
                check(
                    not re.search(
                        r"未验证|未测试|待核实|未核实|待验证|不确定|^未知$|^无$|^猜测",
                        d[key],
                    )
                )
    if k == "物品":
        check(d.get("bought", b) <= b and d.get("start", t) <= t)
        check(
            d["state"] != "候选"
            or not set(d) & {"bought", "mail", "start", "end", "basis"}
        )
        if "end" in d or "start" in d:
            check("basis" in d and d.get("start", "") <= d.get("end", "9999-12-31"))
    if k == "报价":
        check(d.get("valid", b) >= b)
    if k == "使用":
        check(d["start"] <= b)
    if k == "活动":
        check(("hit" in d) == ("total" in d) == ("metric" in d))
        check(d.get("hit", 0) <= d.get("total", 0))
        check(
            d["status"] in ["完成", "部分"]
            or not {"energy", "hit", "actual", "outcome"} & d.keys()
        )
    return d


def show(x, c):
    return str(
        x.quantize(Decimal("1" if c == "JPY" else ".01"), rounding=ROUND_HALF_UP)
    )


def shop(rows, q, t):
    c = q["currency"]
    budget = Decimal(money(q["budget"], c))
    groups = defaultdict(list)
    skip = []
    latest = {}
    conflict = set()
    for x in rows:
        if x["type"] != "报价":
            continue
        key = x["model"], x["spec"], x["currency"], x["evidence"]
        if key not in latest or latest[key]["day"] < x["day"]:
            latest[key] = x
            conflict.discard(key)
        elif latest[key]["day"] == x["day"]:
            conflict.add(key)
    for key, x in latest.items():
        reason = next(
            (
                s
                for test, s in [
                    (key in conflict, "同日冲突"),
                    (x["currency"] != c, "币种不同"),
                    (x["compatible"] != "是", "未确认兼容"),
                    (x.get("valid", x["day"]) < t, "需刷新"),
                    (not {"price", "extra"} <= x.keys(), "成本不全"),
                ]
                if test
            ),
            None,
        )
        if reason:
            skip.append([x["id"], reason])
            continue
        total = Decimal(x["price"]) + Decimal(x["extra"])
        groups[x["spec"]].append(
            dict(
                id=x["id"],
                model=x["model"],
                总价=show(total, c),
                预算内=total <= budget,
            )
        )
    return dict(
        用途=text(q["purpose"]),
        兼容要求=text(q["constraint"]),
        币种=c,
        按规格={
            s: sorted(v, key=lambda a: Decimal(a["总价"])) for s, v in groups.items()
        },
        未比较=skip,
        不买="已有设备满足用途时先沿用；无合格报价则暂缓",
    )


def spend(rows, start, end):
    pay = [r for r in rows if r["type"] == "消费"]
    use = [
        r
        for r in rows
        if r["type"] == "使用" and r["start"] == start and r["day"] == end
    ]
    out = {}
    for c in sorted({r["currency"] for r in pay}):
        a = [r for r in pay if r["currency"] == c]
        z = {}
        out[c] = z
        for k in ("付款", "退款", "续费预告", "待核实"):
            v = [r for r in a if r["kind"] == k]
            freq = Counter((x["day"], x["amount"]) for x in v if "amount" in x)
            suspect = [
                x["id"] for x in v if "amount" in x and freq[x["day"], x["amount"]] > 1
            ]
            known = [
                Decimal(x["amount"])
                for x in v
                if "amount" in x and x["id"] not in suspect
            ]
            z[k] = dict(
                笔数=len(v),
                已知小计=show(sum(known), c) if known else None,
                未知=len(v) - len(known) - len(suspect),
                疑似重复未计=suspect,
            )
        if (
            len(use) == 1
            and use[0]["uses"]
            and z["付款"]["笔数"]
            and not z["付款"]["未知"]
            and not z["付款"]["疑似重复未计"]
            and not any(z[k]["笔数"] for k in ("退款", "待核实"))
        ):
            z["期内付款每次使用"] = show(
                Decimal(z["付款"]["已知小计"]) / use[0]["uses"], c
            )
    return dict(
        分币种=out,
        同期使用次数=use[0]["uses"] if len(use) == 1 else None,
        说明="仅记录范围，退款不冲账；同期付款不等于摊销成本",
    )


def activity(rows, s, e):
    a = [r for r in rows if r["type"] == "活动"]
    done = [r for r in a if r["status"] in ("完成", "部分")]
    periods = defaultdict(set)
    scores = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    energy = defaultdict(list)
    for x in done:
        m = x["day"][:7]
        periods[m].add(x["day"])
        if "energy" in x:
            energy[x["energy"]].append(x["id"])
        if "metric" in x:
            p = scores[x["metric"]][m]
            p[0] += x["hit"]
            p[1] += x["total"]
    months = sorted(periods)
    enough = len(months) >= 3 and all(len(periods[m]) >= 2 for m in months[-3:])
    metrics = {}
    for k, v in scores.items():
        days = {
            m: len(
                {r["day"] for r in done if r.get("metric") == k and r["day"][:7] == m}
            )
            for m in months
        }
        ready = enough and all(days[m] >= 2 and v[m][1] >= 5 for m in months[-3:])
        delta = None
        if ready:
            h, n = v[months[-3]]
            b, c = v[months[-1]]
            delta = round(100 * (b / c - h / n), 1)
        metrics[k] = dict(
            分月命中与样本=dict(v), 可比活动日=days, 末期减首期百分点=delta
        )
    pairs = [x for x in done if "actual" in x and "planned" in x]
    return dict(
        窗口=[s, e],
        状态=Counter(x["status"] for x in a),
        计划分钟=sum(r["planned"] for r in a if "planned" in r)
        if any("planned" in r for r in a)
        else None,
        实报分钟=sum(r["actual"] for r in done if "actual" in r)
        if any("actual" in r for r in done)
        else None,
        缺实际分钟=sum("actual" not in r for r in done),
        配对数=len(pairs),
        配对实际减计划分钟=sum(x["actual"] - x["planned"] for x in pairs)
        if pairs
        else None,
        延期原因=Counter(r.get("reason", "未知") for r in a if r["status"] == "延期"),
        自报精力对应编号=energy,
        分月活动日={m: len(periods[m]) for m in months},
        指标=metrics,
        下一步=(
            "下一月固定同一条件练两天，只调整一个变量，按相同标准复测。"
            if enough
            else "不足三个有记录月份且各至少两天，先补实际活动日。"
        ),
        说明="只看有记录月份，缺月未知；表现还需同一指标每月两天且至少五样本，不能推断偏好或因果",
    )


def report(op, q, a, t):
    name = text(q["name"]).casefold()
    s = day(q.get("start", "0001-01-01"))
    e = day(q.get("end", t))
    check(s <= e <= t)
    types = {
        "保修": ["物品"],
        "比价": ["报价", "物品"],
        "价值": ["消费", "使用"],
        "回看": ["决策"],
        "复用": ["经验"],
        "草稿": ["经验"],
        "分析": ["活动"],
    }
    if op == "价值":
        check("start" in q and "end" in q)
    rows = sorted(
        [
            x
            for x in a
            if x["type"] in types[op]
            and x["name"].casefold() == name
            and s <= x["day"] <= e
        ],
        key=lambda x: (x["day"], x["id"]),
    )
    z = {}
    if op == "保修":
        for x in rows:
            z[x["id"]] = (
                "非确认持有"
                if x["state"] != "持有"
                else "起止或依据不全"
                if not {"start", "end", "basis"} <= x.keys()
                else "已过所记截止日"
                if x["end"] < t
                else "处于所记日期范围，条款另核"
            )
    elif op == "比价":
        z = shop(rows, q, t)
    elif op == "价值":
        z = spend(rows, s, e)
    elif op == "分析":
        z = activity(rows, s, e)
    elif op == "回看":
        z = [
            (r["id"], r["choice"], r["review"], r.get("result", "结果待核"))
            for r in rows
        ]
    else:
        if op == "草稿":
            rows = [r for r in rows if r["id"] == integer(q["id"], 1)]
            check(len(rows) == 1, "请选择有效经验")
        for x in rows:
            ref = f"[经验 {x['id']} · {x['day']}]"
            gap = [] if x.get("cause") else ["原因未验证，不做归因"]
            z[x["id"]] = dict(选题=x["symptom"], 缺口=gap, 依据=ref)
            if op == "草稿":
                z[x["id"]]["内部初稿"] = (
                    f"# {x['name']}：{x['symptom']}\n\n在{x['scope']}范围内，我们观察到：{x['symptom']}。{ref}\n\n"
                    + (
                        "核实的原因：" + x["cause"]
                        if "cause" in x
                        else "目前无法确定原因"
                    )
                    + f"。处理方法：{x['action']}。{ref}\n\n验证结果：{x['test']}。超出上述条件需要重新验证。{ref}\n\n来源：{x['evidence']}（内部核对，未发布）"
                )
    return dict(结果=z, 依据=rows)


def run(db, q, t):
    check(type(q) == dict and q.get("source") in ("webchat", "weixin"), "仅本人私聊")
    op = q["op"]
    write = op in ("新增", "更正", "撤销")
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    db.execute(
        "CREATE TABLE IF NOT EXISTS history(id INTEGER PRIMARY KEY, data TEXT NOT NULL)"
    )
    events = [
        json.loads(x[0]) for x in db.execute("SELECT data FROM history ORDER BY id")
    ]
    rev = len(events)
    a = {}
    for i, event in enumerate(events, 1):
        if "id" in event:
            a.pop(event["id"])
        if "data" in event:
            a[i] = dict(event["data"], id=i, source=event["source"])
    if "preview" in q:
        check(not write and type(q["preview"]) == list and 0 < len(q["preview"]) <= 100)
        temp = [
            dict(clean(x, t), id=i, source=q["source"])
            for i, x in enumerate(q["preview"], 1)
        ]
        check(
            len(
                {
                    json.dumps(
                        {k: v for k, v in x.items() if k != "id"}, sort_keys=True
                    )
                    for x in temp
                }
            )
            == len(temp)
        )
        keys = [(x["type"], x["mail"]) for x in temp if "mail" in x]
        check(len(keys) == len(set(keys)))
        return dict(rev=rev, 仅临时数据=True, **report(op, q, temp, t))
    if not write:
        if op == "列表":
            v = [
                {k: x[k] for k in ("id", "name", "day", "type")}
                for x in reversed(list(a.values()))
                if ("type" not in q or q["type"] == x["type"])
                and (
                    "name" not in q
                    or text(q["name"]).casefold() in x["name"].casefold()
                )
            ]
            o = integer(q.get("offset", 0))
            return dict(rev=rev, 列表=v[o : o + 15], 更多=len(v) > o + 15)
        if op == "详情":
            return dict(rev=rev, 记录=a[integer(q["id"], 1)])
        return dict(rev=rev, **report(op, q, a.values(), t))
    check(
        set(q)
        == {"source", "op", "explicit", "rev"}
        | ({"id"} if op != "新增" else set())
        | ({"data"} if op != "撤销" else set())
        and q["explicit"] is True,
        "须明确授权",
    )
    check(integer(q["rev"]) == rev, "版本已变化")
    target = q.get("id")
    event = dict(
        source=q["source"],
        op=op,
        at=datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
    )
    if op != "新增":
        check(integer(target, 1) in a)
        event["id"] = target
    if op != "撤销":
        d = clean(q["data"], t)
        event["data"] = d
        if target:
            check(a[target]["type"] == d["type"])
        for i, x in a.items():
            if i == target:
                continue
            if d == {k: v for k, v in x.items() if k not in ("id", "source")}:
                return dict(rev=rev, 重复未写=i)
            if x["type"] != d["type"]:
                continue
            if "mail" in d and d["mail"] == x.get("mail"):
                raise ValueError("同一来信已关联，请核对")
            if (
                d["type"] == "消费"
                and d["day"] == x["day"]
                and d["kind"] == x["kind"]
                and d["evidence"] == x["evidence"]
            ):
                raise ValueError("同日同笔依据，请核对")
            if d["name"].casefold() != x["name"].casefold():
                continue
            if d["type"] == "使用":
                check(x["day"] < d["start"] or d["day"] < x["start"], "使用窗口重叠")
            if d["type"] == "活动" and d["day"] == x["day"]:
                check(d["evidence"] != x["evidence"], "同一活动请更正")
    body = json.dumps(event, ensure_ascii=False)
    i = db.execute("INSERT INTO history(data) VALUES (?)", (body,)).lastrowid
    check(
        i == rev + 1
        and db.execute("SELECT data FROM history WHERE id=?", (i,)).fetchone()
        == (body,)
    )
    return dict(rev=i, 已回读=i, 原编号=target)


def main():
    os.umask(0o077)
    q = json.load(sys.stdin)
    db = sqlite3.connect(Path(__file__).with_suffix(".sqlite"), timeout=8)
    with db:
        r = run(db, q, str(datetime.now(ZoneInfo("Asia/Shanghai")).date()))
    db.close()
    print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(
            json.dumps(
                {
                    "拒绝或失败": str(e)
                    if type(e) == ValueError
                    and len(e.args) == 1
                    and str(e)
                    in [
                        "版本已变化",
                        "须明确授权",
                        "请先脱敏",
                        "同一来信已关联，请核对",
                        "同日同笔依据，请核对",
                        "使用窗口重叠",
                        "同一活动请更正",
                    ]
                    else "检查输入和状态，勿盲重试"
                },
                ensure_ascii=False,
            )
        )
        sys.exit(2)
