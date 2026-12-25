"""Offline locations. No network requests. Caller holds agenda lock."""

import re
from urllib.parse import quote, urlsplit

DB = "places-v1.json"
HELP = """📍 /cal 地点 列表 · 地点 查 别名 · 地点 存 别名 地点=名称 地址=街道 地图=https://… 备注=说明
/cal 加 明天 15:00 见面 提前30分钟 地点=@别名 备注=带资料 链接=https://…
/cal 详情 事件编号 · /cal 导航 别名 或 /cal 导航 事件编号。别名只同步名称；明写地址会同步，地图链接点击后交给地图服务。"""
FIELDS = {
    "地点": "name",
    "地址": "address",
    "备注": "note",
    "链接": "url",
    "地图": "map",
}
KEYS = {
    "LOCATION",
    "X-MANGO-NAME",
    "X-MANGO-ALIAS",
    "X-MANGO-MAP",
    "DESCRIPTION",
    "URL",
}


def ok(v, msg):
    if not v:
        raise ValueError(msg)


def alias(s):
    ok(
        re.fullmatch(r"[\w\-·]{1,32}", s) and not s.isdecimal(),
        "别名用1–32个中英文、数字、下划线或短横线，不能是纯数字。",
    )
    return s


def url(s, is_map=False):
    try:
        u = urlsplit(s)
        host = (u.hostname or "").lower()
        port = u.port
    except ValueError:
        raise ValueError("链接格式无效。")
    ok(
        u.scheme == "https"
        and host
        and "." in host
        and not u.username
        and "@" not in u.netloc
        and port in (None, 443)
        and not re.search(r'[\s<>"\\]|%0[ad]', s, re.IGNORECASE)
        and not re.search(
            r"(?i)[?&](access_token|token|password|signature|secret|key|api_key)=", s
        ),
        "请使用无凭据的 HTTPS 链接。",
    )
    if is_map:
        ok(
            any(
                host == d or host.endswith("." + d)
                for d in (
                    "amap.com",
                    "autonavi.com",
                    "maps.apple.com",
                    "map.qq.com",
                    "map.baidu.com",
                    "j.map.baidu.com",
                    "maps.app.goo.gl",
                    "maps.google.com",
                )
            ),
            "地图链接仅支持高德、苹果、腾讯、百度或谷歌地图的常用 HTTPS 域名。",
        )
    return s


def split(text, load, book=False):
    fields = {}
    parts = re.split(r"\s+(地点|地址|备注|链接|地图)[=＝]", text)
    for k, v in zip(parts[1::2], parts[2::2]):
        f = FIELDS[k]
        v = v.strip()
        ok(
            f not in fields
            and 0 < len(v) <= ({"name": 100, "address": 160, "note": 300}.get(f, 500))
            and not re.search(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", v),
            "字段为空、重复、过长或含控制字符。",
        )
        fields[f] = url(v, f == "map") if f in ("url", "map") else v
    name = fields.get("name", "")
    if name.startswith("@"):
        key = alias(name[1:])
        ok(
            not book and not {"address", "map"} & fields.keys() and key in load(DB),
            "别名不存在或同时指定了其他地址，请先查地点库。",
        )
        fields["alias"] = key
        fields["name"] = key
    return parts[0].strip(), fields


def location(f):
    return " · ".join(dict.fromkeys(v for v in [f.get("name"), f.get("address")] if v))


def summary(f):
    return "".join(
        "\n" + k + v
        for k, v in [
            ("📍 ", location(f)),
            ("📝 ", f.get("note")),
            ("🔗 ", f.get("url")),
            ("🗺 ", f.get("map")),
        ]
        if v
    )


def read(ev):
    return {k: str(ev[k]) for k in KEYS if k in ev}


def put(ev, f):
    if not f:
        return

    def setval(k, v):
        ev.pop(k, None)
        if v:
            ev.add(k, v)

    if location(f):
        ok(
            not any(
                k in ev
                for k in (
                    "GEO",
                    "X-APPLE-STRUCTURED-LOCATION",
                    "X-APPLE-TRAVEL-ADVISORY-BEHAVIOR",
                )
            ),
            "原日程有客户端定位信息，请在原客户端更换地点。",
        )
        for k in ("LOCATION", "X-MANGO-NAME", "X-MANGO-ALIAS", "X-MANGO-MAP"):
            ev.pop(k, None)
        setval("LOCATION", location(f))
        setval("X-MANGO-NAME", f.get("name"))
        setval("X-MANGO-ALIAS", f.get("alias"))
    if "map" in f:
        ev.pop("X-MANGO-ALIAS", None)
        setval("X-MANGO-MAP", f["map"])
    if "url" in f:
        setval("URL", f["url"])
    if "note" in f:
        setval("DESCRIPTION", f["note"])


def short(ev):
    name = str(ev.get("X-MANGO-NAME", ""))
    loc = str(ev.get("LOCATION", ""))
    return (
        " ".join(name.split())[:60]
        if name and (loc == name or loc.startswith(name + " · "))
        else ""
    )


def nav(f):
    target = location(f)
    links = []
    if f.get("map"):
        links.append("🗺 原地图链接 " + url(f["map"], True))
    if target:
        q = quote(target.replace(" · ", " "), safe="")
        links += [
            "高德搜索 https://uri.amap.com/search?keyword=" + q,
            "苹果地图 https://maps.apple.com/?q=" + q,
        ]
    ok(links, "没有可用地点或地图链接。")
    return "\n".join(links) + "\n点击后由地图服务处理；搜索结果请核对。"


def handle(a, cmd, idx):
    if cmd in ("地点", "地点 帮助"):
        return HELP
    db = a.load(DB)
    if cmd == "地点 列表":
        return "📍 " + "、".join(sorted(db)) if db else "暂无已保存地点。"
    if cmd.startswith("地点 存 "):
        key, f = split(cmd[5:].strip(), a.load, True)
        alias(key)
        ok(location(f) or f.get("map"), "请提供地点、地址或地图链接。")
        ok(key not in db or db[key] == f, "已有同名地点，未覆盖，请换一个别名。")
        db[key] = f
        a.save(DB, db)
        ok(a.load(DB).get(key) == f, "地点保存待核对。")
        return "✅ 已在本机保存地点：" + key
    if cmd.startswith("地点 查 "):
        k = cmd[5:].strip()
        ok(k in db, "未找到该别名。")
        return "📍 " + k + summary(db[k])
    if cmd.startswith(("导航 ", "详情 ")):
        k = cmd[3:].strip().removeprefix("@")
        if cmd.startswith("详情 "):
            ok(k.isdecimal(), "请使用日程编号。")
        if k.isdecimal():
            ok(k in idx, "请先查询日程编号。")
            path, tag, _, _, _start = idx[k]
            raw, current = a.dav("GET", path)
            ok(current == tag, "日程有变化，请重新查询。")
            cal = a.Calendar.from_ical(raw)
            vs = cal.walk("VEVENT")
            ok(
                len(vs) == 1 and "RRULE" not in vs[0] and "RDATE" not in vs[0],
                "重复日程请用具体地点名称。",
            )
            v = vs[0]
            k = str(v.get("X-MANGO-ALIAS", ""))
            loc = str(v.get("LOCATION", ""))
            if cmd.startswith("详情 "):
                fields = {
                    "name": loc,
                    "note": " ".join(str(v.get("DESCRIPTION", "")).split())[:500],
                }
                for key, field in [("URL", "url"), ("X-MANGO-MAP", "map")]:
                    if v.get(key):
                        try:
                            fields[field] = url(str(v[key]), field == "map")
                        except ValueError:
                            fields[field] = "[链接已隐藏，请到客户端核对]"
                return (
                    "📅 "
                    + " ".join(str(v.get("SUMMARY", "")).split())
                    + summary(fields)
                    + ("\n私有别名，按需查询导航。" if k else "")
                )
            if not k or k != loc:
                return nav({"name": loc, "map": str(v.get("X-MANGO-MAP", ""))})
        ok(k in db, "未找到该别名。")
        return nav(db[k])
    return HELP
