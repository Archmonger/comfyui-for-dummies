"""Web image search (DuckDuckGo, Bing fallback) and reverse image search (TinEye)."""
from __future__ import annotations

import asyncio
import base64
import html as _html
import json
import re
import time
from typing import Any

import aiohttp

UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
TIMEOUT = aiohttp.ClientTimeout(total=30)
_CACHE_TTL = 600
_cache: dict[tuple, tuple[float, list[dict[str, Any]], bool]] = {}   # key -> (time, items, exhausted)


class SearchError(Exception):
    pass


# ---------------------------------------------------------------- image search
async def _ddg_images(s: aiohttp.ClientSession, query: str, offset: int) -> list[dict[str, Any]]:
    async with s.get("https://duckduckgo.com/", params={"q": query}) as r:
        page = await r.text()
    m = re.search(r"vqd=[\"']?([\d-]+)", page)
    if not m:
        raise SearchError("DuckDuckGo did not provide a search token")
    params = {"l": "us-en", "o": "json", "q": query, "vqd": m.group(1), "f": ",,,,,", "p": "1", "s": str(offset)}
    async with s.get("https://duckduckgo.com/i.js", params=params, headers={"Referer": "https://duckduckgo.com/"}) as r:
        text = await r.text()
    try:
        data = json.loads(text)
    except ValueError as e:
        raise SearchError("DuckDuckGo returned a non-JSON response") from e
    if "results" not in data:
        raise SearchError("DuckDuckGo requested a bot challenge")
    return [{"title": x.get("title", ""), "image": x.get("image", ""), "thumbnail": x.get("thumbnail", ""),
             "page": x.get("url", ""), "width": x.get("width"), "height": x.get("height"), "source": x.get("source", "")}
            for x in data["results"] if x.get("image")]


async def _bing_images(s: aiohttp.ClientSession, query: str, offset: int) -> list[dict[str, Any]]:
    params = {"q": query, "first": str(offset), "count": "35", "mmasync": "1"}
    async with s.get("https://www.bing.com/images/async", params=params) as r:
        page = await r.text()
    out = []
    for block in re.findall(r'<li[^>]*>(.*?)</li>', page, re.S):
        mm = re.search(r'class="iusc"[^>]*?\sm="([^"]+)"', block)
        if not mm:
            continue
        try:
            d = json.loads(_html.unescape(mm.group(1)))
        except ValueError:
            continue
        dim = re.search(r'(\d+)\s*(?:&#215;|×|x)\s*(\d+)', block)
        out.append({"title": d.get("t") or d.get("desc") or "", "image": d.get("murl", ""), "thumbnail": d.get("turl", ""),
                    "page": d.get("purl", ""), "width": int(dim.group(1)) if dim else None, "height": int(dim.group(2)) if dim else None,
                    "source": "bing"})
    return [x for x in out if x["image"]]


async def image_search(query: str, results: int = 5, next_: int = 0) -> tuple[list[dict[str, Any]], int | None, str]:
    """Returns (items, next_offset or None if exhausted, provider). Pages are cached briefly so `next` is cheap."""
    results = max(1, min(int(results), 30))
    next_ = max(0, int(next_))
    key = ("img", query.strip().lower())
    now = time.time()
    for k in [k for k, v in _cache.items() if now - v[0] >= _CACHE_TTL]:
        del _cache[k]
    hit = _cache.get(key)
    items, exhausted, provider = (list(hit[1]), hit[2], "cache") if hit else ([], False, "")
    seen = {x["image"] for x in items}
    async with aiohttp.ClientSession(headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}, timeout=TIMEOUT) as s:
        while len(items) < next_ + results and not exhausted:
            batch, prov = [], ""
            try:
                batch, prov = await _ddg_images(s, query, len(items)), "DuckDuckGo"
            except (SearchError, aiohttp.ClientError, asyncio.TimeoutError):
                pass
            if not batch:
                try:
                    batch, prov = await _bing_images(s, query, len(items)), "Bing (DuckDuckGo unavailable)"
                except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                    if not items:
                        raise SearchError(f"image search failed: {type(e).__name__}: {e}") from e
            new = [x for x in batch if x["image"] not in seen]
            seen.update(x["image"] for x in new)
            if not new:
                exhausted = True
                break
            items += new
            provider = provider if provider not in ("", "cache") else prov
    if items:   # an empty answer is usually a block or outage: do not remember it as "no results"
        _cache[key] = (hit[0] if hit else now, items, exhausted)
    page = items[next_: next_ + results]
    more = next_ + results < len(items) or not exhausted
    return page, (next_ + len(page) if more and page else None), provider or "cache"


# ---------------------------------------------------------------- reverse image search (TinEye)
TINEYE = "https://tineye.com"


def _parse_tineye(data: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for m in data.get("matches", []) or []:
        for dom in m.get("domains", []) or []:
            for b in dom.get("backlinks", []) or []:
                out.append({"page": b.get("backlink") or b.get("url", ""), "image": b.get("url") or m.get("image_url", ""),
                            "domain": dom.get("domain", ""), "crawled": b.get("crawl_date", ""),
                            "width": m.get("width"), "height": m.get("height")})
    return out


async def reverse_image_search(content: str, kind: str, page: int = 1) -> tuple[list[dict[str, Any]], int | None]:
    """content = image URL or base64 / data-URL image. kind = 'URL' | 'StringEncodedImage'. Returns (matches, next_page)."""
    headers = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Referer": TINEYE + "/", "Accept-Language": "en-US,en;q=0.9"}
    try:
        return await _tineye(content, kind, page, headers)
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        raise SearchError(f"TinEye could not be reached: {type(e).__name__}: {e}") from e


async def _tineye(content: str, kind: str, page: int, headers: dict[str, str]) -> tuple[list[dict[str, Any]], int | None]:
    async with aiohttp.ClientSession(headers=headers, timeout=TIMEOUT) as s:
        params: dict[str, str] = {"page": str(max(1, page)), "sort": "score", "order": "desc"}
        if kind.lower() == "url":
            params["url"] = content.strip()
        else:
            raw = content.split(",", 1)[1] if content.startswith("data:") else content
            try:
                blob = base64.b64decode(raw, validate=False)
            except Exception as e:
                raise SearchError("content is not valid base64") from e
            form = aiohttp.FormData()
            form.add_field("image", blob, filename="image.jpg", content_type="image/jpeg")
            async with s.post(TINEYE + "/search", data=form, allow_redirects=True) as r:
                if r.status == 403:
                    raise SearchError(_blocked())
                m = re.search(r"/search/([0-9a-f]{16,})", str(r.url))
            if not m:
                raise SearchError("TinEye did not accept the uploaded image")
            params["query_hash"] = m.group(1)
        async with s.get(TINEYE + "/api/v1/result_json/", params=params) as r:
            if r.status == 403:
                raise SearchError(_blocked())
            if r.status != 200:
                raise SearchError(f"TinEye returned HTTP {r.status}")
            try:
                data = await r.json(content_type=None)
            except ValueError as e:
                raise SearchError("TinEye returned an unexpected response") from e
    matches = _parse_tineye(data)
    total_pages = int(data.get("pages") or data.get("total_pages") or 0)
    return matches, (page + 1 if page < total_pages else None)


def _blocked() -> str:
    return ("TinEye blocked the request (HTTP 403): it rejects automated clients from this network. "
            "Retry later, or give the user the image URL and ask them to run a reverse image search manually.")
