"""wecom-mention —— 企微群机器人 webhook @人通知卡片方法论（cherrypick 自 warecheck 生产实证）。

三件套：
  envfile  凭据管理：GROUP/WEBHOOK 双键绑定 + URL 严格校验 + 0600 权限检查
  identity 身份解析：显示名 → 官方 userid（wecom-cli 通讯录，别名精确匹配 + sqlite 0600 缓存）
  card     卡片构造：markdown 卡片（正文 <@userid> 真 @）+ text mentioned_mobile_list 兜底
  send     发送纪律：禁代理/防重定向/errcode 判定/本地 journal 幂等/端点限速

核心事实（踩过的坑都在这里）：
  1. 群机器人 webhook 没有服务端幂等——重试防双发必须本地 journal（键+内容摘要冲突检测）。
  2. markdown 消息 @ 人=正文写 <@userid>（不是显示名！display 别名永远不能当 userid 用）；
     text 消息才用 mentioned_list / mentioned_mobile_list。
  3. markdown 上限 4096 字节、text 2048；超长分片后 @ 只放第一片。
  4. 本机代理会拦截 qyapi 隧道——发送必须显式 ProxyHandler({}) 直连 + 禁重定向。
  5. 密钥永不入异常文本/日志/journal：endpoint 用 sha256 指纹代替，URL 校验白名单域。
"""
__version__ = "0.1.0"

from .card import build_markdown, build_text, split_markdown  # noqa: F401
from .envfile import load_bindings, url_invalid_reason  # noqa: F401
from .send import WebhookSender  # noqa: F401
