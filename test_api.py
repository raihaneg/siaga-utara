import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import api


class DashboardDataTests(unittest.TestCase):
    def test_api_endpoint_returns_live_snapshot_limited_to_north_jakarta(self):
        from unittest.mock import patch
        snapshot = {
            "fetched_at": "now",
            "tma": {"available": True, "data": {"stations": [
                {"name": "Bendung Katulampa", "value_cm": 20},
                {"name": "Waduk Pluit", "value_cm": -180},
                {"name": "Pasar Ikan - Laut", "value_cm": 215},
                {"name": "Pos Sunter Hulu", "value_cm": 80},
            ]}},
            "weather": {"available": True, "data": {"location": "Penjaringan, Penjaringan"}},
        }
        with patch("api.sources.fetch_live_data", return_value=snapshot) as fetch:
            result = api.dashboard_data()
        fetch.assert_called_once_with()
        stations = result["tma"]["data"]["stations"]
        self.assertEqual([row["name"] for row in stations], ["Waduk Pluit", "Pasar Ikan - Laut"])
        self.assertEqual(result["region"]["name"], "Jakarta Utara")
        self.assertEqual(result["weather"]["data"]["location"], "Penjaringan, Jakarta Utara")
        self.assertEqual(snapshot["weather"]["data"]["location"], "Penjaringan, Penjaringan")
        self.assertEqual(len(snapshot["tma"]["data"]["stations"]), 4)

    def test_unavailable_tma_remains_unavailable_in_north_jakarta_snapshot(self):
        from unittest.mock import patch
        snapshot = {"tma": {"available": False, "error": "offline"}, "rob": {"available": True}}
        with patch("api.sources.fetch_live_data", return_value=snapshot):
            result = api.dashboard_data()
        self.assertFalse(result["tma"]["available"])
        self.assertEqual(result["region"]["name"], "Jakarta Utara")


class DotenvTests(unittest.TestCase):
    def test_load_config_reads_only_required_keys_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text(
                "TELEGRAM_BOT_TOKEN=bot-secret\n"
                "TELEGRAM_CHAT_ID=12345\n"
                "NOTIFY_BUTTON_PASSWORD=button-secret-with-at-least-thirty-two-bytes\n",
                encoding="utf-8",
            )
            config = api.load_config(env_path)
        self.assertEqual(config.token, "bot-secret")
        self.assertEqual(config.chat_id, "12345")
        self.assertEqual(config.password, "button-secret-with-at-least-thirty-two-bytes")


class MessageAndRateLimitTests(unittest.TestCase):
    def test_message_uses_live_source_summary_without_demo_label(self):
        from unittest.mock import patch
        snapshot = {
            "tma": {"available": True, "data": {"observed_at": "2026-12-09 22:00 WIB", "stations": [
                {"name": "Pasar Ikan - Laut", "value_cm": 132, "source_code": "T"}
            ]}},
            "rob": {"available": True, "data": {"validity": "hari ini", "warning": "NIHIL"}},
            "weather": {"available": True, "data": {"location": "Penjaringan", "forecasts": [
                {"datetime": "2026-12-09 22:00:00", "weather": "Berawan", "temperature_c": 28}
            ]}},
        }
        with patch("api.dashboard_data", return_value=snapshot):
            text = api.build_message()
        self.assertIn("Pasar Ikan - Laut: 132 cm", text)
        self.assertIn("NIHIL", text)
        self.assertIn("BMKG", text)
        self.assertNotIn("DEMO", text.upper())
        self.assertLessEqual(len(text), api.MAX_MESSAGE_LENGTH)

    def test_rate_limiter_allows_three_and_rejects_fourth_within_window(self):
        now = [100.0]
        limiter = api.RateLimiter(clock=lambda: now[0])
        self.assertEqual([limiter.allow() for _ in range(4)], [True, True, True, False])
        now[0] += 60.0
        self.assertTrue(limiter.allow())


class ApiSendTests(unittest.TestCase):
    def setUp(self):
        self.config = api.Config("token-from-file", "chat-from-file", "strong-password")
        self.limiter = api.RateLimiter()
        self.sender = Mock()

    def test_wrong_password_does_not_send(self):
        status, body = api.handle_send({"password": "wrong"}, self.config, self.limiter, self.sender)
        self.assertEqual(status, 401)
        self.assertEqual(body["ok"], False)
        self.sender.assert_not_called()

    def test_valid_password_sends_fixed_message_to_configured_chat(self):
        status, body = api.handle_send({"password": "strong-password"}, self.config, self.limiter, self.sender)
        self.assertEqual(status, 200)
        self.assertEqual(body["ok"], True)
        self.sender.assert_called_once_with(
            "token-from-file", "chat-from-file", api.build_message()
        )

    def test_request_cannot_select_chat_or_message(self):
        status, _ = api.handle_send(
            {"password": "strong-password", "chat_id": "attacker", "message": "override"},
            self.config,
            self.limiter,
            self.sender,
        )
        self.assertEqual(status, 400)
        self.sender.assert_not_called()

    def test_fourth_authenticated_send_is_rejected(self):
        for _ in range(3):
            self.assertEqual(
                api.handle_send({"password": "strong-password"}, self.config, self.limiter, self.sender)[0],
                200,
            )
        status, _ = api.handle_send(
            {"password": "strong-password"}, self.config, self.limiter, self.sender
        )
        self.assertEqual(status, 429)
        self.assertEqual(self.sender.call_count, 3)

    def test_invalid_payload_is_rejected(self):
        for payload in (None, [], {}, {"password": 7}, {"password": ""}):
            with self.subTest(payload=payload):
                status, _ = api.handle_send(payload, self.config, api.RateLimiter(), self.sender)
                self.assertEqual(status, 400)
        self.sender.assert_not_called()

    def test_failed_telegram_send_does_not_leak_details(self):
        sender = Mock(side_effect=api.TelegramSendError("sensitive failure"))
        status, body = api.handle_send(
            {"password": "strong-password"}, self.config, api.RateLimiter(), sender
        )
        self.assertEqual(status, 502)
        self.assertNotIn("sensitive", json.dumps(body))


if __name__ == "__main__":
    unittest.main()
