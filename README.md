# wecom-mention

> 企微**群机器人 webhook** @人通知卡片的可复用方法论与最小实现——从 [warecheck](https://github.com/fyaic/warecheck) 生产实证中 cherrypick，stdlib only、零依赖、零出站测试。
> 配套实测指南：[docs/wecom-at-people-guide.md](docs/wecom-at-people-guide.md)（双端实测的创建步骤/正误姿势/前提/验收/故障速查，2026-11-09 macOS 5.0.13+iOS）。

## 解决什么问题

脚本/bot 要往企微群里发一张**带真 @ 提醒的卡片**（被 @ 的人有角标红点），并且：
发不错群、重试不双发、密钥不泄漏、本机代理不捣乱。这四件事 webhook API 一个都不帮你，
全部要在调用侧做对——本仓把 warecheck 踩过坑的答案固化下来。

## 五分钟上手

```bash
# 1. 群里添加机器人：群聊右上角「···」→ 群设置面板 →「消息推送」→ 添加 →
#    选「自定义消息推送」→ 填名称、复制 Webhook 地址（丢了只能删机器人重建）。
#    （企微 macOS 5.0.13 实测入口；部分版本叫「群机器人」）
cp config/config.example.env config/wecom-webhooks.env && chmod 600 config/wecom-webhooks.env
#    填 PICKUP_WECOM_TEST_GROUP / PICKUP_WECOM_TEST_WEBHOOK

# 2. 解析要 @ 的人（显示名 → 官方 userid；走 wecom-cli 通讯录，结果进 0600 sqlite 缓存）
python demo.py resolve --org 示例组织 "Alice（张三）"

# 3. 发卡片（markdown 真 @；title+条目+尾行 <@userid>）
python demo.py send --group "测试群甲" --at "Bob（李四）" \
    --headline "提货费待录 2 票" \
    --line "D0012345 供应商A｜佛山=非免费" \
    --line "D0012348 供应商B｜义乌=免费小票"
```

群里的效果（markdown 卡片）：

> **提货费待录 2 票**
> - D0012345 供应商A｜佛山=非免费
> - D0012348 供应商B｜义乌=免费小票
>
> <span style="color:#1e6fff">@Bob（李四）</span>（蓝色可点击，有角标）

## 方法论：六条硬事实（每条都有事故背书）

### 1. @ 的两条路线，选错=群里没角标

| 路线 | @ 怎么写 | 上限 |
|---|---|---|
| **markdown 消息** | `content` 里写 `<@userid>`（尾行集中放） | 4096 字节 |
| **text 消息** | `mentioned_list`（userid）/ `mentioned_mobile_list`（手机号） | 2048 字节 |

- markdown 是「卡片观感」（加粗标题+列表），**@ 必须是官方 userid**（`wobO-` 开头，wecom-cli contact users search 或管理后台通讯录获取）——显示名/花名/bridge 别名写进去只是纯文本。
- ~~text+`mentioned_list` 兜底~~ **不推荐**：双端实测 text 路线在**手机端不显示 @**（黑色）；仅拿不到 userid 只有手机号时作桌面端降级（`build_text` 已标注）。
- `markdown_v2` 不支持 @——别用。
- 超长分片（`split_markdown`）：按行累计 ~3800B 切片，`<@userid>` 只放第一片。

**两条必须满足的前提（双端实测，2026-11-09）**：
1. **被 @ 的人必须在群里**——群机器人无法 @ 群外成员，API 返回 errcode=0 但对方收不到提醒；
2. **userid 必须正确**——errcode=0 ≠ @ 成功，新群必做一次真人验收：手机+电脑各看一遍，@ 是蓝色、企微弹提醒、点 @ 能打开名片。

### 2. 显示名 → userid：wecom-cli 通讯录（bridge 没有这个 API）

`Resolver`（`identity.py`）：
- 关键词用显示名括号内的中文名（`英文名（中文名）` 形态更准）；
- 匹配=别名集精确比对（显示名/alias/去括号词干；全半角括号归一+casefold）+组织前缀过滤；
- **截断的模糊结果不是唯一性证据**（API `hint` 字段）——不唯一=解析失败，宁可不 @；
- 结果进 0600 sqlite 缓存：命中 24h、阴性 120s（上游抖动不反复打 CLI）。

### 3. 双键绑定防发错群

env 文件 `<PREFIX>_<NAME>_GROUP` + `<PREFIX>_<NAME>_WEBHOOK` 成对（`envfile.py`）——
群名与 URL 绑定校验 + 不同群不得共用 URL。webhook API 不校验「这个 key 属于哪个群」，
拿错 key 发错群是静默事故。

### 4. 重试防双发=本地 journal（webhook 没有服务端幂等键）

与 wecom-bridge（有 `idempotency_key`）不同，webhook 重试就是重发。`WebhookSender`
（`send.py`）本地 sqlite journal：同 key 同内容摘要 → `duplicate` 直接回执；同 key 异摘要
→ `idempotency_conflict` 报错（内容漂移不许静默重发）。

### 5. 网络三防：禁代理/禁重定向/域白名单

- **本机代理会拦 qyapi 隧道**（`tunnel error: unexpected end of file`）——opener 显式
  `ProxyHandler({})` 直连；
- 3xx 不跟随（`NoRedirect`）——防密钥被重定向带去钓鱼端点；
- URL 只接受 `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=<[A-Za-z0-9_-]{20,200}>`。

### 6. 密钥永不泄漏

journal 存 endpoint 的 sha256 指纹；异常文本不 stringify（URL 会出现在 `URLError` 消息里）
——receipt 只带固定短码（`errcode_N`/`transport_failed`/异常类型名）。env 文件 0600 权限
强制检查。

## 库 API 一页

```python
from wecom_mention import load_bindings, Resolver, WebhookSender, split_markdown

bindings = load_bindings("config/wecom-webhooks.env")     # {群名: URL}（含全部校验）
who = Resolver(organization="示例组织")("Alice（张三）")  # → {"userid": ...} | None
cards = split_markdown("提货费待录 2 票", lines, [who["userid"]])
sender = WebhookSender()
receipt = sender.send("pickup-daily-2026-12-30-m1", bindings["测试群甲"],
                      "测试群甲", cards[0])
# receipt["state"] ∈ sent | duplicate | failed | rate_limited | unknown
```

## 灰度纪律（新通道上线模板，学 warecheck trial）

1. 测试群先行（正式群永不首发）；
2. 逐条目白名单/限次（`max_per_group`）；
3. 观测 receipt 与群里实际渲染（API accepted ≠ 客户端展示了提醒——`verification:
   official_api_accepted` 只是接收确认）；
4. 切换正式=只改 env 绑定，代码零改动。

## 测试

```bash
python -m pytest tests/ -q    # 17 个零出站单测（post/子进程全注入 fake）
```

## 来源与致谢

方法论与纪律 cherrypick 自 [fyaic/warecheck](https://github.com/fyaic/warecheck)
（`phase1/webhook.py`、`phase1/webhook_directory.py`，生产多群在用）；简化了 warecheck
的业务耦合（flow/channel 绑定、synthetic_test 域），保留全部安全纪律。
