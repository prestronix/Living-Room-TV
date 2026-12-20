from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.config import DEFAULT_ACTIVE_SERVICES, Settings
from app.db import Database
from app.discovery import (
    DiscoveryService,
    build_discover_params,
    filter_us_flatrate_services,
    match_justwatch_offer,
)
from app.tv import normalize_deep_link


def test_filter_us_flatrate_services_strict_and_deduped() -> None:
    payload = {
        "results": {
            "US": {
                "flatrate": [
                    {"provider_id": 9, "provider_name": "Amazon Prime Video"},
                    {"provider_id": 119, "provider_name": "Amazon Prime Video"},
                    {"provider_id": 2100, "provider_name": "Amazon Prime Video with Ads"},
                    {"provider_id": 8, "provider_name": "Netflix"},
                    {"provider_id": 2303, "provider_name": "Paramount Plus Premium"},
                    {"provider_id": 2616, "provider_name": "Paramount Plus Essential"},
                    {"provider_id": 384, "provider_name": "Max"},  # not subscribed
                    {"provider_id": 337, "provider_name": "Disney Plus"},
                ],
                "rent": [
                    {"provider_id": 2, "provider_name": "Apple TV"},
                ],
                "buy": [
                    {"provider_id": 3, "provider_name": "Google Play Movies"},
                ],
            }
        }
    }

    matched = filter_us_flatrate_services(payload, DEFAULT_ACTIVE_SERVICES)
    keys = [item["service"] for item in matched]
    # Ordered by DEFAULT_ACTIVE_SERVICES: netflix, prime, paramount, disney, hulu
    assert keys == ["netflix", "prime", "paramount", "disney"]


def test_build_discover_params_movie_vs_tv_and_bollywood() -> None:
    movie_thriller = build_discover_params(
        media_type="movie",
        category="thriller",
        page=1,
        active_services=DEFAULT_ACTIVE_SERVICES,
        today_str="2026-12-20",
    )
    assert movie_thriller["sort_by"] == "primary_release_date.desc"
    assert movie_thriller["primary_release_date.lte"] == "2026-12-20"
    assert movie_thriller["with_genres"] == "53"
    assert movie_thriller["vote_count.gte"] == 15
    assert movie_thriller["with_watch_monetization_types"] == "flatrate"
    assert movie_thriller["with_watch_providers"] == "8|1796|9|119|2100|531|2303|2616|337|15"

    tv_thriller = build_discover_params(
        media_type="tv",
        category="thriller",
        page=2,
        active_services=DEFAULT_ACTIVE_SERVICES,
        today_str="2026-12-20",
    )
    assert tv_thriller["sort_by"] == "first_air_date.desc"
    assert tv_thriller["first_air_date.lte"] == "2026-12-20"
    assert tv_thriller["with_genres"] == "9648,80"
    assert tv_thriller["page"] == 2

    bollywood = build_discover_params(
        media_type="movie",
        category="bollywood",
        page=1,
        active_services=DEFAULT_ACTIVE_SERVICES,
        today_str="2026-12-20",
    )
    assert bollywood["with_original_language"] == "hi"
    assert "with_genres" not in bollywood
    assert bollywood["vote_count.gte"] == 3


def test_normalize_deep_link() -> None:
    assert normalize_deep_link("netflix", "http://netflix.com/watch/812345") == "https://www.netflix.com/title/812345?source=30"
    assert normalize_deep_link("prime", "www.primevideo.com/detail/abc") == "https://app.primevideo.com/detail/abc"
    assert (
        normalize_deep_link("prime", "https://www.amazon.com/detail?gti=amzn1.dv.gti.123")
        == "https://app.primevideo.com/detail?gti=amzn1.dv.gti.123"
    )
    assert normalize_deep_link("disney", "") == "https://www.disneyplus.com"
    assert normalize_deep_link("paramount", "https://www.paramountplus.com/shows/tulsa-king/") == "pplus://www.paramountplus.com/shows/tulsa-king/"
    assert normalize_deep_link("hulu", "intent://watch#Intent;end") == "intent://watch#Intent;end"


def test_justwatch_offer_matching() -> None:
    entries = [
        {
            "title": "Inception",
            "object_type": "MOVIE",
            "release_year": 2010,
            "offers": [
                {"monetization_type": "RENT", "short_name": "nfx", "url": "https://netflix.com/rent"},
                {"monetization_type": "FLATRATE", "short_name": "nfx", "url": "http://netflix.com/title/70131314"},
            ],
        }
    ]
    url = match_justwatch_offer(entries, "Inception", "2010", "movie", "netflix")
    assert url == "https://www.netflix.com/title/70131314?source=30"


def test_sqlite_caching_and_recent_launches(tmp_path) -> None:
    db = Database(tmp_path / "test.db")

    db.set_provider_cache("movie:123", [{"service": "netflix", "name": "Netflix"}], ttl_seconds=60)
    assert db.get_provider_cache("movie:123") == [{"service": "netflix", "name": "Netflix"}]

    db.set_discover_cache("movie:all:1", {"results": [{"tmdb_id": 1}]}, ttl_seconds=60)
    assert db.get_discover_cache("movie:all:1") == {"results": [{"tmdb_id": 1}]}

    db.set_deeplink_cache("movie:123:netflix", "https://www.netflix.com/watch/1", False, ttl_seconds=60)
    assert db.get_deeplink_cache("movie:123:netflix") == {
        "url": "https://www.netflix.com/watch/1",
        "is_fallback": False,
    }

    # Test deduplication & 16-item cap
    for idx in range(20):
        db.record_launch(
            tmdb_id=idx,
            media_type="movie",
            title=f"Title {idx}",
            year="2025",
            poster_path=f"/p{idx}.jpg",
            service="netflix",
            deep_link=f"https://www.netflix.com/watch/{idx}",
        )
    recent = db.get_recent_launches(limit=16)
    assert len(recent) == 16
    assert recent[0]["tmdb_id"] == 19
    db.close()


@pytest.mark.asyncio
async def test_resolve_deep_link_fallback_chain(tmp_path) -> None:
    db = Database(tmp_path / "test_dl.db")
    settings = Settings(
        tmdb_api_key="test",
        rapidapi_key="",
        google_tv_ip="",
        cec_wake_delay_seconds=4.0,
        port=8080,
        active_services=DEFAULT_ACTIVE_SERVICES,
    )
    svc = DiscoveryService(settings=settings, db=db)

    # 1. JustWatch fallback succeeds when RapidAPI key is blank
    fake_jw = [
        {
            "title": "Dune",
            "object_type": "MOVIE",
            "release_year": 2021,
            "offers": [
                {"monetization_type": "FLATRATE", "short_name": "hlu", "url": "https://www.hulu.com/movie/dune"}
            ],
        }
    ]
    with patch("app.discovery._justwatch_search_sync", return_value=fake_jw):
        res = await svc.resolve_deep_link(438631, "movie", "Dune", "2021", "hulu")
        assert res["url"] == "https://www.hulu.com/movie/dune"
        assert res["is_fallback"] is False

    # 2. Safe final fallback to service root URL when neither RapidAPI nor JustWatch finds a match
    with patch("app.discovery._justwatch_search_sync", return_value=[]):
        res_home = await svc.resolve_deep_link(999999, "movie", "Unknown", "2025", "disney")
        assert res_home["url"] == "https://www.disneyplus.com"
        assert res_home["is_fallback"] is True

    db.close()
