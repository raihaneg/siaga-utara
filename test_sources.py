import unittest

import sources


class OfficialSourceParserTests(unittest.TestCase):
    def test_north_jakarta_scope_filters_other_stations_without_mutating_source(self):
        raw = {
            "fetched_at": "now",
            "tma": {"available": True, "data": {"stations": [
                {"name": "Bendung Katulampa", "value_cm": 20},
                {"name": "Waduk Pluit", "value_cm": -180},
                {"name": "Pasar Ikan - Laut", "value_cm": 215},
                {"name": "Pos Sunter Hulu", "value_cm": 80},
            ]}},
            "weather": {"available": True, "data": {"location": "Penjaringan, Penjaringan"}},
        }
        result = sources.scope_north_jakarta_snapshot(raw)
        self.assertEqual(
            [row["name"] for row in result["tma"]["data"]["stations"]],
            ["Waduk Pluit", "Pasar Ikan - Laut"],
        )
        self.assertEqual(result["region"]["name"], "Jakarta Utara")
        self.assertEqual(result["weather"]["data"]["location"], "Penjaringan, Jakarta Utara")
        self.assertEqual(len(raw["tma"]["data"]["stations"]), 4)
        self.assertEqual(raw["weather"]["data"]["location"], "Penjaringan, Penjaringan")

    def test_north_jakarta_scope_preserves_unavailable_source_state(self):
        raw = {"tma": {"available": False, "error": "offline"}}
        result = sources.scope_north_jakarta_snapshot(raw)
        self.assertFalse(result["tma"]["available"])
        self.assertEqual(result["region"]["name"], "Jakarta Utara")

    def test_waterlevel_parser_uses_latest_bpbd_column_and_source_timestamp(self):
        html = """
        <input type="date" id="datetma" value="2026-12-09" name="tgl">
        <table><tr><td></td><td>Waktu</td></tr>
        <tr><td>Pintu Air</td><td>22:00</td><td>21:00</td></tr>
        <tr><td>Pasar Ikan - Laut</td><td class="siaga3">132 cm (T)</td><td class="siaga4">130 cm (T)</td></tr>
        <tr><td>Waduk Pluit</td><td class="siaga4">-185 cm (MT)</td><td class="siaga4">-180 cm (T)</td></tr>
        </table>
        """
        result = sources.parse_waterlevel_html(html)
        self.assertEqual(result["observed_at"], "2026-12-09 22:00 WIB")
        self.assertEqual(result["stations"], [
            {"name": "Pasar Ikan - Laut", "value_cm": 132, "source_code": "T", "status_code": "siaga3"},
            {"name": "Waduk Pluit", "value_cm": -185, "source_code": "MT", "status_code": "siaga4"},
        ])

    def test_waterlevel_parser_ignores_historical_status_and_unknown_classes(self):
        html = """
        <table>
        <tr><td>Pintu Air</td><td>15:00</td><td>14:00</td></tr>
        <tr><td>Pos Contoh</td><td>200 cm (T)</td><td class="siaga1">250 cm (H)</td></tr>
        <tr><td>Pos Lain</td><td class="unknown">100 cm (M)</td><td class="siaga3">120 cm (T)</td></tr>
        </table>
        """
        result = sources.parse_waterlevel_html(html)
        self.assertIsNone(result["stations"][0]["status_code"])
        self.assertIsNone(result["stations"][1]["status_code"])

    def test_waterlevel_parser_rejects_empty_or_unrecognized_source(self):
        with self.assertRaises(ValueError):
            sources.parse_waterlevel_html("<html>tidak ada tabel TMA</html>")

    def test_maritime_parser_preserves_official_warning_and_validity(self):
        html = """
        <h1>Informasi Cuaca Maritim &amp; Gelombang Air Laut</h1>
        <p>07:00 - 19:00 WIB, 09 Desember 2026</p>
        <h3>Peringatan Dini</h3><p>Waspada gelombang tinggi di Teluk Jakarta.</p>
        <h3>Kondisi Sinoptik</h3><p>Angin timur.</p>
        """
        result = sources.parse_maritime_html(html)
        self.assertEqual(result["validity"], "07:00 - 19:00 WIB, 09 Desember 2026")
        self.assertEqual(result["warning"], "Waspada gelombang tinggi di Teluk Jakarta.")

    def test_maritime_parser_understands_no_warning_without_inventing_one(self):
        html = "<p>Peringatan Dini</p><p>NIHIL (Tidak ada peringatan gelombang tinggi)</p>"
        self.assertEqual(sources.parse_maritime_html(html)["warning"],
                         "NIHIL (Tidak ada peringatan gelombang tinggi)")

    def test_bmkg_parser_returns_forecast_and_location(self):
        payload = {
            "lokasi": {"desa": "Penjaringan", "kecamatan": "Penjaringan"},
            "data": [{"cuaca": [[
                {"local_datetime": "2026-12-09 22:00:00", "weather_desc": "Berawan", "t": 28, "hu": 80},
                {"local_datetime": "2026-12-10 01:00:00", "weather_desc": "Hujan Ringan", "t": 27, "hu": 88},
            ]]}],
        }
        result = sources.parse_bmkg_forecast(payload)
        self.assertEqual(result["location"], "Penjaringan, Penjaringan")
        self.assertEqual(result["forecasts"][0]["weather"], "Berawan")
        self.assertEqual(result["forecasts"][1]["temperature_c"], 27)

    def test_bmkg_parser_rejects_invalid_payload(self):
        with self.assertRaises(ValueError):
            sources.parse_bmkg_forecast({"data": []})


if __name__ == "__main__":
    unittest.main()
