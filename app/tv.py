from __future__ import annotations

import asyncio
import logging
import socket
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse, urlunparse

from androidtvremote2 import AndroidTVRemote
from zeroconf import ServiceBrowser, ServiceListener, Zeroconf

from app.config import SERVICE_CATALOG

logger = logging.getLogger(__name__)

MDNS_SERVICE_TYPE = "_androidtvremote2._tcp.local."
GOOGLECAST_SERVICE_TYPE = "_googlecast._tcp.local."

SUPPORTED_REMOTE_KEYS = {
    "POWER",
    "DPAD_UP",
    "DPAD_DOWN",
    "DPAD_LEFT",
    "DPAD_RIGHT",
    "DPAD_CENTER",
    "BACK",
    "HOME",
    "MEDIA_PLAY_PAUSE",
    "VOLUME_UP",
    "VOLUME_DOWN",
}


def normalize_deep_link(service: str, url: str) -> str:
    """Normalize provider deep-link URLs for Google TV App Link dispatch."""
    spec = SERVICE_CATALOG.get(service)
    fallback_url = spec.root_url if spec else ""
    if not url or not isinstance(url, str):
        return fallback_url

    cleaned = url.strip()
    if not cleaned:
        return fallback_url

    # Preserve native Android intent or custom app schemes if provided
    if cleaned.startswith(("intent://", "nflx://", "disneyplus://", "hulu://", "pplus://")):
        return cleaned

    if "://" not in cleaned:
        cleaned = "https://" + cleaned.lstrip("/")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return fallback_url

    scheme = "https"
    netloc = parsed.netloc.lower()
    path = parsed.path or ""

    query = parsed.query
    if service == "netflix":
        if "netflix.com" in netloc:
            netloc = "www.netflix.com"
            # Google TV Netflix app (com.netflix.ninja) reliably handles /title/<id>?source=30
            if path.startswith("/watch/"):
                path = "/title/" + path[len("/watch/"):]
            elif path in ("", "/"):
                path = "/browse"
            if "source=" not in (query or ""):
                query = f"{query}&source=30" if query else "source=30"
    elif service == "prime":
        if "primevideo.com" in netloc or "amazon.com" in netloc:
            # US Google TV Prime Video app (com.amazon.amazonvideo.livingroom)
            # handles app.primevideo.com App Links (e.g. /detail?gti=...)
            if "gti=" in (parsed.query or "") or path.startswith("/detail"):
                netloc = "app.primevideo.com"
            elif "primevideo.com" in netloc:
                netloc = "app.primevideo.com"
            else:
                netloc = "www.amazon.com"
    elif service == "disney":
        if "disneyplus.com" in netloc:
            netloc = "www.disneyplus.com"
    elif service == "hulu":
        if "hulu.com" in netloc:
            netloc = "www.hulu.com"
    elif service == "paramount":
        if "paramountplus.com" in netloc:
            return f"pplus://www.paramountplus.com{path}" + (f"?{parsed.query}" if parsed.query else "")

    return urlunparse((scheme, netloc, path, "", query, ""))


class _TVDiscoveryListener(ServiceListener):
    def __init__(self, service_type: str, require_remote_port: bool = False) -> None:
        self.service_type = service_type
        self.require_remote_port = require_remote_port
        self.found: Optional[Tuple[str, str]] = None

    def add_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        if self.found is not None:
            return
        info = zc.get_service_info(type_, name, timeout=2000)
        if not info:
            return
        addresses = info.parsed_addresses()
        ipv4 = [addr for addr in addresses if ":" not in addr]
        ip = ipv4[0] if ipv4 else (addresses[0] if addresses else None)
        if ip:
            if self.require_remote_port and not _tcp_reachable_sync(ip, 6466, 1.0):
                return
            friendly = name.replace(f".{self.service_type}", "").strip(".")
            self.found = (ip, friendly)

    def update_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        self.add_service(zc, type_, name)

    def remove_service(self, zc: Zeroconf, type_: str, name: str) -> None:
        pass


def discover_google_tv_sync(timeout: float = 3.5) -> Optional[Tuple[str, str]]:
    """Discover a Google TV / Android TV Remote v2 device on the LAN via mDNS."""
    zc = Zeroconf()
    primary = _TVDiscoveryListener(MDNS_SERVICE_TYPE, require_remote_port=False)
    cast_fallback = _TVDiscoveryListener(GOOGLECAST_SERVICE_TYPE, require_remote_port=True)
    try:
        ServiceBrowser(zc, MDNS_SERVICE_TYPE, primary)
        ServiceBrowser(zc, GOOGLECAST_SERVICE_TYPE, cast_fallback)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and primary.found is None:
            time.sleep(0.1)
        return primary.found or cast_fallback.found
    except Exception as exc:
        logger.warning("mDNS discovery error: %s", exc)
        return None
    finally:
        zc.close()


async def discover_google_tv(timeout: float = 3.5) -> Optional[Tuple[str, str]]:
    return await asyncio.to_thread(discover_google_tv_sync, timeout)


def _tcp_reachable_sync(host: str, port: int = 6466, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class TVManager:
    """Persistent async manager for Google TV Streamer via androidtvremote2."""

    def __init__(
        self,
        cert_path: Path,
        key_path: Path,
        configured_ip: str = "",
        cec_wake_delay_seconds: float = 4.0,
        last_launched: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.cert_path = cert_path
        self.key_path = key_path
        self.configured_ip = configured_ip.strip()
        self.cec_wake_delay_seconds = cec_wake_delay_seconds

        self.connected: bool = False
        self.pairing_required: bool = False
        self.tv_name: str = ""
        self.tv_ip: str = ""
        self.is_on: Optional[bool] = None
        self.current_app: str = ""
        self.last_launched: Optional[Dict[str, Any]] = last_launched

        self._remote: Optional[AndroidTVRemote] = None
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._power_on_event = asyncio.Event()
        self._launch_lock = asyncio.Lock()

    def get_status(self) -> Dict[str, Any]:
        return {
            "connected": self.connected,
            "pairing_required": self.pairing_required,
            "tv_name": self.tv_name,
            "tv_ip": self.tv_ip,
            "is_on": self.is_on,
            "current_app": self.current_app,
            "last_launched": self.last_launched,
        }

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._connection_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._remote is not None:
            try:
                self._remote.disconnect()
            except Exception:
                pass
            self._remote = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self.connected = False

    async def _resolve_target_ip(self) -> Optional[Tuple[str, str]]:
        if self.configured_ip:
            reachable = await asyncio.to_thread(_tcp_reachable_sync, self.configured_ip, 6466, 1.5)
            if reachable:
                return (self.configured_ip, self.tv_name or "Google TV")
            logger.info(
                "Configured GOOGLE_TV_IP=%s unreachable; falling back to mDNS discovery",
                self.configured_ip,
            )

        discovered = await discover_google_tv(timeout=3.5)
        if discovered:
            return discovered
        return None

    def _on_is_on_updated(self, is_on: bool) -> None:
        self.is_on = is_on
        if is_on:
            self._power_on_event.set()
        else:
            self._power_on_event.clear()

    def _on_current_app_updated(self, current_app: str) -> None:
        self.current_app = current_app or ""

    def _on_is_available_updated(self, available: bool) -> None:
        self.connected = bool(available)
        if not available:
            logger.warning("Google TV connection became unavailable")

    async def _connection_loop(self) -> None:
        backoff = 2.0
        while not self._stop_event.is_set():
            if not (self.cert_path.exists() and self.key_path.exists()):
                self.pairing_required = True
                self.connected = False
                await asyncio.sleep(5.0)
                continue

            self.pairing_required = False
            target = await self._resolve_target_ip()
            if not target:
                self.connected = False
                logger.info("Google TV not found yet; retrying in %.0fs", backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)
                continue

            ip, friendly_name = target
            self.tv_ip = ip
            if friendly_name:
                self.tv_name = friendly_name

            remote = AndroidTVRemote(
                client_name="Living Room TV",
                certfile=str(self.cert_path),
                keyfile=str(self.key_path),
                host=ip,
            )
            remote.add_is_on_updated_callback(self._on_is_on_updated)
            remote.add_current_app_updated_callback(self._on_current_app_updated)
            remote.add_is_available_updated_callback(self._on_is_available_updated)

            try:
                await remote.async_connect()
                self._remote = remote
                self.connected = True
                self.is_on = remote.is_on
                if self.is_on:
                    self._power_on_event.set()
                else:
                    self._power_on_event.clear()
                self.current_app = remote.current_app or ""
                if remote.device_info and remote.device_info.get("model"):
                    model = remote.device_info.get("model", "")
                    if not self.tv_name:
                        self.tv_name = model
                backoff = 2.0
                logger.info("Connected to Google TV (%s at %s)", self.tv_name or "Google TV", ip)

                remote.keep_reconnecting()
                while not self._stop_event.is_set():
                    await asyncio.sleep(3.0)
                    if not self.connected:
                        # keep_reconnecting handles reconnects, but if it stays down long,
                        # break out to re-run mDNS in case IP changed.
                        await asyncio.sleep(5.0)
                        if not self.connected:
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.connected = False
                logger.warning("Google TV connection error (%s): %s", ip, exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)
            finally:
                try:
                    remote.disconnect()
                except Exception:
                    pass
                if self._remote is remote:
                    self._remote = None

    def _require_connected(self) -> AndroidTVRemote:
        if self.pairing_required:
            raise RuntimeError("TV is not paired yet. Run 'python pair.py' on the Mac mini.")
        if self._remote is None or not self.connected:
            raise RuntimeError("Google TV is currently unreachable on the network.")
        return self._remote

    async def send_key(self, key: str) -> None:
        normalized_key = key.strip().upper()
        if normalized_key not in SUPPORTED_REMOTE_KEYS:
            raise ValueError(f"Unsupported remote key: {key}")
        remote = self._require_connected()
        remote.send_key_command(normalized_key)

    async def wake_if_needed(self) -> bool:
        """Wake TV if sleeping and wait for HDMI-CEC handshake. Returns True if wake was sent."""
        remote = self._require_connected()
        if self.is_on is True:
            return False

        self._power_on_event.clear()
        remote.send_key_command("POWER")
        try:
            await asyncio.wait_for(self._power_on_event.wait(), timeout=12.0)
        except asyncio.TimeoutError:
            logger.warning("Timed out waiting for TV is_on==True; continuing launch")

        if self.cec_wake_delay_seconds > 0:
            await asyncio.sleep(self.cec_wake_delay_seconds)
        return True

    async def wake_and_launch(
        self,
        deep_link: str,
        launch_meta: Dict[str, Any],
    ) -> Dict[str, Any]:
        async with self._launch_lock:
            remote = self._require_connected()
            woke_tv = await self.wake_if_needed()
            remote.send_launch_app_command(deep_link)
            self.last_launched = {
                **launch_meta,
                "deep_link": deep_link,
            }
            return {
                "woke_tv": woke_tv,
                "deep_link": deep_link,
                "last_launched": self.last_launched,
            }

    async def resend_last(self) -> Dict[str, Any]:
        if not self.last_launched or not self.last_launched.get("deep_link"):
            raise RuntimeError("No title has been launched yet.")
        return await self.wake_and_launch(
            deep_link=self.last_launched["deep_link"],
            launch_meta=self.last_launched,
        )
