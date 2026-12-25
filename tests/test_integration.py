import asyncio
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_plan_scenarios():
    subprocess.run(
        [sys.executable, str(Path(__file__).with_name("plan_scenarios.py"))],
        check=True,
        timeout=60,
    )


def test_end_to_end(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        addr = "127.0.0.1:" + str(s.getsockname()[1])
    url = "http://" + addr + "/tester/sandbox/"
    conf = tmp_path / "config"
    conf.write_text(
        f"[server]\nhosts = {addr}\n[auth]\ntype = none\n[storage]\nfilesystem_folder = {tmp_path}/storage\n[logging]\nlevel = error\n"
    )
    env = dict(
        os.environ,
        MANGO_CALDAV_URL=url,
        MANGO_CALDAV_USER="tester",
        MANGO_CALDAV_PASSWORD="dummy",
        MANGO_STATE_DIR=str(tmp_path / "state"),
    )
    env.pop("MANGO_PASSWORD_FILE", None)
    proc = subprocess.Popen([shutil.which("radicale"), "--config", str(conf)])
    try:
        c = requests.Session()
        c.trust_env = False
        c.auth = ("tester", "dummy")
        for _ in range(80):
            try:
                c.request(
                    "PROPFIND",
                    url.removesuffix("sandbox/"),
                    headers={"Depth": "0"},
                    timeout=2,
                ).raise_for_status()
                break
            except requests.ConnectionError:
                time.sleep(0.1)
        c.request("MKCALENDAR", url, timeout=4).raise_for_status()
        script = 'from mango_caldav.cli import run;import sys;print(run(sys.argv[1],human=sys.argv[2]=="owner"))'

        def run(cmd, human=False):
            return subprocess.check_output(
                [sys.executable, "-c", script, cmd, "owner" if human else "agent"],
                env=env,
                text=True,
                timeout=15,
            )

        def commit(cmd):
            result = run(cmd)
            confirmation = re.search(r"/(cal|todo|plan) 确认 \d{4}", result)[0]
            return run(confirmation, True)

        first = run("/cal 加 明天 14:00 会议 地点=图书馆")
        assert "无日程" in run("/cal 明天")
        code = re.search(r"/cal 确认 \d{4}", first)[0]
        assert (
            subprocess.run(
                ["mango-caldav", code], env=env, stdin=subprocess.DEVNULL
            ).returncode
            != 0
        )
        assert "已创建" in run(code, True)
        assert "图书馆" in run("/cal 明天")
        assert "时间冲突" in run("/cal 加 明天 14:30 阅读")
        assert "已修改" in commit("/cal 改 1 明天 16:00 会议")
        run("/cal 明天")
        assert "已删除" in commit("/cal 删 1")
        assert "已恢复" in commit("/cal 恢复 1")
        assert "已添加" in commit("/todo 加 明天 18:00 整理资料 提前15分钟")
        assert "整理资料" in run("/todo 列表")
        assert "已延期" in commit("/todo 延期 1 2天")
        run("/todo 列表")
        assert "已完成" in commit("/todo 完成 1")
        day = (datetime.now(ZoneInfo("Asia/Shanghai")) + timedelta(days=5)).date()
        spec = f"/plan 预览 学习 | 日程 {day} 09:00-10:00 阅读 共2周 | 待办 {day} 19:00 总结"
        assert "创建 3 项" in commit(spec)

        async def check():
            async with stdio_client(
                StdioServerParameters(command=shutil.which("mango-caldav-mcp"), env=env)
            ) as streams:
                async with ClientSession(*streams) as client:
                    await client.initialize()
                    assert [t.name for t in (await client.list_tools()).tools] == [
                        "calendar"
                    ]
                    for cmd, expected in [
                        ("/plan 列表", "学习"),
                        ("/todo 确认 1234", "仅本人"),
                        ("/cal 明天", "会议"),
                    ]:
                        out = await client.call_tool("calendar", {"command": cmd})
                        assert expected in out.content[0].text

        asyncio.run(check())
    finally:
        proc.terminate()
        proc.wait(timeout=10)
