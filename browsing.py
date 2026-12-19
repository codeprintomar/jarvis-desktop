"""Looking things up on the web and bringing the answer back.

Three things, all read-only: search the web, open a page and read it, and find a
real YouTube video (the actual watch link, not a search page). Nothing here
types into an account, buys anything, or posts anything.

No API key is needed: the search is DuckDuckGo's plain HTML page and YouTube's
own results page, both parsed for the few fields the answer needs.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
TIMEOUT = 20


def _fetch(url: str, accept: str = "text/html") -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": accept, "Accept-Language": "ar,en;q=0.8"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, "replace")


def strip_html(raw: str, limit: int = 4000) -> str:
    text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:limit]


# ------------------------------------------------------------------- search

def _real_url(link: str) -> str:
    """Bing wraps results in a redirect; the real address hides in the u= value."""
    link = html.unescape(link)
    match = re.search(r"[?&]u=a1([A-Za-z0-9_\-]+)", link)
    if not match:
        return link
    blob = match.group(1)
    padding = "=" * (-len(blob) % 4)
    try:
        import base64
        return base64.urlsafe_b64decode(blob + padding).decode("utf-8", "replace")
    except Exception:
        return link


def _bing(query: str) -> list:
    url = ("https://www.bing.com/search?q=" + urllib.parse.quote(query)
           + "&setlang=ar&count=8")
    raw = _fetch(url)
    results = []
    for block in raw.split('class="b_algo"')[1:9]:
        head = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not head:
            continue
        link = _real_url(head.group(1))
        title = strip_html(head.group(2), 200)
        snippet = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        text = strip_html(snippet.group(1), 300) if snippet else ""
        if title and link.startswith("http"):
            results.append({"title": title, "url": link, "snippet": text})
    return results


def _ddg_html(query: str) -> list:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    raw = _fetch(url)
    results = []
    for block in re.findall(r'(?is)<a[^>]+class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                            raw)[:8]:
        link, title = block
        link = html.unescape(link)
        match = re.search(r"uddg=([^&]+)", link)
        if match:
            link = urllib.parse.unquote(match.group(1))
        clean_title = strip_html(title, 200)
        if clean_title and link.startswith("http"):
            results.append({"title": clean_title, "url": link, "snippet": ""})
    snippets = re.findall(r'(?is)class="result__snippet"[^>]*>(.*?)</a>', raw)[:8]
    for index, snippet in enumerate(snippets):
        if index < len(results):
            results[index]["snippet"] = strip_html(snippet, 300)
    return results


def _ddg_lite(query: str) -> list:
    url = "https://lite.duckduckgo.com/lite/?q=" + urllib.parse.quote(query)
    raw = _fetch(url)
    results = []
    for link, title in re.findall(r'(?is)<a[^>]+class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                                  raw)[:8]:
        results.append({"title": strip_html(title, 200), "url": html.unescape(link),
                        "snippet": ""})
    return [item for item in results if item["url"].startswith("http")]


def web_search(query: str, count: int = 5) -> list:
    """A few results as dicts: title, url, snippet."""
    query = (query or "").strip()
    if not query:
        return []
    for fetcher in (_bing, _ddg_html, _ddg_lite):
        try:
            results = fetcher(query)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            results = []
        if results:
            return results[:count]
    return []


def search_text(query: str, count: int = 5) -> str:
    results = web_search(query, count)
    if not results:
        return (f"مفيش نتايج للبحث عن «{query}». ممكن الشبكة تكون قافلة أو البحث "
                "محتاج إعادة محاولة.")
    lines = [f"نتايج البحث عن «{query}»:"]
    for index, item in enumerate(results, 1):
        lines.append(f"{index}. {item['title']}\n   {item['url']}")
        if item.get("snippet"):
            lines.append("   " + item["snippet"][:220])
    return "\n".join(lines)


# ------------------------------------------------------------------ youtube

def _youtube_results(query: str) -> list:
    url = ("https://www.youtube.com/results?search_query="
           + urllib.parse.quote(query) + "&hl=ar&gl=EG")
    raw = _fetch(url)
    match = re.search(r"var ytInitialData = (\{.*?\});</script>", raw)
    if not match:
        match = re.search(r'window\["ytInitialData"\] = (\{.*?\});', raw)
    if not match:
        return []
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return []
    videos = []

    def walk(node):
        if isinstance(node, dict):
            if "videoRenderer" in node:
                renderer = node["videoRenderer"]
                video_id = renderer.get("videoId")
                title = ""
                runs = (renderer.get("title") or {}).get("runs") or []
                if runs:
                    title = "".join(part.get("text", "") for part in runs)
                if not title:
                    title = (renderer.get("title") or {}).get("simpleText", "")
                channel = ""
                owner = (renderer.get("ownerText") or {}).get("runs") or []
                if owner:
                    channel = owner[0].get("text", "")
                length = (renderer.get("lengthText") or {}).get("simpleText", "")
                if video_id and title:
                    videos.append({"title": title, "channel": channel, "length": length,
                                   "url": "https://www.youtube.com/watch?v=" + video_id})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return videos


def youtube_search(query: str, count: int = 5) -> list:
    query = (query or "").strip()
    if not query:
        return []
    try:
        return _youtube_results(query)[:count]
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return []


def youtube_text(query: str, count: int = 5) -> str:
    videos = youtube_search(query, count)
    if not videos:
        return f"مفيش فيديوهات لقيتها على يوتيوب عن «{query}»."
    lines = [f"فيديوهات يوتيوب عن «{query}»:"]
    for index, video in enumerate(videos, 1):
        bits = [video.get("channel") or "", video.get("length") or ""]
        bits = [b for b in bits if b]
        suffix = (" — " + " • ".join(bits)) if bits else ""
        lines.append(f"{index}. {video['title']}{suffix}\n   {video['url']}")
    return "\n".join(lines)
