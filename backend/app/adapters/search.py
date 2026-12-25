from __future__ import annotations

import json
import sqlite3
import ssl
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List, Tuple

import httpx

from app.config import settings


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    provider: str


_LAST_SEARXNG_HEALTH: Dict[str, object] = {
    "state": "unknown",  # healthy | rate_limited | fallback_serper | offline
    "detail": "",
    "last_provider": "",
    "ts": 0.0,
}

_CACHE_LOCK = threading.Lock()


def _cache_db_path() -> Path:
    base = Path(__file__).resolve().parents[2] / "data"
    base.mkdir(parents=True, exist_ok=True)
    return base / "search_cache.db"


def _init_cache_db() -> None:
    with _CACHE_LOCK:
        conn = sqlite3.connect(_cache_db_path())
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS search_cache (
                    query_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    results_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()


def _cache_get(query: str) -> Tuple[List[SearchResult], str] | None:
    ttl = max(1, settings.search_cache_ttl_hours) * 3600
    key = query.strip().lower()
    _init_cache_db()
    with _CACHE_LOCK:
        conn = sqlite3.connect(_cache_db_path())
        try:
            row = conn.execute(
                "SELECT provider, results_json, created_at FROM search_cache WHERE query_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            provider, payload, created_at = row
            if (time.time() - float(created_at)) > ttl:
                conn.execute("DELETE FROM search_cache WHERE query_key = ?", (key,))
                conn.commit()
                return None
            items = json.loads(payload)
            return [SearchResult(**it) for it in items], provider
        except Exception:
            return None
        finally:
            conn.close()


def _cache_set(query: str, provider: str, results: List[SearchResult]) -> None:
    if not results:
        return
    key = query.strip().lower()
    _init_cache_db()
    with _CACHE_LOCK:
        conn = sqlite3.connect(_cache_db_path())
        try:
            conn.execute(
                "INSERT OR REPLACE INTO search_cache (query_key, provider, results_json, created_at) VALUES (?, ?, ?, ?)",
                (key, provider, json.dumps([asdict(r) for r in results]), time.time()),
            )
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


def search_cache_stats() -> Dict[str, object]:
    try:
        _init_cache_db()
        with _CACHE_LOCK:
            conn = sqlite3.connect(_cache_db_path())
            try:
                cnt = conn.execute("SELECT COUNT(*) FROM search_cache").fetchone()[0]
                return {"cached_queries": int(cnt), "ttl_hours": settings.search_cache_ttl_hours}
            finally:
                conn.close()
    except Exception:
        return {"cached_queries": 0, "ttl_hours": settings.search_cache_ttl_hours}


class SearXNGAdapter:
    name = "searxng"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    async def is_reachable(self) -> bool:
        """Fast reachability check via /config (does not burn upstream search engine quotas)."""
        if not self.base_url:
            return False
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r = await client.get(f"{self.base_url}/config")
                if r.status_code == 200:
                    return True
                r2 = await client.get(f"{self.base_url}/")
                return r2.status_code == 200
        except Exception:
            return False

    async def _query_once(self, client: httpx.AsyncClient, query: str, max_results: int, engines: str = "") -> Tuple[List[SearchResult], List[str], int]:
        params = {"q": query, "format": "json", "language": "en"}
        if engines:
            params["engines"] = engines
        r = await client.get(f"{self.base_url}/search", params=params)
        if r.status_code != 200:
            return [], [f"HTTP {r.status_code}"], r.status_code
        data = r.json()
        raw_results = data.get("results") or []
        unresponsive = [str(x[0]) for x in (data.get("unresponsive_engines") or []) if x]
        results: List[SearchResult] = []
        for item in raw_results[:max_results]:
            url = item.get("url") or ""
            if not url.startswith("http"):
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or "")[:300],
                    url=url,
                    snippet=str(item.get("content") or "")[:500],
                    provider=self.name,
                )
            )
        return results, unresponsive, 200

    async def search_with_status(self, query: str, max_results: int = 8) -> Tuple[List[SearchResult], str]:
        """Returns (results, status_note) where status_note is ok | rate_limited | offline."""
        if not self.base_url:
            return [], "offline"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                # 1) Default balanced engine pool
                results, unresponsive, code = await self._query_once(client, query, max_results)
                if code != 200:
                    _LAST_SEARXNG_HEALTH.update({"state": "rate_limited", "detail": f"HTTP {code}", "ts": time.time()})
                    return [], "rate_limited"
                if results:
                    _LAST_SEARXNG_HEALTH.update({"state": "healthy", "detail": f"{len(results)} results", "last_provider": "searxng", "ts": time.time()})
                    return results, "ok"

                # 2) Gentle single fallback to alternative less-throttled engines (no aggressive retry/bypass)
                alt_engines = [e for e in ("bing", "mojeek", "qwant", "yahoo", "wikipedia") if e not in [u.lower() for u in unresponsive]]
                if alt_engines:
                    results2, unresponsive2, _ = await self._query_once(client, query, max_results, engines=",".join(alt_engines[:3]))
                    if results2:
                        _LAST_SEARXNG_HEALTH.update({"state": "healthy", "detail": f"{len(results2)} results (alt engines)", "last_provider": "searxng", "ts": time.time()})
                        return results2, "ok"
                    unresponsive = list(dict.fromkeys(unresponsive + unresponsive2))

                if unresponsive:
                    eng_names = ", ".join(unresponsive[:4])
                    _LAST_SEARXNG_HEALTH.update({
                        "state": "rate_limited",
                        "detail": f"Upstream engines temporarily throttled: {eng_names}",
                        "ts": time.time(),
                    })
                    return [], "rate_limited"

                _LAST_SEARXNG_HEALTH.update({"state": "healthy", "detail": "0 hits for query", "ts": time.time()})
                return [], "ok"
        except Exception as exc:
            _LAST_SEARXNG_HEALTH.update({"state": "offline", "detail": type(exc).__name__, "ts": time.time()})
            return [], "offline"

    async def search(self, query: str, max_results: int = 8) -> List[SearchResult]:
        res, _status = await self.search_with_status(query, max_results=max_results)
        return res


class SerperAdapter:
    name = "serper"

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def search(self, query: str, max_results: int = 8) -> List[SearchResult]:
        if not self.api_key:
            return []
        try:
            async with httpx.AsyncClient(timeout=10.0, verify=ssl.create_default_context()) as client:
                r = await client.post(
                    "https://google.serper.dev/search",
                    headers={"X-API-KEY": self.api_key, "Content-Type": "application/json"},
                    json={"q": query, "num": max_results},
                )
                if r.status_code != 200:
                    return []
                data = r.json()
                results: List[SearchResult] = []
                for item in (data.get("organic") or [])[:max_results]:
                    url = item.get("link") or ""
                    if not url.startswith("http"):
                        continue
                    results.append(
                        SearchResult(
                            title=str(item.get("title") or "")[:300],
                            url=url,
                            snippet=str(item.get("snippet") or "")[:500],
                            provider=self.name,
                        )
                    )
                return results
        except Exception:
            return []


async def check_searxng_reachable() -> bool:
    if not settings.searxng_url:
        return False
    return await SearXNGAdapter(settings.searxng_url).is_reachable()


def get_searxng_health() -> Dict[str, object]:
    return {**_LAST_SEARXNG_HEALTH, **search_cache_stats()}


async def run_search_with_status(query: str, max_results: int | None = None) -> Tuple[List[SearchResult], str]:
    """Check local cache -> SearXNG (with gentle alt-engine fallback) -> optional Serper.dev fallback."""
    limit = max_results or settings.search_max_results

    # 1) Local SQLite cache (instant & avoids burning upstream rate limits)
    cached = _cache_get(query)
    if cached is not None:
        c_results, c_provider = cached
        _LAST_SEARXNG_HEALTH.update({"last_provider": f"{c_provider}_cache", "ts": time.time()})
        return c_results[:limit], "cached"

    # 2) Local SearXNG
    sx_status = "offline"
    if settings.searxng_url:
        sx = SearXNGAdapter(settings.searxng_url)
        res, sx_status = await sx.search_with_status(query, limit)
        if res:
            _cache_set(query, "searxng", res)
            return res, "ok"

    # 3) Optional Serper.dev reliable fallback when SearXNG is throttled/offline/empty
    if settings.serper_api_key:
        sp_res = await SerperAdapter(settings.serper_api_key).search(query, limit)
        if sp_res:
            _cache_set(query, "serper", sp_res)
            _LAST_SEARXNG_HEALTH.update({
                "state": "fallback_serper",
                "detail": "Using Serper.dev fallback (SearXNG throttled or empty)",
                "last_provider": "serper",
                "ts": time.time(),
            })
            return sp_res, "fallback_serper"

    return [], sx_status


async def run_search(query: str, max_results: int | None = None) -> List[SearchResult]:
    res, _st = await run_search_with_status(query, max_results=max_results)
    return res
