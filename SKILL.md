---
name: wechat-article
description: 读取、抓取、转存微信公众号（mp.weixin.qq.com）文章。只要用户给出 mp.weixin.qq.com 链接（/s?__biz=…、/s/xxx 短链、分享卡片里的链接），或提到"公众号文章""帮我看看这个链接""这篇文章讲什么""转成 markdown""存档/收藏这篇""抓一下这几篇公众号"，就必须用本 skill 的脚本抓取，绝不要用内置的网页抓取或搜索工具去取正文——那些请求会被微信判为异常，只能拿到"环境异常，完成验证后即可继续访问"的验证码页。同时覆盖批量抓取多篇文章、下载正文图片、以及判断文章是否已被删除、被屏蔽、链接失效或被微信临时限流。
---

# 微信公众号文章抓取

## 为什么不能直接用网页抓取

微信公众号有反爬拦截：不像正常浏览器/微信客户端的请求，`mp.weixin.qq.com` 可能返回
`mp/wappoc_appmsgcaptcha` 拦截页（页面文字"环境异常，完成验证后即可继续访问"）。
内置网页抓取工具、裸 `curl`、第三方文本代理往往拿到的都是这一页，而不是文章内容。

本 skill 的脚本使用常见浏览器与微信客户端 User-Agent 档案（iPhone / Android / Windows /
macOS 微信与桌面 Chrome），按有限次数依次尝试，因此能覆盖大多数正常公开文章页。这套流程已经
固化，直接调用即可，不要自己重新试验或并发重抓。

**合规边界**：脚本只做克制的公开页面访问；命中验证码/环境验证页或限流页时会安全停止并返回明确
错误码，**不绕过、不破解、不自动求解验证码**。不要尝试用其他工具或额外脚本绕过验证流程。

## 用法

```bash
SKILL_DIR=~/.agents/skills/wechat-article

python3 "$SKILL_DIR/scripts/fetch_wechat_article.py" "<url>" --out wechat_articles --json
```

默认行为：抓取 → 转成带 YAML frontmatter 的 Markdown → 写入
`<--out>/<发布日期>-<标题>.md`，并向 stdout 打印一段人读摘要。加了 `--json` 就改成输出
JSON 摘要，其中 `output` 字段是生成的文件路径，接着用读取文件的工具把正文读出来。

## 完整命令行参数

| 参数 | 默认值 | 用途 |
|---|---|---|
| `URL ...` | 无 | 一个或多个文章链接（`mp.weixin.qq.com/s?...` 或 `/s/xxx`）；`--from-html` 时最多一个且可省略 |
| `--out DIR` | `wechat_articles` | 输出目录 |
| `--name NAME` | 无 | 自定义文件名；批量时作为标题后缀（会做路径安全清理） |
| `--stdout` | 关闭 | 直接把 Markdown 打到标准输出，不写文件；与 `--json` 互斥 |
| `--json` | 关闭 | 打印 JSON 摘要（含 `output` 路径、字数、图片数、`error_code` 等）；与 `--stdout` 互斥 |
| `--download-images` | 关闭 | 下载正文图片到同名 `.assets/` 目录并改写为相对路径；`--stdout` 时不下载 |
| `--from-html FILE` | 无 | 不联网，解析本地保存的 HTML（只能是单篇文章；永不调用第三方兜底） |
| `--dump-html FILE` | 无 | 把抓到的原始 HTML 保存到指定路径，便于排查结构变化 |
| `--fallback-jina` | 关闭 | 正文容器为空时**显式**启用第三方文本代理 `r.jina.ai` 兜底；会把 URL 发给第三方 |
| `--timeout SECONDS` | `30` | 单次请求超时秒数 |
| `--retries N` | `2` | 最多尝试几个 UA 档案；调大会增加请求数，更容易被限流，不建议随意加 |
| `--cache-dir DIR` | `<--out>/.wechat-cache` | HTML 缓存目录；`--stdout` 时默认系统临时目录下的 `wechat-article-cache` |
| `--cache-ttl HOURS` | `24` | 缓存有效小时数；`0` 表示不读缓存 |
| `--refresh` | 关闭 | 忽略缓存，强制重新抓取并更新缓存 |
| `--no-cache` | 关闭 | 禁用缓存读写（既不读缓存也不写缓存） |
| `--delay SECONDS` | `2.5` | 批量抓取时真实网络请求之间的基础间隔；命中本地缓存不等待 |
| `-v`, `--verbose` | 关闭 | 打印每次尝试的结果，排查为什么抓不到 |
| `--version` | — | 输出 `wechat-article 2.0.0` |
| `-h`, `--help` | — | 显示帮助 |

`--stdout` 与 `--json` 不能同时使用；`--from-html` 只能配合单个 URL 使用。

## 批量抓取、限速与熔断

把多个 URL 依次传给脚本，不要并发。脚本默认行为：

- 仅当上一篇真实访问了网络时才在下一篇前休眠（`--delay` 默认 2.5 秒，带 0.85–1.25 倍随机抖动）；
  命中本地缓存不等待。
- 每篇默认只尝试 2 个 UA 档案；一旦命中限流立刻停手，不再继续换 UA。
- 任意一篇返回 `rate_limited` 时开启**批量熔断**：后续链接不再发起网络请求，直接返回
  `error_code: "circuit_open"`；但已有有效本地缓存的文章仍会正常离线输出。
- 批量中任意一篇失败，进程退出码为 `1`；全部成功为 `0`。

因此看到 `rate_limited` 或 `circuit_open` 时，应停止批量任务、等待几分钟到几十分钟再重试剩余
链接，**不要通过增大 `--retries`、`--delay 0` 或循环重抓来硬试**。

## 结构化 JSON 输出与错误码

`--json` 单篇输出一个对象，批量输出对象数组。成功对象包含 `ok`、`url`、`title`、`account`、
`author`、`publish_time`、`chars`、`images`、`ua_profile`、`elapsed`、`output`；失败对象包含
`ok: false`、`url`、`error`、`error_code`、`hint`。同时 stderr 也会打印失败原因。

| `error_code` | 含义 | 该怎么办 |
|---|---|---|
| `invalid_url` | URL 非法、非 `http/https`（如 `file://`）、非 `mp.weixin.qq.com`，或重定向目标不安全 | 请用户重新复制完整链接；不要重试无效链接 |
| `rate_limited` | 微信侧临时限流（如"未知错误，请稍后再试"） | **等几分钟到几十分钟**，期间不要再请求同一篇；批量任务会熔断后续链接 |
| `captcha_blocked` | 有限次 UA 尝试后仍被验证码/环境验证页拦截 | 尊重平台验证流程并停止；稍后再试，或请用户把网页另存为 HTML 后用 `--from-html` |
| `article_unavailable` | 文章已删除、违规屏蔽、账号迁移、链接参数错误、需在微信打开，或未找到正文容器（纯图片/视频/分享） | 直接向用户说明原因，重试没有意义 |
| `network_error` | HTTP 状态码 ≥400、响应为空/超限、超时或网络请求失败 | 检查网络后稍后再试；必要时改用 `--from-html` |
| `io_error` | 本地 HTML 读取失败、输出/缓存写入失败，或输出路径越界被拒绝 | 检查目录权限与磁盘空间，或换 `--out` / `--cache-dir` |
| `circuit_open` | 批量抓取中前一篇已限流，熔断器打开，当前链接未再发起网络请求 | 停止批量任务，等待后重试剩余链接；已有缓存仍会输出 |
| `fetch_error` | 未归类的抓取错误 | 查看错误文本与 `hint` |

处理原则：优先读取 `error_code` 与 `hint` 分流，**不要无脑重试**。限流会因重试而加重；触发它的
典型原因是反复抓同一篇或并发抓很多篇。默认 24 小时本地缓存（缓存在 `<--out>/.wechat-cache/`，
缓存键按 `__biz`/`mid`/`idx`/`sn` 归一化，分享链接里不同的 `scene`/`srcid`/`chksm` 参数会命中
同一条缓存）就是为了减少重复请求。`--refresh` 可强制重抓，`--no-cache` 可完全禁用缓存。

## 抓完之后怎么呈现

用户通常在问"这篇讲什么"，而不是要一个文件路径。所以：

1. 用 `--json` 拿到 `output` 路径，读取那个 Markdown 文件；
2. 向用户交代：标题、公众号、发布时间、正文规模、保存路径；
3. 给出结构化摘要——按文章自身的小节组织，保留关键判断和建议，不要只写一段泛泛的概述；
4. 用户明确要全文、要存档或要转格式时，再把正文完整呈现或做后续处理。

除非用户要求，不要主动把整篇正文粘进对话。

## 边界

- 只处理图文消息。纯图片 / 视频 / 分享类消息没有正文容器，脚本会给出说明。
- 不支持抓取公众号的历史消息列表或按账号批量拉文章——链接必须指向具体某一篇。
- 需要登录、付费或仅关注者可读的内容抓不到，这是权限问题不是抓取问题。
- 文章里的图片默认保留原始 `mmbiz.qpic.cn` 链接（微信公众号图片链接长期有效）。
  要完全离线存档时再加 `--download-images`；图片下载使用安全 URL 校验与 DNS 解析，失败时保留
  原始链接，不会让整篇文章失败。
- 渲染器会丢弃 `file://`、`javascript:`、`data:` 等不安全图片地址；`--from-html` 仅用于解析
  可信来源的本地 HTML。
- 第三方代理 `r.jina.ai` 默认关闭；只有显式 `--fallback-jina` 且正文容器为空时才会使用，并把
  文章 URL 发送给第三方；`--from-html` 永不调用第三方兜底。
- 合规底线：只用于个人归档、学习研究与已授权内容备份；尊重作者版权与平台规范；**不绕过、不
  破解、不自动求解验证码**。

## 维护这个 skill

改动脚本后跑一遍离线回归测试，它用 `tests/fixture-article.html` 复刻了公众号编辑器的
各种排版（嵌套 section、列表、表格、代码块、引用、懒加载图片、微信专有组件），并覆盖 URL
安全、SSRF/LFI、原子写入、缓存、时区、批量熔断与 CLI 行为：

```bash
python3 "$SKILL_DIR/tests/run_tests.py"            # 离线，179 项检查
TZ=UTC python3 "$SKILL_DIR/tests/run_tests.py"     # 验证 UTC 时区确定性
TZ=Asia/Shanghai python3 "$SKILL_DIR/tests/run_tests.py"
python3 "$SKILL_DIR/tests/run_tests.py" --network  # 额外跑一次真实抓取冒烟
```

`--network` 需要联网，并通过环境变量 `WECHAT_TEST_URL` 提供真实文章链接；未设置时自动跳过。

如果微信改了页面结构，先用 `--dump-html` 存下原始 HTML 再对着调；
`tests/fixture-article.html` 是最好的参照样本。
