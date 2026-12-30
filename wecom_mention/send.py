"""send.py —— webhook 发送纪律（warecheck 生产版核心子集，stdlib only）。

纪律五条（每条都有事故背书）：
  1. **禁代理直连**：本机代理对 qyapi 的 CONNECT 隧道会「unexpected end of file」
     （tunnel error）——opener 显式 ProxyHandler({}) 绕开环境代理。
  2. **禁重定向**：3xx 不跟随（NoRedirect）——防密钥被 302 带去钓鱼端点。
  3. **本地幂等 journal**：webhook API 没有服务端幂等键（与 wecom-bridge 不同！）。
     重试防双发完全靠本地：key+内容 sha256 落 sqlite，同 key 同摘要=已发直接回执，
     同 key 异摘要=冲突报错（内容漂移不许静默重发）。
  4. **密钥永不落盘**：journal 存 endpoint 的 sha256 指纹；异常文本不 stringify
     （URL 在异常里=泄密）——失败只记固定短码+异常类型名。
  5. **端点限速**：企微 webhook 20 条/min——本地按 endpoint 指纹滑窗计数，超了
     本次拒发（not_sent，调用方决定重试节奏）。
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

PER_MINUTE = 20
TIMEOUT = 10


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener():
    # ProxyHandler({}) = 显式空代理表：忽略环境变量里的 http_proxy/all_proxy
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _post_json(endpoint: str, body: dict, timeout: int = TIMEOUT) -> tuple[int, object]:
    req = urllib.request.Request(
        endpoint, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with _opener().open(req, timeout=timeout) as resp:
        return resp.getcode(), resp.read(65536)


class WebhookSender:
    """带 journal 幂等与限速的发送器。post 注入点供测试零出站。

    journal：sqlite（默认 ~/.config/wecom-mention/journal.db，0600），表
    attempts(key PK, digest, endpoint_sha, group_name, state, ts)。
    """

    def __init__(self, journal_path: str | Path | None = None, post=None,
                 per_minute: int = PER_MINUTE):
        self.path = Path(journal_path).expanduser() \
            if journal_path else Path("~/.config/wecom-mention/journal.db").expanduser()
        self._post = post or _post_json
        self.per_minute = per_minute
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS attempts ("
                       "key TEXT PRIMARY KEY, digest TEXT NOT NULL, "
                       "endpoint_sha TEXT NOT NULL, group_name TEXT NOT NULL, "
                       "state TEXT NOT NULL, ts REAL NOT NULL)")

    def send(self, key: str, endpoint: str, group_name: str, payload: dict) -> dict:
        """→ receipt{state: sent|failed|duplicate|rate_limited, ...}（绝不含 URL）。"""
        digest = hashlib.sha256(json.dumps([group_name, payload], sort_keys=True,
                                           ensure_ascii=False).encode()).hexdigest()
        endpoint_sha = hashlib.sha256(endpoint.encode()).hexdigest()
        receipt = {"key": key, "group": group_name, "state": "failed"}
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT digest,state FROM attempts WHERE key=?",
                             (key,)).fetchone()
            if old:
                db.rollback()
                if old[0] != digest:
                    return {**receipt, "state": "failed",
                            "reason": "idempotency_conflict"}
                return {**receipt, "state": "duplicate"}
            now = time.time()
            n = db.execute("SELECT COUNT(*) FROM attempts WHERE endpoint_sha=? AND ts>?",
                           (endpoint_sha, now - 60)).fetchone()[0]
            if n >= self.per_minute:
                db.rollback()
                return {**receipt, "state": "rate_limited"}
            db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?)",
                       (key, digest, endpoint_sha, group_name, "attempting", now))
            db.commit()
        state, reason = "unknown", None
        try:
            code, raw = self._post(endpoint, payload)
            if code == 200 and isinstance(raw, (bytes, bytearray)):
                try:
                    result = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    result = None
                if isinstance(result, dict) and type(result.get("errcode")) is int:
                    if result["errcode"] == 0:
                        state = "sent"
                    else:
                        state, reason = "failed", f"errcode_{result['errcode']}"
                else:
                    reason = "invalid_response"
            else:
                reason = f"http_{code}"
        except urllib.error.URLError as e:
            reason = ("connection_refused"
                      if isinstance(getattr(e, "reason", None), OSError)
                      and getattr(e.reason, "errno", None) == errno.ECONNREFUSED
                      else "transport_failed")
        except Exception as e:                    # noqa: BLE001 —— 异常文本可能含 URL，只留类型名
            reason = f"{type(e).__name__}"
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.execute("UPDATE attempts SET state=? WHERE key=?", (state, key))
            db.commit()
        out = {**receipt, "state": state}
        if reason:
            out["reason"] = reason
        return out
