import re
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import requests

from mango_caldav import planning as p
from mango_caldav import plans as m
from mango_caldav.planning import a

with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    a.home = d
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    addr = "127.0.0.1:" + str(s.getsockname()[1])
    s.close()
    c = requests.Session()
    c.trust_env = False
    c.auth = ("tester", "test")
    conf = d / "config"
    conf.write_text(
        f"[server]\nhosts = {addr}\n[auth]\ntype = none\n[storage]\nfilesystem_folder = {d}/storage\n[logging]\nlevel = error\n"
    )
    proc = subprocess.Popen([shutil.which("radicale"), "--config", str(conf)])
    a.root = "/tester/plan/"

    def dav(method, path, body=b"", headers={}):
        assert path.startswith("/tester/")
        r = c.request(
            method,
            "http://" + addr + path,
            data=body,
            headers={"Content-Type": "application/xml", **headers},
            timeout=4,
        )
        r.raise_for_status()
        return r.content, r.headers.get("ETag")

    a.dav = dav
    try:
        for _ in range(60):
            try:
                dav("PROPFIND", "/tester/", headers={"Depth": "0"})
                break
            except requests.ConnectionError:
                time.sleep(0.1)
        dav("MKCALENDAR", a.root)
        day = a.now().date() + m.D(days=7)
        call = lambda cmd, ch="local", src="tool": m.execute(cmd, ch, src)
        code = lambda cmd: re.search("/plan 确认 (\\d{4})", call(cmd))[1]
        snap = lambda: p.snapshot(day, 40, dav, a.root)

        def deny(cmd, *args):
            try:
                call(cmd, *args)
            except ValueError:
                return
            raise AssertionError("not denied")

        spec = f"预览 练习 | 日程 {day} 14:00-15:00 测试 提前15分钟 共3周 | 待办 {day} 19:00 整理"
        k = code(spec)
        assert not snap()
        deny("确认 " + k)
        deny("确认 " + k, "other", "direct")
        deny(spec + " 每周4次")
        confirm = lambda k: call("确认 " + k, "local", "direct")
        print(confirm(k))
        assert len(snap()) == 4
        deny("确认 " + k, "local", "direct")
        deny(spec)
        assert "练习" in call("列表", "other")
        assert "提前15分钟" in call("详情 1")
        print(confirm(code("延期 1 2天")))
        assert min(x["end"].date() for x in snap()) == day + m.D(days=2)
        print(confirm(code("撤销 1")))
        assert not snap()
        print(confirm(code("恢复 1")))
        assert len(snap()) == 4
        task = next(x for x in snap() if not x["event"])
        k = code("延期 1 1天")
        raw, tag = dav("GET", task["path"])
        dav(
            "PUT",
            task["path"],
            p.change(raw, "完成"),
            {"If-Match": tag, "Content-Type": "text/calendar"},
        )
        deny("确认 " + k, "local", "direct")
        assert "跳过 1" in call("撤销 1")
        k = code("延期 1 3天")
        ev = next(x for x in snap() if x["event"])
        raw, tag = dav("GET", ev["path"])
        dav(
            "PUT",
            ev["path"],
            raw.replace("测试".encode(), b"update"),
            {"If-Match": tag, "Content-Type": "text/calendar"},
        )
        deny("确认 " + k, "local", "direct")
        print("PASS completion, stale, owner, replay, conflict")
        k = code(f"预览 中断 | 日程 {day} 10:00-11:00 测试 共2周")
        calls = []

        def broken(method, *args, **kwargs):
            if method == "PUT":
                calls.append(1)
                if len(calls) == 2:
                    raise TimeoutError()
            return dav(method, *args, **kwargs)

        a.dav = broken
        assert "1/2" in confirm(k)
        assert "结果未知" in call("详情 2")
        deny("恢复 2")
        print("PASS partial failure")
    finally:
        proc.terminate()
        proc.wait()
