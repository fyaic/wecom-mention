"""card.py —— @人卡片构造（markdown 真 @ 优先，text+手机号兜底）。

企微群机器人 webhook 的两条 @ 路线（选错=群里看不到角标）：
  - **markdown 消息**：@ 必须写在 content 里，形如 <@userid>——渲染成蓝色可点击的
    真 @。显示名/花名/bridge 别名放进去只是纯文本，不会有角标。
  - **text 消息**：@ 走 mentioned_list（userid 数组）/ mentioned_mobile_list（手机号
    数组），content 不用写任何 @。

上限：markdown 4096 字节、text 2048 字节（超长 API 直接拒）——split_markdown 按
条目行累计分片（默认 3800B 余量），@ 尾行只放第一片（后续片读者已收到提醒）。

身份契约（warecheck identity 纪律）：传入的 userid 必须来自通讯录授权查询
（identity.py），调用方不得把显示名当 userid 传进来。
"""
from __future__ import annotations

import re

MARKDOWN_LIMIT = 4096
TEXT_LIMIT = 2048
_MARKDOWN_BUDGET = 3800          # 分片预算（字节）：给标题/尾行/编码膨胀留余量
_USERID_RE = re.compile(r"[A-Za-z0-9_.@-]{1,128}")


class CardError(ValueError):
    pass


def _check_userid(uid: str) -> str:
    if not isinstance(uid, str) or not _USERID_RE.fullmatch(uid) or uid == "@all":
        raise CardError("card_userid_invalid")
    return uid


def build_markdown(headline: str, lines: list[str], userids: list[str]) -> dict:
    """markdown 卡片：**标题** + 条目行 + 空 行 + <@uid>…（全部 userid 才走这条路线）。

    headline 不含 @（真 @ 由尾行渲染）；条目行调用方给纯文本（每行一条）。
    """
    uids = [_check_userid(u) for u in userids]
    if not uids:
        raise CardError("card_no_userids")
    mention_row = " ".join(f"<@{u}>" for u in dict.fromkeys(uids))
    content = f"**{headline}**\n" + "\n".join(lines) + "\n\n" + mention_row
    if len(content.encode()) > MARKDOWN_LIMIT:
        raise CardError("card_markdown_too_long")
    return {"msgtype": "markdown", "markdown": {"content": content}}


def build_text(headline: str, lines: list[str], *,
               userids: list[str] | None = None,
               mobiles: list[str] | None = None) -> dict:
    """text 消息兜底——**不推荐**：2026-11-09 双端实测（macOS 5.0.13+iOS，
    用户指南实证）text+mentioned_list 在**手机端不显示 @**（黑色纯文本）；
    markdown 正文内嵌 <@userid> 才双端蓝色。仅当确实拿不到 userid、只有
    手机号时作为桌面端降级使用。"""
    mentioned = [_check_userid(u) for u in (userids or [])]
    mobile_list = [m for m in (mobiles or []) if re.fullmatch(r"\+?[0-9]{7,15}", m)]
    if not mentioned and not mobile_list:
        raise CardError("card_no_mention_identity")
    content = headline + "\n" + "\n".join(lines)
    if len(content.encode()) > TEXT_LIMIT:
        raise CardError("card_text_too_long")
    text: dict = {"content": content}
    if mentioned:
        text["mentioned_list"] = list(dict.fromkeys(mentioned))
    if mobile_list:
        text["mentioned_mobile_list"] = list(dict.fromkeys(mobile_list))
    return {"msgtype": "text", "text": text}


def split_markdown(headline: str, lines: list[str], userids: list[str]) -> list[dict]:
    """超长 markdown 自动分片：每片独立卡片消息，@ 尾行只放第一片。"""
    uids = [_check_userid(u) for u in userids]
    if not uids:
        raise CardError("card_no_userids")
    mention_row = " ".join(f"<@{u}>" for u in dict.fromkeys(uids))
    shards: list[list[str]] = [[]]
    used = len(f"**{headline}**".encode()) + len(("\n\n" + mention_row).encode())
    for ln in lines:
        cost = len(ln.encode()) + 1
        if used + cost > _MARKDOWN_BUDGET and shards[-1]:
            shards.append([])
            used = len(f"**{headline}**（续）".encode())
        shards[-1].append(ln)
        used += cost
    cards = []
    for i, body in enumerate(shards):
        head = headline if i == 0 else f"{headline}（{i + 1}/{len(shards)}）"
        tail = "\n\n" + mention_row if i == 0 else ""
        content = f"**{head}**\n" + "\n".join(body) + tail
        if len(content.encode()) > MARKDOWN_LIMIT:
            raise CardError("card_markdown_too_long")
        cards.append({"msgtype": "markdown", "markdown": {"content": content}})
    return cards
