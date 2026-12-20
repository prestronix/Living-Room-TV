from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Set

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
POSTERS_DIR = DATA_DIR / "posters"
STATIC_DIR = BASE_DIR / "static"
DB_PATH = DATA_DIR / "tv_control.db"
CERT_PATH = DATA_DIR / "cert.pem"
KEY_PATH = DATA_DIR / "key.pem"

load_dotenv(BASE_DIR / ".env")


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    POSTERS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class ServiceSpec:
    key: str
    name: str
    tmdb_ids: Set[int]
    root_url: str
    rapidapi_ids: Set[str]
    justwatch_packages: Set[str]


SERVICE_CATALOG: Dict[str, ServiceSpec] = {
    "netflix": ServiceSpec(
        key="netflix",
        name="Netflix",
        tmdb_ids={8, 1796},
        root_url="https://www.netflix.com",
        rapidapi_ids={"netflix"},
        justwatch_packages={"nfx"},
    ),
    "prime": ServiceSpec(
        key="prime",
        name="Prime Video",
        tmdb_ids={9, 119, 2100},
        root_url="https://app.primevideo.com",
        rapidapi_ids={"prime", "amazon"},
        justwatch_packages={"amp", "prv"},
    ),
    "paramount": ServiceSpec(
        key="paramount",
        name="Paramount+",
        tmdb_ids={531, 2303, 2616},
        root_url="https://www.paramountplus.com",
        rapidapi_ids={"paramount"},
        justwatch_packages={"pmp"},
    ),
    "disney": ServiceSpec(
        key="disney",
        name="Disney+",
        tmdb_ids={337},
        root_url="https://www.disneyplus.com",
        rapidapi_ids={"disney"},
        justwatch_packages={"dnp"},
    ),
    "hulu": ServiceSpec(
        key="hulu",
        name="Hulu",
        tmdb_ids={15},
        root_url="https://www.hulu.com",
        rapidapi_ids={"hulu"},
        justwatch_packages={"hlu"},
    ),
}

TMDB_PROVIDER_TO_SERVICE: Dict[int, str] = {}
for _svc_key, _spec in SERVICE_CATALOG.items():
    for _pid in _spec.tmdb_ids:
        TMDB_PROVIDER_TO_SERVICE[_pid] = _svc_key

DEFAULT_ACTIVE_SERVICES = ["netflix", "prime", "paramount", "disney", "hulu"]


@dataclass
class Settings:
    tmdb_api_key: str
    rapidapi_key: str
    google_tv_ip: str
    cec_wake_delay_seconds: float
    port: int
    active_services: List[str]


def load_settings() -> Settings:
    raw_services = os.getenv("ACTIVE_SERVICES", ",".join(DEFAULT_ACTIVE_SERVICES))
    services = [
        s.strip().lower()
        for s in raw_services.split(",")
        if s.strip().lower() in SERVICE_CATALOG
    ]
    if not services:
        services = list(DEFAULT_ACTIVE_SERVICES)

    try:
        cec_delay = float(os.getenv("CEC_WAKE_DELAY_SECONDS", "4.0"))
    except ValueError:
        cec_delay = 4.0

    try:
        port = int(os.getenv("PORT", "8080"))
    except ValueError:
        port = 8080

    return Settings(
        tmdb_api_key=os.getenv("TMDB_API_KEY", "").strip(),
        rapidapi_key=os.getenv("RAPIDAPI_KEY", "").strip(),
        google_tv_ip=os.getenv("GOOGLE_TV_IP", "").strip(),
        cec_wake_delay_seconds=cec_delay,
        port=port,
        active_services=services,
    )


def get_active_tmdb_provider_pipe(active_services: List[str]) -> str:
    ids: List[int] = []
    for svc in active_services:
        spec = SERVICE_CATALOG.get(svc)
        if spec:
            ids.extend(sorted(spec.tmdb_ids))
    return "|".join(str(pid) for pid in ids)
