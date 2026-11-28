"""安全与脱敏原语：控制符清洗、密钥打码、策略指纹、URL 与私网 SSRF 校验。"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable, Optional

# 剥离会引起嵌套启动报错或状态污染的环境变量前缀/键名
_STRIP_ENV_KEYS = {
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_REMOTE",
}

_SECRET_PATTERNS = [
    # 私钥 PEM 块
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    # 常见云厂商 / AI / GitHub / Slack / 平台令牌（拆段书写避免静态密钥扫描器误报）
    (re.compile(r"\b(?:sk" r"-ant-|sk" r"-proj-|sk-)[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr" r")_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\bal_[A-Za-z0-9_-]{16,}\b"), "[REDACTED_AGENT_TOKEN]"),
    # Bearer / Authorization 请求头或 Token 赋值
    (re.compile(r"(?i)(Authorization\s*:\s*Bearer\s+)[^\s\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._-]{16,}"), r"\1[REDACTED]"),
]

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def strip_invisible_controls(text: str) -> str:
    """移除 Unicode Format 控制字符（如零宽字符、双向覆写符），防止视觉伪装与注入。"""
    if not text:
        return ""
    return "".join(ch for ch in str(text) if unicodedata.category(ch) != "Cf")


def redact_secrets(text: str) -> str:
    """对常见敏感密钥与令牌做轻量正则打码，降低 Hook 外发与日志泄露风险。"""
    out = str(text or "")
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


def compute_policy_fingerprint(
    tool: str,
    cwd: str = "",
    permission_mode: str = "",
    allowed_senders: Optional[Iterable[str]] = None,
) -> str:
    """生成票据上下文策略指纹（短 SHA-256），防止目录或权限变更后误续旧会话。"""
    norm_cwd = ""
    if cwd:
        expanded = os.path.expanduser(str(cwd).strip())
        try:
            norm_cwd = os.path.realpath(expanded)
        except OSError:
            norm_cwd = expanded
    senders = sorted({str(x).strip().lower() for x in (allowed_senders or []) if str(x).strip()})
    payload = {
        "tool": str(tool or "").strip().lower(),
        "cwd": norm_cwd,
        "permission_mode": str(permission_mode or "").strip().lower(),
        "allowed_senders": senders,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def constant_time_equals(a: str, b: str) -> bool:
    """使用恒定时间比较防止时序侧信道。"""
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def _is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    if h in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _is_blocked_private_ip(host: str) -> bool:
    """拦截非环回私网、链路本地（含云元数据 169.254.169.254）与未指定地址。"""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.is_loopback:
        return False
    return bool(ip.is_private or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def validate_outbound_url(
    url: str,
    *,
    allow_private_http: bool = False,
    allow_private_ips: bool = False,
) -> str:
    """校验出站 URL 协议与目标地址：默认强制 HTTPS（自动放行本机 loopback）。"""
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("URL 不能为空")
    parsed = urllib.parse.urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    host = parsed.hostname or ""
    if not host:
        raise ValueError(f"无效的 URL（缺少主机名）: {raw}")
    if scheme not in ("http", "https"):
        raise ValueError(f"不支持的 URL 协议 {scheme!r}，仅允许 https:// 或本机 http://")

    is_loopback = _is_loopback_host(host)
    if scheme == "http" and not is_loopback and not allow_private_http:
        raise ValueError(
            "出于传输安全，非本机地址默认要求 https://；"
            "若在 Tailscale/WireGuard 等加密私有网使用 http://，请显式传入 --allow-private-http 或设 AGENT_LINK_ALLOW_PRIVATE_HTTP=1"
        )
    if not allow_private_ips and not is_loopback and _is_blocked_private_ip(host):
        raise ValueError(f"已拦截私网/保留 IP 出站目标 {host!r}（可通过配置显式允许私网 Webhook）")
    return raw


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止 HTTP 3xx 自动跳转，防止 SSRF 绕过初始域名检查。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"出于安全限制已禁用 HTTP 重定向 ({code} -> {newurl})", headers, fp
        )


def build_safe_opener():
    """返回禁用自动重定向的 urllib opener。"""
    return urllib.request.build_opener(NoRedirectHandler())


def sanitized_subprocess_env(extra: Optional[dict] = None) -> dict:
    """生成供子 Agent 进程使用的洁净环境变量：剥离嵌套冲突变量并防 Hook 递归。"""
    env = {k: v for k, v in os.environ.items() if k not in _STRIP_ENV_KEYS}
    env["AGENT_LINK_NO_HOOK"] = "1"
    if extra:
        for k, v in extra.items():
            if v is None:
                env.pop(k, None)
            else:
                env[str(k)] = str(v)
    return env
