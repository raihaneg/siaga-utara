import unittest

import notify


class StatusClassificationTests(unittest.TestCase):
    def test_live_status_message_explains_official_stage_and_does_not_guess_from_cm(self):
        snapshot = {
            "fetched_at": "09-12-2026 22:00 WIB",
            "tma": {"available": True, "source": "https://bpbd.jakarta.go.id/waterlevel", "data": {
                "observed_at": "2026-12-09 22:00 WIB", "stations": [
                    {"name": "Pasar Ikan - Laut", "value_cm": 132, "source_code": "T", "status_code": "siaga1"},
                    {"name": "Waduk Pluit", "value_cm": -185, "source_code": "MT", "status_code": None},
                ]}},
            "rob": {"available": False},
            "weather": {"available": False},
        }
        message = notify.format_live_message(snapshot, "Ringkasan status")
        self.assertIn("AWAS / SIAGA I", message)
        self.assertIn("bahaya", message.casefold())
        self.assertIn("tidak ada satu ambang cm yang berlaku untuk semua pos", message.casefold())
        self.assertIn("Status resmi BPBD tidak terbaca", message)
        self.assertIn("tidak dapat ditentukan dari angka TMA saja", message)

    def test_live_status_message_attributes_raw_values_to_official_sources(self):
        snapshot = {
            "fetched_at": "09-12-2026 22:00 WIB",
            "tma": {"available": True, "source": "https://bpbd.jakarta.go.id/waterlevel", "data": {
                "observed_at": "2026-12-09 22:00 WIB", "stations": [
                    {"name": "Pasar Ikan - Laut", "value_cm": 132, "source_code": "T"},
                    {"name": "Bendung Katulampa", "value_cm": 20, "source_code": "M"},
                ]}},
            "rob": {"available": True, "source": "https://bpbd.jakarta.go.id/gelombanglaut", "data": {
                "validity": "19:00-07:00 WIB", "warning": "NIHIL (Tidak ada peringatan gelombang tinggi)"}},
            "weather": {"available": True, "source": "https://api.bmkg.go.id/publik/prakiraan-cuaca", "data": {
                "location": "Penjaringan, Penjaringan", "forecasts": [
                    {"datetime": "2026-12-09 22:00:00", "weather": "Berawan", "temperature_c": 28}
                ]}},
        }
        message = notify.format_live_message(snapshot, "Ringkasan status")
        self.assertIn("BPBD / Dinas SDA", message)
        self.assertIn("Pasar Ikan - Laut: 132 cm (T)", message)
        self.assertNotIn("Bendung Katulampa", message)
        self.assertIn("Jakarta Utara", message)
        self.assertIn("NIHIL (Tidak ada peringatan gelombang tinggi)", message)
        self.assertIn("Prakiraan BMKG — Penjaringan", message)
        self.assertIn("https://bpbd.jakarta.go.id/waterlevel", message)
        self.assertNotIn("DEMO", message.upper())
        self.assertNotIn("Normal", message)
        self.assertNotIn("Siaga", message)


class HtmlParsingTests(unittest.TestCase):
    def test_dashboard_has_no_embedded_station_snapshot(self):
        from pathlib import Path
        html = Path("/root/siaga-utara/index.html").read_text(encoding="utf-8")
        self.assertIn("let stations=[]", html)
        self.assertIn("fetch('/api/data'", html)
        self.assertNotIn("const stations=[", html)


class StationStatusAlertTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        env = root / ".env"
        env.write_text(
            "TELEGRAM_BOT_TOKEN=test-token\nTELEGRAM_CHAT_ID=admin-chat\n",
            encoding="utf-8",
        )
        self.config_patch = patch.dict(notify.CONFIG, {
            "env_file": env,
            "state_file": root / "rob_state.json",
            "delivery_state_file": root / "delivery.json",
            "send_lock_file": root / "send.lock",
            "station_status_state_file": root / "station_statuses.json",
            "alert_subscribers_file": root / "alert_subscribers.json",
            "global_minimum_send_interval_seconds": 0,
            "chat_minimum_send_interval_seconds": 0,
        })
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_status_transition_uses_bpbd_stage_and_not_measurement_thresholds(self):
        snapshot = {
            "tma": {"available": True, "data": {"observed_at": "2026-12-21 15:00 WIB", "stations": [
                {"name": "Bendung Katulampa", "value_cm": 20, "source_code": "H", "status_code": "siaga1"},
                {"name": "Pos Besar", "value_cm": 9999, "source_code": "T", "status_code": None},
            ]}},
        }
        changes = notify.station_status_changes(
            {"Bendung Katulampa": "siaga3", "Pos Besar": "siaga4"}, snapshot
        )
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["station"], "Bendung Katulampa")
        self.assertEqual(changes[0]["previous_code"], "siaga3")
        self.assertEqual(changes[0]["current_code"], "siaga1")

    def test_first_snapshot_is_silent_and_establishes_baseline(self):
        snapshot = {"tma": {"available": True, "data": {"observed_at": "now", "stations": [
            {"name": "Pos A", "value_cm": 220, "source_code": "T", "status_code": "siaga1"},
        ]}}}
        self.assertEqual(notify.station_status_changes({}, snapshot), [])
        self.assertEqual(notify.station_status_snapshot(snapshot), {"Pos A": "siaga1"})

    def test_alert_message_explains_each_level_and_its_danger_meaning(self):
        changes = [
            {"station": "Pos A", "previous_code": "siaga4", "current_code": "siaga1", "value_cm": 240},
            {"station": "Pos B", "previous_code": "siaga3", "current_code": "siaga2", "value_cm": 180},
            {"station": "Pos C", "previous_code": "siaga4", "current_code": "siaga3", "value_cm": 90},
            {"station": "Pos D", "previous_code": "siaga3", "current_code": "siaga4", "value_cm": 20},
        ]
        message = notify.format_station_status_alert(changes, "2026-12-21 15:00 WIB")
        self.assertIn("AWAS / SIAGA I — status bahaya tertinggi pada pos", message)
        self.assertIn("SIAGA II — perlu meningkatkan kesiapsiagaan", message)
        self.assertIn("WASPADA / SIAGA III — pantau perkembangan", message)
        self.assertIn("NORMAL / SIAGA IV — status pos normal saat pengamatan", message)
        self.assertIn("tidak ada satu ambang cm yang berlaku untuk semua pos", message.casefold())

    def test_alert_message_cites_official_status_timestamp_and_limits_claim(self):
        message = notify.format_station_status_alert([{
            "station": "Bendung Katulampa",
            "previous_code": "siaga3",
            "current_code": "siaga1",
            "value_cm": 220,
            "source_code": "H",
        }], "2026-12-21 15:00 WIB")
        self.assertIn("Bendung Katulampa", message)
        self.assertIn("WASPADA / SIAGA III", message)
        self.assertIn("AWAS / SIAGA I", message)
        self.assertIn("220 cm", message)
        self.assertIn("2026-12-21 15:00 WIB", message)
        self.assertIn("https://bpbd.jakarta.go.id/waterlevel", message)
        self.assertIn("bukan kepastian genangan", message.casefold())

    def test_status_change_fans_out_once_to_opted_in_private_users(self):
        from datetime import datetime
        from pathlib import Path
        from zoneinfo import ZoneInfo

        state_path = notify.CONFIG["station_status_state_file"]
        notify.write_station_status_state(state_path, {
            "statuses": {"Bendung Katulampa": "siaga4"},
            "pending_events": [],
        })
        notify.write_alert_subscribers(notify.CONFIG["alert_subscribers_file"], ["admin-chat", "user-2"])
        snapshot = {"tma": {"available": True, "data": {"observed_at": "2026-12-21 15:00 WIB", "stations": [
            {"name": "Bendung Katulampa", "value_cm": 220, "source_code": "H", "status_code": "siaga3"},
        ]}}}
        sent = []
        now = datetime(2026, 12, 21, 15, 10, tzinfo=ZoneInfo("Asia/Jakarta"))
        self.assertEqual(
            notify.process_station_status_alerts(snapshot, now, lambda _token, chat, text: sent.append((chat, text))),
            (2, 0),
        )
        self.assertEqual([chat for chat, _text in sent], ["admin-chat", "user-2"])
        self.assertTrue(all("SIAGA" in text for _chat, text in sent))
        self.assertEqual(
            notify.process_station_status_alerts(snapshot, now, lambda _token, chat, text: sent.append((chat, text))),
            (0, 0),
        )
        self.assertEqual(len(sent), 2)

    def test_run_once_alerts_for_status_changes_outside_north_jakarta(self):
        from datetime import datetime
        from unittest.mock import patch
        from zoneinfo import ZoneInfo

        notify.write_station_status_state(notify.CONFIG["station_status_state_file"], {
            "statuses": {"Bendung Katulampa": "siaga4", "Waduk Pluit": "siaga4"},
            "pending_events": [],
        })
        notify.write_alert_subscribers(notify.CONFIG["alert_subscribers_file"], ["admin-chat", "user-2"])
        snapshot = {
            "fetched_at": "2026-12-21 15:10 WIB",
            "tma": {"available": True, "data": {"observed_at": "2026-12-21 15:00 WIB", "stations": [
                {"name": "Bendung Katulampa", "value_cm": 220, "source_code": "H", "status_code": "siaga3"},
                {"name": "Waduk Pluit", "value_cm": -175, "source_code": "MT", "status_code": "siaga4"},
            ]}},
            "rob": {"available": True, "data": {"warning": "NIHIL"}},
            "weather": {"available": False},
        }
        sent = []
        now = datetime(2026, 12, 21, 15, 10, tzinfo=ZoneInfo("Asia/Jakarta"))
        with patch.object(notify.sources, "fetch_live_data", return_value=snapshot):
            result = notify.run_once(now, lambda _token, chat, text: sent.append((chat, text)))
        self.assertEqual(result, (2, 0))
        self.assertEqual([chat for chat, _text in sent], ["admin-chat", "user-2"])
        self.assertTrue(all("Bendung Katulampa" in text for _chat, text in sent))

    def test_pending_alert_retries_even_if_current_tma_feed_is_unavailable(self):
        state_path = notify.CONFIG["station_status_state_file"]
        notify.write_station_status_state(state_path, {
            "statuses": {"Pos A": "siaga3"},
            "pending_events": [{
                "event_id": "old-event",
                "changes": [{
                    "station": "Pos A",
                    "previous_code": "siaga4",
                    "current_code": "siaga3",
                    "value_cm": 200,
                    "source_code": "T",
                }],
                "observed_at": "2026-12-21 14:00 WIB",
                "recipients": ["admin-chat"],
                "delivered_to": [],
            }],
        })
        sent = []
        snapshot = {"tma": {"available": False}}
        self.assertEqual(
            notify.process_station_status_alerts(
                snapshot, sender=lambda _token, chat, text: sent.append((chat, text))
            ),
            (1, 0),
        )
        self.assertEqual([chat for chat, _text in sent], ["admin-chat"])

    def test_run_once_retries_pending_alert_when_current_feed_is_unavailable(self):
        from unittest.mock import patch

        notify.write_station_status_state(notify.CONFIG["station_status_state_file"], {
            "statuses": {"Pos A": "siaga3"},
            "pending_events": [{
                "event_id": "waiting-event",
                "changes": [{
                    "station": "Pos A",
                    "previous_code": "siaga4",
                    "current_code": "siaga3",
                    "value_cm": 200,
                    "source_code": "T",
                }],
                "observed_at": "2026-12-21 14:00 WIB",
                "recipients": ["admin-chat"],
                "delivered_to": [],
            }],
        })
        sent = []
        with patch.object(notify.sources, "fetch_live_data", return_value={"tma": {"available": False}}):
            result = notify.run_once(sender=lambda _token, chat, text: sent.append((chat, text)))
        self.assertEqual(result, (1, 1))
        self.assertEqual([chat for chat, _text in sent], ["admin-chat"])

    def test_delivery_failure_keeps_alert_pending_for_retry(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        state_path = notify.CONFIG["station_status_state_file"]
        notify.write_station_status_state(state_path, {
            "statuses": {"Pos A": "siaga4"},
            "pending_events": [],
        })
        notify.write_alert_subscribers(notify.CONFIG["alert_subscribers_file"], ["admin-chat"])
        snapshot = {"tma": {"available": True, "data": {"observed_at": "2026-12-21 15:00 WIB", "stations": [
            {"name": "Pos A", "value_cm": 200, "source_code": "T", "status_code": "siaga3"},
        ]}}}
        now = datetime(2026, 12, 21, 15, 10, tzinfo=ZoneInfo("Asia/Jakarta"))
        failed = notify.process_station_status_alerts(
            snapshot, now, lambda *_args: (_ for _ in ()).throw(notify.TelegramSendError("offline"))
        )
        self.assertEqual(failed, (0, 1))
        self.assertEqual(len(notify.read_station_status_state(state_path)["pending_events"]), 1)
        sent = []
        retried = notify.process_station_status_alerts(
            snapshot, now, lambda _token, chat, text: sent.append((chat, text))
        )
        self.assertEqual(retried, (1, 0))
        self.assertEqual([chat for chat, _text in sent], ["admin-chat"])
        self.assertEqual(notify.read_station_status_state(state_path)["pending_events"], [])

    def test_subscriber_list_persists_private_chat_ids(self):
        path = notify.CONFIG["alert_subscribers_file"]
        notify.write_alert_subscribers(path, ["admin-chat", "user-2"])
        self.assertEqual(notify.read_alert_subscribers(path), ["admin-chat", "user-2"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class TransitionTests(unittest.TestCase):
    def test_schedule_is_due_once_per_hour_in_wib(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        for hour in range(24):
            at_hour = datetime(2026, 11, 30, hour, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
            key = f"2026-11-30T{hour:02d}:00"
            self.assertEqual(notify.next_due_schedule(at_hour, set()), key)
            self.assertIsNone(notify.next_due_schedule(at_hour, {key}))
        self.assertEqual(
            notify.next_due_schedule(
                datetime(2026, 11, 30, 23, 4, tzinfo=ZoneInfo("Asia/Jakarta")),
                set(),
            ),
            "2026-11-30T23:00",
        )
        self.assertIsNone(
            notify.next_due_schedule(
                datetime(2026, 11, 30, 23, 5, tzinfo=ZoneInfo("Asia/Jakarta")),
                set(),
            )
        )

    def test_rate_limit_blocks_sends_within_minimum_interval(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 18, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        metadata = {"last_sent_epoch": now.timestamp() - 10}
        self.assertFalse(notify.send_allowed(metadata, now))
        self.assertTrue(
            notify.send_allowed(metadata, now + timedelta(seconds=60))
        )


class DeliveryBehaviorTests(unittest.TestCase):
    def _run_fixture(self, delivery_metadata=None):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = root / ".env"
        env.write_text(
            "TELEGRAM_BOT_TOKEN=test-token\nTELEGRAM_CHAT_ID=test-chat\n",
            encoding="utf-8",
        )
        state = root / "last_status.json"
        state.write_text('{"peringatan_maritim_rob":"NIHIL"}', encoding="utf-8")
        delivery = root / "delivery_state.json"
        if delivery_metadata is not None:
            notify.write_delivery_state(delivery, delivery_metadata)
        overrides = {
            "env_file": env,
            "state_file": state,
            "delivery_state_file": delivery,
            "station_status_state_file": root / "station_status_state.json",
            "alert_subscribers_file": root / "alert_subscribers.json",
            "updates_state_file": root / "telegram_updates.json",
            "send_lock_file": root / "telegram_send.lock",
            "minimum_send_interval_seconds": 60,
        }
        snapshot = {
            "fetched_at": "2026-12-09 12:00 WIB",
            "tma": {"available": True, "source": "https://bpbd.jakarta.go.id/waterlevel", "data": {
                "observed_at": "2026-12-09 12:00 WIB", "stations": [
                    {"name": "Pasar Ikan - Laut", "value_cm": 220, "source_code": "T"},
                    {"name": "Waduk Pluit", "value_cm": -175, "source_code": "MT"},
                ]}},
            "rob": {"available": True, "source": "https://bpbd.jakarta.go.id/gelombanglaut", "data": {
                "validity": "hari ini", "warning": "Waspada gelombang tinggi"}},
            "weather": {"available": True, "source": "https://api.bmkg.go.id/publik/prakiraan-cuaca", "data": {
                "location": "Penjaringan", "forecasts": [
                    {"datetime": "2026-12-09 12:00:00", "weather": "Berawan", "temperature_c": 28}
                ]}},
        }
        source_patch = patch.object(notify.sources, "fetch_live_data", return_value=snapshot)
        source_patch.start()
        self.addCleanup(source_patch.stop)
        return patch, overrides, state, delivery

    def test_legacy_status_state_migrates_quietly_without_false_warning(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        patch, overrides, state, _delivery = self._run_fixture()
        state.write_text('{"Pos A":"Normal","Pos B":"Siaga"}', encoding="utf-8")
        sent = []
        now = datetime(2026, 11, 30, 12, 10, tzinfo=ZoneInfo("Asia/Jakarta"))
        with patch.dict(notify.CONFIG, overrides):
            self.assertEqual(notify.run_once(now, lambda _token, _chat, text: sent.append(text)), (0, 0))
        self.assertEqual(sent, [])
        self.assertEqual(notify.read_state(state), {"peringatan_maritim_rob": "Waspada gelombang tinggi"})

    def test_transition_is_sent_once_with_full_summary(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        patch, overrides, state, _delivery = self._run_fixture()
        sent = []
        with patch.dict(notify.CONFIG, overrides):
            self.assertEqual(
                notify.run_once(now, lambda _token, _chat, text: sent.append(text)),
                (1, 0),
            )
            self.assertEqual(
                notify.run_once(
                    now + timedelta(seconds=60),
                    lambda _token, _chat, text: sent.append(text),
                ),
                (0, 0),
            )
        self.assertEqual(len(sent), 1)
        self.assertIn("Perubahan peringatan resmi", sent[0])
        self.assertIn("Pasar Ikan - Laut: 220 cm (T)", sent[0])
        self.assertIn("Waspada gelombang tinggi", sent[0])
        self.assertEqual(
            notify.read_state(state), {"peringatan_maritim_rob": "Waspada gelombang tinggi"}
        )

    def test_rate_limited_transition_is_deferred_then_sent(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        recent = notify.record_delivery({}, now - timedelta(seconds=10))
        patch, overrides, state, _delivery = self._run_fixture(recent)
        sent = []
        with patch.dict(notify.CONFIG, overrides):
            self.assertEqual(
                notify.run_once(now, lambda _token, _chat, text: sent.append(text)),
                (0, 1),
            )
            self.assertEqual(notify.read_state(state)["peringatan_maritim_rob"], "NIHIL")
            self.assertEqual(
                notify.run_once(
                    now + timedelta(seconds=60),
                    lambda _token, _chat, text: sent.append(text),
                ),
                (1, 0),
            )
        self.assertEqual(len(sent), 1)

    def test_test_send_uses_complete_source_attributed_message(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        patch, overrides, _state, _delivery = self._run_fixture()
        sent = []
        with patch.dict(notify.CONFIG, overrides):
            notify.send_test_message(
                now,
                lambda token, chat, text: sent.append((token, chat, text)),
            )
        self.assertEqual(len(sent), 1)
        token, chat, message = sent[0]
        self.assertTrue(message.startswith("SIAGA UTARA — UJI PESAN STATUS"))
        self.assertIn("Pasar Ikan - Laut: 220 cm (T)", message)
        self.assertIn("Waspada gelombang tinggi", message)
        self.assertIn("Prakiraan BMKG — Penjaringan", message)
        self.assertNotIn(token, message)
        self.assertNotIn(chat, message)

    def test_scheduled_summary_is_persisted_and_not_repeated(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 7, 1, tzinfo=ZoneInfo("Asia/Jakarta"))
        patch, overrides, state, delivery = self._run_fixture()
        state.write_text('{"peringatan_maritim_rob":"Waspada gelombang tinggi"}', encoding="utf-8")
        sent = []
        with patch.dict(notify.CONFIG, overrides):
            self.assertEqual(
                notify.run_once(now, lambda _token, _chat, text: sent.append(text)),
                (1, 0),
            )
            self.assertEqual(
                notify.run_once(
                    now + timedelta(minutes=1),
                    lambda _token, _chat, text: sent.append(text),
                ),
                (0, 0),
            )
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0].startswith("SIAGA UTARA — Ringkasan terjadwal"))
        self.assertIn("Pasar Ikan - Laut: 220 cm (T)", sent[0])
        self.assertIn("Waspada gelombang tinggi", sent[0])
        self.assertIn("2026-11-30T07:00", notify.read_delivery_state(delivery)["sent_schedules"])


    def test_status_request_accepts_any_private_user_and_rejects_groups(self):
        allowed = {
            "message": {
                "text": "/status",
                "chat": {"id": 12345, "type": "private"},
                "from": {"id": 12345},
            }
        }
        other_private_user = {
            "message": {
                "text": "/status",
                "chat": {"id": 54321, "type": "private"},
                "from": {"id": 54321},
            }
        }
        group_chat = {
            "message": {
                "text": "/status",
                "chat": {"id": -54321, "type": "group"},
                "from": {"id": 54321},
            }
        }
        self.assertTrue(notify.is_private_status_request(allowed))
        self.assertTrue(notify.is_private_status_request(other_private_user))
        self.assertFalse(notify.is_private_status_request(group_chat))

    def test_status_reply_uses_live_sources_and_requesting_recipient(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        patch, overrides, _state, _delivery = self._run_fixture()
        update = {
            "message": {
                "text": "/status",
                "chat": {"id": "other-private-user", "type": "private"},
                "from": {"id": "other-private-user"},
            }
        }
        sent = []
        with patch.dict(notify.CONFIG, overrides):
            processed, wait = notify.handle_status_command(
                update,
                now,
                lambda token, chat, text: sent.append((token, chat, text)),
            )
        self.assertTrue(processed)
        self.assertEqual(wait, 0)
        self.assertEqual(len(sent), 1)
        token, chat, message = sent[0]
        self.assertEqual((token, chat), ("test-token", "other-private-user"))
        self.assertTrue(message.startswith("SIAGA UTARA — Ringkasan status"))
        self.assertIn("Pasar Ikan - Laut: 220 cm (T)", message)
        self.assertIn("Waspada gelombang tinggi", message)
        self.assertIn("Prakiraan BMKG — Penjaringan", message)
        self.assertNotIn(token, message)
        self.assertNotIn(chat, message)

    def test_status_reply_is_deferred_by_persistent_rate_limit(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        now = datetime(2026, 11, 30, 12, 0, tzinfo=ZoneInfo("Asia/Jakarta"))
        recent = notify.record_delivery({}, now - timedelta(seconds=10))
        patch, overrides, _state, _delivery = self._run_fixture(recent)
        update = {
            "message": {
                "text": "/status",
                "chat": {"id": "test-chat", "type": "private"},
                "from": {"id": "test-chat"},
            }
        }
        sent = []
        with patch.dict(notify.CONFIG, overrides):
            processed, wait = notify.handle_status_command(
                update,
                now,
                lambda token, chat, text: sent.append(text),
            )
        self.assertFalse(processed)
        self.assertGreater(wait, 0)
        self.assertEqual(sent, [])

    def test_telegram_command_offset_is_persisted(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "updates.json"
            self.assertIsNone(notify.read_update_offset(path))
            notify.write_update_offset(path, 987654)
            self.assertEqual(notify.read_update_offset(path), 987654)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
    def test_first_poll_skips_preexisting_updates_and_saves_offset(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch as mock_patch

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "updates.json"
            batches = [[{"update_id": 50}], []]
            with mock_patch.object(
                notify, "get_telegram_updates", side_effect=batches
            ) as get_updates:
                self.assertEqual(notify.initialize_update_offset("fake-token", path), 51)
            self.assertEqual(notify.read_update_offset(path), 51)
            self.assertEqual(get_updates.call_count, 2)

    def test_polling_conflict_error_never_contains_bot_token(self):
        from unittest.mock import patch as mock_patch
        import urllib.error

        secret = "do-not-print-this-token"
        error = urllib.error.HTTPError(
            f"https://api.telegram.org/bot{secret}/getUpdates",
            409,
            "Conflict",
            {},
            None,
        )
        with mock_patch("notify.urllib.request.urlopen", side_effect=error):
            with self.assertRaises(notify.TelegramPollingError) as caught:
                notify.get_telegram_updates(secret, None, 0)
        self.assertIn("409", str(caught.exception))
        self.assertNotIn(secret, str(caught.exception))
        error.close()


if __name__ == "__main__":
    unittest.main()
