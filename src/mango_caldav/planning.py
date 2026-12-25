"""CalDAV adapters. No delivery or scheduler."""

import hashlib
import json
import uuid
from datetime import datetime, timedelta

from icalendar import Alarm, Calendar, Todo

from . import agenda as a
from . import report
from .agenda import UTC, check, dt


def key(*parts):
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def clean(x):
    return " ".join(str(x).split())[:180]


def value(x, k):
    return x.decoded(k) if k in x else None


def fetch(dav, root, kind, lo, hi):
    for path, tag, body in report.query(dav, root, kind, lo, hi):
        cal = Calendar.from_ical(body)
        series = any(
            "RRULE" in z or "RDATE" in z or "RECURRENCE-ID" in z for z in cal.walk(kind)
        )
        items = a.rec.of(cal).between(lo, hi) if kind == "VEVENT" else cal.walk("VTODO")
        for x in items:
            status = str(x.get("STATUS", "")).upper()
            if status == "CANCELLED":
                continue
            event = kind == "VEVENT"
            start = x.start if event else value(x, "DTSTART")
            end = x.end if event else value(x, "DUE")
            done = value(x, "COMPLETED")
            if not event and not end and start and "DURATION" in x:
                end = start + value(x, "DURATION")
            uid = str(x["UID"])
            rid = value(x, "RECURRENCE-ID") or (start if event else None)
            closed = status == "COMPLETED" or done is not None
            alerts = []
            unsupported = 0
            for al in x.walk("VALARM"):
                if closed:
                    continue
                trig = value(al, "TRIGGER")
                base = (
                    end
                    if str(al["TRIGGER"].params.get("RELATED", "START")).upper()
                    == "END"
                    else start
                )
                if (
                    "REPEAT" in al
                    or str(al.get("ACTION", "")) != "DISPLAY"
                    or (not event and "RRULE" in x)
                ):
                    unsupported += 1
                    continue
                if isinstance(trig, datetime):
                    alerts.append(dt(trig))
                elif base and isinstance(trig, timedelta):
                    alerts.append(dt(base) + trig)
                else:
                    unsupported += 1
            yield {
                "place": a.places.short(x) if event else "",
                "stable": key(root, kind, uid, rid if series else None),
                "id": key(root, uid, rid),
                "path": path,
                "tag": tag,
                "title": clean(x.get("SUMMARY", "未命名")),
                "event": event,
                "start": dt(start) if start else None,
                "end": dt(end) if end else None,
                "all_day": bool(end and not isinstance(end, datetime)),
                "done": dt(done) if done else None,
                "closed": closed,
                "alerts": alerts,
                "unsupported": unsupported,
                "repeat": not event and "RRULE" in x,
                "busy": str(x.get("TRANSP", "")) != "TRANSPARENT",
            }


def snapshot(day, days=1, dav=a.dav, root=a.root):
    return [
        row
        for kind in ("VEVENT", "VTODO")
        for row in fetch(dav, root, kind, dt(day), dt(day) + timedelta(days=days))
    ]


def validate_task(title, due, minutes):
    check(title and clean(title) == title, "标题须在 180 字以内，不能包含连续空白。")
    now = a.now()
    if isinstance(due, datetime):
        check(due.tzinfo and due > now, "截止时间已过或缺少时区。")
    elif due is not None:
        check(due >= now.date(), "截止日期已过。")
    if minutes is not None:
        check(
            isinstance(due, datetime)
            and 0 <= minutes <= 43200
            and due - timedelta(minutes=minutes) > now,
            "提醒须在未来，需明确截止时刻且最多提前 30 天。",
        )


def task_bytes(title, due=None, minutes=None):
    validate_task(title, due, minutes)
    uid = str(uuid.uuid4())
    c = Calendar()
    c.add("VERSION", "2.0")
    c.add("PRODID", "-//Mango//Todo//CN")
    x = Todo()
    c.add_component(x)
    for k, v in [
        ("UID", uid),
        ("SUMMARY", title),
        ("DTSTAMP", a.now().astimezone(UTC)),
        ("STATUS", "NEEDS-ACTION"),
    ]:
        x.add(k, v)
    if due:
        if isinstance(due, datetime):
            check(due.tzinfo, "缺少时区")
            due = due.astimezone(UTC)
        x.add("DUE", due)
    if minutes is not None:
        check(
            isinstance(due, datetime) and 0 <= minutes <= 43200, "提醒需要明确截止时间"
        )
        al = Alarm()
        al.add("ACTION", "DISPLAY")
        al.add("DESCRIPTION", title)
        al.add("TRIGGER", -timedelta(minutes=minutes), parameters={"RELATED": "END"})
        x.add_component(al)
    return uid, c.to_ical()


def change(raw, op, new_due=None):
    c = Calendar.from_ical(raw)
    items = c.walk("VTODO")
    check(len(items) == 1 and not c.walk("VEVENT"), "仅处理单条待办")
    x = items[0]
    check(
        not any(
            k in x
            for k in (
                "RRULE",
                "RDATE",
                "EXDATE",
                "RECURRENCE-ID",
                "ATTENDEE",
                "ORGANIZER",
                "DURATION",
                "COMPLETED",
            )
        )
        and str(x.get("STATUS")) not in ("COMPLETED", "CANCELLED"),
        "请从客户端处理",
    )

    def setval(k, v):
        x.pop(k, None)
        x.add(k, v)

    now = a.now().astimezone(UTC)
    if op == "完成":
        setval("STATUS", "COMPLETED")
        setval("PERCENT-COMPLETE", 100)
        setval("COMPLETED", now)
    elif op == "延期":
        due = value(x, "DUE")
        check(
            due and type(due) == type(new_due) and dt(new_due) > dt(due), "延期时间不符"
        )
        check(
            all(
                isinstance(value(al, "TRIGGER"), timedelta)
                and al["TRIGGER"].params.get("RELATED") == "END"
                for al in x.walk("VALARM")
            ),
            "存在不能随截止时间移动的提醒",
        )
        setval(
            "DUE",
            dt(new_due).astimezone(UTC) if isinstance(new_due, datetime) else new_due,
        )
    else:
        raise ValueError("不支持的操作")
    setval("SEQUENCE", int(x.get("SEQUENCE", 0)) + 1)
    setval("DTSTAMP", now)
    setval("LAST-MODIFIED", now)
    return c.to_ical()
