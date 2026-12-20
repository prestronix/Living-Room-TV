#!/usr/bin/env python3
"""One-time interactive pairing script for Google TV Streamer (Android TV Remote v2)."""
from __future__ import annotations

import asyncio
import sys

from androidtvremote2 import AndroidTVRemote

from app.config import CERT_PATH, KEY_PATH, ensure_data_dirs, load_settings
from app.tv import discover_google_tv


async def main() -> int:
    ensure_data_dirs()
    settings = load_settings()

    host = settings.google_tv_ip
    friendly_name = "Google TV"

    if host:
        print(f"Using configured GOOGLE_TV_IP from .env: {host}")
    else:
        print("Searching your Wi-Fi network for Google TV Streamer via mDNS...")
        found = await discover_google_tv(timeout=5.0)
        if not found:
            print(
                "\nCould not auto-discover your Google TV Streamer.\n"
                "Make sure your TV is awake and on the same home network, or set\n"
                "GOOGLE_TV_IP=<tv-ip> in .env (check TV Settings -> Network & Internet -> Wi-Fi)."
            )
            return 1
        host, friendly_name = found
        print(f"Found: {friendly_name} at {host}")

    remote = AndroidTVRemote(
        client_name="Living Room TV",
        certfile=str(CERT_PATH),
        keyfile=str(KEY_PATH),
        host=host,
    )

    print("Generating client certificates (if missing)...")
    await remote.async_generate_cert_if_missing()

    print(f"Starting pairing with {friendly_name} ({host})...")
    await remote.async_start_pairing()

    code = input("\nEnter the 6-character code shown on your TV screen: ").strip()
    if not code:
        print("No code entered. Pairing cancelled.")
        return 1

    await remote.async_finish_pairing(code)
    print(f"\nSuccess! Certificates saved permanently to:\n  {CERT_PATH}\n  {KEY_PATH}")
    print("You can now start the server with: uvicorn app.main:app --host 0.0.0.0 --port 8080")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\nPairing cancelled.")
        sys.exit(1)
