"""envfile.py —— webhook 凭据加载（warecheck 生产纪律：双键绑定+严格校验+权限检查）。

env 文件格式（0600，gitignored；示例见 config/config.example.env）：

    PICKUP_WECOM_TEST_GROUP='测试群显示名'
    PICKUP_WECOM_TEST_WEBHOOK='https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<uuid>'

GROUP 与 WEBHOOK 成对出现（双键绑定）：加载时校验群名与 URL 绑定关系，防「拿 A 群的
key 发进 B 群」——这类错位 webhook API 不拦，发出去就是事故。

URL 只接受 https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<[A-Za-z0-9_-]{20,200}>，
无 fragment、无多余参数——防被重定向到钓鱼端点带走密钥。
"""
from __future__ import annotations

import re
import shlex
import stat
import urllib.parse
from pathlib import Path

ALLOWED_HOST = "qyapi.weixin.qq.com"
ALLOWED_PATH = "/cgi-bin/webhook/send"
_KEY_RE = re.compile(r"[A-Za-z0-9_-]{20,200}")


class EnvFileError(ValueError):
    """凭据面错误。消息固定短码（env_file_*），绝不携带 URL/密钥内容。"""


def url_invalid_reason(url: str) -> str | None:
    """webhook URL 白名单校验；合法返回 None，否则返回短码原因。"""
    try:
        u = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(u.query)
    except ValueError:
        return "webhook_url_unparsable"
    if u.scheme != "https" or u.netloc != ALLOWED_HOST:
        return "webhook_url_host_invalid"
    if u.path != ALLOWED_PATH or u.fragment:
        return "webhook_url_path_invalid"
    if set(query) != {"key"} or len(query["key"]) != 1 \
            or not _KEY_RE.fullmatch(query["key"][0]):
        return "webhook_url_key_invalid"
    return None


def _parse_kv(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, sep, v = line.partition("=")
        if not sep or k in values:
            raise EnvFileError("env_file_invalid_line")
        try:
            parts = shlex.split(v)
        except ValueError as e:
            raise EnvFileError("env_file_invalid_line") from e
        if len(parts) != 1:
            raise EnvFileError("env_file_invalid_line")
        values[k] = parts[0]
    return values


def load_bindings(env_path: str | Path, prefix: str = "PICKUP_WECOM") -> dict[str, str]:
    """env 文件 → {群名: webhook URL}。

    prefix 例 PICKUP_WECOM：识别 <prefix>_<NAME>_GROUP / <prefix>_<NAME>_WEBHOOK 对。
    校验：文件权限 0600（group/other 位有任一位即拒——密钥文件不能组可读）；
    GROUP 与 WEBHOOK 必须成对；URL 过白名单；不同群不得共用同一 URL（错位信号）。
    """
    p = Path(env_path).expanduser()
    try:
        mode = stat.S_IMODE(p.stat().st_mode)
    except OSError as e:
        raise EnvFileError("env_file_missing") from e
    if mode & 0o077:
        raise EnvFileError("env_file_permissions")     # 0600 纪律
    values = _parse_kv(p)
    pairs: dict[str, dict[str, str]] = {}
    for k, v in values.items():
        stem = k[len(prefix) + 1:] if k.startswith(prefix + "_") else ""
        if stem.endswith("_GROUP") and stem[:-len("_GROUP")]:
            pairs.setdefault(stem[:-len("_GROUP")], {})["group"] = v
        elif stem.endswith("_WEBHOOK") and stem[:-len("_WEBHOOK")]:
            pairs.setdefault(stem[:-len("_WEBHOOK")], {})["webhook"] = v
    result: dict[str, str] = {}
    for name, pair in pairs.items():
        group, url = pair.get("group"), pair.get("webhook")
        if not group or not url:
            raise EnvFileError(f"env_file_pair_incomplete:{name}")
        reason = url_invalid_reason(url)
        if reason:
            raise EnvFileError(reason)
        if url in result.values():
            raise EnvFileError("env_file_endpoints_not_distinct")
        result[group] = url
    if not result:
        raise EnvFileError("env_file_empty")
    return result
