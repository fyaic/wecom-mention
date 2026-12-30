"""零出站单测（post/子进程全部注入 fake）。"""
import json
import stat
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wecom_mention.card import (CardError, build_markdown, build_text,
                                split_markdown)
from wecom_mention.envfile import EnvFileError, load_bindings, url_invalid_reason
from wecom_mention.identity import Resolver
from wecom_mention.send import WebhookSender

GOOD_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + "a" * 36


# ---------- envfile ----------

def _env(tmp_path, lines, mode=0o600):
    p = tmp_path / "webhooks.env"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    p.chmod(mode)
    return p


def test_envfile_bindings_and_distinct(tmp_path):
    p = _env(tmp_path, [
        "PICKUP_WECOM_TEST_GROUP='测试群甲'",
        f"PICKUP_WECOM_TEST_WEBHOOK='{GOOD_URL}'",
    ])
    assert load_bindings(p) == {"测试群甲": GOOD_URL}


def test_envfile_rejects_loose_permissions(tmp_path):
    p = _env(tmp_path, ["PICKUP_WECOM_TEST_GROUP='G'", f"PICKUP_WECOM_TEST_WEBHOOK='{GOOD_URL}'"],
             mode=0o644)
    with pytest.raises(EnvFileError, match="env_file_permissions"):
        load_bindings(p)


def test_envfile_rejects_incomplete_pair(tmp_path):
    p = _env(tmp_path, ["PICKUP_WECOM_TEST_GROUP='G'"])
    with pytest.raises(EnvFileError, match="pair_incomplete"):
        load_bindings(p)


def test_envfile_rejects_non_qyapi_url(tmp_path):
    p = _env(tmp_path, [
        "PICKUP_WECOM_TEST_GROUP='G'",
        "PICKUP_WECOM_TEST_WEBHOOK='https://evil.example.com/cgi-bin/webhook/send?key=" + "a" * 36 + "'",
    ])
    with pytest.raises(EnvFileError, match="host_invalid"):
        load_bindings(p)


def test_url_validator_cases():
    assert url_invalid_reason(GOOD_URL) is None
    assert url_invalid_reason("http://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + "a" * 36)
    assert url_invalid_reason(GOOD_URL + "#frag")
    assert url_invalid_reason(GOOD_URL.replace("key=", "key=x&extra=1"))
    assert url_invalid_reason("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=short")


# ---------- card ----------

def test_markdown_card_mentions_in_content():
    card = build_markdown("提货费待录 2 票", ["- D1 甲｜佛山=非免费", "- D2 乙｜义乌=免费小票"],
                          ["uid001"])
    assert card["msgtype"] == "markdown"
    assert "<@uid001>" in card["markdown"]["content"]
    assert card["markdown"]["content"].startswith("**提货费待录 2 票**")


def test_markdown_rejects_display_name_as_userid():
    with pytest.raises(CardError, match="userid_invalid"):
        build_markdown("h", ["l"], ["张三（不是 userid）"])


def test_text_card_mobile_fallback():
    card = build_text("标题", ["行1"], userids=[], mobiles=["13812345678"])
    assert card["text"]["mentioned_mobile_list"] == ["13812345678"]


def test_split_markdown_puts_mention_only_on_first_shard():
    lines = [f"- D{i:04d} 供应商｜佛山=非免费" for i in range(120)]      # 超 3800B
    cards = split_markdown("标题", lines, ["uid9"])
    assert len(cards) > 1
    assert all(c["msgtype"] == "markdown" for c in cards)
    assert "<@uid9>" in cards[0]["markdown"]["content"]
    assert all("<@uid9>" not in c["markdown"]["content"] for c in cards[1:])
    for c in cards:
        assert len(c["markdown"]["content"].encode()) <= 4096


# ---------- identity ----------

def _cli_payload(name="张三", userid="uid001", display="Zhang（张三）", hint=None):
    return json.dumps({"users": [{"name": display, "alias": "", "userid": userid,
                                  "departments": ["测试组织/部门甲"]}],
                       **({"hint": hint} if hint else {})})


def test_resolver_exact_alias_and_org_prefix(tmp_path):
    def fake_run(args):
        if args[:3] == ["auth", "show", "--status"]:
            return "authorized"
        return _cli_payload()

    r = Resolver("测试组织", cache_path=tmp_path / "id.db", run_cli=fake_run)
    p = r("Zhang（张三）")
    assert p and p["userid"] == "uid001" and p["identity_verified"] is True


def test_resolver_uses_chinese_keyword_from_parens(tmp_path):
    seen = {}

    def fake_run(args):
        if args[:3] == ["auth", "show", "--status"]:
            return "authorized"
        seen["kw"] = json.loads(args[-1])
        return _cli_payload()

    Resolver("测试组织", cache_path=tmp_path / "id.db", run_cli=fake_run)("Zhang（张三）")
    assert seen["kw"] == {"keywords": ["张三"]}          # 括号内中文名做关键词


def test_resolver_truncated_result_not_unique(tmp_path):
    def fake_run(args):
        if args[:3] == ["auth", "show", "--status"]:
            return "authorized"
        return _cli_payload(hint="truncated")

    r = Resolver("测试组织", cache_path=tmp_path / "id.db", run_cli=fake_run)
    assert r("Zhang（张三）") is None                    # 截断结果不作唯一性证据


def test_resolver_negative_cached(tmp_path):
    calls = []

    def fake_run(args):
        calls.append(1)
        if args[:3] == ["auth", "show", "--status"]:
            return "authorized"
        return json.dumps({"users": []})

    r = Resolver("测试组织", cache_path=tmp_path / "id.db", run_cli=fake_run)
    assert r("张三") is None
    assert r("张三") is None
    assert len(calls) == 2                               # 第二次命中阴性缓存（120s TTL）


# ---------- send ----------

def test_sender_sent_and_duplicate(tmp_path):
    posts = []

    def fake_post(endpoint, body, timeout=10):
        posts.append((endpoint, body))
        return 200, json.dumps({"errcode": 0}).encode()

    s = WebhookSender(journal_path=tmp_path / "j.db", post=fake_post)
    r1 = s.send("k1", GOOD_URL, "测试群甲", {"msgtype": "text", "text": {"content": "x"}})
    r2 = s.send("k1", GOOD_URL, "测试群甲", {"msgtype": "text", "text": {"content": "x"}})
    assert r1["state"] == "sent" and r2["state"] == "duplicate"
    assert len(posts) == 1                               # 重试不双发
    assert "qyapi" not in json.dumps(r1)                 # receipt 不带 URL


def test_sender_conflict_on_drift(tmp_path):
    def fake_post(endpoint, body, timeout=10):
        return 200, json.dumps({"errcode": 0}).encode()

    s = WebhookSender(journal_path=tmp_path / "j.db", post=fake_post)
    s.send("k1", GOOD_URL, "G", {"msgtype": "text", "text": {"content": "a"}})
    r = s.send("k1", GOOD_URL, "G", {"msgtype": "text", "text": {"content": "b"}})
    assert r["state"] == "failed" and r["reason"] == "idempotency_conflict"


def test_sender_errcode_and_transport_no_url_leak(tmp_path):
    def fake_post(endpoint, body, timeout=10):
        raise urllib.error.URLError("secret-in-message " + endpoint)

    s = WebhookSender(journal_path=tmp_path / "j.db", post=fake_post)
    r = s.send("k1", GOOD_URL, "G", {"msgtype": "text", "text": {"content": "a"}})
    assert r["state"] == "unknown"
    assert "secret" not in json.dumps(r)                 # 异常文本不泄漏


def test_sender_local_rate_limit(tmp_path):
    def fake_post(endpoint, body, timeout=10):
        return 200, json.dumps({"errcode": 0}).encode()

    s = WebhookSender(journal_path=tmp_path / "j.db", post=fake_post, per_minute=2)
    assert s.send("a", GOOD_URL, "G", {"t": 1})["state"] == "sent"
    assert s.send("b", GOOD_URL, "G", {"t": 2})["state"] == "sent"
    assert s.send("c", GOOD_URL, "G", {"t": 3})["state"] == "rate_limited"


def test_resolver_chinese_name_miss_falls_back_to_full_name(tmp_path):
    """灰度实测（2026-12-30）：「英文名（中文名）」形态的部分联系人括号中文名
    搜不到（中文别名未入索引）——须用全名/英文名兜底再搜一次。"""
    calls = []

    def fake_run(args):
        if args[:3] == ["auth", "show", "--status"]:
            return "authorized"
        kw = json.loads(args[-1])["keywords"][0]
        calls.append(kw)
        if kw == "张三":                       # 中文名：0 结果
            return json.dumps({"users": []})
        return _cli_payload()                   # 全名：唯一命中

    r = Resolver("测试组织", cache_path=tmp_path / "id.db", run_cli=fake_run)
    p = r("Zhang（张三）")
    assert p and p["userid"] == "uid001"
    assert calls == ["张三", "Zhang（张三）"]    # 先中文名、miss 后全名兜底
