"""Live installed-CLI documentation inspector and opt-in cached web search."""

from __future__ import annotations

import asyncio
import html
import re
import shutil
import urllib.parse
from typing import Any

import httpx

from ..memory.store import TieredMemoryStore

_SAFE_CMD_RE = re.compile(r"^[a-zA-Z0-9._+-]{1,64}$")
_DDG_LINK_RE = re.compile(
    r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
    r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>',
    re.DOTALL | re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub("", raw))).strip()


def _extract_relevant_lines(full_text: str, topic: str | None, max_chars: int = 4500) -> str:
    lines = [line.rstrip() for line in full_text.splitlines()]
    if not topic:
        out = "\n".join(lines)
        return out[:max_chars]

    needle = topic.lower()
    matched_idx: list[int] = [i for i, line in enumerate(lines) if needle in line.lower()]
    if not matched_idx:
        out = "\n".join(lines)
        return out[:max_chars]

    picked: set[int] = set()
    for idx in matched_idx[:8]:
        for j in range(max(0, idx - 1), min(len(lines), idx + 4)):
            picked.add(j)
    excerpt = "\n".join(lines[i] for i in sorted(picked))
    return excerpt[:max_chars]


async def inspect_installed_cli_help(
    command: str,
    topic: str | None = None,
    memory_store: TieredMemoryStore | None = None,
) -> tuple[bool, str, str]:
    """Read live `--help` / `man` output from the locally installed binary and cache into RAG.

    Returns `(ok, stdout_excerpt, stderr)`.
    """
    cmd = command.strip()
    if not _SAFE_CMD_RE.match(cmd):
        return False, "", f"Invalid command identifier '{command}'. Only simple binary names are permitted."

    exe = shutil.which(cmd)
    attempts: list[list[str]] = []
    if exe:
        attempts.append([exe, "--help"])
    if shutil.which("man"):
        attempts.append(["man", "-P", "cat", cmd])

    if not attempts:
        return False, "", f"Command '{cmd}' is not installed and 'man' is unavailable."

    collected: list[str] = []
    last_err = ""
    for argv in attempts:
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "COLUMNS": "120"},
            )
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=8.0)
            text = (out_b or b"").decode("utf-8", errors="replace").strip()
            if not text:
                text = (err_b or b"").decode("utf-8", errors="replace").strip()
            if text and len(text) > 40:
                collected.append(text)
                break
        except Exception as exc:
            last_err = str(exc)

    if not collected:
        return False, "", last_err or f"No help or man page output available for '{cmd}'."

    full_help = collected[0]
    if memory_store is not None:
        memory_store.upsert(
            kind="doc",
            title=f"cli:{cmd}",
            content=full_help[:12000],
            tags=f"cli man help {cmd}",
        )

    excerpt = _extract_relevant_lines(full_help, topic=topic)
    return True, excerpt, ""


def parse_ddg_html(page_html: str, max_results: int = 5) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for href, title_html, snip_html in _DDG_LINK_RE.findall(page_html):
        url = urllib.parse.unquote(href)
        if "uddg=" in url:
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            if "uddg" in parsed and parsed["uddg"]:
                url = parsed["uddg"][0]
        results.append({
            "title": _strip_html(title_html),
            "url": url,
            "snippet": _strip_html(snip_html),
        })
        if len(results) >= max_results:
            break
    return results


async def search_web_duckduckgo(
    query: str,
    max_results: int = 5,
    memory_store: TieredMemoryStore | None = None,
    transport: Any | None = None,
) -> list[dict[str, str]]:
    """Query DuckDuckGo HTML endpoint (opt-in online only) and cache snippets into local SQLite RAG."""
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True, transport=transport) as client:
        resp = await client.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) WoollyLocalAI/0.1"},
        )
        resp.raise_for_status()
        results = parse_ddg_html(resp.text, max_results=max_results)

    if memory_store is not None and results:
        digest = "\n".join(f"- {r['title']}: {r['snippet']} ({r['url']})" for r in results)
        memory_store.upsert(
            kind="web_cache",
            title=f"web:{query.strip()[:80]}",
            content=digest,
            tags="web_search",
        )
    return results
