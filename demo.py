#!/usr/bin/env python3
"""demo.py —— wecom-mention 最小可用演示（真实发送前先看 README 的灰度纪律）。

  # 解析某显示名的 userid（走 wecom-cli 通讯录+缓存）
  python demo.py resolve --org 示例组织 "Alice（张三）"

  # 向 env 里绑定的「测试群」发一张 @人 markdown 卡片
  python demo.py send --env config/wecom-webhooks.env --group "测试群甲" \
      --at "Bob（李四）" --headline "提货费待录 2 票" \
      --line "D0012345 供应商A｜佛山=非免费" --line "D0012348 供应商B｜义乌=免费小票"
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone, timedelta

from wecom_mention.card import split_markdown
from wecom_mention.envfile import EnvFileError, load_bindings
from wecom_mention.identity import Resolver
from wecom_mention.send import WebhookSender

SH_TZ = timezone(timedelta(hours=8))


def cmd_resolve(args) -> int:
    r = Resolver(args.org, cache_path=args.cache)
    person = r(args.name)
    if not person:
        print(f"[resolve] 未解析（缓存计数 {dict(r.cache_counts)}）——检查显示名/组织前缀/CLI 授权")
        return 1
    print(f"[resolve] {args.name} → userid={person['userid']} "
          f"(display={person['display']}, source={person['identity_source']})")
    return 0


def cmd_send(args) -> int:
    try:
        bindings = load_bindings(args.env)
    except EnvFileError as e:
        print(f"[send] 凭据面错误：{e}", file=sys.stderr)
        return 2
    url = bindings.get(args.group)
    if not url:
        print(f"[send] 群 {args.group!r} 未在 env 绑定（已绑定：{list(bindings)}）",
              file=sys.stderr)
        return 2
    uids = []
    if args.at:
        r = Resolver(args.org, cache_path=args.cache)
        for name in args.at:
            p = r(name)
            if not p:
                print(f"[send] 警告：{name} 未解析到 userid——降级不 @（文本保留名字）")
            else:
                uids.append(p["userid"])
    headline = args.headline + (f"（{args.fallback_name}）" if not uids and args.fallback_name
                                else "")
    cards = split_markdown(headline, args.line, uids) if uids else []
    if not cards:                                  # 无 userid：纯文本卡片（无 @）
        from wecom_mention.card import CardError, build_text
        try:
            cards = [build_text(headline, args.line, userids=[], mobiles=[])]
        except CardError:
            cards = [{"msgtype": "text", "text": {"content": headline + "\n"
                                                  + "\n".join(args.line)}}]
    sender = WebhookSender()
    today = datetime.now(SH_TZ).strftime("%Y-%m-%d")
    rc = 0
    for i, card in enumerate(cards):
        receipt = sender.send(f"demo-{today}-{i}", url, args.group, card)
        print(f"[send] 片 {i + 1}/{len(cards)} → {receipt['state']}"
              + (f"（{receipt.get('reason')}）" if receipt.get("reason") else ""))
        if receipt["state"] not in ("sent", "duplicate"):
            rc = 1
    if uids:
        # 实测教训（docs/wecom-at-people-guide.md）：errcode=0 不代表 @ 成功
        print("[验收] 新群必做一次真人验收：手机+电脑各看——@ 是蓝色、企微弹提醒、"
              "点 @ 能打开名片。")
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("resolve", help="显示名 → userid（wecom-cli 通讯录+缓存）")
    p1.add_argument("--org", required=True, help="组织名（部门路径前缀）")
    p1.add_argument("--cache", help="identity 缓存 db 路径（默认 ~/.config/wecom-mention/）")
    p1.add_argument("name", help="显示名，如「英文名（中文名）」")
    p1.set_defaults(func=cmd_resolve)

    p2 = sub.add_parser("send", help="向绑定的群发 @人卡片（真实出站）")
    p2.add_argument("--env", default="config/wecom-webhooks.env", help="凭据 env 文件")
    p2.add_argument("--org", default="示例组织", help="identity 解析组织前缀")
    p2.add_argument("--cache", help="identity 缓存 db 路径")
    p2.add_argument("--group", required=True, help="目标群显示名（须在 env 绑定）")
    p2.add_argument("--at", action="append", default=[], help="要 @ 的显示名（可多次）")
    p2.add_argument("--fallback-name", help="全部未解析时写进标题的文本名")
    p2.add_argument("--headline", required=True, help="卡片标题（不含 @）")
    p2.add_argument("--line", action="append", required=True, help="条目行（可多次）")
    p2.set_defaults(func=cmd_send)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
