from __future__ import annotations

import asyncio
import datetime
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.config import (
    POSTERS_DIR,
    SERVICE_CATALOG,
    TMDB_PROVIDER_TO_SERVICE,
    Settings,
    get_active_tmdb_provider_pipe,
)
from app.db import Database
from app.tv import normalize_deep_link

logger = logging.getLogger(__name__)

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_POSTER_BASE_URL = "https://image.tmdb.org/t/p/w342"
RAPIDAPI_HOST = "streaming-availability.p.rapidapi.com"
JUSTWATCH_GRAPHQL_URL = "https://apis.justwatch.com/graphql"

SAFE_POSTER_RE = re.compile(r"^[A-Za-z0-9_-]+\.jpg$")

DISCOVER_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "all": {"label": "All Recent"},
    "bollywood": {"label": "Bollywood", "with_original_language": "hi", "min_votes": 3},
    "thriller": {"label": "Thriller", "movie_genres": "53", "tv_genres": "9648,80"},
    "comedy": {"label": "Comedy", "movie_genres": "35", "tv_genres": "35"},
    "action": {"label": "Action", "movie_genres": "28", "tv_genres": "10759"},
    "drama": {"label": "Drama", "movie_genres": "18", "tv_genres": "18"},
    "scifi": {"label": "Sci-Fi", "movie_genres": "878", "tv_genres": "10765"},
    "crime": {"label": "Crime", "movie_genres": "80", "tv_genres": "80"},
    "horror": {"label": "Horror", "movie_genres": "27", "tv_genres": "9648"},
    "family": {"label": "Family", "movie_genres": "10751", "tv_genres": "10751"},
    "documentary": {"label": "Documentary", "movie_genres": "99", "tv_genres": "99"},
}


def filter_us_flatrate_services(
    providers_payload: Dict[str, Any], active_services: List[str]
) -> List[Dict[str, str]]:
    """Filter TMDB /watch/providers payload to active US flatrate subscriptions."""
    us_data = (providers_payload.get("results") or {}).get("US") or {}
    flatrate = us_data.get("flatrate") or []

    active_set = set(active_services)
    seen = set()
    matched: List[Dict[str, str]] = []

    for entry in flatrate:
        pid = entry.get("provider_id")
        if pid is None:
            continue
        service_key = TMDB_PROVIDER_TO_SERVICE.get(int(pid))
        if not service_key or service_key not in active_set or service_key in seen:
            continue
        seen.add(service_key)
        matched.append(
            {
                "service": service_key,
                "name": SERVICE_CATALOG[service_key].name,
            }
        )

    # Sort by the configured active_services order for consistent button ordering
    order_index = {svc: idx for idx, svc in enumerate(active_services)}
    matched.sort(key=lambda item: order_index.get(item["service"], 999))
    return matched


def build_discover_params(
    media_type: str,
    category: str,
    page: int,
    active_services: List[str],
    today_str: Optional[str] = None,
) -> Dict[str, Any]:
    """Build TMDB /discover/movie or /discover/tv query parameters."""
    if media_type not in ("movie", "tv"):
        raise ValueError(f"Unsupported media_type: {media_type}")
    cat_key = category if category in DISCOVER_CATEGORIES else "all"
    cat_cfg = DISCOVER_CATEGORIES[cat_key]

    today = today_str or datetime.date.today().isoformat()
    min_votes = cat_cfg.get("min_votes", 15)

    params: Dict[str, Any] = {
        "language": "en-US",
        "page": max(1, page),
        "watch_region": "US",
        "with_watch_monetization_types": "flatrate",
        "with_watch_providers": get_active_tmdb_provider_pipe(active_services),
        "vote_count.gte": min_votes,
        "include_adult": "false",
    }

    if media_type == "movie":
        params["sort_by"] = "primary_release_date.desc"
        params["primary_release_date.lte"] = today
        if "movie_genres" in cat_cfg:
            params["with_genres"] = cat_cfg["movie_genres"]
    else:
        params["sort_by"] = "first_air_date.desc"
        params["first_air_date.lte"] = today
        if "tv_genres" in cat_cfg:
            params["with_genres"] = cat_cfg["tv_genres"]

    if "with_original_language" in cat_cfg:
        params["with_original_language"] = cat_cfg["with_original_language"]

    return params


def _extract_title_and_year(item: Dict[str, Any], media_type: str) -> Dict[str, str]:
    if media_type == "movie":
        title = item.get("title") or item.get("original_title") or "Untitled"
        date_str = item.get("release_date") or ""
    else:
        title = item.get("name") or item.get("original_name") or "Untitled"
        date_str = item.get("first_air_date") or ""
    year = date_str[:4] if len(date_str) >= 4 else ""
    poster_path = item.get("poster_path") or ""
    poster_url = f"/api/poster/{poster_path.lstrip('/')}" if poster_path else ""
    return {
        "title": title,
        "year": year,
        "poster_path": poster_path,
        "poster_url": poster_url,
    }


def _justwatch_search_sync(title: str, country: str = "US", count: int = 8) -> List[Dict[str, Any]]:
    """Query JustWatch using simple-justwatch-python-api, with direct GraphQL fallback on Python <3.10."""
    try:
        from simplejustwatchapi.justwatch import search as jw_search

        entries = jw_search(title, country=country, language="en", count=count, best_only=False)
        normalized: List[Dict[str, Any]] = []
        for entry in entries:
            offers = []
            for offer in getattr(entry, "offers", []) or []:
                pkg = getattr(offer, "package", None)
                offers.append(
                    {
                        "monetization_type": (getattr(offer, "monetization_type", "") or "").upper(),
                        "short_name": (getattr(pkg, "short_name", "") or "").lower() if pkg else "",
                        "url": getattr(offer, "url", "") or "",
                    }
                )
            normalized.append(
                {
                    "title": getattr(entry, "title", "") or "",
                    "object_type": (getattr(entry, "object_type", "") or "").upper(),
                    "release_year": getattr(entry, "release_year", None),
                    "offers": offers,
                }
            )
        return normalized
    except TypeError:
        # simple-justwatch-python-api uses `str | None` in NamedTuple on Python <3.10
        pass
    except Exception as exc:
        logger.warning("simplejustwatchapi error: %s", exc)

    # Direct JustWatch GraphQL fallback (works on Python 3.9+)
    gql_query = """
    query GetSearchTitles($country: Country!, $language: Language!, $first: Int!, $filter: TitleFilter) {
      popularTitles(country: $country, first: $first, filter: $filter) {
        edges {
          node {
            objectType
            content(country: $country, language: $language) {
              title
              originalReleaseYear
            }
            offers(country: $country, platform: WEB) {
              monetizationType
              standardWebURL
              package {
                shortName
              }
            }
          }
        }
      }
    }
    """
    variables = {
        "country": country,
        "language": "en",
        "first": count,
        "filter": {"searchQuery": title},
    }
    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.post(
                JUSTWATCH_GRAPHQL_URL,
                json={"query": gql_query, "variables": variables},
                headers={"User-Agent": "LivingRoomTV/1.0"},
            )
            resp.raise_for_status()
            data = resp.json()
        edges = ((data.get("data") or {}).get("popularTitles") or {}).get("edges") or []
        results: List[Dict[str, Any]] = []
        for edge in edges:
            node = edge.get("node") or {}
            content = node.get("content") or {}
            offers = []
            for offer in node.get("offers") or []:
                pkg = offer.get("package") or {}
                offers.append(
                    {
                        "monetization_type": (offer.get("monetizationType") or "").upper(),
                        "short_name": (pkg.get("shortName") or "").lower(),
                        "url": offer.get("standardWebURL") or "",
                    }
                )
            results.append(
                {
                    "title": content.get("title") or "",
                    "object_type": (node.get("objectType") or "").upper(),
                    "release_year": content.get("originalReleaseYear"),
                    "offers": offers,
                }
            )
        return results
    except Exception as exc:
        logger.warning("JustWatch GraphQL fallback error: %s", exc)
        return []


def match_justwatch_offer(
    entries: List[Dict[str, Any]],
    title: str,
    year: str,
    media_type: str,
    service: str,
) -> Optional[str]:
    """Find the best US FLATRATE offer URL for a service from JustWatch entries."""
    spec = SERVICE_CATALOG.get(service)
    if not spec:
        return None
    target_packages = spec.justwatch_packages
    target_type = "MOVIE" if media_type == "movie" else "SHOW"
    target_title = title.strip().lower()
    target_year = int(year) if year and year.isdigit() else None

    for entry in entries:
        obj_type = (entry.get("object_type") or "").upper()
        if obj_type and obj_type != target_type:
            continue
        entry_title = (entry.get("title") or "").strip().lower()
        if target_title and entry_title and target_title not in entry_title and entry_title not in target_title:
            continue
        entry_year = entry.get("release_year")
        if target_year and entry_year and abs(int(entry_year) - target_year) > 1:
            continue

        for offer in entry.get("offers") or []:
            if (offer.get("monetization_type") or "").upper() != "FLATRATE":
                continue
            pkg = (offer.get("short_name") or "").lower()
            url = offer.get("url") or ""
            if pkg in target_packages and url:
                return normalize_deep_link(service, url)
    return None


class DiscoveryService:
    """TMDB discovery/search, RapidAPI + JustWatch deep-link resolution, and poster proxy."""

    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db

    def _require_tmdb_key(self) -> str:
        if not self.settings.tmdb_api_key:
            raise RuntimeError(
                "TMDB_API_KEY is not set in .env. Follow the One-Time Setup Checklist to add it."
            )
        return self.settings.tmdb_api_key

    async def _fetch_tmdb_providers(
        self, client: httpx.AsyncClient, media_type: str, tmdb_id: int
    ) -> List[Dict[str, str]]:
        cache_key = f"{media_type}:{tmdb_id}"
        cached = self.db.get_provider_cache(cache_key)
        if cached is not None:
            # Re-filter against currently active services in case config changed
            active_set = set(self.settings.active_services)
            return [item for item in cached if item.get("service") in active_set]

        api_key = self._require_tmdb_key()
        resp = await client.get(
            f"{TMDB_BASE_URL}/{media_type}/{tmdb_id}/watch/providers",
            params={"api_key": api_key},
        )
        resp.raise_for_status()
        services = filter_us_flatrate_services(resp.json(), self.settings.active_services)
        self.db.set_provider_cache(cache_key, services, ttl_seconds=86400)
        return services

    async def search_titles(self, query: str) -> Dict[str, Any]:
        cleaned = query.strip()
        if not cleaned:
            return {"results": [], "filtered_out_count": 0}

        api_key = self._require_tmdb_key()
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{TMDB_BASE_URL}/search/multi",
                params={
                    "api_key": api_key,
                    "query": cleaned,
                    "include_adult": "false",
                    "language": "en-US",
                    "page": 1,
                },
            )
            resp.raise_for_status()
            raw_results = resp.json().get("results") or []

            candidates = [
                item for item in raw_results if item.get("media_type") in ("movie", "tv")
            ][:10]

            provider_tasks = [
                self._fetch_tmdb_providers(client, item["media_type"], int(item["id"]))
                for item in candidates
            ]
            provider_lists = await asyncio.gather(*provider_tasks, return_exceptions=True)

        matched_cards: List[Dict[str, Any]] = []
        filtered_out_count = 0

        for item, providers in zip(candidates, provider_lists):
            if isinstance(providers, Exception) or not providers:
                filtered_out_count += 1
                continue
            media_type = item["media_type"]
            meta = _extract_title_and_year(item, media_type)
            matched_cards.append(
                {
                    "tmdb_id": int(item["id"]),
                    "media_type": media_type,
                    "title": meta["title"],
                    "year": meta["year"],
                    "poster_path": meta["poster_path"],
                    "poster_url": meta["poster_url"],
                    "services": providers,
                }
            )

        return {
            "results": matched_cards,
            "filtered_out_count": filtered_out_count,
        }

    async def discover_titles(
        self, media_type: str = "movie", category: str = "all", page: int = 1
    ) -> Dict[str, Any]:
        if media_type not in ("movie", "tv"):
            media_type = "movie"
        cat_key = category if category in DISCOVER_CATEGORIES else "all"
        page_num = max(1, page)

        cache_key = f"{media_type}:{cat_key}:{page_num}"
        cached = self.db.get_discover_cache(cache_key)
        if cached is not None:
            return cached

        api_key = self._require_tmdb_key()
        params = build_discover_params(
            media_type=media_type,
            category=cat_key,
            page=page_num,
            active_services=self.settings.active_services,
        )
        params["api_key"] = api_key

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(f"{TMDB_BASE_URL}/discover/{media_type}", params=params)
            resp.raise_for_status()
            data = resp.json()
            raw_items = (data.get("results") or [])[:12]

            provider_tasks = [
                self._fetch_tmdb_providers(client, media_type, int(item["id"]))
                for item in raw_items
            ]
            provider_lists = await asyncio.gather(*provider_tasks, return_exceptions=True)

        cards: List[Dict[str, Any]] = []
        for item, providers in zip(raw_items, provider_lists):
            if isinstance(providers, Exception) or not providers:
                continue
            meta = _extract_title_and_year(item, media_type)
            cards.append(
                {
                    "tmdb_id": int(item["id"]),
                    "media_type": media_type,
                    "title": meta["title"],
                    "year": meta["year"],
                    "poster_path": meta["poster_path"],
                    "poster_url": meta["poster_url"],
                    "services": providers,
                }
            )

        payload = {
            "results": cards,
            "page": page_num,
            "total_pages": int(data.get("total_pages") or 1),
            "media_type": media_type,
            "category": cat_key,
        }
        self.db.set_discover_cache(cache_key, payload, ttl_seconds=21600)
        return payload

    async def _resolve_via_rapidapi(
        self, tmdb_id: int, media_type: str, service: str
    ) -> Optional[str]:
        if not self.settings.rapidapi_key:
            return None
        spec = SERVICE_CATALOG.get(service)
        if not spec:
            return None

        url = f"https://{RAPIDAPI_HOST}/shows/{media_type}/{tmdb_id}"
        headers = {
            "X-RapidAPI-Key": self.settings.rapidapi_key,
            "X-RapidAPI-Host": RAPIDAPI_HOST,
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url, headers=headers, params={"country": "us"})
                if resp.status_code in (401, 403, 429):
                    logger.warning("RapidAPI returned %s; falling back to JustWatch", resp.status_code)
                    return None
                resp.raise_for_status()
                data = resp.json()

            us_options = (data.get("streamingOptions") or {}).get("us") or []
            for opt in us_options:
                if (opt.get("type") or "").lower() != "subscription":
                    continue
                svc_id = ((opt.get("service") or {}).get("id") or "").lower()
                if svc_id in spec.rapidapi_ids:
                    link = opt.get("videoLink") or opt.get("link") or ""
                    if link:
                        return normalize_deep_link(service, link)
        except Exception as exc:
            logger.warning("RapidAPI deep-link lookup failed: %s", exc)
        return None

    async def resolve_deep_link(
        self,
        tmdb_id: int,
        media_type: str,
        title: str,
        year: str,
        service: str,
    ) -> Dict[str, Any]:
        """Lazily resolve exact title deep link (RapidAPI -> JustWatch -> service home)."""
        if service not in SERVICE_CATALOG:
            raise ValueError(f"Unsupported service: {service}")

        cache_key = f"{media_type}:{tmdb_id}:{service}"
        cached = self.db.get_deeplink_cache(cache_key)
        if cached is not None:
            return cached

        # 1. Primary: RapidAPI Movie of the Night
        resolved_url = await self._resolve_via_rapidapi(tmdb_id, media_type, service)
        if resolved_url:
            self.db.set_deeplink_cache(cache_key, resolved_url, is_fallback=False, ttl_seconds=172800)
            return {"url": resolved_url, "is_fallback": False}

        # 2. Automatic zero-key fallback: JustWatch
        jw_entries = await asyncio.to_thread(_justwatch_search_sync, title, "US", 8)
        jw_url = match_justwatch_offer(jw_entries, title, year, media_type, service)
        if jw_url:
            self.db.set_deeplink_cache(cache_key, jw_url, is_fallback=False, ttl_seconds=172800)
            return {"url": jw_url, "is_fallback": False}

        # 3. Safe final fallback: Service root App Link URL
        root_url = SERVICE_CATALOG[service].root_url
        self.db.set_deeplink_cache(cache_key, root_url, is_fallback=True, ttl_seconds=3600)
        return {"url": root_url, "is_fallback": True}

    async def get_or_download_poster(self, filename: str) -> Optional[Path]:
        if not SAFE_POSTER_RE.match(filename):
            return None
        POSTERS_DIR.mkdir(parents=True, exist_ok=True)
        local_path = POSTERS_DIR / filename
        if local_path.exists() and local_path.stat().st_size > 0:
            return local_path

        remote_url = f"{TMDB_POSTER_BASE_URL}/{filename}"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(remote_url)
                if resp.status_code != 200:
                    return None
                tmp_path = local_path.with_suffix(".tmp")
                tmp_path.write_bytes(resp.content)
                tmp_path.replace(local_path)
                return local_path
        except Exception as exc:
            logger.warning("Poster download failed for %s: %s", filename, exc)
            return None
