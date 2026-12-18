#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_wechat_article.py 的离线回归测试。

夹具 tests/fixture-article.html 复刻了公众号编辑器常见的排版结构：
嵌套 <section>、透明 <div>、<ul>/<ol>、<table>、<blockquote>、<pre><code>、
懒加载图片、微信专有组件标签、HTML 实体、转义后的尖括号文本。

运行： python3 tests/run_tests.py
加 --network 时额外跑一次真实文章抓取冒烟测试（需要联网，并通过
环境变量 WECHAT_TEST_URL 提供真实文章链接；未设置则自动跳过）。
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import types
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
SCRIPT = SKILL_DIR / "scripts" / "fetch_wechat_article.py"
FIXTURE = HERE / "fixture-article.html"

SAMPLE_URL = os.environ.get("WECHAT_TEST_URL", "")


def load_module():
    spec = importlib.util.spec_from_file_location("fetch_wechat_article", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class patch_attr:
    """极简属性替换上下文，避免测试依赖第三方库。"""

    def __init__(self, obj, name, value):
        self.obj = obj
        self.name = name
        self.value = value
        self.old = None

    def __enter__(self):
        self.old = getattr(self.obj, self.name)
        setattr(self.obj, self.name, self.value)
        return self

    def __exit__(self, exc_type, exc, tb):
        setattr(self.obj, self.name, self.old)
        return False


def make_args(module, **overrides):
    defaults = dict(
        urls=[],
        out="wechat_articles",
        name=None,
        stdout=False,
        json=False,
        download_images=False,
        from_html=None,
        dump_html=None,
        timeout=30,
        retries=2,
        cache_dir=None,
        cache_ttl=24,
        refresh=False,
        verbose=False,
        fallback_jina=False,
        delay=0.0,
        no_cache=False,
    )
    defaults.update(overrides)
    return types.SimpleNamespace(**defaults)


FAILURES = []
CHECKS = [0]


def check(name: str, condition: bool, detail: str = ""):
    CHECKS[0] += 1
    if condition:
        print(f"  ✓ {name}")
    else:
        print(f"  ✗ {name}{(' — ' + detail) if detail else ''}")
        FAILURES.append(name)


def render_fixture(env=None) -> str:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--from-html", str(FIXTURE), "--stdout"],
        capture_output=True, text=True, env=env,
    )
    if proc.returncode != 0:
        print(proc.stderr)
        raise SystemExit("夹具渲染失败")
    return proc.stdout


def test_markdown_conversion(markdown: str):
    print("\n[1] Markdown 结构转换")

    cases = [
        ("标题带 ## 前缀", "## 二级标题" in markdown),
        ("标题带 ### 前缀", "### 三级标题" in markdown),
        ("无序列表逐项成行", "- 无序项一\n- 无序项二" in markdown),
        ("有序列表保留编号", "1. 有序项一\n2. 有序项二" in markdown),
        ("无序与有序列表不混成一个块", "- 无序项二\n1. 有序项一" not in markdown),
        ("引用合并为同一个块", "> 这是一段引用。\n> 引用第二行。" in markdown),
        ("表格表头完整", "| 企业情况 | 推荐路线 |" in markdown),
        ("表格分隔行", "|---|---|" in markdown),
        ("表格数据行", "| 文档问答为主 | RAG |" in markdown),
        ("表格保留单元格内的竖线转义前文本", "| AI 需要调用业务 API | Agent + Tool |" in markdown),
        ("代码块用围栏包裹", "```\ndef hello():\n    return \"world\"\n```" in markdown),
        ("行内代码", "`inline_code()`" in markdown),
        ("加粗", "**加粗**" in markdown),
        ("斜体", "*斜体*" in markdown),
        ("外链转成 Markdown 链接", "[外部链接](https://example.com/a?x=1&y=2)" in markdown),
        ("链接不会吞掉前面的正文", "第二段里有一个 [外部链接]" in markdown),
        ("空 href 不生成链接", "空链接不该变成 markdown" in markdown),
        ("空 href 的裸文本独立成段", "空链接不该变成 markdown\n\n## 二级标题" in markdown),
        ("懒加载图片取 data-src",
         "![](https://mmbiz.qpic.cn/mmbiz_png/aaa/640?wx_fmt=png&from=appmsg)" in markdown),
        ("普通 img 取 src",
         "![](https://mmbiz.qpic.cn/mmbiz_jpg/bbb/640?wx_fmt=jpeg)" in markdown),
        ("不输出 base64 占位图", "data:image" not in markdown),
        ("分隔线转成 ---", "\n---\n" in markdown),
        ("<br> 转成 Markdown 硬换行", "分隔线之后，带  \n手动换行。" in markdown),
        ("实体与 nbsp 处理正确", "包含 & 转义" in markdown and "还有 不换行空格" in markdown),
        ("透明 div 内的多段各自成段",
         "div 包裹的段落一\n\ndiv 包裹的段落二" in markdown),
        ("只由嵌套容器包裹的文本被保留", "只由嵌套容器包裹的文本" in markdown),
        ("语音组件转成提示", "〔语音：语音标题〕" in markdown),
        ("iframe 转成提示", "〔内嵌内容：https://v.qq.com/iframe/player.html?vid=xyz〕" in markdown),
        ("公众号名片转成提示", "〔公众号名片：某公众号〕" in markdown),
        ("样式 span 不产生多余空行", "小字红字" in markdown),
        ("转义尖括号保持为字面文本", "<script>不该被当成标签</script>" in markdown),
        ("没有连续 3 个以上空行", "\n\n\n" not in markdown),
    ]
    for name, condition in cases:
        check(name, condition)


def test_metadata(markdown: str):
    print("\n[2] 元数据提取")
    check("title 来自 var msg_title", 'title: "夹具：排版元素全覆盖"' in markdown)
    check("account 来自 var nickname", 'account: "测试公众号"' in markdown)
    check("publish_time 由 var ct 换算", 'publish_time: "2026-10-09 08:00"' in markdown)
    check("digest 来自 var msg_desc", "用于验证 Markdown 转换器" in markdown)
    check("cover 来自 var msg_cdn_url", "mmbiz.qpic.cn/cover/0" in markdown)
    check("正文首行是 H1 标题", "# 夹具：排版元素全覆盖" in markdown)


def test_detectors(module):
    print("\n[3] 拦截与错误页识别")

    captcha = (
        "<html><head><title></title></head><body>"
        "<h2>环境异常</h2><p>当前环境异常，完成验证后即可继续访问。</p>"
        '<a href="https://mp.weixin.qq.com/mp/wappoc_appmsgcaptcha?poc_token=abc">去验证</a>'
        "</body></html>"
    )
    check("识别验证码拦截页", module.looks_like_captcha(captcha))
    check("拦截页不算文章", not module.looks_like_article(captcha))

    real = '<div class="rich_media_content" id="js_content">正文</div>'
    check("识别真实文章", module.looks_like_article(real))
    check("真实文章不误判为拦截", not module.looks_like_captcha(real))

    deleted = "<html><body>该内容已被发布者删除</body></html>"
    check("识别已删除文章", module.fatal_reason(deleted) == "文章已被发布者删除")

    banned = "<html><body>此内容因违规无法查看</body></html>"
    check("识别违规屏蔽", module.fatal_reason(banned) == "文章因违规被平台屏蔽，无法查看")

    params = "<html><body>参数错误</body></html>"
    check("识别参数错误", module.fatal_reason(params) is not None)

    check("正常文章没有 fatal 原因", module.fatal_reason(real) is None)

    limited = (
        "<html><head><title>未知错误</title></head><body>"
        "<div class='mesg-block'><p>未知错误，请稍后再试</p></div></body></html>"
    )
    check("识别限流页", module.rate_limited(limited))
    check("正常文章不误判为限流", not module.rate_limited(real))
    check("限流页不算 fatal（应可重试）", module.fatal_reason(limited) is None)


def test_cache_key(module):
    print("\n[5] 缓存键归一化")
    base = ("https://mp.weixin.qq.com/s?__biz=Mzg5Mjc3NTg1Mw==&mid=2247492384"
            "&idx=1&sn=9d92a4120955fc9d6f30e7e50999a07b")
    with_tracking = base + "&mpshare=1&scene=24&srcid=1009abc&sharer_shareinfo=xyz#rd"
    check("追踪参数不影响缓存键",
          module.cache_key(base) == module.cache_key(with_tracking))
    other_article = ("https://mp.weixin.qq.com/s?__biz=Mzg5Mjc3NTg1Mw==&mid=2247492385"
                     "&idx=1&sn=9d92a4120955fc9d6f30e7e50999a07b")
    check("不同文章缓存键不同", module.cache_key(base) != module.cache_key(other_article))
    check("缓存键是固定长度十六进制", len(module.cache_key(base)) == 20)


def test_cache_roundtrip(module, tmp_dir: Path):
    print("\n[6] 缓存读写")
    real = '<html><body><div class="rich_media_content" id="js_content">正文</div></body></html>'
    captcha = '<html><body>环境异常<a href="/mp/wappoc_appmsgcaptcha">去验证</a></body></html>'
    url = "https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=BBB"

    check("未写入时读缓存为空", module.read_cache(tmp_dir, url, 24) is None)
    module.write_cache(tmp_dir, url, real)
    check("写入后能读回", module.read_cache(tmp_dir, url, 24) == real)
    check("ttl=0 时不读缓存", module.read_cache(tmp_dir, url, 0) is None)
    check("超时缓存失效", module.read_cache(tmp_dir, url, -1) is None)

    other = "https://mp.weixin.qq.com/s?__biz=AAA&mid=2&idx=1&sn=CCC"
    check("不同参数构成不同缓存条目", module.cache_key(url) != module.cache_key(other))
    module.write_cache(tmp_dir, other, captcha)
    check("拦截页不会被写入缓存", module.read_cache(tmp_dir, other, 24) is None)


def test_slugify(module):
    print("\n[4] 文件名生成")
    check(
        "中文标题保留可读性",
        module.slugify("从 RAG 到 Ontology：企业 AI 底座") == "从-RAG-到-Ontology-企业-AI-底座",
    )
    check("路径分隔符被清理", "/" not in module.slugify("a/b:c*d?e"))
    check("空标题有兜底", module.slugify("") == "wechat-article")
    check("超长标题被截断", len(module.slugify("长" * 300)) <= 80)


def test_cli_errors():
    print("\n[7] 命令行参数校验")
    no_url = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    check("缺 URL 时报错", no_url.returncode != 0 and "至少要给一个文章链接" in no_url.stderr)

    only_html = subprocess.run(
        [sys.executable, str(SCRIPT), "--from-html", str(FIXTURE), "--stdout"],
        capture_output=True, text=True,
    )
    check("--from-html 时 URL 可省略", only_html.returncode == 0 and "二级标题" in only_html.stdout)
    check(
        "--from-html 无 URL 时输出空 url",
        'url: ""' in only_html.stdout and 'url: "https://"' not in only_html.stdout,
    )

    file_url = subprocess.run(
        [sys.executable, str(SCRIPT), "file:///etc/passwd", "--json", "--no-cache"],
        capture_output=True, text=True,
    )
    try:
        file_payload = json.loads(file_url.stdout)
    except (ValueError, TypeError):
        file_payload = {}
    check(
        "CLI 对 file:// 返回 invalid_url 并说明只支持 http/https",
        file_url.returncode != 0
        and file_payload.get("error_code") == "invalid_url"
        and "http/https" in file_payload.get("error", ""),
    )


def test_security_urls(module):
    print("\n[8] URL 校验与 SSRF/LFI 防护")
    bad_article_urls = [
        ("LFI file:// 链接", "file:///etc/passwd"),
        ("回环地址 127.0.0.1", "http://127.0.0.1/x"),
        ("云元数据 169.254.169.254", "http://169.254.169.254/latest/meta-data/"),
        ("curl 参数注入 -o evil", "-o evil"),
        ("非微信域名", "https://example.com/s?x=1"),
        ("相似域名后缀绕过", "https://mp.weixin.qq.com.evil.com/s?x=1"),
        ("URL 含换行/控制字符", "https://mp.weixin.qq.com/s?x=1\r\n-o evil"),
        ("javascript 协议", "javascript:alert(1)"),
    ]
    for label, candidate in bad_article_urls:
        try:
            module.validate_article_url(candidate)
            raised = False
            code = None
        except module.FetchError as exc:
            raised = True
            code = exc.error_code
        check(f"validate_article_url 拒绝：{label}", raised and code == "invalid_url")

    valid_url = "https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=BBB"
    check("validate_article_url 放行合法链接",
          module.validate_article_url(valid_url) == valid_url)
    check("validate_article_url 域名大小写不敏感",
          module.validate_article_url("HTTPS://MP.WEIXIN.QQ.COM/s?x=1").startswith("HTTPS://"))
    err = module.FetchError("boom", code="rate_limited")
    check("FetchError 继承 RuntimeError 且带 error_code",
          isinstance(err, RuntimeError) and err.error_code == "rate_limited"
          and module.FetchError("x").error_code == "fetch_error")

    unsafe = [
        ("file://", "file:///etc/passwd"),
        ("data:", "data:image/png;base64,AAAA"),
        ("javascript:", "javascript:alert(1)"),
        ("localhost", "http://localhost/a"),
        ("*.local", "http://printer.local/a"),
        ("*.internal", "http://metadata.google.internal/a"),
        ("私有 IPv4 10/8", "http://10.0.0.1/"),
        ("私有 IPv4 172.16/12", "http://172.16.0.1/"),
        ("私有 IPv4 192.168/16", "http://192.168.1.1/"),
        ("回环 IPv4", "http://127.0.0.1/x"),
        ("链路本地 IPv4", "http://169.254.169.254/latest/meta-data/"),
        ("未指定地址", "http://0.0.0.0/"),
        ("组播地址", "http://224.0.0.1/"),
        ("保留地址", "http://240.0.0.1/"),
        ("回环 IPv6", "http://[::1]/"),
        ("链路本地 IPv6", "http://[fe80::1]/"),
        ("私有 IPv6", "http://[fc00::1]/"),
        ("前导 - 参数注入", "-o evil"),
        ("控制字符", "https://example.com/a\nb"),
        ("非标准数字主机 127.1", "http://127.1/x"),
        ("非标准整数主机 2130706433", "http://2130706433/x"),
    ]
    for label, candidate in unsafe:
        check(f"is_safe_http_url 拒绝：{label}", not module.is_safe_http_url(candidate))

    for candidate in (
        "https://mp.weixin.qq.com/s?__biz=AAA",
        "https://mmbiz.qpic.cn/mmbiz_png/a/640?wx_fmt=png",
        "http://8.8.8.8/ok",
    ):
        check(f"is_safe_http_url 放行公网链接：{candidate.split('/')[2]}",
              module.is_safe_http_url(candidate))

    def fake_dns_mixed(host, port=None, *args, **kwargs):
        return [
            (2, 1, 6, "", ("93.184.216.34", 0)),
            (2, 1, 6, "", ("10.0.0.5", 0)),
        ]

    def fake_dns_public(host, port=None, *args, **kwargs):
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    with patch_attr(module, "socket", types.SimpleNamespace(getaddrinfo=fake_dns_mixed)):
        check("DNS 任一解析结果为内网 IP 即拒绝",
              not module.is_safe_http_url("https://cdn.example.com/a.png", resolve_dns=True))
    with patch_attr(module, "socket", types.SimpleNamespace(getaddrinfo=fake_dns_public)):
        check("DNS 全部为公网 IP 才放行",
              module.is_safe_http_url("https://cdn.example.com/a.png", resolve_dns=True))

    handler = module.SafeRedirectHandler()
    try:
        handler.redirect_request(None, None, 302, "Found", {}, "http://127.0.0.1/x")
        rejected = False
        code = None
    except module.FetchError as exc:
        rejected = True
        code = exc.error_code
    check("SafeRedirectHandler 拒绝重定向到内网", rejected and code == "invalid_url")

    try:
        module.http_get("file:///etc/passwd", "UA")
        blocked = False
    except module.FetchError as exc:
        blocked = exc.error_code == "invalid_url"
    check("http_get 入口拒绝 file://", blocked)


def test_http_hardening(module, tmp_dir: Path):
    print("\n[9] HTTP 与图片下载加固")
    valid_url = "https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=TEST"

    captured = []

    def fake_run_ok(cmd, *args, **kwargs):
        captured.append(list(cmd))
        return types.SimpleNamespace(
            returncode=0, stdout=b"<html>ok</html>\n200", stderr=b""
        )

    with patch_attr(module, "_curl_path", lambda: "/usr/bin/curl"), \
            patch_attr(module, "subprocess", types.SimpleNamespace(run=fake_run_ok)):
        html = module.http_get(valid_url, "UA")
    check("http_get 使用 curl 返回正文", html == "<html>ok</html>")

    cmd = captured[-1]

    def has_pair(seq, first, second):
        return any(seq[i] == first and seq[i + 1] == second
                   for i in range(len(seq) - 1))

    check("curl 强制 --proto 仅 http/https", has_pair(cmd, "--proto", "=http,https"))
    check("curl 强制 --proto-redir 仅 http/https",
          has_pair(cmd, "--proto-redir", "=http,https"))
    check("curl 限制 --max-redirs 5", has_pair(cmd, "--max-redirs", "5"))
    check("curl 限制 --max-filesize MAX_HTML_BYTES",
          has_pair(cmd, "--max-filesize", str(module.MAX_HTML_BYTES)))
    check("curl 附加 -w 状态码", has_pair(cmd, "-w", "\n%{http_code}"))
    check("curl 使用 -- 隔离 URL", len(cmd) >= 2 and cmd[-2] == "--" and cmd[-1] == valid_url)

    def fake_run_status(status):
        def _run(cmd, *args, **kwargs):
            return types.SimpleNamespace(
                returncode=0, stdout=b"server error\n" + str(status).encode(), stderr=b""
            )
        return _run

    for status in (404, 500):
        try:
            with patch_attr(module, "_curl_path", lambda: "/usr/bin/curl"), \
                    patch_attr(module, "subprocess",
                               types.SimpleNamespace(run=fake_run_status(status))):
                module.http_get(valid_url, "UA")
            rejected = False
            code = None
        except module.FetchError as exc:
            rejected = True
            code = exc.error_code
        check(f"http_get 拒绝 HTTP {status}", rejected and code == "network_error")

    try:
        with patch_attr(module, "_curl_path", lambda: "/usr/bin/curl"), \
                patch_attr(module, "subprocess", types.SimpleNamespace(
                    run=lambda cmd, *a, **k: types.SimpleNamespace(
                        returncode=0, stdout=b"\n200", stderr=b""))):
            module.http_get(valid_url, "UA")
        empty_rejected = False
    except module.FetchError as exc:
        empty_rejected = exc.error_code == "network_error"
    check("http_get 拒绝空响应体", empty_rejected)

    # 图片下载：懒创建目录、SSRF、HTML 伪装、有效图片原子落盘
    asset_dir = tmp_dir / "img.assets"
    hook = module.make_image_downloader(asset_dir, "https://mp.weixin.qq.com/")
    check("图片下载器初始化时不创建 assets 目录", not asset_dir.exists())

    unsafe_image = "http://127.0.0.1/x.png"
    check("不安全图片 URL 原样返回且不建目录",
          hook(unsafe_image) == unsafe_image and not asset_dir.exists())

    def fake_dns_public(host, port=None, *args, **kwargs):
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    image_cmds = []

    def make_image_run(payload):
        def _run(cmd, *args, **kwargs):
            image_cmds.append(list(cmd))
            out_path = cmd[cmd.index("-o") + 1]
            Path(out_path).write_bytes(payload)
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        return _run

    img_url = "https://cdn.example.com/a.png?wx_fmt=png"
    with patch_attr(module, "socket",
                    types.SimpleNamespace(getaddrinfo=fake_dns_public)), \
            patch_attr(module, "_curl_path", lambda: "/usr/bin/curl"), \
            patch_attr(module, "subprocess", types.SimpleNamespace(
                run=make_image_run(b"<!DOCTYPE html><html>blocked</html>"))):
        rejected_url = hook(img_url)
    check("伪装成 HTML 的图片被拒绝且不留下空目录",
          rejected_url == img_url and not asset_dir.exists())

    with patch_attr(module, "socket",
                    types.SimpleNamespace(getaddrinfo=fake_dns_public)), \
            patch_attr(module, "_curl_path", lambda: "/usr/bin/curl"), \
            patch_attr(module, "subprocess", types.SimpleNamespace(
                run=make_image_run(b"\x89PNG\r\n\x1a\n" + b"0" * 32))):
        saved = hook(img_url)
    check("有效图片原子写入并返回相对路径",
          saved == "img.assets/img-001.png" and (asset_dir / "img-001.png").exists())
    check("图片下载后无临时文件残留",
          [p.name for p in asset_dir.iterdir()] == ["img-001.png"])

    image_cmd = image_cmds[-1]
    check("图片 curl 含 -f 失败即停", "-f" in image_cmd)
    check("图片 curl 强制协议与跳转限制",
          has_pair(image_cmd, "--proto", "=http,https")
          and has_pair(image_cmd, "--proto-redir", "=http,https")
          and has_pair(image_cmd, "--max-redirs", "5"))
    check("图片 curl 限制 --max-filesize MAX_IMAGE_BYTES",
          has_pair(image_cmd, "--max-filesize", str(module.MAX_IMAGE_BYTES)))
    check("图片 curl 使用 -- 隔离 URL",
          len(image_cmd) >= 2 and image_cmd[-2] == "--" and image_cmd[-1] == img_url)
    out_path = image_cmd[image_cmd.index("-o") + 1]
    check("图片先下载到 asset_dir 内临时文件",
          Path(out_path).parent.resolve() == asset_dir.resolve()
          and Path(out_path).name != "img-001.png")


def test_atomic_and_cache_hygiene(module, tmp_dir: Path):
    print("\n[10] 原子写入与缓存卫生")
    target = tmp_dir / "atomic.md"
    module.atomic_write_text(target, "old")
    check("atomic_write_text 正常写入", target.read_text(encoding="utf-8") == "old")

    names_before = {p.name for p in tmp_dir.iterdir()}

    def boom(src, dst):
        raise OSError("replace failed")

    failed = False
    with patch_attr(module.os, "replace", boom):
        try:
            module.atomic_write_text(target, "new")
        except OSError:
            failed = True
    names_after = {p.name for p in tmp_dir.iterdir()}
    check("atomic_write_text 失败时清理临时文件且保留旧内容",
          failed and names_before == names_after
          and target.read_text(encoding="utf-8") == "old")

    base = ("https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=BBB")
    check("IDENTITY_PARAMS 不含 chksm",
          module.IDENTITY_PARAMS == ("__biz", "mid", "idx", "sn"))
    check("chksm 不影响缓存键",
          module.cache_key(base + "&chksm=aaa") == module.cache_key(base + "&chksm=bbb"))

    cache_dir = tmp_dir / "atomic-cache"
    real = '<html><body><div class="rich_media_content" id="js_content">正文</div></body></html>'
    module.write_cache(cache_dir, base, real)
    check("缓存写入后无临时文件残留",
          cache_dir.is_dir()
          and all(not p.name.endswith(".tmp") for p in cache_dir.iterdir()))

    args_stdout = make_args(module, stdout=True)
    check("--stdout 默认缓存目录位于系统临时目录",
          module.resolve_cache_dir(args_stdout)
          == Path(tempfile.gettempdir()) / "wechat-article-cache")
    explicit = tmp_dir / "explicit-cache"
    args_explicit = make_args(module, stdout=True, cache_dir=str(explicit))
    check("显式 --cache-dir 优先", module.resolve_cache_dir(args_explicit) == explicit)

    # --no-cache 同时禁用读写
    fixture_html = FIXTURE.read_text(encoding="utf-8")
    url = "https://mp.weixin.qq.com/s?__biz=AAA&mid=88&idx=1&sn=NOCACHE"
    calls = []

    def fake_fetch(*args, **kwargs):
        calls.append(1)
        return fixture_html, "fake", []

    no_cache_dir = tmp_dir / "no-cache-dir"
    args_no_cache = make_args(
        module, out=str(tmp_dir / "nc-out"), cache_dir=str(no_cache_dir), no_cache=True
    )
    with patch_attr(module, "fetch_html", fake_fetch):
        result = module.process(url, args_no_cache)
    check("--no-cache 不写缓存",
          result["ok"] and not no_cache_dir.exists())

    calls.clear()
    normal_cache = tmp_dir / "normal-cache"
    args_cached = make_args(
        module, out=str(tmp_dir / "cached-out"), cache_dir=str(normal_cache), no_cache=False
    )
    with patch_attr(module, "fetch_html", fake_fetch):
        first = module.process(url, args_cached)
        second = module.process(url, args_cached)
    check("缓存正常时第二次命中缓存",
          first["ok"] and second["ok"] and len(calls) == 1)

    args_no_cache_read = make_args(
        module, out=str(tmp_dir / "nc-out2"), cache_dir=str(normal_cache), no_cache=True
    )
    with patch_attr(module, "fetch_html", fake_fetch):
        third = module.process(url, args_no_cache_read)
    check("--no-cache 不读已有缓存", third["ok"] and len(calls) == 2)


def test_output_stem_and_path(module, tmp_dir: Path):
    print("\n[11] 文件名与路径穿越防护")
    args = make_args(module, urls=["https://mp.weixin.qq.com/s?x=1"])

    malicious_publish = {"title": "安全测试", "publish_time": "../../evil 2026"}
    stem = module.output_stem(malicious_publish, args)
    check("非法 publish_time 不进入文件名前缀",
          stem == "安全测试" and ".." not in stem and "/" not in stem and "\\" not in stem)

    good_meta = {"title": "标题", "publish_time": "2026-10-09 08:00"}
    check("合法 publish_time 保留日期前缀",
          module.output_stem(good_meta, args) == "2026-10-09-标题")

    html = (
        '<html><body><div id="js_content"><p>正文</p></div>'
        '<span id="publish_time">../../evil</span></body></html>'
    )
    meta = module.extract_metadata(html, "")
    check("DOM publish_time 路径穿越文本不成为路径前缀",
          meta["publish_time"] == "../../evil"
          and module.output_stem(meta, args) == "wechat-article")

    malicious_name_args = make_args(module, name="../../evil", urls=["x"])
    name_stem = module.output_stem({"title": "x", "publish_time": ""}, malicious_name_args)
    check("--name 中的路径分隔符被清理",
          "/" not in name_stem and "\\" not in name_stem and ".." not in name_stem)

    try:
        module.resolve_output_target(tmp_dir, "../escape")
        rejected = False
        code = None
    except module.FetchError as exc:
        rejected = True
        code = exc.error_code
    check("解析后的输出路径越界会被拒绝", rejected and code == "io_error")


def test_renderer_regressions(module, markdown: str):
    print("\n[12] Markdown 渲染器回归")
    check("表格单元格内多段落用 <br> 保留",
          "| 第一行<br>第二行 | 单元格二 |" in markdown)
    check("表格单元格文本不泄漏为独立段落",
          "\n第一行\n" not in markdown and "第一行\n\n第二行" not in markdown)
    check("含三反引号的代码块使用四反引号围栏",
          '````python\n```\nprint("fence")\n```\n````' in markdown)
    check("空 strong 不产生 ****", "****" not in markdown)
    check("strong 外侧空白移到标记外",
          "强调清理： **加粗** 结束。" in markdown)
    check("图片保留非空 alt",
          "![示意图](https://mmbiz.qpic.cn/mmbiz_png/ccc/640?wx_fmt=png)" in markdown)

    nested_cell_html = (
        '<html><body><div id="js_content"><table><tr><td>'
        '<section>甲</section><div>乙</div><ul><li>丙</li><li>丁</li></ul>'
        '</td></tr></table></div></body></html>'
    )
    nested_md = module.render_markdown(module.extract_tokens(nested_cell_html))
    check("td 内 section/div/li 都不逃出单元格",
          "| 甲<br>乙<br>丙<br>丁 |" in nested_md)

    empty_inline_html = (
        '<html><body><div id="js_content"><p>'
        '前<code></code><em></em><del></del><strong></strong>后'
        '</p></div></body></html>'
    )
    empty_md = module.render_markdown(module.extract_tokens(empty_inline_html))
    check("空行内标签不产生空标记", empty_md == "前后")

    url_html = (
        '<html><body><div id="js_content">'
        '<p><a href="https://example.com/a b(c)">链接</a></p>'
        '<p><img src="https://example.com/x y(1).png" alt="图"></p>'
        '</div></body></html>'
    )
    url_md = module.render_markdown(module.extract_tokens(url_html))
    check("链接目标转义空格和右括号",
          "[链接](https://example.com/a%20b(c%29)" in url_md)
    check("图片目标转义空格和右括号",
          "![图](https://example.com/x%20y(1%29.png)" in url_md)

    unsafe_img_html = (
        '<html><body><div id="js_content">'
        '<p><img src="file:///etc/passwd" alt="秘密"></p>'
        '<p><img src="javascript:alert(1)"></p>'
        '</div></body></html>'
    )
    unsafe_img_md = module.render_markdown(module.extract_tokens(unsafe_img_html))
    check("file:///javascript: 图片不进入 Markdown 输出",
          "file://" not in unsafe_img_md
          and "javascript:" not in unsafe_img_md
          and "![" not in unsafe_img_md)


def test_timezone_determinism(module):
    print("\n[13] UTC+8 时间确定性")
    check("WECHAT_TZ 固定为 UTC+8",
          module.WECHAT_TZ.utcoffset(None) == timedelta(hours=8))
    outputs = []
    for tz in ("UTC", "America/Los_Angeles", "Asia/Shanghai"):
        env = os.environ.copy()
        env["TZ"] = tz
        outputs.append(render_fixture(env))
    check("不同时区下 publish_time 都等于 2026-10-09 08:00",
          all('publish_time: "2026-10-09 08:00"' in out for out in outputs))
    check("不同时区渲染结果的时间字段一致",
          len({line for out in outputs for line in out.splitlines()
               if line.startswith("publish_time:")}) == 1)


def test_false_positive_markers(module):
    print("\n[14] 合法文章敏感词不误判")
    text = (
        '<html><body><div class="rich_media_content" id="js_content"><p>'
        '本文讨论参数错误、环境异常、系统繁忙、系统繁忙、wappoc_appmsgcaptcha '
        '以及操作过于频繁等提示，但这是一篇正常文章。'
        '</p></div></body></html>'
    )
    check("含敏感词的合法文章被识别为文章", module.looks_like_article(text))
    check("合法文章不误判为验证码", not module.looks_like_captcha(text))
    check("合法文章不误判为限流", not module.rate_limited(text))
    check("合法文章不误判为 fatal", module.fatal_reason(text) is None)

    with patch_attr(module, "http_get", lambda *a, **k: text):
        html, profile, attempts = module.fetch_html(
            "https://mp.weixin.qq.com/s?__biz=AAA", max_profiles=1
        )
    check("fetch_html 优先返回合法文章而不是错误页", html == text and profile)

    with patch_attr(module, "http_get", lambda *a, **k: '<div id="js_content">正文</div>'):
        check("looks_like_article 不匹配普通 js_content 文本",
              not module.looks_like_article("页面里有 js_content 字样但不是容器"))


def test_fallback_jina_opt_in(module, tmp_dir: Path):
    print("\n[15] 第三方兜底默认关闭")
    empty_html = '<html><body><div class="rich_media_content" id="js_content"></div></body></html>'
    url = "https://mp.weixin.qq.com/s?__biz=AAA&mid=9&idx=1&sn=JINA"
    calls = []

    def fake_fetch_html(*args, **kwargs):
        return empty_html, "fake", []

    def fake_jina(*args, **kwargs):
        calls.append(args)
        return "第三方正文内容"

    base_args = dict(out=str(tmp_dir / "jina-out"), stdout=True, no_cache=True)
    captured = io.StringIO()
    with patch_attr(module, "fetch_html", fake_fetch_html), \
            patch_attr(module, "fetch_via_jina", fake_jina), \
            contextlib.redirect_stdout(captured):
        result = module.process(url, make_args(module, **base_args))
    check("默认不调用 Jina 兜底",
          result["ok"] and not calls and "第三方正文内容" not in captured.getvalue())

    captured = io.StringIO()
    with patch_attr(module, "fetch_html", fake_fetch_html), \
            patch_attr(module, "fetch_via_jina", fake_jina), \
            contextlib.redirect_stdout(captured):
        result = module.process(
            url, make_args(module, fallback_jina=True, **base_args)
        )
    check("显式 --fallback-jina 才调用第三方",
          result["ok"] and len(calls) == 1 and "第三方正文内容" in captured.getvalue())

    calls.clear()
    empty_file = tmp_dir / "empty.html"
    empty_file.write_text(empty_html, encoding="utf-8")
    captured = io.StringIO()
    with patch_attr(module, "fetch_via_jina", fake_jina), \
            contextlib.redirect_stdout(captured):
        result = module.process(
            "",
            make_args(
                module, **{**base_args, "fallback_jina": True,
                           "from_html": str(empty_file)}
            ),
        )
    check("--from-html 永不调用第三方兜底", result["ok"] and not calls)


def test_cli_fixes(module, tmp_dir: Path):
    print("\n[16] CLI 行为修复")
    conflict = subprocess.run(
        [sys.executable, str(SCRIPT), "--from-html", str(FIXTURE), "--stdout", "--json"],
        capture_output=True, text=True,
    )
    check("--stdout 与 --json 互斥返回非零",
          conflict.returncode != 0
          and "--stdout" in conflict.stderr and "--json" in conflict.stderr)

    help_proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"], capture_output=True, text=True
    )
    check("CLI 帮助包含新选项 --fallback-jina/--delay/--no-cache",
          all(flag in help_proc.stdout
              for flag in ("--fallback-jina", "--delay", "--no-cache")))
    check("CLI 描述不宣称绕过验证码",
          "不绕过" in help_proc.stdout and "自动处理微信的验证码拦截" not in help_proc.stdout)

    work = tmp_dir / "cwd"
    work.mkdir()
    system_tmp = tmp_dir / "systemtmp"
    system_tmp.mkdir()
    html = FIXTURE.read_text(encoding="utf-8")
    url = "https://mp.weixin.qq.com/s?__biz=AAA&mid=77&idx=1&sn=STDOUT"
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    old_cwd = os.getcwd()
    try:
        os.chdir(work)
        with patch_attr(module, "fetch_html", lambda *a, **k: (html, "fake", [])), \
                patch_attr(module.tempfile, "gettempdir", lambda: str(system_tmp)), \
                contextlib.redirect_stdout(out_buf), \
                contextlib.redirect_stderr(err_buf):
            rc = module.main([url, "--stdout"])
    finally:
        os.chdir(old_cwd)
    check("--stdout 不在 CWD 创建 wechat_articles",
          rc == 0 and "二级标题" in out_buf.getvalue()
          and not (work / "wechat_articles").exists())
    check("--stdout 缓存写入系统临时目录",
          (system_tmp / "wechat-article-cache").is_dir()
          and any((system_tmp / "wechat-article-cache").iterdir()))


def test_batch_circuit_breaker(module, tmp_dir: Path):
    print("\n[17] 批量限流熔断")
    limited = (
        "<html><body><div class='mesg-block'>"
        "<p>未知错误，请稍后再试</p></div></body></html>"
    )
    calls = []

    def fake_http_get(url, ua, *args, **kwargs):
        calls.append(url)
        return limited

    urls = [
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=1&idx=1&sn=CIRCUIT1",
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=2&idx=1&sn=CIRCUIT2",
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=3&idx=1&sn=CIRCUIT3",
    ]
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with patch_attr(module, "http_get", fake_http_get), \
            contextlib.redirect_stdout(out_buf), \
            contextlib.redirect_stderr(err_buf):
        rc = module.main(
            urls + ["--json", "--no-cache", "--delay", "0",
                    "--out", str(tmp_dir / "circuit-out")]
        )
    payload = json.loads(out_buf.getvalue())
    check("限流触发后只请求第一篇文章", len(calls) == 1)
    check("首篇失败带 error_code=rate_limited",
          payload[0].get("error_code") == "rate_limited")
    check("后续链接熔断为 circuit_open 且不再请求",
          [item.get("error_code") for item in payload[1:]]
          == ["circuit_open", "circuit_open"])
    check("熔断结果带清晰解释和 hint",
          all(item.get("error") and item.get("hint") for item in payload[1:]))
    check("批量熔断返回非零退出码", rc == 1)


def test_batch_collisions(module, tmp_dir: Path):
    print("\n[18] 批量重名文件避让")
    fixture_html = FIXTURE.read_text(encoding="utf-8")
    urls = [
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=11&idx=1&sn=DUP1",
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=12&idx=1&sn=DUP2",
    ]
    out_dir = tmp_dir / "dup-out"
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with patch_attr(module, "fetch_html",
                    lambda *a, **k: (fixture_html, "fake", [])), \
            contextlib.redirect_stdout(out_buf), \
            contextlib.redirect_stderr(err_buf):
        rc = module.main(
            urls + ["--json", "--no-cache", "--delay", "0", "--out", str(out_dir)]
        )
    payload = json.loads(out_buf.getvalue())
    check("批量同标题文章均成功",
          rc == 0 and isinstance(payload, list) and all(item["ok"] for item in payload))
    paths = [Path(item["output"]).resolve() for item in payload]
    check("批量重名生成两个不同文件",
          len(set(paths)) == 2 and all(path.exists() for path in paths))

    base_stem = module.output_stem(
        module.extract_metadata(fixture_html, urls[0]), make_args(module, urls=urls)
    )
    expected_second = base_stem + "-" + module.cache_key(urls[1])[:6]
    check("第二篇重名文件附加 cache_key 后缀",
          paths[0].stem == base_stem and paths[1].stem == expected_second)

    used = set()
    s1 = module.unique_output_stem("dup", urls[0], used)
    s2 = module.unique_output_stem("dup", urls[0], used)
    s3 = module.unique_output_stem("dup", urls[0], used)
    check("相同缓存键再次冲突时追加计数器",
          s1 == "dup" and s2 != s1 and s3 != s2 and s3.endswith("-2"))


def test_batch_pacing(module, tmp_dir: Path):
    print("\n[19] 批量抓取间隔")
    fixture_html = FIXTURE.read_text(encoding="utf-8")
    urls = [
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=21&idx=1&sn=PACE1",
        "https://mp.weixin.qq.com/s?__biz=AAA&mid=22&idx=1&sn=PACE2",
    ]
    fetch_calls = []
    sleeps = []

    def fake_fetch(*args, **kwargs):
        fetch_calls.append(1)
        return fixture_html, "fake", []

    cache_dir = tmp_dir / "pace-cache"
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with patch_attr(module, "fetch_html", fake_fetch), \
            patch_attr(module.time, "sleep",
                       lambda seconds: sleeps.append(seconds)), \
            patch_attr(module.random, "uniform", lambda a, b: 1.0), \
            contextlib.redirect_stdout(out_buf), \
            contextlib.redirect_stderr(err_buf):
        rc = module.main(
            urls + ["--json", "--cache-dir", str(cache_dir),
                    "--delay", "1.5", "--out", str(tmp_dir / "pace-out1")]
        )
    check("批量连续网络请求间按 --delay 休眠",
          rc == 0 and sleeps == [1.5])

    sleeps.clear()
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with patch_attr(module, "fetch_html", fake_fetch), \
            patch_attr(module.time, "sleep",
                       lambda seconds: sleeps.append(seconds)), \
            patch_attr(module.random, "uniform", lambda a, b: 1.0), \
            contextlib.redirect_stdout(out_buf), \
            contextlib.redirect_stderr(err_buf):
        rc = module.main(
            urls + ["--json", "--cache-dir", str(cache_dir),
                    "--delay", "1.5", "--out", str(tmp_dir / "pace-out2")]
        )
    check("批量命中本地缓存时不等待",
          rc == 0 and sleeps == [] and len(fetch_calls) == 2)


def test_network():
    print("\n[20] 联网冒烟测试（真实公众号文章）")
    if not SAMPLE_URL:
        print("  ⚠ 跳过：未设置 WECHAT_TEST_URL 环境变量（--network 需要真实文章链接）")
        return
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), SAMPLE_URL, "--stdout", "--refresh"],
        capture_output=True, text=True, timeout=180,
    )
    if proc.returncode != 0:
        if "限流" in proc.stderr:
            # 限流是外部状态，不该让测试变红；但要明确说出来
            print("  ⚠ 跳过：微信侧正在限流，请稍后重跑联网测试")
            return
        check("真实文章抓取成功", False, proc.stderr.strip()[:200])
        return
    check("真实文章抓取成功", True)
    check("抓到了正文", "企业 AI" in proc.stdout)
    check("带上了元数据", "publish_time:" in proc.stdout)


def main():
    print(f"夹具：{FIXTURE}")
    markdown = render_fixture()
    module = load_module()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        for name in ("cache", "http", "atomic", "stem", "jina", "cli",
                     "batch", "batch-dup", "pace"):
            (tmp_path / name).mkdir(parents=True, exist_ok=True)
        test_markdown_conversion(markdown)
        test_metadata(markdown)
        test_detectors(module)
        test_slugify(module)
        test_cache_key(module)
        test_cache_roundtrip(module, tmp_path / "cache")
        test_cli_errors()
        test_security_urls(module)
        test_http_hardening(module, tmp_path / "http")
        test_atomic_and_cache_hygiene(module, tmp_path / "atomic")
        test_output_stem_and_path(module, tmp_path / "stem")
        test_renderer_regressions(module, markdown)
        test_timezone_determinism(module)
        test_false_positive_markers(module)
        test_fallback_jina_opt_in(module, tmp_path / "jina")
        test_cli_fixes(module, tmp_path / "cli")
        test_batch_circuit_breaker(module, tmp_path / "batch")
        test_batch_collisions(module, tmp_path / "batch-dup")
        test_batch_pacing(module, tmp_path / "pace")
    if "--network" in sys.argv:
        test_network()

    print(f"\n{'=' * 50}")
    if FAILURES:
        print(f"失败 {len(FAILURES)}/{CHECKS[0]} 项：")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print(f"全部通过（{CHECKS[0]} 项检查）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
