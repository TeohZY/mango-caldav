"""A single trusted calendar collection per process. No redirects or discovery."""

import base64
import hashlib
import http.client
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

url = os.getenv("MANGO_CALDAV_URL", "")
user = os.getenv("MANGO_CALDAV_USER", "")
server = urlsplit(url)
root = server.path
identity = hashlib.sha256((url + "\0" + user).encode()).hexdigest()[:24]
home = (
    Path(os.getenv("MANGO_STATE_DIR", str(Path.home() / ".local/state/mango-caldav")))
    / identity
)


def validate():
    if (
        not user
        or ":" in user
        or not server.hostname
        or server.username is not None
        or server.query
        or server.fragment
        or not re.fullmatch(r"/(?:[\w.@+-]+/)+", root, re.ASCII)
        or any(x in (".", "..") for x in root.split("/"))
    ):
        raise ValueError(
            "请设置用户名和完整日历集合 URL（路径使用简单英文名，以 / 结尾）。"
        )
    if server.scheme != "https" and not (
        server.scheme == "http" and server.hostname in ("127.0.0.1", "::1")
    ):
        raise ValueError("仅支持 HTTPS 或本机回环 HTTP。")


def password():
    file = os.getenv("MANGO_PASSWORD_FILE")
    if file:
        p = Path(file)
        st = p.stat()
        if not p.is_file() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("密码文件须由当前用户持有，权限 600。")
        value = p.read_text().rstrip("\r\n")
    else:
        value = os.getenv("MANGO_CALDAV_PASSWORD", "")
    if not value:
        raise ValueError("请配置密码文件或密码环境变量。")
    return value


class MissingResource(ValueError):
    """Only a confirmed 404 on a GET, not a transport error."""


def dav(method, path, body=b"", headers=None):
    validate()
    if (
        not path.startswith(root)
        or (
            path != root
            and not re.fullmatch(r"[A-Za-z0-9_@.+-]+", unquote(path[len(root) :]))
        )
        or ".." in unquote(path)
        or unquote(path[len(root) :]) == "."
        or "?" in path
        or "#" in path
    ):
        raise ValueError("日历资源路径不合法。")
    cls = (
        http.client.HTTPSConnection
        if server.scheme == "https"
        else http.client.HTTPConnection
    )
    conn = cls(server.hostname, server.port, timeout=15)
    try:
        auth = base64.b64encode(f"{user}:{password()}".encode()).decode("ascii")
        conn.request(
            method,
            path,
            body,
            {
                "Content-Type": "application/xml; charset=utf-8",
                **(headers or {}),
                "Authorization": "Basic " + auth,
            },
        )
        res = conn.getresponse()
        if method == "GET" and res.status == 404:
            raise MissingResource("CalDAV HTTP 404，未找到日历资源。")
        if (
            res.status
            not in {
                "REPORT": (207,),
                "GET": (200,),
                "PUT": (200, 201, 204),
                "DELETE": (200, 204),
            }[method]
        ):
            raise ValueError(f"CalDAV HTTP {res.status}，请检查权限、路径或跨端变更。")
        data = res.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("响应过大，停止处理。")
        return data, res.getheader("ETag")
    finally:
        conn.close()
