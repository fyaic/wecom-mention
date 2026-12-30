# 企业微信 @人 操作指南

> 来源：双端实测指南（2026-11-09，macOS 企微 5.0.13 + iOS），原文 PDF 转写。
> 本仓 `README.md` 的方法论与本文实测结论同源；冲突时以本文实测为准。

## 第一部分：创建群机器人（你操作，2 分钟）

### 1. 打开群聊，点右上角「···」

在群设置面板里找到**「消息推送」**选项（原文红框处）。

> 入口名差异：这个企微版本里叫「消息推送」，部分版本叫「群机器人」——找的时候两个名字都看一眼。

*（原文第 2 页为界面截图：群设置面板中「消息推送」位置红框标注，无文字内容。）*

### 2. 点击「添加」按钮

### 3. 选择「自定义消息推送」

### 4. 填写名称，复制 Webhook 地址

创建成功后显示 Webhook 地址（红框处），**立即复制保存——丢了只能删机器人重建**。

到这里人工部分完成。下面第二部分交给 Agent / 开发者。

---

## 第二部分：代码实现（给 Agent / 开发者，直接复制）

### 正确姿势：webhook + markdown 消息 + `<@userid>` 写在正文里

```python
# PYTHON 3 · 零依赖 · 直接运行
import json, urllib.request

def send_with_mention(webhook_url, text, userids):
    """发送带蓝色 @ 卡片的消息（手机+电脑均有效）"""
    mentions = ''.join(f' <@{uid}>' for uid in userids)
    payload = {
        'msgtype': 'markdown',
        'markdown': {'content': f'{text}{mentions}'}
    }
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read())

# ── 使用示例 ──
result = send_with_mention(
    "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=你的key",
    "**任务提醒** 以下单据需要处理：",
    ["wobO-mCAAAxxxxxxxxxxxxxxx"],   # 被@人 userid
)
print(result)   # {'errcode': 0, 'errmsg': 'ok'}
```

> 本仓等价 API：`wecom_mention.send.WebhookSender` + `wecom_mention.card.split_markdown`
> （在此之上叠加了 journal 幂等/限速/禁代理直连/密钥纪律，见 README）。

### 错误姿势（三条弯路，都实测过不行）

| ❌ 错误 | 为什么不行 |
|---|---|
| `wecom-cli` 两条路径 | CLI 都不能 @ 人 |
| `text` + `mentioned_list` | **手机端不显示 @**（黑色纯文本） |
| `markdown_v2` | 不支持 @ |

### 两个必须满足的前提

| 前提 | 说明 |
|---|---|
| **被 @ 的人必须在群里** | 群机器人无法 @ 群外成员，**API 返回成功但对方收不到提醒** |
| **userid 必须正确** | `wobO-` 开头。获取：`wecom-cli contact users search` 或管理后台通讯录 |

### 验收（新群必做一次）

发测试消息后，被 @ 的人用**手机和电脑各看一遍**：

- ✅ @ 颜色是蓝色（双端都是蓝色）
- ✅ 企微弹出提醒通知
- ✅ 点 @ 能打开名片

> **注意：`errcode=0` 不代表 @ 成功，必须真人验收。**

---

## 实际效果（蓝色 @ 卡片）

以下是 webhook + markdown + `<@userid>` 在群聊中的实际显示效果：

*（原文第 7 页为群聊截图：蓝色 @ 卡片渲染效果。）*

## 故障速查

| 症状 | 原因 | 解法 |
|---|---|---|
| 手机上 @ 黑色 | text + mentioned_list | 换 markdown 内嵌 |
| 双端都不显示 @ | 人不在群 / userid 错 | 拉人 / 核对 userid |
| 出现 `<@wobO-..>` 原样 | markdown 没生效 | 确认 `msgtype: markdown` |
| @ 显示但没弹提醒 | 客户端通知关了 | 检查企微通知设置 |
| `errcode=0` 但没反应 | API 不校验 @ 有效性 | 真人验收 |
| wecom-cli 不行 | CLI 不支持 @ | 改走 webhook |

## 官方依据

消息推送配置说明：`<@userid>` 为 webhook `text`/`markdown` 专属；`markdown_v2` 不支持。

---
*2026-11-09 · 双端实测验证（macOS 5.0.13 + iOS）*
