# Changelog

本项目的所有重要变更都记录在此文件。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循
[Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [2.0.0] - 2026-12-18

首个面向公开开源发布的版本，聚焦安全、可靠性、渲染质量、CLI 体验与工程化打包。

### Security

- 收紧 CLI URL 归一化：仅在链接非空、不以 `-` 开头、不含 `://` 且不以
  `http:`/`https:`/`file:`/`javascript:`/`data:`/`ftp:` 开头时补全 `https://`，确保
  `file:///etc/passwd`、`ftp://...` 等显式协议原样进入校验并返回准确的协议错误。
- Markdown 图片渲染只接受 `http://`/`https://`（大小写不敏感）；`file://`、`javascript:`、
  `data:` 等不安全图片 `src` 不再下载或写入 Markdown。
- `SafeRedirectHandler` 支持 `resolve_dns` 选项并传递给 `is_safe_http_url()`；
  `_build_safe_opener(resolve_dns=...)` 透传该选项，图片下载链路启用 DNS 解析校验
  （`resolve_dns=True`）。
- 完善 SSRF/LFI 防护：文章 URL 仅允许 `mp.weixin.qq.com` 的 `http/https` 链接；拒绝认证信息、
  控制字符、空白字符、以 `-` 开头的参数注入候选、内网/回环/链路本地/组播/保留/未指定地址及
  非标准数字主机；重定向目标与图片下载 URL 均重新校验。
- HTTP 请求层加固：`curl` 强制仅 `http/https` 协议与重定向协议、最多 5 次重定向、限制响应
  大小并使用 `--` 隔离 URL；图片下载使用 `-f` 失败即停。
- 输出与资源路径增加越界校验，防止文件名与 `.assets` 目录路径穿越；原子写入失败时清理临时文件。
- 缓存只保存确认包含文章正文容器的 HTML，验证码拦截页与非文章响应不会写入或读回缓存。
- 新增 `SECURITY.md`，说明支持版本、内置缓解措施与漏洞报告流程。

### Reliability

- Markdown、缓存与 `--dump-html` 全部采用同目录临时文件 + `os.replace()` 原子写入。
- 缓存键基于 `__biz`/`mid`/`idx`/`sn` 身份参数归一化，忽略 `scene`/`srcid`/`mpshare`/`chksm`
  等追踪参数；默认 24 小时 TTL，支持 `--cache-dir`、`--cache-ttl`、`--refresh`、`--no-cache`。
- `--stdout` 模式默认将缓存放入系统临时目录，避免污染当前工作区。
- 批量抓取默认在真实网络请求之间随机退避（`--delay`，默认 2.5 秒，0.85–1.25 倍抖动），命中
  本地缓存不等待。
- 任意一篇命中限流（`rate_limited`）即打开批量熔断器，后续链接不再发起网络请求并返回
  `circuit_open`；已有有效本地缓存的条目不中断输出。
- 统一结构化 `error_code` 与可操作 `hint`：`invalid_url`、`rate_limited`、`captcha_blocked`、
  `article_unavailable`、`network_error`、`io_error`、`circuit_open`、`fetch_error`。
- 固定 UTC+8 时区生成 `publish_time` 与 `fetched_at`，在不同 `TZ` 环境下输出一致。
- HTTP 响应与图片均设置大小上限，并对伪装成图片的 HTML 响应进行拒绝。
- 第三方文本代理 `r.jina.ai` 默认关闭，仅在显式 `--fallback-jina` 且正文容器为空时调用；
  `--from-html` 模式永不调用。

### Renderer

- 完整转换公众号常见排版：嵌套 `<section>`、透明 `<div>` 分段、有序/无序列表、表格（含单元格内
  多段落 `<br>` 与竖线转义）、引用、代码块（含动态围栏）、行内代码、强调、链接、懒加载图片
  （`data-src`）、分隔线、硬换行、HTML 实体。
- 微信富媒体组件（语音、视频、音频、小程序卡片、公众号名片、视频号卡片等）转换为可读提示；
  脚本/样式标签跳过；转义尖括号文本保持字面值。
- 图片渲染丢弃 `data:`、`file:`、`javascript:` 等不安全协议；保留图片 `alt`，并正确转义图片
  URL 中的空格与右括号。
- 输出带 YAML frontmatter 与 H1 标题、来源信息行；无正文时给出明确提示。

### CLI

- 新增并完善完整参数集：`--out`、`--name`、`--stdout`、`--json`、`--download-images`、
  `--from-html`、`--dump-html`、`--fallback-jina`、`--timeout`、`--retries`、`--cache-dir`、
  `--cache-ttl`、`--refresh`、`--no-cache`、`--delay`、`-v/--verbose`、`--version`。
- `--stdout` 与 `--json` 互斥校验；`--from-html` 仅支持单篇文章；缺省 URL 时给出清晰中文错误。
- `--json` 输出机器可读摘要（单篇为对象，批量时为数组），失败时同时向 stderr 输出错误与 `hint`。
- 批量同名文章自动避让：第二篇起附加缓存键短后缀，仍冲突时追加计数器，避免覆盖与资源目录共用。
- `--version` 输出 `wechat-article 2.0.0`；新增 `wechat-article` 控制台脚本入口。

### Open-Source Packaging

- 新增 PEP 621 `pyproject.toml`：项目名 `wechat-article-fetcher`、版本 `2.0.0`、Python >=3.9、
  零第三方依赖，保留 `scripts/fetch_wechat_article.py` 布局并映射 `wechat_article` 模块。
- 新增 MIT `LICENSE`（Copyright (c) 2026）、`.gitignore`、`SECURITY.md` 与中文开源 `README.md`。
- 新增 GitHub Actions CI，在 Ubuntu/macOS × Python 3.9/3.11/3.13 上执行语法检查、UTC 与
  Asia/Shanghai 时区离线测试以及 CLI 版本冒烟。
- 离线回归测试扩充至 179 项，新增不安全图片协议丢弃与 `file://` CLI 错误回归检查。
- 新增 Keep a Changelog 格式的 `CHANGELOG.md`。

## [1.0.0] - 2026-10-12

### Added

- 首个内部版本：抓取 `mp.weixin.qq.com` 文章页并抽取 `#js_content` 正文，转换为 Markdown。
- 提取标题、公众号、作者、发布时间、摘要与封面，生成带 YAML frontmatter 的 Markdown 文件。
- 支持批量 URL、`--stdout`、`--json`、`--from-html`、`--download-images` 与基础本地缓存。
- 使用有限 UA 档案按序尝试；识别验证码拦截页、限流页、已删除/违规屏蔽等不可读页面。
- 提供 `tests/fixture-article.html` 夹具与离线回归测试，覆盖基础排版转换与元数据提取。
