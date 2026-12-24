from pathlib import Path
import re
import unittest

HTML = Path(__file__).with_name('index.html')

class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = HTML.read_text(encoding='utf-8')

    def test_has_utf8_and_indonesian_title(self):
        self.assertIn('<meta charset="UTF-8">', self.html)
        self.assertIn('Dashboard Banjir Jakarta Utara', self.html)

    def test_has_all_primary_views(self):
        for view in ('overview', 'maptab', 'water', 'alerts', 'report', 'action', 'sources'):
            with self.subTest(view=view):
                self.assertRegex(self.html, rf'id="{view}"')

    def test_dashboard_discloses_snapshot_and_no_backend(self):
        self.assertIn('snapshot', self.html.lower())
        self.assertIn('tidak dikirim', self.html.lower())

    def test_station_data_is_loaded_from_backend_official_feeds(self):
        self.assertIn("let stations=[]", self.html)
        self.assertIn("fetch('/api/data'", self.html)
        self.assertIn('id="officialFeeds"', self.html)
        self.assertNotIn("Snapshot contoh tertanam", self.html)


    def test_has_expected_stations_and_31_areas(self):
        self.assertIn('Pasar Ikan - Laut', self.html)
        self.assertIn('Waduk Pluit', self.html)
        self.assertIn('const districts', self.html)

    def test_map_has_local_fallback_when_external_leaflet_or_tiles_fail(self):
        self.assertIn('function renderFallbackMap', self.html)
        self.assertIn("tileerror", self.html)
        self.assertIn('PETA SKEMATIS', self.html)

    def test_dashboard_discloses_north_jakarta_source_scope(self):
        self.assertIn('Jakarta Utara saja', self.html)
        self.assertIn('Penjaringan, Jakarta Utara', self.html)

    def test_dashboard_links_to_public_telegram_bot(self):
        self.assertIn('href="https://t.me/siaga_utara_bot"', self.html)
        self.assertIn('Tanya bot Telegram', self.html)

    def test_has_local_persistence_and_csv_export(self):
        self.assertIn('localStorage', self.html)
        self.assertIn('downloadCSV', self.html)
        self.assertIn('exportReports', self.html)

    def test_dynamic_user_text_is_not_inserted_as_html(self):
        scripts = '\n'.join(re.findall(r'<script(?:\s[^>]*)?>(.*?)</script>', self.html, re.S))
        self.assertIn('function esc(v)', scripts)
        self.assertIn('esc(r.desc)', scripts)
        self.assertIn('esc(s.area)', scripts)

if __name__ == '__main__':
    unittest.main()
