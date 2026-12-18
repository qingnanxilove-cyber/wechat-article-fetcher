#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取并转换微信公众号（mp.weixin.qq.com）文章，输出 Markdown。

工作方式
--------
脚本使用常见的微信/浏览器 User-Agent 档案，以克制的请求节奏访问
`mp.weixin.qq.com` 文章页，并抽取 `#js_content` 正文容器转换为 Markdown。
微信对非客户端请求可能返回验证码/环境验证页或临时限流页；遇到这类情况
脚本会尊重平台验证流程并安全停止（换用有限 UA 档案后仍失败就退出），
不会绕过、破解或自动求解验证码。它只做正常公开页面抓取，不保证每次成功。

默认只抓取微信官方域名；正文图片下载前会校验 URL 并解析 DNS，拒绝内网、
回环、链路本地等不安全地址。第三方文本代理（r.jina.ai）默认关闭，仅在显式
传入 `--fallback-jina` 且正文容器为空时才会使用。

用法
----
    python3 fetch_wechat_article.py <url> [<url> ...] [选项]

常用选项：
    --out DIR            输出目录（默认 ./wechat_articles）
    --stdout             把 Markdown 打到标准输出，不写文件
    --json               打印机器可读的摘要（含生成的文件路径）
    --download-images    把正文图片下载到同名 .assets 目录并改写为相对路径
    --from-html FILE     跳过抓取，直接解析本地保存的 HTML（离线调试用）
    --dump-html FILE     把抓到的原始 HTML 存下来，便于排查结构变化
    --fallback-jina      正文容器为空时显式启用第三方文本代理兜底（默认关闭）
    --delay SECONDS      批量抓取的基础间隔秒数（默认 2.5）
    --no-cache           禁用缓存读写
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html as html_mod
import ipaddress
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zlib
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

VERSION = "2.0.0"

MAX_HTML_BYTES = 10 * 1024 * 1024
MAX_IMAGE_BYTES = 25 * 1024 * 1024
WECHAT_TZ = timezone(timedelta(hours=8))

# UA 档案：使用常见的微信/浏览器 User-Agent。顺序只是尝试优先级，
# 微信的拦截判定是概率性的，单个档案也可能偶发命中验证页；命中后按有限次数尝试。
UA_PROFILES = [
    {
        "name": "wechat-iphone",
        "ua": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
            "MicroMessenger/8.0.49(0x1800312b) NetType/WIFI Language/zh_CN"
        ),
    },
    {
        "name": "wechat-android",
        "ua": (
            "Mozilla/5.0 (Linux; Android 14; PJD110 Build/UKQ1.230924.001; wv) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/122.0.0.0 "
            "Mobile Safari/537.36 MMWEBID/1234 MicroMessenger/8.0.49.2600(0x2800313D) "
            "WeChat/arm64 Weixin NetType/WIFI Language/zh_CN ABI/arm64"
        ),
    },
    {
        "name": "wechat-windows",
        "ua": (
            "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36 MicroMessenger/7.0.20.1781(0x6700143B) "
            "WindowsWechat(0x63090b19) XWEB/11563"
        ),
    },
    {
        "name": "wechat-mac",
        "ua": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) MicroMessenger/3.8.9(0x13080910) MacWechat/3.8.9"
        ),
    },
    {
        "name": "desktop-chrome",
        "ua": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
    },
]

# 命中任意一条 => 拿到的是验证码拦截页而不是文章
CAPTCHA_MARKERS = (
    "wappoc_appmsgcaptcha",
    "环境异常",
    "完成验证后即可继续访问",
    "poc_token",
)

# 命中任意一条 => 微信侧临时限流。此时继续换 UA 重试只会加深封锁，必须立刻停手。
RATE_LIMIT_MARKERS = (
    "未知错误，请稍后再试",
    "系统繁忙",
    "操作过于频繁",
    "访问过于频繁",
)

# 命中任意一条 => 文章本身不可读，直接给出人话解释，不用再换 UA 重试
FATAL_MARKERS = (
    ("该内容已被发布者删除", "文章已被发布者删除"),
    ("此内容因违规无法查看", "文章因违规被平台屏蔽，无法查看"),
    ("此内容发送失败无法查看", "内容发送失败，无法查看"),
    ("该内容已被发布者删除或无法查看", "文章已被删除或无法查看"),
    ("该公众号已迁移", "该公众号已迁移，链接需更新"),
    ("账号已迁移", "账号已迁移，链接需更新"),
    ("此账号已自主注销", "该公众号已自主注销"),
    ("无法查看该内容", "无法查看该内容（可能已被删除或设为私密）"),
    ("参数错误", "链接参数错误（通常是链接被截断或已失效）"),
    ("请在微信客户端打开链接", "需要在微信客户端内打开该链接"),
    ("此内容需在微信客户端打开", "需要在微信客户端内打开该链接"),
    ("该内容涉及侵权", "内容涉及侵权，已被屏蔽"),
)

# 这些标签是微信编辑器/组件的包装，对正文语义没有贡献，直接当透明处理
INLINE_TAGS = {
    "span", "a", "strong", "b", "em", "i", "u", "font", "label", "sub", "sup",
    "mark", "small", "big", "del", "s", "ins", "abbr", "cite", "q", "time",
    "tt", "var", "kbd", "samp", "ruby", "rt", "rp", "bdi", "bdo", "dfn",
    "strike", "center", "nobr", "wbr",
}

# 块级容器：会进入帧栈，闭合时决定是否断段
BLOCK_TAGS = {
    "p", "div", "section", "article", "aside", "header", "footer", "main",
    "nav", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote",
    "pre", "figure", "figcaption", "dl", "dt", "dd", "fieldset", "form",
    "address", "details", "summary", "hr", "table", "thead", "tbody", "tfoot",
    "tr", "td", "th", "caption", "colgroup",
}

# 透明的块级容器：内部有块级子元素时不该额外产生空行；
# 只有当它们"直接"装着文本（没有嵌套块）时才按一个段落处理。
TRANSPARENT_BLOCKS = {
    "div", "section", "article", "aside", "header", "footer", "main", "nav",
    "ul", "ol", "figure", "dl", "fieldset", "form", "details", "table",
    "thead", "tbody", "tfoot", "tr", "colgroup",
}

# 有语义前缀的块级元素
BLOCK_PREFIX = {
    "h1": "# ", "h2": "## ", "h3": "### ", "h4": "#### ",
    "h5": "##### ", "h6": "###### ",
    "li": "- ", "blockquote": "> ", "dd": "  ", "dt": "**",
}

# 闭标签时无条件断段（只要缓冲区有内容）
FORCED_BLOCK = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre",
    "figcaption", "dt", "dd", "caption", "summary", "address",
}

SKIP_TAGS = {"script", "style", "noscript", "template"}

# 微信的富媒体组件，正文里用一行提示代替
MEDIA_COMPONENT_TAGS = {
    "mpvoice": "语音",
    "mp-common-videosnippet": "视频",
    "mp-common-mpaudioplay": "音频",
    "mp-common-mpaudioplay-item": "音频",
    "mpcpc": "小程序卡片",
    "qqmusic": "音乐",
    "mp-common-product": "商品卡片",
    "mp-common-profile": "公众号名片",
    "mpcps": "视频号卡片",
}

DEFAULT_REFERER = "https://mp.weixin.qq.com/"
JINA_PREFIX = "https://r.jina.ai/"
ALLOWED_ARTICLE_HOST = "mp.weixin.qq.com"
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


class FetchError(RuntimeError):
    """抓取阶段的错误，带结构化 error_code 供上层按原因分流。"""

    def __init__(self, message, code="fetch_error"):
        super().__init__(message)
        self.error_code = code
        self.code = code


# --------------------------------------------------------------------------
# URL 安全校验
# --------------------------------------------------------------------------

def _has_control_chars(value: str) -> bool:
    return bool(_CTRL_CHARS_RE.search(value))


def _is_public_ip(ip) -> bool:
    """判断 IP 是否为公网可路由地址，排除内网/回环/链路本地/组播/保留/未指定。"""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_public_ip(ip.ipv4_mapped)
    if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified):
        return False
    if isinstance(ip, ipaddress.IPv6Address) and getattr(ip, "is_site_local", False):
        return False
    return bool(ip.is_global)


def validate_article_url(url: str) -> str:
    """校验文章 URL：只允许 http/https 且主机必须是 mp.weixin.qq.com。"""
    if not isinstance(url, str) or not url:
        raise FetchError("URL 为空或格式无效", code="invalid_url")
    if _has_control_chars(url):
        raise FetchError("URL 含有控制字符，已拒绝", code="invalid_url")
    if url.startswith("-") or url.lstrip().startswith("-"):
        raise FetchError("URL 不能以 '-' 开头（防止命令行参数注入）", code="invalid_url")
    if any(ch.isspace() for ch in url):
        raise FetchError("URL 中不能包含空白字符", code="invalid_url")
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise FetchError(f"URL 格式无效：{exc}", code="invalid_url") from exc
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise FetchError(f"只支持 http/https 链接，收到：{scheme or '无协议'}", code="invalid_url")
    if parsed.username or parsed.password:
        raise FetchError("URL 不允许包含认证信息", code="invalid_url")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host != ALLOWED_ARTICLE_HOST:
        raise FetchError(
            f"只支持 {ALLOWED_ARTICLE_HOST} 域名，收到：{host or '无主机'}",
            code="invalid_url",
        )
    return url


def is_safe_http_url(url: str, resolve_dns: bool = False) -> bool:
    """判断 URL 是否可安全用于 HTTP 下载（SSRF/LFI 防护）。

    仅允许 http/https；拒绝控制字符、以 '-' 开头的字符串、localhost、
    *.local / *.internal 以及任何私有/回环/链路本地/组播/保留/未指定 IP。
    resolve_dns=True 时会解析域名并确认每一个解析结果都是公网 IP。
    """
    if not isinstance(url, str) or not url:
        return False
    if _has_control_chars(url):
        return False
    if url.startswith("-") or url.lstrip().startswith("-"):
        return False
    if any(ch.isspace() for ch in url):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return False
    if (host == "local" or host == "internal"
            or host.endswith(".local") or host.endswith(".internal")):
        return False

    literal_ip = None
    try:
        literal_ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal_ip = None
    if literal_ip is not None and not _is_public_ip(literal_ip):
        return False
    if literal_ip is None and re.fullmatch(
            r"(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+))*", host, re.I):
        # 拒绝 127.1 / 2130706433 之类的非标准数字主机写法
        return False

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None)
        except Exception:  # noqa: BLE001 - 解析失败按不安全处理
            return False
        if not infos:
            return False
        for info in infos:
            sockaddr = info[4]
            address = sockaddr[0] if sockaddr else ""
            try:
                resolved_ip = ipaddress.ip_address(str(address).split("%", 1)[0])
            except ValueError:
                return False
            if not _is_public_ip(resolved_ip):
                return False
    return True


class SafeRedirectHandler(HTTPRedirectHandler):
    """urllib 重定向处理器：每次重定向前重新校验目标 URL。"""

    def __init__(self, resolve_dns: bool = False):
        super().__init__()
        self.resolve_dns = resolve_dns

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_safe_http_url(newurl, resolve_dns=self.resolve_dns):
            raise FetchError(f"拒绝重定向到不安全地址：{newurl}", code="invalid_url")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_safe_opener(resolve_dns: bool = False):
    return build_opener(SafeRedirectHandler(resolve_dns=resolve_dns))


# --------------------------------------------------------------------------
# HTTP 抓取
# --------------------------------------------------------------------------

def _curl_path():
    return shutil.which("curl")


def _curl_safety_args(max_bytes: int):
    return [
        "--proto", "=http,https",
        "--proto-redir", "=http,https",
        "--max-redirs", "5",
        "--max-filesize", str(max_bytes),
    ]


def _looks_like_html_bytes(data: bytes) -> bool:
    head = data[:1024].lstrip().lower()
    return head.startswith(b"<html") or head.startswith(b"<!doctype")


def http_get(url: str, ua: str, timeout: int = 30, referer: str = DEFAULT_REFERER,
             max_bytes: int = MAX_HTML_BYTES) -> str:
    """发一次 GET 请求并返回 HTML 文本。优先用 curl，失败时退回 urllib。"""
    if not is_safe_http_url(url):
        raise FetchError("请求地址不安全或协议不受支持，已拒绝", code="invalid_url")

    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": referer,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    curl = _curl_path()
    last_error = None
    if curl:
        cmd = [curl, "-sS", "-L", "--compressed", "--max-time", str(timeout)]
        cmd += _curl_safety_args(max_bytes)
        for key, value in headers.items():
            cmd += ["-H", f"{key}: {value}"]
        cmd += ["-w", "\n%{http_code}", "--", url]
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode == 0:
            raw_output = proc.stdout
            marker = raw_output.rfind(b"\n")
            status = None
            if marker != -1:
                status_text = raw_output[marker + 1:].strip()
                if re.fullmatch(rb"\d{3}", status_text):
                    body_bytes = raw_output[:marker]
                    status = int(status_text)
                else:
                    body_bytes = raw_output
            else:
                body_bytes = raw_output
            if status is not None and status >= 400:
                raise FetchError(f"请求失败：HTTP {status}", code="network_error")
            if len(body_bytes) > max_bytes:
                raise FetchError("响应超过大小限制", code="network_error")
            if not body_bytes.strip():
                raise FetchError("请求失败：响应为空", code="network_error")
            return body_bytes.decode("utf-8", "replace")
        err = proc.stderr.decode("utf-8", "replace").strip() or f"curl 退出码 {proc.returncode}"
        last_error = err
    else:
        last_error = "未找到 curl"

    try:
        request = Request(url, headers={**headers, "Accept-Encoding": "gzip, deflate"})
        opener = _build_safe_opener()
        with opener.open(request, timeout=timeout) as response:
            status = getattr(response, "status", None)
            if status is None:
                try:
                    status = response.getcode()
                except Exception:  # noqa: BLE001
                    status = None
            if status is not None and status >= 400:
                raise FetchError(f"请求失败：HTTP {status}", code="network_error")
            encoding = (response.headers.get("Content-Encoding") or "").lower()
            raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise FetchError("响应超过大小限制", code="network_error")
        if encoding == "gzip":
            raw = gzip.decompress(raw)
        elif encoding == "deflate":
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
        if len(raw) > max_bytes:
            raise FetchError("响应超过大小限制", code="network_error")
        if not raw.strip():
            raise FetchError("请求失败：响应为空", code="network_error")
        return raw.decode("utf-8", "replace")
    except FetchError:
        raise
    except HTTPError as exc:
        raise FetchError(
            f"请求失败：{last_error}；urllib 也失败：HTTP {exc.code}",
            code="network_error",
        ) from exc
    except Exception as exc:  # noqa: BLE001 - 统一转成 FetchError 便于上层处理
        raise FetchError(
            f"请求失败：{last_error}；urllib 也失败：{exc}",
            code="network_error",
        ) from exc


def looks_like_article(text: str) -> bool:
    return bool(re.search(r'<div\b[^>]*\bid=["\']js_content["\']', text, re.I))


def looks_like_captcha(text: str) -> bool:
    if looks_like_article(text):
        return False
    return any(marker in text for marker in CAPTCHA_MARKERS)


def rate_limited(text: str) -> bool:
    """微信的软限流页只有一行为"未知错误，请稍后再试"，且没有任何正文容器。"""
    if looks_like_article(text):
        return False
    return any(marker in text for marker in RATE_LIMIT_MARKERS)


def fatal_reason(text: str):
    """返回文章不可读的原因；可读时返回 None。"""
    if looks_like_article(text):
        return None
    for marker, reason in FATAL_MARKERS:
        if marker in text:
            return reason
    return None


def fetch_html(url: str, timeout: int = 30, max_profiles: int = 2, verbose: bool = False):
    """按 UA 档案依次尝试，返回 (html, 使用的档案名, 尝试记录)。

    只有"验证码拦截"才值得换下一个 UA；一旦出现限流页就立刻停手——
    换 UA 重试只会让封锁时间更长。脚本不会绕过或自动求解验证码，
    验证失败时安全停止并给出明确错误码。

    max_profiles 限制最多用几个 UA 档案。默认只用前 2 个（iPhone / Android 微信），
    因为这俩覆盖绝大多数情况，把请求数压到最低才不容易触发限流。
    """
    attempts = []
    saw_captcha = False
    saw_non_article = False
    last_network_error = None
    profiles = UA_PROFILES[:max(1, max_profiles)]
    for index, profile in enumerate(profiles):
        try:
            text = http_get(url, profile["ua"], timeout=timeout)
        except FetchError as exc:
            if exc.error_code == "invalid_url":
                raise
            last_network_error = exc
            attempts.append(f"{profile['name']} 网络错误：{exc}")
            if verbose:
                print(f"  · {attempts[-1]}", file=sys.stderr)
            continue

        # 合法文章优先判定：正文里讨论「环境异常」「参数错误」等词不应被误杀
        if looks_like_article(text):
            return text, profile["name"], attempts

        if rate_limited(text):
            raise FetchError(
                "微信侧临时限流（返回「未知错误，请稍后再试」页）。"
                "通常等几分钟到几十分钟自行恢复，连续重试只会延长封锁。",
                code="rate_limited",
            )

        reason = fatal_reason(text)
        if reason:
            raise FetchError(reason, code="article_unavailable")

        if looks_like_captcha(text):
            saw_captcha = True
            attempts.append(f"{profile['name']} 被验证码拦截")
        else:
            saw_non_article = True
            attempts.append(f"{profile['name']} 未找到正文容器")
        if verbose:
            print(f"  · {attempts[-1]}", file=sys.stderr)
        if index < len(profiles) - 1:
            # 被拦后稍微等一下再换 UA，避免把请求打得太密
            time.sleep(1.5 + index * 0.8)

    if saw_captcha:
        raise FetchError(
            "所有尝试过的微信 UA 档案都没能拿到正文（被验证码/环境验证拦截）。"
            "脚本会尊重微信的验证流程并停止请求，不会绕过或自动求解验证码。",
            code="captcha_blocked",
        )
    if last_network_error is not None and not saw_non_article:
        raise FetchError(f"请求失败：{last_network_error}", code="network_error") from last_network_error
    if saw_non_article:
        raise FetchError(
            "未能找到正文容器（可能是纯图片 / 视频 / 分享类消息，或页面结构有变化）。",
            code="article_unavailable",
        )
    raise FetchError(
        "所有尝试过的微信 UA 档案都没能拿到正文" + (f"（{len(attempts)} 次尝试）" if attempts else ""),
        code="article_unavailable",
    )


def fetch_via_jina(url: str, timeout: int = 45):
    """显式开启 --fallback-jina 时的第三方文本代理兜底。返回 Markdown 文本。"""
    try:
        text = http_get(JINA_PREFIX + url, UA_PROFILES[-1]["ua"], timeout=timeout)
    except FetchError:
        return None
    if looks_like_captcha(text) or rate_limited(text):
        return None
    return text


# --------------------------------------------------------------------------
# 本地缓存
# --------------------------------------------------------------------------
# 微信对同一来源的频繁请求会临时限流，而同一篇文章经常被反复引用。
# 所以抓到成功结果后就落盘缓存，默认 24 小时内命中缓存不再发请求。

# 只用于计算缓存键：这些参数决定"是哪篇文章"，其余（scene/srcid/mpshare/chksm…）都是来源追踪参数
IDENTITY_PARAMS = ("__biz", "mid", "idx", "sn")


def atomic_write_text(path: Path, content: str):
    """先写同目录临时文件再原子替换，避免中途失败留下半个文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(content)
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def resolve_cache_dir(args) -> Path:
    """确定缓存目录：--stdout 且未显式指定时放进系统临时目录，避免污染工作区。"""
    explicit = getattr(args, "cache_dir", None)
    if explicit:
        return Path(explicit)
    if getattr(args, "stdout", False):
        return Path(tempfile.gettempdir()) / "wechat-article-cache"
    return Path(getattr(args, "out", "wechat_articles")) / ".wechat-cache"


def cache_key(url: str) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    parts = [parsed.netloc + parsed.path]
    identity = [(name, query[name][0]) for name in IDENTITY_PARAMS if query.get(name)]
    if identity:
        parts.append("&".join(f"{name}={value}" for name, value in identity))
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:20]
    return digest


def read_cache(cache_dir: Path, url: str, ttl_hours: float):
    if ttl_hours <= 0:
        return None
    path = cache_dir / f"{cache_key(url)}.html"
    try:
        info = path.stat()
    except OSError:
        return None
    if ttl_hours and (time.time() - info.st_mtime) > ttl_hours * 3600:
        return None
    try:
        html = path.read_text(encoding="utf-8")
    except OSError:
        return None
    # 缓存里绝不该出现拦截页；万一有就当没有
    if looks_like_captcha(html) or not looks_like_article(html):
        return None
    return html


def write_cache(cache_dir: Path, url: str, html: str):
    if looks_like_captcha(html) or not looks_like_article(html):
        return
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(cache_dir / f"{cache_key(url)}.html", html)
    except OSError:
        pass


# --------------------------------------------------------------------------
# HTML -> 标记流
# --------------------------------------------------------------------------

class ContentTokenStream(HTMLParser):
    """把 #js_content 容器内的内容抽成扁平的标记流（先不做语义转换）。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = None          # None=还没进入容器；整数=当前 div 嵌套深度
        self.done = False
        self.tokens = []

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        attrs = {k.lower(): (v if v is not None else "") for k, v in attrs}
        if self.depth is None:
            if tag == "div" and attrs.get("id") == "js_content":
                self.depth = 1
            return
        if tag == "div":
            self.depth += 1
        self.tokens.append(("start", tag, attrs))

    def handle_endtag(self, tag):
        if self.done or self.depth is None:
            return
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self.done = True
                return
        self.tokens.append(("end", tag, {}))

    def handle_data(self, data):
        if self.done or self.depth is None:
            return
        if data:
            self.tokens.append(("data", None, data))

    def handle_comment(self, data):
        return


def extract_tokens(html: str):
    stream = ContentTokenStream()
    stream.feed(html)
    stream.close()
    return stream.tokens


# --------------------------------------------------------------------------
# 标记流 -> Markdown
# --------------------------------------------------------------------------

def escape_md_url(url: str) -> str:
    """转义 Markdown 链接/图片目标里的空格和右括号。"""
    url = re.sub(r"\s", "%20", url)
    return url.replace(")", "%29")


class MarkdownRenderer:
    def __init__(self, image_hook=None):
        self.blocks = []          # 已完成的块
        self.pending = []         # 当前行内缓冲
        self.stack = []           # 帧栈：[{'tag','direct','prefix'}]
        self.root_direct = False
        self.in_pre = False
        self.pre_buf = []
        self.pre_lang = ""
        self.skip_depth = 0
        self.table_stack = []     # [{'rows': [[cell,...],...], 'current': [cell,...]|None}]
        self.image_hook = image_hook  # 传入 url 返回替换后的 url（用于下载图片）

    # -- 行内缓冲 --------------------------------------------------------
    def emit(self, text: str):
        if not text:
            return
        self.pending.append(text)
        if self.stack:
            self.stack[-1]["direct"] = True
        else:
            self.root_direct = True

    def text(self) -> str:
        return "".join(self.pending).strip()

    def take_text(self) -> str:
        value = self.text()
        self.pending = []
        if self.stack:
            self.stack[-1]["direct"] = False
        else:
            self.root_direct = False
        return value

    # -- 块输出 ----------------------------------------------------------
    def flush(self, prefix=None):
        value = self.take_text()
        if not value:
            return
        if prefix is None:
            prefix = ""
            # 闭合的帧已经出栈，所以优先用调用方传进来的前缀；这里只兜底找仍在栈上的
            for frame in reversed(self.stack):
                if frame["prefix"]:
                    prefix = frame["prefix"]
                    break
        if prefix == "**":
            prefix = ""
            value = f"**{value}**"
        if prefix:
            # 多行内容每一行都要带前缀，否则引用块/列表会断
            joined = "\n".join(
                prefix + line if line.strip() else prefix.rstrip()
                for line in value.split("\n")
            )
        else:
            joined = value
        joined = joined.rstrip()
        if not joined:
            return
        # 连续的列表项 / 引用行应该合成一个块，否则 Markdown 会渲染成
        # 中间带空行的松散列表，或者被拆成两个独立引用
        if self.blocks and self.mergeable(self.blocks[-1], joined):
            self.blocks[-1] = self.blocks[-1] + "\n" + joined
        else:
            self.blocks.append(joined)

    @staticmethod
    def mergeable(previous: str, current: str) -> bool:
        if not previous or not current:
            return False
        if previous.startswith("> ") and current.startswith("> "):
            return True
        # 只有同一种列表才合并：无序列表和有序列表混在一起会渲染错
        unordered = re.compile(r"^[-*+]\s")
        ordered = re.compile(r"^\d+[.)]\s")
        return bool(
            (unordered.match(previous) and unordered.match(current))
            or (ordered.match(previous) and ordered.match(current))
        )

    def flush_root(self):
        if self.root_direct:
            self.flush()

    # -- 表格单元格辅助 --------------------------------------------------
    def _in_table_cell(self) -> bool:
        return any(frame.get("tag") in ("td", "th") for frame in self.stack)

    def _cell_break(self):
        if "".join(self.pending).strip():
            if not self.pending or not self.pending[-1].endswith("\n"):
                self.pending.append("\n")

    # -- 代码块语言提示 --------------------------------------------------
    @staticmethod
    def _lang_from_attrs(attrs) -> str:
        if not attrs:
            return ""
        data_lang = (attrs.get("data-lang") or "").strip()
        if data_lang:
            return data_lang.split()[0]
        for cls in (attrs.get("class") or "").split():
            match = re.match(r"^(?:language-|lang-)(.+)$", cls, re.I)
            if match:
                return match.group(1)
        return ""

    # -- 行内强调/代码帧 -------------------------------------------------
    def _push_inline(self, kind: str, marker: str):
        self.stack.append({
            "tag": "__inline",
            "kind": kind,
            "marker": marker,
            "start": len(self.pending),
            "direct": False,
            "prefix": "",
            "counter": 0,
        })

    def _close_inline(self, kind: str):
        frame = None
        for index in range(len(self.stack) - 1, -1, -1):
            candidate = self.stack[index]
            if candidate.get("tag") == "__inline" and candidate.get("kind") == kind:
                frame = self.stack.pop(index)
                break
        if frame is None:
            return
        start = frame["start"]
        raw = "".join(self.pending[start:])
        del self.pending[start:]
        stripped = raw.strip()
        if not stripped:
            output = raw
        else:
            leading_len = len(raw) - len(raw.lstrip())
            leading = raw[:leading_len]
            trailing_len = len(raw) - len(raw.rstrip())
            trailing = raw[len(raw) - trailing_len:] if trailing_len else ""
            if kind == "code":
                longest = max((len(m.group(0)) for m in re.finditer(r"`+", stripped)), default=0)
                marker = "`" * max(1, longest + 1)
            else:
                marker = frame["marker"]
            output = leading + marker + stripped + marker + trailing
        if output:
            self.pending.append(output)
            if self.stack:
                self.stack[-1]["direct"] = True
            else:
                self.root_direct = True

    # -- 供解析循环调用 --------------------------------------------------
    def start(self, tag, attrs):
        if tag in SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return

        if self.in_pre:
            if tag == "br":
                self.pre_buf.append("\n")
            elif tag in ("pre", "code"):
                lang = self._lang_from_attrs(attrs)
                if lang and not self.pre_lang:
                    self.pre_lang = lang
            return

        if tag == "br":
            # 微信里的 <br> 是硬换行；用 Markdown 的两个空格 + 换行保留语义。
            # 先把缓冲里已有的尾部空格去掉，否则会凑成 3 个空格被当成行尾空白清掉。
            if self.pending:
                self.pending[-1] = self.pending[-1].rstrip(" \t")
            self.emit("  \n")
            return

        if tag == "hr":
            self.flush()
            self.blocks.append("---")
            return

        if tag in ("img", "image"):
            self.handle_image(attrs)
            return

        if tag in MEDIA_COMPONENT_TAGS:
            self.flush()
            label = MEDIA_COMPONENT_TAGS[tag]
            name = attrs.get("name") or attrs.get("data-title") or ""
            self.blocks.append(f"> 〔{label}{'：' + name if name else ''}〕")
            return

        if tag == "iframe":
            src = attrs.get("data-src") or attrs.get("src") or ""
            self.flush()
            if src.startswith("http"):
                self.blocks.append(f"> 〔内嵌内容：{src}〕")
            return

        if tag == "source" or tag == "track":
            return

        if tag in ("td", "th"):
            if self.table_stack and self.table_stack[-1].get("current") is None:
                self.table_stack[-1]["current"] = []
            self.stack.append({"tag": tag, "direct": False, "prefix": "", "counter": 0})
            return

        if tag == "code":
            self._push_inline("code", "`")
            return

        if tag == "pre":
            self.flush()
            self.in_pre = True
            self.pre_buf = []
            self.pre_lang = self._lang_from_attrs(attrs)
            return

        if tag in ("strong", "b"):
            self._push_inline("strong", "**")
            return
        if tag in ("em", "i"):
            self._push_inline("em", "*")
            return
        if tag in ("del", "s", "strike"):
            self._push_inline("del", "~~")
            return

        if tag == "a":
            href = (attrs.get("href") or "").strip()
            if href.startswith("http") and "mp.weixin.qq.com/mp/redirect" not in href:
                # 记下缓冲位置：闭合时只取 <a> 内部的文本当链接文字，
                # 否则会把链接前面已经写好的正文一起吃掉
                self.stack.append({"tag": "__link", "direct": False, "prefix": "",
                                   "href": href, "start": len(self.pending),
                                   "counter": 0})
            return

        if tag in BLOCK_TAGS:
            if not self.stack and self.pending:
                # 游离在块级元素外的裸文本要先收尾，否则会被粘进下一个块
                self.flush()
            if tag == "table":
                self.table_stack.append({"rows": [], "current": None})
            if tag == "li":
                # 有序列表要保留编号，否则"第一步/第二步"这类语义会丢失
                prefix = "- "
                for frame in reversed(self.stack):
                    if frame["tag"] == "ol":
                        frame["counter"] += 1
                        prefix = f"{frame['counter']}. "
                        break
                    if frame["tag"] == "ul":
                        break
            else:
                prefix = BLOCK_PREFIX.get(tag, "")
            self.stack.append({
                "tag": tag,
                "direct": False,
                "prefix": prefix,
                "counter": 0,
            })
            return

        # 其余未知标签（含 INLINE_TAGS）按透明处理

    def end(self, tag, attrs=None):
        if tag in SKIP_TAGS:
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth:
            return

        if self.in_pre:
            if tag == "pre":
                self.in_pre = False
                code = "".join(self.pre_buf).strip("\n")
                lang = self.pre_lang
                self.pre_buf = []
                self.pre_lang = ""
                if code.strip():
                    longest = max(
                        (len(m.group(0)) for m in re.finditer(r"`+", code)),
                        default=0,
                    )
                    fence = "`" * max(3, longest + 1)
                    self.blocks.append(fence + lang + "\n" + code + "\n" + fence)
            return

        if tag == "code":
            self._close_inline("code")
            return
        if tag in ("strong", "b"):
            self._close_inline("strong")
            return
        if tag in ("em", "i"):
            self._close_inline("em")
            return
        if tag in ("del", "s", "strike"):
            self._close_inline("del")
            return

        if tag == "a":
            frame = None
            for index in range(len(self.stack) - 1, -1, -1):
                if self.stack[index]["tag"] == "__link":
                    frame = self.stack.pop(index)
                    break
            if frame is not None:
                label = "".join(self.pending[frame["start"]:]).strip()
                del self.pending[frame["start"]:]
                self.pending.append(f"[{label or frame['href']}]({escape_md_url(frame['href'])})")
                if self.stack:
                    self.stack[-1]["direct"] = True
                else:
                    self.root_direct = True
            return

        if tag in ("td", "th"):
            cell = self.take_text()
            if self.stack and self.stack[-1]["tag"] in ("td", "th"):
                self.stack.pop()
            if self.table_stack and self.table_stack[-1].get("current") is not None:
                self.table_stack[-1]["current"].append(cell)
            return

        if tag == "tr":
            if self.table_stack:
                ctx = self.table_stack[-1]
                if ctx.get("current") is not None:
                    ctx["rows"].append(ctx["current"])
                    ctx["current"] = None
            if self.stack and self.stack[-1]["tag"] == "tr":
                self.stack.pop()
            return

        if tag == "table":
            if self.table_stack:
                ctx = self.table_stack.pop()
                if ctx.get("current") is not None:
                    ctx["rows"].append(ctx["current"])
                self.render_table(ctx["rows"])
            for index in range(len(self.stack) - 1, -1, -1):
                if self.stack[index]["tag"] == "table":
                    del self.stack[index:]
                    break
            return

        if tag in BLOCK_TAGS:
            frame = None
            for index in range(len(self.stack) - 1, -1, -1):
                if self.stack[index]["tag"] == tag:
                    frame = self.stack.pop(index)
                    break
            if frame is None:
                return
            in_cell = self._in_table_cell()
            if tag in FORCED_BLOCK:
                if in_cell:
                    self._cell_break()
                else:
                    self.flush(prefix=frame["prefix"] or None)
            elif frame["direct"]:
                # 透明的 div/section 直接装着文本时才当作一个段落
                if in_cell:
                    self._cell_break()
                else:
                    self.flush(prefix=frame["prefix"] or None)
            return

    def handle_image(self, attrs):
        src = (attrs.get("data-src") or attrs.get("src") or "").strip()
        if not src or src.startswith("data:"):
            return
        if src.startswith("//"):
            src = "https:" + src
        # 只接受 http/https 图片地址；file://、javascript: 等协议既不下载也不输出
        if not src.lower().startswith(("http://", "https://")):
            return
        if self.image_hook:
            src = self.image_hook(src)
        alt = (attrs.get("alt") or "").strip()
        self.emit(f"![{alt}]({escape_md_url(src)})")

    def render_table(self, rows):
        rows = [row for row in rows if any(cell.strip() for cell in row)]
        if not rows:
            return
        width = max(len(row) for row in rows)
        lines = []
        for index, row in enumerate(rows):
            cells = [self.escape_cell(cell) for cell in row] + [""] * (width - len(row))
            lines.append("| " + " | ".join(cells) + " |")
            if index == 0:
                lines.append("|" + "---|" * width)
        self.blocks.append("\n".join(lines))

    @staticmethod
    def escape_cell(cell: str) -> str:
        return re.sub(r"\s*\n+\s*", "<br>", cell.strip()).replace("|", "\\|")

    def data(self, text):
        if self.skip_depth:
            return
        if self.in_pre:
            self.pre_buf.append(text)
            return
        value = text.replace("\xa0", " ").replace("\u200b", "").replace("\ufeff", "")
        value = re.sub(r"[ \t\r\f\v]+", " ", value)
        if not value.strip():
            # 纯空白只保留单个空格，避免把相邻行内元素粘在一起
            if self.pending and not self.pending[-1].endswith((" ", "\n")):
                self.pending.append(" ")
            return
        self.emit(value)

    # -- 收尾 ------------------------------------------------------------
    def finish(self) -> str:
        self.flush_root()
        text = "\n\n".join(self.blocks)
        # 只清理 3 个以上空格的行尾空白：2 个空格是 Markdown 的硬换行标记，必须留下
        text = re.sub(r"[ \t]{3,}\n", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()


def render_markdown(tokens, image_hook=None) -> str:
    renderer = MarkdownRenderer(image_hook=image_hook)
    for kind, tag, payload in tokens:
        if kind == "start":
            renderer.start(tag, payload)
        elif kind == "end":
            renderer.end(tag)
        else:
            renderer.data(payload)
    return renderer.finish()


# --------------------------------------------------------------------------
# 元数据
# --------------------------------------------------------------------------

def decode_js_string(value: str) -> str:
    value = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), value)
    value = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), value)
    value = value.replace("\\/", "/").replace("\\'", "'").replace('\\"', '"')
    return html_mod.unescape(value).strip()


def js_var_string(html: str, name: str):
    pattern = (
        r"var\s+" + re.escape(name) +
        r"\s*=\s*(?:htmlDecode\(\s*)?(['\"])((?:\\.|(?!\1).)*)\1"
    )
    match = re.search(pattern, html, re.S)
    return decode_js_string(match.group(2)) if match else None


def meta_content(html: str, prop: str):
    pattern = (
        r"<meta[^>]+(?:property|name)=['\"]" + re.escape(prop) +
        r"['\"][^>]*content=['\"]([^'\"]*)['\"]"
    )
    match = re.search(pattern, html, re.I)
    if match:
        return html_mod.unescape(match.group(1)).strip()
    pattern = (
        r"<meta[^>]+content=['\"]([^'\"]*)['\"][^>]*(?:property|name)=['\"]" +
        re.escape(prop) + r"['\"]"
    )
    match = re.search(pattern, html, re.I)
    return html_mod.unescape(match.group(1)).strip() if match else None


def dom_text(html: str, element_id: str):
    pattern = (
        r"id=['\"]" + re.escape(element_id) + r"['\"][^>]*>(.*?)</"
    )
    match = re.search(pattern, html, re.S)
    if not match:
        return None
    value = re.sub(r"<[^>]+>", "", match.group(1))
    return html_mod.unescape(value).strip() or None


def extract_metadata(html: str, url: str) -> dict:
    title = (
        js_var_string(html, "msg_title")
        or dom_text(html, "activity-name")
        or meta_content(html, "og:title")
        or ""
    )

    account = (
        js_var_string(html, "nickname")
        or dom_text(html, "js_name")
        or meta_content(html, "og:article:author")
        or ""
    )

    author = (
        js_var_string(html, "author")
        or dom_text(html, "js_author_name")
        or ""
    )

    timestamp = js_var_string(html, "ct") or js_var_string(html, "createTimestamp")
    publish_time = ""
    if timestamp and str(timestamp).isdigit():
        try:
            publish_time = datetime.fromtimestamp(
                int(timestamp), tz=WECHAT_TZ
            ).strftime("%Y-%m-%d %H:%M")
        except (OSError, OverflowError, ValueError):
            publish_time = ""
    if not publish_time:
        publish_time = dom_text(html, "publish_time") or ""

    digest = (
        js_var_string(html, "msg_desc")
        or meta_content(html, "og:description")
        or meta_content(html, "description")
        or ""
    )

    cover = js_var_string(html, "msg_cdn_url") or meta_content(html, "og:image") or ""

    biz = ""
    query = parse_qs(urlparse(url).query)
    if query.get("__biz"):
        biz = query["__biz"][0]

    return {
        "title": title,
        "account": account,
        "author": author,
        "publish_time": publish_time,
        "digest": digest,
        "cover": cover,
        "biz": biz,
        "source_url": js_var_string(html, "msg_source_url") or "",
        "url": url,
    }


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------

def slugify(title: str, limit: int = 80) -> str:
    value = re.sub(r"[\s\u3000]+", "-", (title or "").strip())
    value = re.sub(
        r"[\\/:*?\"<>|\r\n\t#%&{}<>=@`'\[\]()+.,;!?，。、；：！？""''（）《》【】…—～·「」]+",
        "-",
        value,
    )
    value = re.sub(r"-{2,}", "-", value).strip("-")
    return value[:limit].strip("-") or "wechat-article"


def output_stem(metadata: dict, args) -> str:
    """由标题和发布日期推出输出文件名（不含扩展名）。"""
    publish_time = metadata.get("publish_time") or ""
    date_part = publish_time[:10]
    prefix = (date_part + "-") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_part) else ""
    name = getattr(args, "name", None)
    urls = getattr(args, "urls", None) or []
    if name:
        if len(urls) > 1:
            return f"{slugify(metadata.get('title') or '')}-{slugify(name)}"
        return slugify(name)
    return prefix + slugify(metadata.get("title") or "")


def unique_output_stem(base_stem: str, url: str, used_stems=None) -> str:
    """批量模式下避免同名文章互相覆盖或共用 .assets 目录。"""
    if used_stems is None:
        return base_stem
    stem = base_stem
    if stem in used_stems:
        suffix = cache_key(url)[:6]
        candidate = f"{stem}-{suffix}"
        counter = 2
        while candidate in used_stems:
            candidate = f"{stem}-{suffix}-{counter}"
            counter += 1
        stem = candidate
    used_stems.add(stem)
    return stem


def resolve_output_target(out_dir: Path, stem: str) -> Path:
    """校验最终输出文件解析后直接位于 out_dir 内，防止路径穿越。"""
    out_root = out_dir.resolve()
    target = out_dir / f"{stem}.md"
    resolved = target.resolve()
    if resolved.parent != out_root:
        raise FetchError("输出路径越界，已拒绝写入", code="io_error")
    return target


def build_markdown(metadata: dict, body: str, extra_note: str = "") -> str:
    lines = ["---"]
    lines.append(f"title: {json.dumps(metadata['title'], ensure_ascii=False)}")
    if metadata.get("account"):
        lines.append(f"account: {json.dumps(metadata['account'], ensure_ascii=False)}")
    if metadata.get("author"):
        lines.append(f"author: {json.dumps(metadata['author'], ensure_ascii=False)}")
    if metadata.get("publish_time"):
        lines.append(f"publish_time: {json.dumps(metadata['publish_time'], ensure_ascii=False)}")
    lines.append(f"url: {json.dumps(metadata['url'], ensure_ascii=False)}")
    lines.append(
        f"fetched_at: {json.dumps(datetime.now(WECHAT_TZ).strftime('%Y-%m-%d %H:%M:%S'), ensure_ascii=False)}"
    )
    if metadata.get("digest"):
        lines.append(f"digest: {json.dumps(metadata['digest'], ensure_ascii=False)}")
    if metadata.get("cover"):
        lines.append(f"cover: {json.dumps(metadata['cover'], ensure_ascii=False)}")
    lines.append("---")
    lines.append("")
    if metadata.get("title"):
        lines.append(f"# {metadata['title']}")
        lines.append("")
    meta_bits = []
    if metadata.get("account"):
        meta_bits.append(f"公众号：{metadata['account']}")
    if metadata.get("author"):
        meta_bits.append(f"作者：{metadata['author']}")
    if metadata.get("publish_time"):
        meta_bits.append(f"发布：{metadata['publish_time']}")
    if meta_bits:
        lines.append("> " + " ｜ ".join(meta_bits))
        lines.append("")
    if extra_note:
        lines.append(extra_note)
        lines.append("")
    lines.append(body or "（正文为空：该消息可能是纯图片 / 视频 / 分享类型，或正文容器结构有变化）")
    lines.append("")
    return "\n".join(lines)


def make_image_downloader(asset_dir: Path, referer: str):
    asset_cache = {}

    def hook(url: str) -> str:
        if url in asset_cache:
            return asset_cache[url]
        try:
            if not is_safe_http_url(url, resolve_dns=True):
                return url
            fmt = (parse_qs(urlparse(url).query).get("wx_fmt") or [""])[0]
            ext = {"jpeg": "jpg", "jpg": "jpg", "png": "png", "gif": "gif",
                   "webp": "webp", "svg": "svg", "other": "png"}.get(fmt.lower(), "png")
            name = f"img-{len(asset_cache) + 1:03d}.{ext}"
            target = asset_dir / name

            created_dir = False
            if not asset_dir.exists():
                asset_dir.mkdir(parents=True, exist_ok=True)
                created_dir = True
            tmp_path = None
            try:
                fd, tmp_name = tempfile.mkstemp(
                    prefix=".img-", suffix=".part", dir=str(asset_dir)
                )
                os.close(fd)
                tmp_path = Path(tmp_name)
                curl = _curl_path()
                ok = False
                if curl:
                    cmd = [
                        curl, "-sS", "-f", "-L", "--compressed", "--max-time", "30",
                    ]
                    cmd += _curl_safety_args(MAX_IMAGE_BYTES)
                    cmd += [
                        "-H", f"Referer: {referer}",
                        "-H", f"User-Agent: {UA_PROFILES[0]['ua']}",
                        "-o", str(tmp_path),
                        "--", url,
                    ]
                    proc = subprocess.run(cmd, capture_output=True)
                    ok = proc.returncode == 0
                else:
                    opener = _build_safe_opener(resolve_dns=True)
                    request = Request(url, headers={"User-Agent": UA_PROFILES[0]["ua"],
                                                    "Referer": referer})
                    with opener.open(request, timeout=30) as response:
                        status = getattr(response, "status", None)
                        if status is None:
                            try:
                                status = response.getcode()
                            except Exception:  # noqa: BLE001
                                status = None
                        if status is not None and status >= 400:
                            ok = False
                        else:
                            data = response.read(MAX_IMAGE_BYTES + 1)
                            if len(data) <= MAX_IMAGE_BYTES:
                                with open(tmp_path, "wb") as handle:
                                    handle.write(data)
                                ok = True
                if not ok or not tmp_path.exists():
                    return url
                size = tmp_path.stat().st_size
                if size <= 0 or size > MAX_IMAGE_BYTES:
                    return url
                with open(tmp_path, "rb") as handle:
                    head = handle.read(1024)
                if _looks_like_html_bytes(head):
                    return url
                os.replace(str(tmp_path), str(target))
                tmp_path = None
                asset_cache[url] = f"{asset_dir.name}/{name}"
                return asset_cache[url]
            finally:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                if created_dir:
                    try:
                        if not any(asset_dir.iterdir()):
                            asset_dir.rmdir()
                    except OSError:
                        pass
        except Exception:  # noqa: BLE001 - 图片下载失败不该让整篇文章失败
            return url

    return hook


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def hint_for_error(error_code: str, message: str) -> str:
    if error_code == "rate_limited" or "限流" in message:
        return ("等几分钟到几十分钟再试，期间不要再连续请求同一篇文章。"
                "也可以先看本地缓存里有没有之前抓过的副本。")
    if error_code == "captcha_blocked" or "验证码" in message or "UA 档案" in message:
        return ("微信的验证码/环境验证需要人工在微信客户端完成，本脚本不会绕过或自动求解。"
                "稍后重试，或在微信里点右上角「…」→ 复制链接重新粘贴完整链接；"
                "也可以把页面另存为 HTML 后用 --from-html 解析。")
    if error_code == "invalid_url":
        return "只支持 mp.weixin.qq.com 的 http/https 文章链接；请检查链接是否完整、没有多余字符。"
    if error_code == "network_error":
        return "请检查网络连接或稍后重试；如只是本地网络问题，可先把页面另存为 HTML 再用 --from-html 解析。"
    if error_code == "io_error":
        return "请检查输出目录/缓存目录的写权限和磁盘空间；可换一个 --out 目录重试。"
    return "该文章当前不可读，无需重试；请确认链接在微信里能正常打开。"


def fetch_article(url: str, args, verbose: bool = False, used_stems=None,
                  stem_slot=None, state=None):
    """返回 (metadata, body_markdown, 使用的档案名, 备注)。"""
    html = None
    profile_name = None
    if used_stems is None:
        used_stems = getattr(args, "_used_stems", None)
    if stem_slot is None:
        stem_slot = getattr(args, "_stem_slot", None)
    if state is None:
        state = getattr(args, "_state", None)
    if state is not None:
        state.setdefault("live_network", False)

    if getattr(args, "from_html", None):
        try:
            html = Path(args.from_html).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise FetchError(f"读取本地 HTML 失败：{exc}", code="io_error") from exc
        profile_name = "local-html"
        note = f"> 数据来源：本地文件 `{args.from_html}`"
    else:
        url = validate_article_url(url)
        cache_dir = resolve_cache_dir(args)
        no_cache = bool(getattr(args, "no_cache", False))
        html = None
        if not getattr(args, "refresh", False) and not no_cache:
            html = read_cache(cache_dir, url, args.cache_ttl)
        if html is not None:
            profile_name = "本地缓存"
            note = f"> 数据来源：本地缓存（{args.cache_ttl:g} 小时内）。需要最新内容请加 `--refresh`。"
        else:
            if state is not None:
                state["live_network"] = True
            html, profile_name, attempts = fetch_html(
                url, timeout=args.timeout, max_profiles=args.retries, verbose=verbose
            )
            if not no_cache:
                write_cache(cache_dir, url, html)
            note = ""
            if getattr(args, "dump_html", None):
                try:
                    atomic_write_text(Path(args.dump_html), html)
                except OSError as exc:
                    raise FetchError(f"保存原始 HTML 失败：{exc}", code="io_error") from exc
            if verbose and attempts:
                print(f"  · 前 {len(attempts)} 次尝试未成功，最终使用 {profile_name}", file=sys.stderr)

    metadata = extract_metadata(html, url)
    base_stem = output_stem(metadata, args)
    stem = unique_output_stem(base_stem, url, used_stems)
    if stem_slot is not None:
        stem_slot["stem"] = stem
    tokens = extract_tokens(html)

    if not tokens:
        # 只有显式开启 --fallback-jina 才允许调用第三方文本代理
        fallback = None
        if (not getattr(args, "from_html", None)
                and getattr(args, "fallback_jina", False)):
            fallback = fetch_via_jina(url)
        if fallback:
            body = fallback.strip()
            profile_name += " + jina 兜底"
            return metadata, body, profile_name, (
                "> 说明：正文容器为空，内容来自已显式启用的第三方文本代理"
                "（--fallback-jina），格式可能有损。"
            )
        return metadata, "", profile_name, (
            "> 说明：未能定位到正文容器（可能是纯图片 / 视频 / 分享类消息）。"
            "如需第三方文本代理兜底，请显式传入 --fallback-jina。"
        )

    image_hook = None
    if getattr(args, "download_images", False) and not getattr(args, "stdout", False):
        out_dir = Path(args.out)
        asset_dir = out_dir / (stem + ".assets")
        out_root = out_dir.resolve()
        if asset_dir.resolve().parent != out_root:
            raise FetchError("资源目录路径越界，已拒绝写入", code="io_error")
        image_hook = make_image_downloader(asset_dir, url or DEFAULT_REFERER)
    body = render_markdown(tokens, image_hook=image_hook)
    return metadata, body, profile_name, note


def process(url: str, args, verbose: bool = False, used_stems=None, state=None):
    started = time.time()
    if state is None:
        state = getattr(args, "_state", None)
    if state is None:
        state = {}
    if used_stems is None:
        used_stems = getattr(args, "_used_stems", None)
    state.setdefault("live_network", False)
    stem_slot = {}
    # 通过 args 上的私有字段传递，保持 process/fetch_article 旧调用签名兼容
    setattr(args, "_state", state)
    setattr(args, "_used_stems", used_stems)
    setattr(args, "_stem_slot", stem_slot)
    try:
        metadata, body, profile_name, note = fetch_article(
            url, args, verbose=verbose,
        )
    except FetchError as exc:
        message = str(exc)
        return {
            "ok": False,
            "url": url,
            "error": message,
            "error_code": exc.error_code,
            "hint": hint_for_error(exc.error_code, message),
        }
    except OSError as exc:
        message = f"文件读写失败：{exc}"
        return {
            "ok": False,
            "url": url,
            "error": message,
            "error_code": "io_error",
            "hint": hint_for_error("io_error", message),
        }

    markdown = build_markdown(metadata, body, extra_note=note)

    result = {
        "ok": True,
        "url": url,
        "title": metadata["title"],
        "account": metadata["account"],
        "author": metadata["author"],
        "publish_time": metadata["publish_time"],
        "chars": len(body),
        "images": len(re.findall(r"!\[[^\]]*\]\(", body)),
        "ua_profile": profile_name,
        "elapsed": round(time.time() - started, 2),
    }

    if getattr(args, "stdout", False):
        sys.stdout.write(markdown)
        if not markdown.endswith("\n"):
            sys.stdout.write("\n")
        result["output"] = None
        return result

    out_dir = Path(args.out)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = stem_slot.get("stem") or output_stem(metadata, args)
        target = resolve_output_target(out_dir, stem)
        atomic_write_text(target, markdown)
    except FetchError as exc:
        message = str(exc)
        return {
            "ok": False,
            "url": url,
            "error": message,
            "error_code": exc.error_code,
            "hint": hint_for_error(exc.error_code, message),
        }
    except OSError as exc:
        message = f"写入输出文件失败：{exc}"
        return {
            "ok": False,
            "url": url,
            "error": message,
            "error_code": "io_error",
            "hint": hint_for_error("io_error", message),
        }
    result["output"] = str(target)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "抓取微信公众号文章并转换为 Markdown。"
            "使用常见浏览器/微信 User-Agent 发起有限请求；"
            "遇到验证码或限流会安全停止，不绕过、不求解验证码。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("urls", nargs="*", help="公众号文章链接（mp.weixin.qq.com/s?... 或 /s/xxx）")
    parser.add_argument("--out", default="wechat_articles", help="输出目录（默认 ./wechat_articles）")
    parser.add_argument("--name", help="自定义文件名（批量时作为后缀）")
    parser.add_argument("--stdout", action="store_true", help="把 Markdown 输出到标准输出，不写文件")
    parser.add_argument("--json", action="store_true", help="打印 JSON 摘要")
    parser.add_argument("--download-images", action="store_true", help="下载正文图片到 .assets 目录")
    parser.add_argument("--from-html", help="跳过抓取，直接解析本地 HTML 文件（只能是单篇文章）")
    parser.add_argument("--dump-html", help="把抓到的原始 HTML 保存到该路径")
    parser.add_argument(
        "--fallback-jina", action="store_true", default=False,
        help="正文容器为空时显式启用第三方文本代理 r.jina.ai 兜底（默认关闭；会把 URL 发送给第三方）",
    )
    parser.add_argument("--timeout", type=int, default=30, help="单次请求超时秒数（默认 30）")
    parser.add_argument(
        "--retries", type=int, default=2,
        help="最多尝试几个 UA 档案（默认 2，即先用 iPhone 微信、再试 Android 微信）。"
             "调大可以提高偶发拦截下的成功率，但请求数变多也更容易被限流",
    )
    parser.add_argument("--cache-dir", help="HTML 缓存目录（默认 <--out>/.wechat-cache；--stdout 时为系统临时目录）")
    parser.add_argument("--cache-ttl", type=float, default=24,
                        help="缓存有效小时数，0 表示不读缓存（默认 24）")
    parser.add_argument("--refresh", action="store_true", help="忽略缓存，强制重新抓取")
    parser.add_argument("--no-cache", action="store_true", help="禁用缓存读写（既不读缓存也不写缓存）")
    parser.add_argument(
        "--delay", type=float, default=2.5,
        help='批量抓取多篇时的基础间隔秒数（默认 2.5，命中本地缓存不等待）',
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="打印抓取尝试细节")
    parser.add_argument("--version", action="version", version=f"wechat-article {VERSION}")

    args = parser.parse_args(argv)

    if args.stdout and args.json:
        parser.error("--stdout 与 --json 不能同时使用")
    if args.from_html and len(args.urls) > 1:
        parser.error("--from-html 只能配合单个 URL 使用")
    if not args.urls and not args.from_html:
        parser.error("至少要给一个文章链接（或用 --from-html 指定本地 HTML）")
    if args.from_html and not args.urls:
        # 离线解析时没有真实链接可用，留空占位即可
        args.urls = [""]

    def report_failure(result):
        # 出错信息必须始终可见：--stdout / --json 也要能看到失败原因
        print(f"✗ 抓取失败：{result['error']}", file=sys.stderr)
        print(f"  {result['hint']}", file=sys.stderr)

    results = []
    used_stems = set() if len(args.urls) > 1 else None
    circuit_open = False
    previous_live = False

    for index, raw_url in enumerate(args.urls):
        url = raw_url
        if (
            url
            and not url.startswith("-")
            and "://" not in url
            and not url.lower().startswith(
                ("http:", "https:", "file:", "javascript:", "data:", "ftp:")
            )
        ):
            url = "https://" + url

        if circuit_open:
            # 熔断后不再发网络请求；但已有本地缓存的条目仍可离线输出
            cache_html = None
            if (url and not args.from_html and not args.refresh
                    and not args.no_cache):
                try:
                    validated = validate_article_url(url)
                    cache_html = read_cache(
                        resolve_cache_dir(args), validated, args.cache_ttl
                    )
                except FetchError:
                    cache_html = None
            if cache_html is None:
                result = {
                    "ok": False,
                    "url": url,
                    "error": "触发限流熔断：前面的请求已命中微信限流，后续链接未再发起网络请求。",
                    "error_code": "circuit_open",
                    "hint": ("等几分钟到几十分钟后重试剩余链接；"
                             "已有本地缓存的文章仍会正常输出。"),
                }
                results.append(result)
                report_failure(result)
                continue

        if not circuit_open and index > 0 and previous_live and args.delay > 0:
            time.sleep(args.delay * random.uniform(0.85, 1.25))

        state = {}
        args._used_stems = used_stems
        args._state = state
        result = process(url, args, verbose=args.verbose)
        previous_live = bool(state.get("live_network", False))
        results.append(result)
        if not result["ok"] and result.get("error_code") == "rate_limited":
            circuit_open = True

        if result["ok"]:
            if not args.json and not args.stdout:
                print(f"✓ {result['title'] or '(无标题)'}")
                print(f"  公众号：{result['account'] or '未知'} ｜ 发布：{result['publish_time'] or '未知'}")
                print(f"  正文 {result['chars']} 字，{result['images']} 张图 ｜ UA 档案：{result['ua_profile']}")
                print(f"  已保存：{result['output']}")
        else:
            report_failure(result)

    if args.json:
        payload = results[0] if len(results) == 1 else results
        print(json.dumps(payload, ensure_ascii=False, indent=2))

    return 0 if all(item["ok"] for item in results) else 1


if __name__ == "__main__":
    sys.exit(main())
