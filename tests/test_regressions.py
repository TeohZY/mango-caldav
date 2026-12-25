import re
import shutil
import socket
import subprocess
import time
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import pytest
import requests

from mango_caldav import agenda as a
from mango_caldav import backend, plans, todo


@pytest.fixture
def dav(tmp_path, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        addr = "127.0.0.1:" + str(s.getsockname()[1])
    origin = "http://" + addr
    root = "/tester/calendar/"
    cfg = tmp_path / "config"
    cfg.write_text(
        f"[server]\nhosts = {addr}\n[auth]\ntype = none\n[storage]\nfilesystem_folder = {tmp_path}/store\n[logging]\nlevel = error\n"
    )
    for obj, k, v in [
        (backend, "server", urlsplit(origin + root)),
        (backend, "user", "tester"),
        (backend, "root", root),
        (a, "root", root),
        (a, "home", tmp_path),
    ]:
        monkeypatch.setattr(obj, k, v)
    monkeypatch.delenv("MANGO_PASSWORD_FILE", raising=False)
    monkeypatch.setenv("MANGO_CALDAV_PASSWORD", "dummy")
    proc = subprocess.Popen([shutil.which("radicale"), "--config", str(cfg)])
    try:
        with requests.Session() as c:
            c.trust_env = False
            c.auth = ("tester", "dummy")
            for _ in range(100):
                try:
                    c.request(
                        "PROPFIND",
                        origin + "/tester/",
                        headers={"Depth": "0"},
                        timeout=2,
                    ).raise_for_status()
                    break
                except requests.ConnectionError:
                    time.sleep(0.1)
            c.request("MKCALENDAR", origin + root, timeout=4).raise_for_status()
        yield origin
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def call(cmd, mod=todo):
    return mod.execute(cmd, "local", "direct" if cmd.startswith("确认 ") else "tool")


def proposal(cmd, mod=todo):
    return re.search(r"确认 \d{4}", call(cmd, mod))[0]


def commit(cmd, mod=todo):
    return call(proposal(cmd, mod), mod)


def test_dates(dav):
    pending = proposal("加 明天 任务")
    commit("加 明天 任务")
    for cmd in ("加 明天 任务", pending):
        with pytest.raises(ValueError, match="重复"):
            call(cmd)
    commit("加 明天 00:00 任务")
    commit("加 无期限")
    commit("加 明天 12:00 午餐")
    lines = call("列表").splitlines()
    assert len(lines) == 4 and "无期限" in lines[-1] and "午餐" in lines[-2]
    assert sum("00:00" in line for line in lines) == 1
    assert len(call("明天").splitlines()) == 3


def test_validation(dav, monkeypatch):
    for title in ["a  b", "x" * 181, "明天 14:00 测试 提前43201分钟"]:
        with pytest.raises(ValueError):
            call("加 " + title)
    assert "暂无" in call("待确认")
    clock = datetime(2030, 3, 1, 23, 58, tzinfo=a.Z)
    monkeypatch.setattr(a, "now", lambda: clock)
    date = proposal("加 今天 到期")
    alarm = proposal("加 明天 00:05 闹钟 提前5分钟")
    clock += timedelta(minutes=3)
    for cmd in (date, alarm):
        with pytest.raises(ValueError, match="截止|提醒"):
            call(cmd)
    assert "没有匹配" in call("列表")


def test_href(dav, monkeypatch):
    commit("加 今天 测试")
    commit("加 明天 15:00 测试", a)

    def replace(method, path, *args):
        data, tag = backend.dav(method, path, *args)
        return data.replace(b">/tester/", b">" + prefix.encode() + b"/tester/"), tag

    monkeypatch.setattr(a, "dav", replace)
    prefix = dav
    for mod, cmd in ((todo, "列表"), (a, "明天")):
        prefix = dav
        assert "测试" in call(cmd, mod)
        for prefix in ["https://invalid.example", dav + "/../bad", dav + "/%2e%2e"]:
            with pytest.raises(ValueError):
                call(cmd, mod)


def interrupt(monkeypatch, cmd, after=False):
    k = proposal(cmd, plans)
    writes = []

    def fail(method, path, *args):
        if method == "PUT":
            writes.append(path)
            if len(writes) == 2:
                if after:
                    backend.dav(method, path, *args)
                raise TimeoutError
        return backend.dav(method, path, *args)

    with monkeypatch.context() as m:
        m.setattr(a, "dav", fail)
        assert "1/" in call(k, plans)
    assert len(writes) == 2
    return writes


def spec():
    return f"预览 测试 | 日程 {a.day('明天')} 15:00-16:00 阅读 共3周"


@pytest.mark.parametrize("after", [True, False])
@pytest.mark.parametrize("op", ["创建", "延期 1 1天", "撤销 1", "恢复 1"])
def test_recovery(dav, monkeypatch, after, op):
    if op != "创建":
        commit(spec(), plans)
    if op == "恢复 1":
        commit("撤销 1", plans)
    first, second = interrupt(monkeypatch, spec() if op == "创建" else op, after)
    writes = []

    def observe(method, path, *args):
        if method == "PUT":
            writes.append(path)
        return backend.dav(method, path, *args)

    monkeypatch.setattr(a, "dav", observe)
    k = proposal("核查 1", plans)
    assert not writes
    with pytest.raises(ValueError):
        plans.execute(k, "local", "tool")
    assert "✅" in call(k, plans)
    assert (
        len(writes) == (1 if after else 2)
        and first not in writes
        and (second in writes) != after
    )
    assert len(a.load(plans.STATE)["groups"]["1"]["items"]) == 3
    assert "待核查" not in call("列表", plans)
    assert "确认" in call("恢复 1" if op == "撤销 1" else "延期 1 1天", plans)


def test_remote_change_after_audit(dav, monkeypatch):
    first, _ = interrupt(monkeypatch, spec())
    k = proposal("核查 1", plans)
    data, tag = a.dav("GET", first)
    a.dav(
        "PUT",
        first,
        data.replace(b"END:VEVENT", b"DESCRIPTION:remote\r\nEND:VEVENT"),
        {"Content-Type": "text/calendar", "If-Match": tag},
    )
    with pytest.raises(ValueError):
        call(k, plans)
    assert "确认 " not in call("核查 1", plans)
    assert len(a.load(plans.STATE)["groups"]["1"]["items"]) == 1


def test_final_ack_lost(dav, monkeypatch):
    interrupt(monkeypatch, spec().replace("共3周", "共2周"), True)

    def readonly(method, *args):
        assert method == "GET"
        return backend.dav(method, *args)

    with monkeypatch.context() as m:
        m.setattr(a, "dav", readonly)
        assert "全部已核实" in call("核查 1", plans)
    assert "journal" not in a.load(plans.STATE)["groups"]["1"]
    assert "确认" in call("延期 1 2天", plans)


def test_repeat_interruption(dav, monkeypatch):
    interrupt(monkeypatch, spec())
    interrupt(monkeypatch, "核查 1")
    assert "✅" in commit("核查 1", plans)
    assert (
        len(a.events(a.dt(a.day("今天")), a.dt(a.day("今天")) + timedelta(days=28)))
        == 3
    )


def test_unknown_not_missing(dav, monkeypatch):
    interrupt(monkeypatch, spec())
    before = a.load(plans.STATE)

    def timeout(method, *args):
        assert method == "GET"
        raise TimeoutError

    monkeypatch.setattr(a, "dav", timeout)
    report = call("核查 1", plans)
    assert "结果未知" in report and "确认 " not in report
    assert a.load(plans.STATE) == before


@pytest.mark.parametrize(
    "op,field",
    [("加", "VALARM"), ("改", "VALARM")]
    + [("恢复", k) for k in ("VALARM", "SUMMARY", "DTEND", "LOCATION", "DESCRIPTION")],
)
def test_incomplete_event(dav, monkeypatch, op, field):
    add = "加 明天 15:00 阅读 地点=图书馆 备注=借书"
    if op != "加":
        commit(add, a)
        assert "编号：1" in call("明天", a)
    if op == "恢复":
        commit("删 1", a)
        backup = a.load(a.STATE)["trash"]["1"]["data"]
    code = proposal({"加": add, "改": "改 1 明天 16:00 阅读", "恢复": "恢复 1"}[op], a)
    writes = []

    def incomplete(method, path, body=b"", headers=None):
        if method == "PUT":
            cal = a.Calendar.from_ical(body)
            event = cal.walk("VEVENT")[0]
            if field == "VALARM":
                assert event.walk("VALARM")
                event.subcomponents = []
            else:
                del event[field]
            body = cal.to_ical()
            writes.append(path)
        return backend.dav(method, path, body, headers or {})

    monkeypatch.setattr(a, "dav", incomplete)
    with pytest.raises(ValueError, match="回读"):
        call(code, a)
    assert len(writes) == 1
    if op == "恢复":
        assert a.load(a.STATE)["trash"]["1"]["data"] == backup


@pytest.mark.parametrize("dur", [60, 0])
def test_plan_semantics(dur):
    item = dict(
        uid="example",
        title="Test",
        at="2030-01-01T20:00:00+08:00",
        dur=dur,
        alarm=30,
        off=False,
    )
    raw = plans.render(item)
    normalized = raw.replace(
        b"UID:", b"LAST-MODIFIED:20260101T000000Z\r\nUID:"
    ).replace(b":20300101T120000Z", b";TZID=Asia/Shanghai:20300101T200000")
    assert plans.equivalent(a.Calendar.from_ical(normalized), item)
    for before, after in [
        (b"UID:", b"DESCRIPTION:other\r\nUID:"),
        (b"UID:", b"RRULE:FREQ=DAILY\r\nUID:"),
        (b"T200000", b"T210000"),
        (b"STATUS:", b"STATUS:X-"),
        (b"-PT30M", b"-PT5M"),
        (
            b"RELATED=START" if dur else b"RELATED=END",
            b"RELATED=END" if dur else b"RELATED=START",
        ),
        (b"SEQUENCE:0", b"SEQUENCE:1"),
    ]:
        changed = normalized.replace(before, after)
        assert changed != normalized and not plans.equivalent(
            a.Calendar.from_ical(changed), item
        )


def test_bounded_audit(monkeypatch):
    import threading
    monkeypatch.setattr(a, "root", "/tester/calendar/")

    lock = threading.Lock()
    active = peak = 0
    seen = []

    def read(method, path):
        nonlocal active, peak
        assert method == "GET"
        with lock:
            seen.append(path)
            active += 1
            peak = max(active, peak)
        time.sleep(0.01)
        with lock:
            active -= 1
        if path.endswith("/7.ics"):
            raise TimeoutError
        raise backend.MissingResource("404")

    monkeypatch.setattr(a, "dav", read)
    items = [
        dict(
            uid=str(i),
            title="Test",
            at="2030-01-01T20:00:00+08:00",
            dur=60,
            alarm=30,
            off=False,
        )
        for i in range(48)
    ]
    journal = dict(
        target=dict(items=items), op="创建", selected=list(range(48)), done=[]
    )
    _, remaining, blocked, lines = plans.audit(dict(items=[], journal=journal))
    assert len(set(seen)) == len(seen) == 48 and 1 < peak <= 4
    assert blocked and remaining == [i for i in range(48) if i != 7]
    assert [int(line.split(".")[0]) for line in lines.splitlines()] == list(
        range(1, 49)
    )
    assert "读取失败" in lines.splitlines()[7]
