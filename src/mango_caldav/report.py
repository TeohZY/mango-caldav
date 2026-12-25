"""Shared REPORT request and response validation for events and tasks."""

import re
from datetime import UTC
from urllib.parse import unquote, urlsplit

from defusedxml import ElementTree as ET

from . import backend


def origin(url):
    return (
        url.scheme,
        url.hostname,
        url.port if url.port is not None else (443 if url.scheme == "https" else 80),
    )


def resource(href, root):
    if not href or any(ord(c) < 33 for c in href) or href.startswith("//"):
        raise ValueError("无效的日历资源地址。")
    u = urlsplit(href)
    if (
        u.query
        or u.fragment
        or u.username is not None
        or ((u.scheme or u.netloc) and origin(u) != origin(backend.server))
    ):
        raise ValueError("拒绝非同源或带额外参数的日历地址。")
    name = unquote(u.path[len(root) :])
    if (
        not u.path.startswith(root)
        or not re.fullmatch(r"[A-Za-z0-9_@.+-]+", name)
        or ".." in name
        or name == "."
    ):
        raise ValueError("拒绝集合外或异常的日历路径。")
    return root + name


def query(dav, root, kind, lo, hi):
    interval = ""
    if kind == "VEVENT":
        start, end = [t.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ") for t in (lo, hi)]
        interval = f'<C:time-range start="{start}" end="{end}"/>'
    elif kind != "VTODO":
        raise ValueError("不支持的日历类型。")
    body = (
        '<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">'
        '<D:prop><D:getetag/><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR">'
        f'<C:comp-filter name="{kind}">{interval}</C:comp-filter></C:comp-filter></C:filter></C:calendar-query>'
    )
    raw, _ = dav("REPORT", root, body.encode(), {"Depth": "1"})
    doc = ET.fromstring(raw)
    if doc.tag != "{DAV:}multistatus":
        raise ValueError("预期 CalDAV 多状态响应。")
    seen = set()
    for row in doc.findall("{DAV:}response"):
        path = resource(row.findtext("{DAV:}href"), root)
        props = []
        for part in row.findall("{DAV:}propstat"):
            status = (part.findtext("{DAV:}status") or "").split()
            if len(status) >= 2 and status[1] == "200":
                props.extend(part.findall("{DAV:}prop"))
        tags = [tag.text for prop in props for tag in prop.findall("{DAV:}getetag")]
        contents = [
            item.text
            for prop in props
            for item in prop.findall("{urn:ietf:params:xml:ns:caldav}calendar-data")
        ]
        if (
            path in seen
            or len(tags) != 1
            or not tags[0]
            or not re.fullmatch(r'"[^"\x00-\x20\x7f]*"', tags[0])
            or len(contents) != 1
            or not contents[0]
        ):
            raise ValueError("日历响应重复、不完整或缺少强 ETag，停止处理。")
        seen.add(path)
        yield path, tags[0], contents[0]
