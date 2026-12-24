#!/usr/bin/env python3
"""Local SIAGA UTARA dashboard server and password-gated Telegram endpoint."""

from __future__ import annotations

import hmac
import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import sources

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
INDEX_PATH = BASE_DIR / "index.html"
HOST = "127.0.0.1"
PORT = 8000
MAX_BODY_BYTES = 1024
MAX_MESSAGE_LENGTH = 300
MESSAGE_PREFIX = "SIAGA UTARA — Data sumber resmi"


@dataclass(frozen=True)
class Config:
    token: str
    chat_id: str
    password: str


def load_config(path: Path = ENV_PATH) -> Config:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value

    required = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "NOTIFY_BUTTON_PASSWORD")
    missing = [key for key in required if not values.get(key)]
    if missing:
        raise ValueError("Required notification configuration is missing")
    password = values["NOTIFY_BUTTON_PASSWORD"]
    if len(password.encode("utf-8")) < 32:
        raise ValueError("Notification button password must be at least 32 bytes")
    return Config(
        token=values["TELEGRAM_BOT_TOKEN"],
        chat_id=values["TELEGRAM_CHAT_ID"],
        password=password,
    )


def dashboard_data() -> dict:
    """Return a copy of the official snapshot scoped to Jakarta Utara."""
    return sources.fetch_north_jakarta_snapshot()


def build_message() -> str:
    snapshot = dashboard_data()
    lines = [MESSAGE_PREFIX]
    tma = snapshot.get("tma", {})
    if isinstance(tma, dict) and tma.get("available") and isinstance(tma.get("data"), dict):
        data = tma["data"]
        stations = data.get("stations", [])
        selected = [s for s in stations if isinstance(s, dict) and s.get("name") in ("Pasar Ikan - Laut", "Waduk Pluit", "Pos Sunter Hulu")]
        readings = ", ".join(f"{s['name']}: {s['value_cm']:g} cm" for s in selected)
        lines.append(f"TMA BPBD {data.get('observed_at', '')}: {readings or 'tersedia'}")
    else:
        lines.append("TMA BPBD: data tidak tersedia")
    rob = snapshot.get("rob", {})
    if isinstance(rob, dict) and rob.get("available") and isinstance(rob.get("data"), dict):
        lines.append(f"Rob BPBD/BMKG: {rob['data'].get('warning', 'tidak tercantum')}")
    else:
        lines.append("Rob BPBD/BMKG: data tidak tersedia")
    weather = snapshot.get("weather", {})
    if isinstance(weather, dict) and weather.get("available") and isinstance(weather.get("data"), dict):
        data = weather["data"]
        forecast = (data.get("forecasts") or [{}])[0]
        lines.append(f"BMKG {data.get('location', 'Penjaringan')}: {forecast.get('weather', '—')} {forecast.get('temperature_c', '—')}°C")
    else:
        lines.append("Prakiraan BMKG: data tidak tersedia")
    lines.append("Sumber: bpbd.jakarta.go.id · bmkg.go.id")
    message = chr(10).join(lines)
    if len(message) > MAX_MESSAGE_LENGTH:
        message = message[:MAX_MESSAGE_LENGTH - 1].rstrip() + "…"
    return message


class RateLimiter:
    def __init__(self, limit: int = 3, window_seconds: float = 60.0, clock=time.monotonic):
        self.limit = limit
        self.window_seconds = window_seconds
        self.clock = clock
        self._accepted: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        now = self.clock()
        with self._lock:
            cutoff = now - self.window_seconds
            while self._accepted and self._accepted[0] <= cutoff:
                self._accepted.popleft()
            if len(self._accepted) >= self.limit:
                return False
            self._accepted.append(now)
            return True


class TelegramSendError(Exception):
    """Telegram delivery failed; exception text intentionally carries no secrets."""


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    if len(text) > MAX_MESSAGE_LENGTH:
        raise TelegramSendError("Message length limit exceeded")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = urlencode({"chat_id": chat_id, "text": text}).encode("utf-8")
    request = Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read(65536).decode("utf-8"))
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise TelegramSendError("Telegram rejected the message")
    except TelegramSendError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError):
        raise TelegramSendError("Telegram delivery failed") from None


def handle_send(payload, config: Config, limiter: RateLimiter, sender=send_telegram_message):
    if not isinstance(payload, dict) or set(payload) != {"password"}:
        return 400, {"ok": False, "error": "Permintaan tidak valid."}
    supplied = payload.get("password")
    if not isinstance(supplied, str) or not supplied or len(supplied.encode("utf-8")) > 256:
        return 400, {"ok": False, "error": "Permintaan tidak valid."}
    if not hmac.compare_digest(supplied.encode("utf-8"), config.password.encode("utf-8")):
        return 401, {"ok": False, "error": "Password tidak cocok."}
    if not limiter.allow():
        return 429, {"ok": False, "error": "Batas pengiriman tercapai. Coba lagi nanti."}
    try:
        sender(config.token, config.chat_id, build_message())
    except TelegramSendError:
        return 502, {"ok": False, "error": "Pesan gagal dikirim ke Telegram."}
    return 200, {"ok": True, "message": "Ringkasan sumber resmi berhasil dikirim."}


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "SIAGA-UTARA"
    sys_version = ""

    def _write(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, value: dict) -> None:
        self._write(
            status,
            "application/json; charset=utf-8",
            json.dumps(value, ensure_ascii=False).encode("utf-8"),
        )

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/data":
            try:
                self._json(200, dashboard_data())
            except Exception:
                self._json(502, {"ok": False, "error": "Data sumber resmi tidak tersedia."})
            return
        if path not in ("/", "/index.html"):
            self._json(404, {"ok": False, "error": "Tidak ditemukan."})
            return
        try:
            content = INDEX_PATH.read_bytes()
        except OSError:
            self._json(500, {"ok": False, "error": "Halaman tidak tersedia."})
            return
        self._write(200, "text/html; charset=utf-8", content)

    def do_POST(self) -> None:
        if urlsplit(self.path).path != "/api/send":
            self._json(404, {"ok": False, "error": "Tidak ditemukan."})
            return
        if self.headers.get_content_type() != "application/json":
            self._json(415, {"ok": False, "error": "Tipe permintaan tidak didukung."})
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self._json(413 if length > MAX_BODY_BYTES else 400, {"ok": False, "error": "Ukuran permintaan tidak valid."})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            self._json(400, {"ok": False, "error": "Permintaan tidak valid."})
            return
        status, response = handle_send(payload, self.server.config, self.server.limiter)
        self._json(status, response)

    def log_message(self, format: str, *args) -> None:
        # Never log request bodies or client-supplied data.
        return


def main() -> None:
    config = load_config()
    server = ThreadingHTTPServer((HOST, PORT), DashboardHandler)
    server.daemon_threads = True
    server.config = config
    server.limiter = RateLimiter(limit=3, window_seconds=60.0)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
