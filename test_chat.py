import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import notify


class IsolatedBotTest(unittest.TestCase):
    def setUp(self):
        notify.CHAT_HISTORY.clear()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        env = root / ".env"
        env.write_text("TELEGRAM_BOT_TOKEN=test-token\nTELEGRAM_CHAT_ID=test-chat\n", encoding="utf-8")
        self.config_patch = patch.dict(notify.CONFIG, {
            "env_file": env,
            "delivery_state_file": root / "delivery.json",
            "send_lock_file": root / "send.lock",
            "updates_state_file": root / "updates.json",
            "alert_subscribers_file": root / "subscribers.json",
            "station_status_state_file": root / "station_status_state.json",
        })
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.addCleanup(self.tmp.cleanup)


class ConversationInputTests(IsolatedBotTest):
    def test_any_private_user_can_chat_but_group_messages_are_rejected(self):
        allowed = {
            "message": {
                "text": "Apa kondisi sekarang?",
                "chat": {"id": 987, "type": "private"},
                "from": {"id": 987},
            }
        }
        group = {
            "message": {
                "text": "Apa kondisi sekarang?",
                "chat": {"id": -123, "type": "group"},
                "from": {"id": 987},
            }
        }
        self.assertTrue(notify.is_private_text(allowed))
        self.assertFalse(notify.is_private_text(group))

    def test_model_context_contains_live_data_and_source_safety_rules(self):
        snapshot = {
            "fetched_at": "2026-12-11 12:00 WIB",
            "tma": {"available": True, "data": {"stations": [{"name": "Pasar Ikan - Laut", "value_cm": 132}]}},
            "rob": {"available": False, "error": "Data sumber tidak tersedia"},
            "weather": {"available": True, "data": {"location": "Penjaringan", "forecasts": []}},
        }
        messages = notify.build_chat_messages(snapshot, "Berapa TMA Pasar Ikan?", [])
        self.assertEqual(messages[-1], {"role": "user", "content": "Berapa TMA Pasar Ikan?"})
        system_text = messages[0]["content"]
        self.assertIn("https://bpbd.jakarta.go.id/waterlevel", system_text)
        self.assertIn("132", system_text)
        self.assertIn("Data sumber tidak tersedia", system_text)
        self.assertIn("jangan mengarang", system_text.casefold())
        self.assertIn("bukan status resmi", system_text.casefold())
        self.assertIn("Jakarta Utara saja", system_text)
        self.assertIn("informasi umum", system_text.casefold())
        self.assertIn("data live tidak tersedia", system_text.casefold())
        self.assertIn("/luar", system_text)

    def test_recent_conversation_is_included_and_limited(self):
        snapshot = {"fetched_at": "now"}
        history = [
            {"role": "user", "content": f"U{i}"} if i % 2 == 0 else {"role": "assistant", "content": f"A{i}"}
            for i in range(14)
        ]
        messages = notify.build_chat_messages(snapshot, "Pertanyaan lanjut", history)
        self.assertEqual(len(messages), 12)
        self.assertEqual(messages[-2]["content"], "A13")
        self.assertEqual(messages[-1]["content"], "Pertanyaan lanjut")


class ChatModelTests(IsolatedBotTest):
    def test_local_proxy_chat_completion_parses_assistant_response(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return json.dumps({"choices": [{"message": {"content": "TMA tercatat 132 cm."}}]}).encode()

        messages = [{"role": "user", "content": "Berapa TMA?"}]
        with patch("notify.urllib.request.urlopen", return_value=Response()) as open_url:
            answer = notify.call_chat_model(messages)
        request = open_url.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8645/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer siaga-utara-local-proxy")
        body = json.loads(request.data)
        self.assertEqual(body["messages"], messages)
        self.assertEqual(answer, "TMA tercatat 132 cm.")

    def test_model_failures_are_sanitized(self):
        import urllib.error

        with patch("notify.urllib.request.urlopen", side_effect=urllib.error.URLError("secret-bearing detail")):
            with self.assertRaises(notify.ChatCompletionError) as caught:
                notify.call_chat_model([{"role": "user", "content": "hi"}])
        self.assertNotIn("secret-bearing detail", str(caught.exception))


class ConversationHandlingTests(IsolatedBotTest):
    def test_other_private_user_gets_reply_in_their_own_chat(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        snapshot = {"fetched_at": "now", "tma": {"available": False}}
        sent = []
        prompts = []
        start = datetime(2026, 12, 21, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        with patch.object(notify.sources, "fetch_north_jakarta_snapshot", return_value=snapshot):
            for chat_id, text in (("user-1", "pertanyaan rahasia user satu"), ("user-2", "pertanyaan user dua")):
                update = {"message": {
                    "text": text,
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": chat_id},
                }}
                processed, wait = notify.handle_telegram_update(
                    update,
                    now=start if chat_id == "user-1" else start.replace(minute=0, second=3),
                    sender=lambda _token, chat, reply: sent.append((chat, reply)),
                    chat_client=lambda messages: prompts.append(messages) or "Jawaban umum.",
                )
                self.assertTrue(processed)
                self.assertEqual(wait, 0)
        self.assertEqual([chat for chat, _reply in sent], ["user-1", "user-2"])
        self.assertNotIn("pertanyaan rahasia user satu", json.dumps(prompts[1], ensure_ascii=False))

    def test_authorized_normal_message_gets_grounded_reply_and_keeps_short_context(self):
        snapshot = {
            "fetched_at": "2026-12-11 12:00 WIB",
            "tma": {"available": True, "data": {"stations": [{"name": "Pasar Ikan - Laut", "value_cm": 132, "source_code": "T"}]}},
            "rob": {"available": True, "data": {"warning": "Nihil", "validity": "hari ini"}},
            "weather": {"available": False},
        }
        update = {
            "update_id": 901,
            "message": {
                "text": "Apa kondisi Pasar Ikan?",
                "chat": {"id": "test-chat", "type": "private"},
                "from": {"id": "test-chat"},
            },
        }
        sent = []
        with patch.object(notify.sources, "fetch_live_data", return_value=snapshot):
            processed, wait = notify.handle_telegram_update(
                update,
                sender=lambda _token, chat, text: sent.append((chat, text)),
                chat_client=lambda messages: "Pasar Ikan tercatat 132 cm pada data BPBD.",
            )
        self.assertTrue(processed)
        self.assertEqual(wait, 0)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], "test-chat")
        self.assertIn("Pasar Ikan tercatat 132 cm", sent[0][1])
        self.assertIn("Sumber:", sent[0][1])
        self.assertEqual(notify.CHAT_HISTORY["test-chat"][-2]["role"], "user")
        self.assertEqual(notify.CHAT_HISTORY["test-chat"][-1]["role"], "assistant")

    def test_out_of_area_question_receives_only_dashboard_scope_and_policy(self):
        snapshot = {
            "fetched_at": "2026-12-11 12:00 WIB",
            "tma": {"available": True, "data": {"stations": [
                {"name": "Waduk Pluit", "value_cm": -170, "source_code": "T"},
                {"name": "Pasar Ikan - Laut", "value_cm": 130, "source_code": "T"},
                {"name": "Bendung Katulampa", "value_cm": 20, "source_code": "M"},
            ]}},
            "rob": {"available": True, "data": {"warning": "NIHIL", "validity": "hari ini"}},
            "weather": {"available": True, "data": {"location": "Penjaringan, Penjaringan", "forecasts": []}},
        }
        update = {
            "message": {
                "text": "Bagaimana kondisi banjir Bandung sekarang?",
                "chat": {"id": "test-chat", "type": "private"},
                "from": {"id": "test-chat"},
            }
        }
        sent = []
        prompt = []
        with patch.object(notify.sources, "fetch_live_data", return_value=snapshot):
            processed, wait = notify.handle_telegram_update(
                update,
                sender=lambda _token, chat, text: sent.append((chat, text)),
                chat_client=lambda messages: prompt.extend(messages) or "Saya tidak dapat memverifikasi kondisi live Bandung.",
            )
        self.assertTrue(processed)
        self.assertEqual(wait, 0)
        prompt_text = prompt[0]["content"]
        self.assertIn("Jakarta Utara", prompt_text)
        self.assertNotIn("Bendung Katulampa", prompt_text)
        self.assertIn("informasi umum", prompt_text.casefold())
        self.assertIn("data live tidak tersedia", prompt_text.casefold())
        self.assertIn("Bandung", prompt[-1]["content"])
        self.assertIn("cakupan live bot sama dengan dashboard: jakarta utara saja", sent[0][1].casefold())

    def test_luar_command_shows_other_live_tma_stations_and_keeps_dashboard_scope_separate(self):
        snapshot = {
            "fetched_at": "2026-12-11 12:00 WIB",
            "tma": {"available": True, "data": {
                "observed_at": "2026-12-11 11:00 WIB",
                "stations": [
                    {"name": "Waduk Pluit", "value_cm": -175, "source_code": "T"},
                    {"name": "Pasar Ikan - Laut", "value_cm": 206, "source_code": "T"},
                    {"name": "Pos Sunter Hulu", "value_cm": 80, "source_code": "MT"},
                    {"name": "Bendung Katulampa", "value_cm": 20, "source_code": "M"},
                ],
            }},
        }
        update = {
            "message": {
                "text": "/luar",
                "chat": {"id": "test-chat", "type": "private"},
                "from": {"id": "test-chat"},
            }
        }
        sent = []
        with patch.object(notify.sources, "fetch_live_data", return_value=snapshot):
            processed, wait = notify.handle_telegram_update(
                update,
                sender=lambda _token, chat, text: sent.append((chat, text)),
            )
        self.assertTrue(processed)
        self.assertEqual(wait, 0)
        self.assertEqual(len(sent), 1)
        message = sent[0][1]
        self.assertIn("Pos Sunter Hulu: 80 cm (MT)", message)
        self.assertIn("Bendung Katulampa: 20 cm (M)", message)
        self.assertNotIn("Waduk Pluit: -175 cm", message)
        self.assertNotIn("Pasar Ikan - Laut: 206 cm", message)
        self.assertIn("bukan status resmi", message.casefold())
        self.assertIn("https://bpbd.jakarta.go.id/waterlevel", message)

    def test_luar_command_reports_unavailable_tma_without_fallback_values(self):
        snapshot = {"fetched_at": "now", "tma": {"available": False}}
        message = notify.format_outside_tma_message(snapshot)
        self.assertIn("tidak tersedia", message.casefold())
        self.assertNotIn("Pos Sunter Hulu: 80", message)

    def test_help_explains_luar_command_and_its_limits(self):
        update = {
            "message": {
                "text": "/help",
                "chat": {"id": "test-chat", "type": "private"},
                "from": {"id": "test-chat"},
            }
        }
        sent = []
        processed, wait = notify.handle_telegram_update(
            update,
            sender=lambda _token, chat, text: sent.append((chat, text)),
        )
        self.assertTrue(processed)
        self.assertEqual(wait, 0)
        self.assertIn("/luar", sent[0][1])
        self.assertIn("Sunter Hulu", sent[0][1])
        self.assertIn("/langganan", sent[0][1])
        self.assertIn("/berhenti", sent[0][1])
        self.assertIn("bukan status resmi", sent[0][1].casefold())

    def test_user_can_opt_in_and_stop_station_status_alerts(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        start = datetime(2026, 12, 21, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        sent = []
        for command, when in (("/langganan", start), ("/berhenti", start + timedelta(seconds=3))):
            update = {"message": {
                "text": command,
                "chat": {"id": "new-user", "type": "private"},
                "from": {"id": "new-user"},
            }}
            processed, wait = notify.handle_telegram_update(
                update,
                now=when,
                sender=lambda _token, chat, text: sent.append((chat, text)),
            )
            self.assertTrue(processed)
            self.assertEqual(wait, 0)
            subscribers = notify.read_alert_subscribers()
            if command == "/langganan":
                self.assertIn("new-user", subscribers)
                self.assertIn("test-chat", subscribers)
            else:
                self.assertNotIn("new-user", subscribers)
        self.assertEqual([chat for chat, _text in sent], ["new-user", "new-user"])

    def test_reset_command_clears_ephemeral_context(self):
        notify.CHAT_HISTORY["test-chat"] = [
            {"role": "user", "content": "lama"},
            {"role": "assistant", "content": "jawaban lama"},
        ]
        update = {
            "message": {
                "text": "/reset",
                "chat": {"id": "test-chat", "type": "private"},
                "from": {"id": "test-chat"},
            }
        }
        sent = []
        processed, _wait = notify.handle_telegram_update(
            update,
            sender=lambda _token, chat, text: sent.append((chat, text)),
        )
        self.assertTrue(processed)
        self.assertNotIn("test-chat", notify.CHAT_HISTORY)
        self.assertIn("konteks", sent[0][1].casefold())


if __name__ == "__main__":
    unittest.main()
