"""Fetch and parse live SIAGA UTARA data from official public sources."""

from __future__ import annotations

import copy
import json
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from typing import Any
from zoneinfo import ZoneInfo

BPBD_TMA_URL = "https://bpbd.jakarta.go.id/waterlevel"
BPBD_ROB_URL = "https://bpbd.jakarta.go.id/gelombanglaut"
BMKG_WEATHER_URL = "https://api.bmkg.go.id/publik/prakiraan-cuaca?adm4=31.72.01.1001"
BMKG_WEATHER_SOURCE = "https://data.bmkg.go.id/prakiraan-cuaca/"
CACHE_TTL_SECONDS = 180
NORTH_JAKARTA_STATION_NAMES = frozenset({"Waduk Pluit", "Pasar Ikan - Laut"})
NORTH_JAKARTA_REGION = {
    "name": "Jakarta Utara",
    "districts": ["Penjaringan", "Pademangan", "Tanjung Priok", "Koja", "Kelapa Gading", "Cilincing"],
    "administrative_areas": 31,
    "tma_coverage": ["Waduk Pluit", "Pasar Ikan - Laut"],
    "weather_location": "Penjaringan, Jakarta Utara",
    "rob_scope": "Peringatan pesisir DKI Jakarta; tidak terperinci per kelurahan",
}


def scope_north_jakarta_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Project a source snapshot to the same geographic scope as the dashboard."""
    result = copy.deepcopy(snapshot)
    tma = result.get("tma")
    if isinstance(tma, dict) and tma.get("available") and isinstance(tma.get("data"), dict):
        stations = tma["data"].get("stations", [])
        if isinstance(stations, list):
            tma["data"]["stations"] = [
                station for station in stations
                if isinstance(station, dict)
                and station.get("name") in NORTH_JAKARTA_STATION_NAMES
            ]
        tma["data"]["region"] = NORTH_JAKARTA_REGION["name"]
    weather = result.get("weather")
    if isinstance(weather, dict) and weather.get("available") and isinstance(weather.get("data"), dict):
        weather["data"]["location"] = NORTH_JAKARTA_REGION["weather_location"]
    result["region"] = copy.deepcopy(NORTH_JAKARTA_REGION)
    return result


def fetch_north_jakarta_snapshot() -> dict[str, Any]:
    """Fetch the live feeds and scope them identically for bot and dashboard."""
    return scope_north_jakarta_snapshot(fetch_live_data())


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.table_depth = 0
        self.rows: list[list[str]] = []
        self.row_classes: list[list[str]] = []
        self.row: list[str] | None = None
        self.current_row_classes: list[str] | None = None
        self.cell: list[str] | None = None
        self.cell_class = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.table_depth += 1
        elif self.table_depth == 1 and tag == "tr":
            self.row = []
            self.current_row_classes = []
        elif self.table_depth == 1 and tag in ("td", "th"):
            self.cell = []
            self.cell_class = dict(attrs).get("class") or ""

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self.table_depth == 1 and tag in ("td", "th") and self.cell is not None:
            if self.row is not None:
                self.row.append(" ".join("".join(self.cell).split()))
            if self.current_row_classes is not None:
                self.current_row_classes.append(self.cell_class)
            self.cell = None
            self.cell_class = ""
        elif self.table_depth == 1 and tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row_classes.append(self.current_row_classes or [])
            self.row = None
            self.current_row_classes = None
        elif tag == "table" and self.table_depth:
            self.table_depth -= 1


class _TextParser(HTMLParser):
    BLOCKS = {"br", "p", "div", "h1", "h2", "h3", "h4", "tr", "td", "th", "li"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def parse_waterlevel_html(html: str) -> dict[str, Any]:
    """Parse latest BPBD/Dinas SDA values and its published Siaga class, never thresholds."""
    date_match = re.search(r'<input\b[^>]*\bvalue=["\'](\d{4}-\d{2}-\d{2})["\'][^>]*\bid=["\']datetma', html, re.I)
    if not date_match:
        date_match = re.search(r'\bid=["\']datetma["\'][^>]*\bvalue=["\'](\d{4}-\d{2}-\d{2})', html, re.I)

    parser = _TableParser()
    parser.feed(html)
    rows = parser.rows
    header = next((row for row in rows if row and row[0].casefold() in ("pintu air", "pos")), None)
    if not header or len(header) < 2:
        raise ValueError("BPBD TMA table is missing its current observation column")
    latest_time = header[1]
    stations: list[dict[str, Any]] = []
    for row_index, row in enumerate(rows):
        if len(row) < 2 or row is header:
            continue
        name = row[0].strip()
        if not name or name.casefold() in ("pintu air", "pos"):
            continue
        reading = re.search(r"(-?\d+(?:[.,]\d+)?)\s*cm\s*\(([^)]+)\)", row[1], re.I)
        if not reading:
            continue
        latest_classes = parser.row_classes[row_index][1:2]
        class_tokens = latest_classes[0].casefold().split() if latest_classes else []
        status_code = next(
            (token for token in class_tokens if token in {"siaga1", "siaga2", "siaga3", "siaga4"}),
            None,
        )
        stations.append({
            "name": name,
            "value_cm": float(reading.group(1).replace(",", ".")),
            "source_code": reading.group(2).strip(),
            "status_code": status_code,
        })
    if not stations:
        raise ValueError("No station readings were found in BPBD TMA data")
    observed_date = date_match.group(1) if date_match else ""
    observed_at = f"{observed_date} {latest_time} WIB".strip()
    return {"observed_at": observed_at, "stations": stations}


def parse_maritime_html(html: str) -> dict[str, str]:
    """Extract BPBD's displayed BMKG maritime warning and period verbatim."""
    parser = _TextParser()
    parser.feed(html)
    text = "\n".join(" ".join(part.split()) for part in parser.parts if part.strip())
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    warning_index = next((i for i, line in enumerate(lines) if re.fullmatch(r"peringatan\s+dini", line, re.I)), None)
    if warning_index is None or warning_index + 1 >= len(lines):
        raise ValueError("BPBD maritime warning section was not found")
    warning = lines[warning_index + 1]
    if warning.casefold() in ("peringatan dini", "kondisi sinoptik"):
        raise ValueError("BPBD maritime warning text was empty")
    validity = ""
    for line in lines[:warning_index]:
        if re.search(r"\b\d{1,2}:\d{2}.*\b\d{4}\b", line):
            validity = line
    return {"validity": validity, "warning": warning}


def parse_bmkg_forecast(payload: dict[str, Any]) -> dict[str, Any]:
    """Parse open BMKG ADM4 forecast JSON into display-safe forecast records."""
    location = payload.get("lokasi")
    data = payload.get("data")
    if not isinstance(location, dict) or not isinstance(data, list) or not data:
        raise ValueError("BMKG forecast response has no location or forecast data")
    groups = data[0].get("cuaca") if isinstance(data[0], dict) else None
    if not isinstance(groups, list):
        raise ValueError("BMKG forecast response has an invalid forecast list")
    records: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, list):
            continue
        for item in group:
            if not isinstance(item, dict):
                continue
            when = item.get("local_datetime") or item.get("datetime")
            weather = item.get("weather_desc")
            if not isinstance(when, str) or not isinstance(weather, str):
                continue
            records.append({
                "datetime": when,
                "weather": weather,
                "temperature_c": item.get("t"),
                "humidity_pct": item.get("hu"),
                "rain_mm": item.get("tp"),
                "wind_kmh": item.get("ws"),
            })
    if not records:
        raise ValueError("BMKG forecast response contains no usable forecast records")
    area = ", ".join(str(location.get(key, "")).strip() for key in ("desa", "kecamatan") if location.get(key))
    return {"location": area or "Lokasi tidak diketahui", "forecasts": records}


def _get(url: str, *, accept: str = "text/html") -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "SIAGA-UTARA/1.0 (public monitoring dashboard)", "Accept": accept},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read(2_000_001)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Sumber resmi tidak dapat dihubungi") from exc
    if len(body) > 2_000_000:
        raise RuntimeError("Respons sumber resmi melebihi batas ukuran")
    return body


def _wib_now() -> str:
    return datetime.now(ZoneInfo("Asia/Jakarta")).strftime("%Y-%m-%d %H:%M:%S WIB")


def _source_result(url: str, fetcher, parser) -> dict[str, Any]:
    try:
        value = parser(fetcher(url))
        return {"available": True, "source": url, "retrieved_at": _wib_now(), "data": value}
    except (RuntimeError, ValueError, UnicodeError, json.JSONDecodeError):
        return {"available": False, "source": url, "retrieved_at": _wib_now(), "error": "Data sumber tidak tersedia; coba perbarui kembali."}


def fetch_live_data(fetcher=None, *, use_cache: bool = True) -> dict[str, Any]:
    """Fetch independent official feeds; never substitute fabricated fallback data."""
    fetch = fetcher or _get
    global _CACHE, _CACHE_AT
    now = time.monotonic()
    with _CACHE_LOCK:
        if use_cache and _CACHE is not None and now - _CACHE_AT < CACHE_TTL_SECONDS:
            return _CACHE

    def html_parser(parser):
        def parse(body: bytes):
            return parser(body.decode("utf-8", "replace"))
        return parse

    def bmkg_parser(body: bytes):
        return parse_bmkg_forecast(json.loads(body.decode("utf-8")))

    result = {
        "fetched_at": _wib_now(),
        "tma": _source_result(BPBD_TMA_URL, fetch, html_parser(parse_waterlevel_html)),
        "rob": _source_result(BPBD_ROB_URL, fetch, html_parser(parse_maritime_html)),
        "weather": _source_result(BMKG_WEATHER_URL, fetch, bmkg_parser),
        "weather_source": BMKG_WEATHER_SOURCE,
    }
    with _CACHE_LOCK:
        _CACHE = result
        _CACHE_AT = time.monotonic()
    return result


_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, Any] | None = None
_CACHE_AT = 0.0
