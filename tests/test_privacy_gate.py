"""静态隐私与开源合规门禁测试（拦截硬编码用户路径、私钥、密钥前缀、私网域名与非白名单外部 URL）。"""
from __future__ import annotations

import os
import re
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SKIP_DIRS = {".git", "__pycache__", ".venv", "dist", "build"}


def _extra_forbidden_literals() -> list[str]:
    """支持通过本地环境变量传入额外禁用词，绝不把私有词条明文写入公开仓库。"""
    raw = os.environ.get("AGENT_LINK_EXTRA_FORBIDDEN_LITERALS", "")
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


FORBIDDEN_REGEXES = [
    re.compile(r"/Users/(?!me\b|demo\b)[a-zA-Z0-9._-]+"),
    re.compile(r"/home/(?!me\b|demo\b|dev\b)[a-zA-Z0-9._-]+"),
    re.compile(r"\b[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.ts\.net\b", re.IGNORECASE),
    re.compile(r"\b(?:sk-ant-|sk-proj-|ghp_|gho_|xox[baprs]-|AKIA[0-9A-Z]{12,}|AIza[0-9A-Za-z_-]{30,})"),
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\bop://[a-zA-Z0-9._-]+"),
]

URL_RE = re.compile(r"https?://[^\s\"')>\]`]+")
ALLOWED_TEST_URL_RE = re.compile(
    r"^https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|(?:[a-z0-9-]+\.)?example\.(?:com|org|net)|www\.w3\.org|json-schema\.org|www\.apple\.com/DTDs/PropertyList-1\.0\.dtd)(?::(?:\d+|$)|/|$)",
    re.IGNORECASE,
)


def _iter_repo_files():
    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for fn in files:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, REPO_ROOT)
            # 跳过本检查文件自身的模式表
            if rel == os.path.join("tests", "test_privacy_gate.py"):
                continue
            yield rel, p


class PrivacyGateTests(unittest.TestCase):
    def test_no_private_literals_paths_or_secrets(self) -> None:
        hits = []
        extra_literals = _extra_forbidden_literals()
        for rel, path in _iter_repo_files():
            try:
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except UnicodeDecodeError:
                continue
            lower = text.lower()
            for lit in extra_literals:
                if lit in lower:
                    hits.append(f"{rel}: forbidden literal {lit!r}")
            for pat in FORBIDDEN_REGEXES:
                m = pat.search(text)
                if m:
                    hits.append(f"{rel}: forbidden pattern {m.group(0)!r}")
        self.assertEqual(hits, [], "\n".join(hits))

    def test_examples_and_tests_external_urls_whitelisted(self) -> None:
        bad_urls = []
        for rel, path in _iter_repo_files():
            if not (rel.startswith("tests" + os.sep) or rel.startswith("examples" + os.sep)):
                continue
            with open(path, encoding="utf-8") as f:
                for lineno, line in enumerate(f, 1):
                    for m in URL_RE.finditer(line):
                        url = m.group(0)
                        if not ALLOWED_TEST_URL_RE.match(url):
                            bad_urls.append(f"{rel}:{lineno}: {url}")
        self.assertEqual(bad_urls, [], "\n".join(bad_urls))


if __name__ == "__main__":
    unittest.main()
