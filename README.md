# 微信公众号文章抓取与归档

**WeChat Article Fetcher** — A zero-dependency CLI & AI Agent Skill for archiving WeChat official account articles as clean Markdown.

[![CI](https://github.com/qingnanxilove-cyber/wechat-article-fetcher/actions/workflows/ci.yml/badge.svg)](https://github.com/qingnanxilove-cyber/wechat-article-fetcher/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-2.0.0-blue.svg)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-%3E%3D3.9-3776AB.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen.svg)](#项目简介与核心特性)
[![Offline tests](https://img.shields.io/badge/tests-179%20offline%20checks-success.svg)](#离线测试与-ci)
[![Security](https://img.shields.io/badge/security-SECURITY.md-orange.svg)](SECURITY.md)

## 项目简介与核心特性

`wechat-article-fetcher` 是一个面向个人归档与 AI Agent 场景的微信公众号文章抓取工具。它把
`mp.weixin.qq.com` 文章页转换为带 YAML frontmatter 的干净 Markdown，支持批量抓取、正文图片
本地化、结构化 JSON 输出与可预测的错误处理。

### 核心特性

- **零第三方依赖**：仅使用 Python 3.9+ 标准库；系统有 `curl` 时优先用 `curl` 发起请求，没有时自动
  回退到标准库 `urllib`。
- **生产级安全设计**：只允许 `mp.weixin.qq.com` 的 `http/https` 文章链接；SSRF/LFI 防护覆盖文章
  URL、重定向与图片下载；拒绝内网、回环、链路本地、组播、保留地址及非标准数字主机；Markdown
  渲染器丢弃 `file://`、`javascript:`、`data:` 等不安全图片地址。
- **可靠性设计**：同目录临时文件 + `os.replace` 原子写入；缓存键按文章身份参数归一化，忽略
  `scene`/`srcid`/`chksm` 等追踪参数；拦截页与空正文不会写入缓存；HTTP 响应与图片均有大小上限。
- **按压力度克制**：默认只尝试 2 个常见浏览器/微信客户端 UA 档案；命中验证码/环境验证页或限流页
  时安全停止，不绕过、不破解、不自动求解验证码。
- **批量限速与熔断**：批量抓取时在真实网络请求之间随机退避；一旦命中微信限流，立即打开熔断器，
  后续链接不再发起网络请求，但已有本地缓存的文章仍可离线输出。
- **确定性时间**：发布时间与抓取时间固定使用 UTC+8，不受运行环境 `TZ` 影响。
- **结构化输出**：`--json` 提供机器可读的成功/失败摘要；失败统一带 `error_code` 与可操作的 `hint`。
- **显式第三方兜底**：第三方文本代理 `r.jina.ai` 默认关闭，仅在显式传入 `--fallback-jina` 且正文
  容器为空时启用。
- **可离线验证**：179 项离线回归检查，覆盖 Markdown 转换、元数据、缓存、安全、原子写入、时区、
  批量熔断与 CLI 行为；GitHub Actions 在 Linux/macOS × Python 3.9/3.11/3.13 上运行。

## 架构流程图

```mermaid
flowchart LR
    A["CLI 参数 / Agent Skill"] --> B["URL 归一化与安全校验"]
    B -->|命中本地缓存| H["读取 .wechat-cache HTML"]
    B -->|未命中或 --refresh| C["HTTP 抓取（有限 UA 档案与超时控制）"]
    C -->|合法文章| H2["原子写入本地缓存"]
    H2 --> E["提取 js_content 标记流"]
    H --> E
    C -->|限流| R["返回 rate_limited 并触发批量熔断"]
    C -->|验证或不可读| G["安全停止并返回结构化错误"]
    E -->|正文为空且显式 --fallback-jina| J["第三方文本代理 r.jina.ai"]
    E -->|正文非空| K["Markdown 渲染与可选图片安全下载"]
    J --> L["组装 YAML frontmatter 与正文"]
    K --> L
    L --> M["原子写入 .md 或输出至 stdout"]
    K -.->|图片校验失败| K2["保留原始 URL 或丢弃不安全 src"]
```

## 快速上手

要求 Python 3.9+。无需安装任何 Python 第三方包；`curl` 为可选运行时依赖。

### 直接运行脚本

```bash
python3 scripts/fetch_wechat_article.py \
  "https://mp.weixin.qq.com/s/xxxxxxxx" \
  --out wechat_articles --json
```

默认行为：抓取文章 → 转换为带 YAML frontmatter 的 Markdown → 写入
`<--out>/<发布日期>-<标题>.md`，并在 stdout 打印人读摘要。加 `--json` 后输出 JSON 摘要，其中
`output` 字段是生成的文件路径。也可以用 `--stdout` 直接把 Markdown 打到标准输出。

### 通过 pip 安装 CLI

```bash
git clone https://github.com/qingnanxilove-cyber/wechat-article-fetcher.git
cd wechat-article-fetcher
python3 -m pip install .
wechat-article "https://mp.weixin.qq.com/s/xxxxxxxx" --out wechat_articles --json
wechat-article --version
# wechat-article 2.0.0
```

本地开发可使用可编辑安装：

```bash
python3 -m pip install -e .
```

打包配置位于 `pyproject.toml`：项目名 `wechat-article-fetcher`，版本 `2.0.0`，保留
`scripts/fetch_wechat_article.py` 的目录布局，并通过 `wechat-article` 控制台脚本暴露 CLI。

### 作为 AI Agent Skill 使用

把本目录放到 Agent 的 skills 目录（例如 `~/.agents/skills/wechat-article`），并保留 `SKILL.md`、
`scripts/` 与 `tests/`：

```bash
SKILL_DIR=~/.agents/skills/wechat-article
python3 "$SKILL_DIR/scripts/fetch_wechat_article.py" \
  "https://mp.weixin.qq.com/s/xxxxxxxx" --out wechat_articles --json
```

Agent 应优先读取 `SKILL.md` 了解触发条件、参数与失败处理约定；抓取完成后根据 JSON 中的
`output` 路径读取 Markdown，再按用户需求总结或归档。**不要用内置网页抓取工具直接请求
`mp.weixin.qq.com`**，否则可能拿到「环境异常，完成验证后即可继续访问」的验证码页。

## 完整命令行参数表

```text
python3 scripts/fetch_wechat_article.py [URL ...] [选项]
```

| 参数 | 默认值 | 说明 |
|---|---|---|
| `URL ...` | 无 | 一个或多个公众号文章链接（`mp.weixin.qq.com/s?...` 或 `/s/xxx`）。`--from-html` 模式下最多一个 URL 且可省略。 |
| `--out DIR` | `wechat_articles` | Markdown 输出目录，也是默认缓存目录的父目录。 |
| `--name NAME` | 无 | 自定义文件名；批量抓取时作为标题后缀。文件名会经过清理，防止路径穿越。 |
| `--stdout` | 关闭 | 把 Markdown 输出到标准输出，不写文件；默认缓存目录改为系统临时目录。与 `--json` 互斥。 |
| `--json` | 关闭 | 打印结构化 JSON 摘要：单篇为对象，批量时为数组。与 `--stdout` 互斥。 |
| `--download-images` | 关闭 | 下载正文图片到 `<输出文件名>.assets/` 并改写为相对路径；`--stdout` 模式下不下载。 |
| `--from-html FILE` | 无 | 跳过网络抓取，直接解析本地保存的 HTML；只能配合单篇文章使用，且永不调用第三方兜底。 |
| `--dump-html FILE` | 无 | 把抓取到的原始 HTML 保存到指定路径。 |
| `--fallback-jina` | 关闭 | 仅在正文容器为空时，显式启用第三方文本代理 `r.jina.ai` 兜底；会把文章 URL 发送给第三方。 |
| `--timeout SECONDS` | `30` | 单次 HTTP 请求超时秒数。 |
| `--retries N` | `2` | 最多尝试几个 UA 档案（默认先用 iPhone 微信，再试 Android 微信）。调大增加请求数，更容易触发限流。 |
| `--cache-dir DIR` | `<--out>/.wechat-cache` | HTML 缓存目录；`--stdout` 且未显式指定时默认为系统临时目录下的 `wechat-article-cache`。 |
| `--cache-ttl HOURS` | `24` | 缓存有效小时数；`0` 表示不读取缓存。 |
| `--refresh` | 关闭 | 忽略缓存，强制重新抓取并更新缓存。 |
| `--no-cache` | 关闭 | 同时禁用缓存读写（既不读也不写）。 |
| `--delay SECONDS` | `2.5` | 批量抓取时真实网络请求之间的基础间隔；命中本地缓存不等待。实际间隔在基础的 0.85–1.25 倍之间随机抖动。 |
| `-v`, `--verbose` | 关闭 | 打印每次抓取尝试的细节到 stderr。 |
| `--version` | — | 输出 `wechat-article 2.0.0` 并退出。 |
| `-h`, `--help` | — | 显示帮助信息。 |

约束与退出码：

- `--stdout` 与 `--json` 不能同时使用。
- `--from-html` 只能配合单个 URL 使用（URL 可省略）。
- 未提供 URL 且未指定 `--from-html` 时，参数解析失败（退出码 2）。
- 所有文章成功时退出码为 `0`；任意一篇失败时退出码为 `1`。

## 结构化 JSON 输出与错误码说明

### 成功结果

单篇抓取时 `--json` 输出一个对象；批量抓取时输出对象数组。

```json
{
  "ok": true,
  "url": "https://mp.weixin.qq.com/s?__biz=...&mid=...&idx=1&sn=...",
  "title": "文章标题",
  "account": "公众号名称",
  "author": "作者",
  "publish_time": "2026-10-09 08:00",
  "chars": 1234,
  "images": 2,
  "ua_profile": "wechat-iphone",
  "elapsed": 1.23,
  "output": "wechat_articles/2026-10-09-文章标题.md"
}
```

字段说明：

- `output`：生成的 Markdown 路径；`--stdout` 模式下为 `null`。
- `chars`：正文 Markdown 字符数（不含 frontmatter）。
- `images`：正文中的 Markdown 图片数量。
- `ua_profile`：实际使用的来源，如 `wechat-iphone`、`本地缓存`、`local-html`，或
  `wechat-iphone + jina 兜底`。
- 输出的 Markdown 带 YAML frontmatter，包含 `title`、`url`、`fetched_at`，以及存在时的
  `account`、`author`、`publish_time`、`digest`、`cover`；`fetched_at` 与 `publish_time` 均固定
  使用 UTC+8。

### 失败结果

```json
{
  "ok": false,
  "url": "file:///etc/passwd",
  "error": "只支持 http/https 链接，收到：file",
  "error_code": "invalid_url",
  "hint": "只支持 mp.weixin.qq.com 的 http/https 文章链接；请检查链接是否完整、没有多余字符。"
}
```

失败时同时向 stderr 输出错误与 `hint`，即使使用了 `--stdout` 或 `--json` 也不会隐藏原因。

### 错误码

| `error_code` | 含义 | 建议处理 |
|---|---|---|
| `invalid_url` | URL 为空、格式非法、含控制字符/空白、以 `-` 开头、使用非 `http/https` 协议（如 `file://`）、包含认证信息、主机不是 `mp.weixin.qq.com`，或重定向目标不安全。 | 检查链接是否完整；只使用合法的 `http/https` 微信文章链接。不要重试。 |
| `rate_limited` | 微信返回临时限流页（如「未知错误，请稍后再试」）。 | 等待几分钟到几十分钟，期间不要连续请求同一篇；批量模式下会触发熔断。 |
| `captcha_blocked` | 有限次 UA 尝试后仍被验证码/环境验证页拦截。 | 尊重平台验证流程并停止；稍后再试，或请用户将网页另存为 HTML 后用 `--from-html`。 |
| `article_unavailable` | 文章被删除、违规屏蔽、账号迁移、链接参数错误、只支持在微信客户端打开，或未找到正文容器（可能是纯图片/视频/分享类消息）。 | 向用户说明具体原因；重试通常没有意义。 |
| `network_error` | HTTP 状态码 ≥ 400、响应为空、超过大小上限、请求超时，或 curl/urllib 请求失败。 | 检查网络后稍后重试；必要时改用 `--from-html`。 |
| `io_error` | 读取本地 HTML、写入输出文件、读写缓存失败，或输出/资源路径越界被拒绝。 | 检查目录权限与磁盘空间，或更换 `--out` / `--cache-dir`。 |
| `circuit_open` | 批量抓取中前一篇已命中限流，熔断器打开，当前链接未再发起网络请求。 | 停止批量任务，等待后重试剩余链接；已有本地缓存的文章仍会正常输出。 |
| `fetch_error` | 未归类的抓取错误（`FetchError` 的默认错误码）。 | 查看错误文本与 `hint`。 |

### 批量熔断行为

当任意一篇返回 `rate_limited` 时，主流程会打开熔断器：后续 URL 不再发起新的网络请求，并返回
`error_code: "circuit_open"`。熔断期间如果某篇已有有效本地缓存（且未启用 `--refresh`/`--no-cache`），
仍会直接从缓存输出，不触发网络请求。批量任务任意一篇失败时退出码为 `1`。

## 安全与可靠性设计说明

### SSRF / LFI 与协议限制

- **文章 URL 白名单**：`validate_article_url()` 只接受 `http`/`https` 且主机精确为
  `mp.weixin.qq.com` 的链接；拒绝用户信息（`user:pass@`）、控制字符、空白字符、以 `-` 开头的
  参数注入候选，以及相似域名后缀绕过（如 `mp.weixin.qq.com.evil.com`）。
- **保留显式协议错误**：CLI 的 URL 归一化只在链接非空、不以 `-` 开头、不含 `://` 且不以
  `http:`/`https:`/`file:`/`javascript:`/`data:`/`ftp:` 开头时才补全 `https://`。因此
  `file:///etc/passwd`、`ftp://...` 会原样进入校验，并得到明确的协议错误
  `invalid_url`（提示只支持 `http/https`）。
- **通用下载 URL 校验**：`is_safe_http_url()` 拒绝非 `http/https`、`localhost`、`*.local`、
  `*.internal`、私有/回环/链路本地/组播/保留/未指定 IP，以及 `127.1`、`2130706433` 等非标准
  数字主机写法；可按需解析 DNS 并确认所有解析结果均为公网 IP。
- **重定向安全**：`SafeRedirectHandler` 在每次重定向前重新校验目标 URL，并支持
  `resolve_dns` 参数；`_build_safe_opener(resolve_dns=...)` 透传该选项，图片下载链路使用
  `resolve_dns=True`。
- **请求层加固**：`curl` 强制 `--proto =http,https`、`--proto-redir =http,https`、
  `--max-redirs 5`、`--max-filesize`，并用 `--` 隔离 URL，避免参数注入；图片下载额外使用 `-f`
  在 HTTP 错误时立即失败。标准库回退路径使用带安全重定向处理器的 opener，并限制响应大小。
- **渲染器图片白名单**：`MarkdownRenderer.handle_image()` 只接受 `http://` 或 `https://`
  图片地址（大小写不敏感）；`data:`、`file:`、`javascript:` 等不安全 `src` 会被完全丢弃，
  既不下载也不写入 Markdown。
- **本地文件与输出路径**：`--from-html` 仅在用户显式指定时读取本地 HTML；文件名经过
  `slugify()` 清理，输出目标与 `.assets` 目录都会校验解析后仍位于 `--out` 目录内，防止路径穿越。

### 原子写入与缓存卫生

- Markdown、缓存和 `--dump-html` 均通过同目录临时文件 + `os.replace()` 原子替换；失败时清理临时
  文件，不会留下半截内容或覆盖旧文件。
- 缓存默认 24 小时；缓存键只使用 `__biz`、`mid`、`idx`、`sn` 等文章身份参数，分享链接里的
  `scene`、`srcid`、`mpshare`、`chksm` 等追踪参数不会导致重复缓存。
- 验证码页与找不到正文容器的响应不会写入缓存；读取缓存时也会再次校验内容。
- HTML 响应上限 10 MiB，图片上限 25 MiB；图片先下载到 `assets` 目录内的临时文件，校验大小、
  非空且不是 HTML 伪装后再原子落盘，失败则保留原始图片 URL 且不留下空目录。
- 图片下载失败不会导致整篇文章失败。

### UTC+8 时区确定性

`WECHAT_TZ` 固定为 UTC+8（`timezone(timedelta(hours=8))`），`publish_time` 与 `fetched_at`
均基于该时区生成，不受宿主机 `TZ` 影响。测试会在 `TZ=UTC`、`TZ=America/Los_Angeles` 与
`TZ=Asia/Shanghai` 下验证渲染结果一致。

### 批量限速与熔断

- 默认最多尝试 2 个 UA 档案；只有验证码/未找到正文容器才继续换下一个档案，一旦命中限流立即停止
  本次重试，避免加重封锁。
- 批量抓取时，仅当上一篇真实访问了网络且 `--delay > 0` 时，才在下一篇前休眠
  `delay × random(0.85, 1.25)` 秒；命中本地缓存不等待。
- 任意一篇触发 `rate_limited` 后熔断器打开，后续链接不再发起网络请求，返回 `circuit_open`；
  已有有效缓存的文章仍可离线输出。
- 不建议调大 `--retries` 或使用并发/循环方式反复抓取同一篇文章；限流会因重试而加重。

### 显式第三方兜底

第三方文本代理 `r.jina.ai` **默认关闭**。只有同时满足以下条件才会调用：

1. 未使用 `--from-html`；
2. 显式传入 `--fallback-jina`；
3. 抓取到的 HTML 中正文标记流为空。

启用后文章 URL 会被发送给第三方服务，输出中会注明数据来源与格式可能受损。`--from-html`
模式永不调用第三方兜底。

### 合规抓取与验证码处理

脚本使用常见浏览器与微信客户端 User-Agent，以克制的有限请求访问公开文章页；命中验证码/环境
验证页或限流页时会安全停止并返回明确错误码。**脚本不绕过、不破解、不自动求解验证码，也不提供
验证码代过能力。** 请尊重微信平台规范与作者版权，仅用于个人归档、学习研究和已授权内容备份。

## 离线测试与 CI

离线测试使用 `tests/fixture-article.html` 复刻公众号编辑器常见排版（嵌套 section、列表、表格、
代码块、引用、懒加载图片、微信专有组件等），并通过 mock 覆盖网络与安全边界，默认不发起真实
网络请求。

```bash
# 179 项离线检查
python3 tests/run_tests.py
TZ=UTC python3 tests/run_tests.py
TZ=Asia/Shanghai python3 tests/run_tests.py

# 可选：真实文章联网冒烟（需通过环境变量提供真实文章链接）
WECHAT_TEST_URL="https://mp.weixin.qq.com/s/xxxxxxxx" \
  python3 tests/run_tests.py --network
```

`--network` 冒烟测试在未设置 `WECHAT_TEST_URL` 时自动跳过；若微信侧正在限流也会明确跳过，而
不会将外部状态误判为代码失败。

GitHub Actions 配置位于 `.github/workflows/ci.yml`，在 `push` / `pull_request` 到 `main`
时运行：

- 操作系统矩阵：`ubuntu-latest`、`macos-latest`；
- Python 版本矩阵：`3.9`、`3.11`、`3.13`；
- 步骤：`py_compile` 语法检查、`TZ=UTC` 离线测试、`TZ=Asia/Shanghai` 离线测试，以及
  `python3 scripts/fetch_wechat_article.py --version` CLI 冒烟检查。

## 合规与免责声明

- 本项目**仅供个人归档、学习研究与已授权内容备份**使用。请遵守所在地区法律法规、微信平台
  规范以及内容作者的版权要求；未经授权不得转载、分发或用于商业用途。
- 请尊重作者版权与平台规范，保留原文来源链接与署名信息；删除或屏蔽内容不应被规避。
- 本项目**不绕过、不破解、不自动求解验证码**，也不提供任何绕过平台访问控制、付费墙或登录限制
  的能力；遇到验证码、限流或不可读页面时会安全停止。
- 本项目不保证对所有文章或所有页面结构持续有效；仅支持公开可访问的图文消息，不支持历史消息
  列表抓取、账号批量拉取、登录/付费/仅关注者可读内容。
- 使用本项目产生的任何后果由使用者自行承担；作者与贡献者不对内容版权、平台账号风险或数据
  丢失承担责任。

## License

本项目采用 [MIT License](LICENSE) 开源，Copyright (c) 2026 qingnanxilove-cyber。
