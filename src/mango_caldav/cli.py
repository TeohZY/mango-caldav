"""Single-user entry points. The agent interface never grants direct confirmation."""

import argparse
import fcntl
import os
import re
import sys

from . import agenda, backend, plans, todo

ROUTES = {"cal": agenda, "todo": todo, "plan": plans}


def run(command, *, human=False):
    if len(command) > 6100 or re.search(
        r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", command
    ):
        raise ValueError("只接受单行命令。")
    name, _, arg = command.strip().removeprefix("/").partition(" ")
    arg = arg.strip()
    if name not in ROUTES:
        raise ValueError("请使用 /cal、/todo 或 /plan。")
    mod = ROUTES[name]
    if arg in ("", "help", "帮助"):
        return agenda.helptext if name == "cal" else mod.HELP
    if not human and arg.startswith(("确认", "取消", "地点 存 ")):
        raise ValueError("仅本人可在终端确认、取消或保存地点。")
    backend.validate()
    home = agenda.home
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if (
        home.is_symlink()
        or home.stat().st_uid != os.getuid()
        or home.stat().st_mode & 0o077
    ):
        raise ValueError("状态目录应为本人所有且权限 700。")
    with (home / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return mod.execute(arg, "local", "direct" if human else "tool")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="CalDAV 日程、待办、计划。示例：mango-caldav /cal 今天"
    )
    parser.add_argument("command", nargs="+")
    args = parser.parse_args()
    cmd = " ".join(args.command)
    try:
        direct = bool(
            re.match(r"^/?(?:cal|todo|plan) +(?:确认|取消|地点 存 )", cmd.strip())
        )
        if direct and not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ValueError("请本人在交互终端操作。")
        if direct and input("已核对提议、日期和范围？输入 yes 继续：") != "yes":
            return
        print(run(cmd, human=direct))
    except ValueError as e:
        print(
            str(e) if not str(e).isascii() else "请核对日期、时间或数据格式。",
            file=sys.stderr,
        )
        return 2
    except Exception as exc:
        print(
            f"结果待核实（{type(exc).__name__}），请先查日历，勿重复提交。",
            file=sys.stderr,
        )
        return 1
