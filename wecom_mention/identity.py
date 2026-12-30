"""identity.py —— 显示名 → 官方 userid（warecheck webhook_directory 模式）。

事实链：
  - bridge 没有通讯录查询 API；webhook 的 <@userid> 需要官方 userid。
  - wecom-cli（本机已授权）有 `contact users search --json {"keywords":[kw]}`。
  - 显示名常见形态「英文名（中文名）」——搜索关键词取括号内中文名更准；
    匹配侧做别名集精确比对（显示名/alias/去括号词干，全半角括号归一+casefold）。
  - 截断的模糊结果不能证明唯一（API hint=截断标志）——不唯一=解析失败，宁可不 @。

缓存：sqlite（默认 ~/.config/wecom-mention/identity.db，0600）。命中 TTL 24h，
阴性（解析失败）TTL 120s——上游抖动时不反复打 CLI。cached_only=True 供测试/离线。
子进程注入：run_cli 参数可替换（测试零出站）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

HIT_TTL = 86400
NEG_TTL = 120


def normalize(name: str) -> str:
    return name.replace("（", "(").replace("）", ")").strip().casefold()


class Resolver:
    """显示名 → person{userid, display, identity_verified} 或 None（未解析）。"""

    def __init__(self, organization: str, cache_path: str | Path | None = None,
                 cached_only: bool = False, run_cli=None):
        self.organization = organization
        self.path = Path(cache_path).expanduser() \
            if cache_path else Path("~/.config/wecom-mention/identity.db").expanduser()
        self.cached_only = cached_only
        self._run = run_cli or self._run_wecom_cli
        self.memo: dict[str, dict | None] = {}
        self.cache_counts: Counter = Counter()

    @staticmethod
    def _run_wecom_cli(args: list[str]) -> str:
        p = subprocess.run(["wecom-cli", *args], capture_output=True, text=True, timeout=25)
        if p.returncode:
            raise ValueError("identity_cli_failed")
        return p.stdout.strip()

    def __call__(self, name: str, department_prefix: str = "") -> dict | None:
        key = json.dumps([name, department_prefix, self.organization], ensure_ascii=False)
        if key in self.memo:
            return self.memo[key]
        person = self._resolve(key, name, department_prefix)
        self.memo[key] = person
        return person

    # ---- 缓存层 ----

    def _cache_get(self, key: str) -> tuple[dict | None, bool]:
        if not self.path.exists():
            return None, False
        try:
            with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True,
                                         timeout=1)) as db:
                row = db.execute("SELECT person,expires FROM identities WHERE key=?",
                                 (key,)).fetchone()
        except sqlite3.Error:
            self.cache_counts["unavailable"] += 1
            return None, False
        if not row:
            self.cache_counts["miss"] += 1
            return None, False
        if row[1] <= time.time():
            self.cache_counts["expired"] += 1
            return None, False
        person = json.loads(row[0])
        self.cache_counts["negative" if person is None else "hit"] += 1
        return person, True

    def _cache_put(self, key: str, person: dict | None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS identities ("
                       "key TEXT PRIMARY KEY, person TEXT, expires REAL)")
            db.execute("INSERT OR REPLACE INTO identities VALUES (?,?,?)",
                       (key, json.dumps(person, ensure_ascii=False),
                        time.time() + (HIT_TTL if person else NEG_TTL)))
            db.commit()

    # ---- 解析层 ----

    def _resolve(self, key: str, name: str, department_prefix: str) -> dict | None:
        cached, ok = self._cache_get(key)
        if ok:
            return cached
        if self.cached_only or not self.organization:
            self.cache_counts["organization_unconfigured" if not self.organization
                              else "cached_only"] += 1
            return None
        person, reason = self._directory_lookup(name, department_prefix)
        self._cache_put(key, person)
        self.cache_counts[reason] += 1
        return person

    def _directory_lookup(self, name: str, department_prefix: str) -> tuple[dict | None, str]:
        try:
            status = self._run(["auth", "show", "--status"])
            if status != "authorized":
                return None, "identity_unauthorized"
            # 关键词候选（灰度实测 2026-12-30：部分联系人括号中文名搜不到——
            # 中文别名未入搜索索引；英文名/全名兜底。依次尝试，首个有结果的为准）
            match = re.search(r"[（(](.*?)[）)]", name)
            keywords = [match.group(1)] if match else []
            keywords.append(name)
            data, found = {}, {}
            for kw in dict.fromkeys(keywords):
                data = json.loads(self._run(
                    ["contact", "users", "search", "--json",
                     json.dumps({"keywords": [kw]}, ensure_ascii=False)]))
                if data.get("users"):
                    break
            for u in data.get("users", []):
                display = u.get("name", "")
                aliases = {normalize(display), normalize(u.get("alias", "")),
                           normalize(display).split("(")[0].strip()}
                zh = re.search(r"\((.*?)\)", normalize(display))
                if zh:
                    aliases.add(zh.group(1).strip())
                if normalize(name) not in aliases:
                    continue
                departments = u.get("departments", [])
                if not any(d.startswith(self.organization + "/") for d in departments):
                    continue
                if department_prefix and not any(
                        d.startswith(self.organization + "/" + department_prefix)
                        for d in departments):
                    continue
                uid = u.get("userid")
                if not (isinstance(uid, str) and re.fullmatch(r"[A-Za-z0-9_.@-]{1,128}", uid)
                        and uid != "@all"):
                    continue
                found[uid] = {"userid": uid, "display": display,
                              "identity_verified": True,
                              "identity_source": "authorized_wecom_cli"}
            # 截断的模糊结果不是唯一性证据（warecheck 教训）
            if len(found) == 1 and not data.get("hint"):
                return next(iter(found.values())), "matched"
            return None, "identity_not_unique_or_incomplete"
        except Exception:
            return None, "identity_lookup_failed"
