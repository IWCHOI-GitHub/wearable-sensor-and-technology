"""Tests for the ESP32 serial protocol parsing/translation (Phase 2: heartbeat).

The serial line layer must be robust to garbage: real serial ports emit
boot noise and partial lines, so anything malformed must be dropped, not crash.
"""
import math

import serial_bridge as sb


class TestParseEsp32Line:
    def test_parses_heartbeat(self):
        line = '{"type":"heartbeat","ts":12345,"uptime":12}'
        assert sb.parse_esp32_line(line) == {"kind": "heartbeat", "uptime": 12}

    def test_heartbeat_without_uptime_defaults_to_zero(self):
        assert sb.parse_esp32_line('{"type":"heartbeat"}') == {"kind": "heartbeat", "uptime": 0}

    def test_empty_line_returns_none(self):
        assert sb.parse_esp32_line("") is None

    def test_whitespace_line_returns_none(self):
        assert sb.parse_esp32_line("   \r\n") is None

    def test_malformed_json_returns_none(self):
        assert sb.parse_esp32_line('{"type":"heartbeat" <<boot garbage') is None

    def test_non_object_json_returns_none(self):
        # A bare array or number is valid JSON but not an ESP32 message.
        assert sb.parse_esp32_line("[1,2,3]") is None

    def test_missing_type_returns_none(self):
        assert sb.parse_esp32_line('{"uptime":5}') is None

    def test_unknown_type_returns_none(self):
        # Future sensor types (ppg/ecg) are added in later phases via TDD;
        # until then an unrecognised type is dropped, not crashed on.
        assert sb.parse_esp32_line('{"type":"banana"}') is None


class TestParseTemp:
    def test_parses_temp_value(self):
        line = '{"type":"temp","value":36.73}'
        assert sb.parse_esp32_line(line) == {"kind": "temp", "value": 36.73}

    def test_parses_integer_temp_as_float(self):
        assert sb.parse_esp32_line('{"type":"temp","value":37}') == {"kind": "temp", "value": 37.0}

    def test_temp_without_value_returns_none(self):
        assert sb.parse_esp32_line('{"type":"temp"}') is None

    def test_temp_with_non_numeric_value_returns_none(self):
        assert sb.parse_esp32_line('{"type":"temp","value":"hot"}') is None


class TestParsePpg:
    def test_parses_ppg_arrays_as_floats(self):
        line = '{"type":"ppg","ir":[1,2,3],"red":[4,5,6]}'
        assert sb.parse_esp32_line(line) == {
            "kind": "ppg", "ir": [1.0, 2.0, 3.0], "red": [4.0, 5.0, 6.0]
        }

    def test_ppg_missing_red_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ppg","ir":[1,2]}') is None

    def test_ppg_empty_arrays_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ppg","ir":[],"red":[]}') is None

    def test_ppg_non_numeric_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ppg","ir":["x"],"red":[1]}') is None

    def test_ppg_non_list_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ppg","ir":5,"red":6}') is None


class TestStreamProcessorPpg:
    def test_heartbeat_still_yields_connected_status(self):
        proc = sb.StreamProcessor()
        frames = proc.handle({"kind": "heartbeat", "uptime": 3})
        assert len(frames) == 1
        assert frames[0]["status"]["connected"] is True

    def test_temp_still_yields_temp_status(self):
        proc = sb.StreamProcessor()
        frames = proc.handle({"kind": "temp", "value": 36.6})
        assert frames[0]["status"]["temp"] == 36.6

    def test_ppg_batch_yields_wave_frame_with_ir_samples(self):
        proc = sb.StreamProcessor()
        frames = proc.handle({"kind": "ppg", "ir": [1.0, 2.0], "red": [1.0, 2.0]})
        waves = [f for f in frames if f["type"] == "wave"]
        assert len(waves) == 1
        assert waves[0]["ppg"] == [1.0, 2.0]

    def test_ppg_stream_eventually_reports_hr_and_spo2(self):
        proc = sb.StreamProcessor(ppg_sr=100)
        fs, freq = 100, 1.25  # 75 bpm
        last_hr, last_spo2 = None, None
        for start in range(0, 600, 10):
            ir = [50000 + 400 * math.sin(2 * math.pi * freq * (start + i) / fs) for i in range(10)]
            red = [40000 + 150 * math.sin(2 * math.pi * freq * (start + i) / fs) for i in range(10)]
            for frame in proc.handle({"kind": "ppg", "ir": ir, "red": red}):
                if frame["type"] == "status":
                    if frame["status"]["hr"] is not None:
                        last_hr = frame["status"]["hr"]
                    if frame["status"]["spo2"] is not None:
                        last_spo2 = frame["status"]["spo2"]
        assert last_hr is not None and 72 <= last_hr <= 78
        assert last_spo2 is not None and 70 <= last_spo2 <= 100


class TestParseEcg:
    def test_parses_ecg_raw_and_leadsoff(self):
        line = '{"type":"ecg","raw":[1,2,3],"leadsOff":false}'
        assert sb.parse_esp32_line(line) == {
            "kind": "ecg", "raw": [1.0, 2.0, 3.0], "leadsOff": False
        }

    def test_ecg_leadsoff_defaults_false_when_absent(self):
        assert sb.parse_esp32_line('{"type":"ecg","raw":[1,2]}') == {
            "kind": "ecg", "raw": [1.0, 2.0], "leadsOff": False
        }

    def test_ecg_leadsoff_true(self):
        ev = sb.parse_esp32_line('{"type":"ecg","raw":[0],"leadsOff":true}')
        assert ev["leadsOff"] is True

    def test_ecg_missing_raw_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ecg","leadsOff":false}') is None

    def test_ecg_empty_raw_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ecg","raw":[]}') is None

    def test_ecg_non_numeric_raw_returns_none(self):
        assert sb.parse_esp32_line('{"type":"ecg","raw":["x"]}') is None


def _ecg_spikes(start, n, fs=240, bpm=75, amp=1.0):
    """A baseline-ish ECG with a sharp R-peak every 60/bpm seconds."""
    period = int(fs * 60 / bpm)
    out = []
    for i in range(start, start + n):
        out.append(amp if (i % period) == 0 else 0.0)
    return out


class TestStreamProcessorEcg:
    def test_ecg_batch_yields_wave_frame(self):
        proc = sb.StreamProcessor()
        frames = proc.handle({"kind": "ecg", "raw": [0.0, 1.0, 0.0], "leadsOff": False})
        waves = [f for f in frames if f["type"] == "wave"]
        assert len(waves) == 1
        assert waves[0]["ecg"] == [0.0, 1.0, 0.0]

    def test_ecg_stream_reports_hr_from_r_peaks(self):
        proc = sb.StreamProcessor(ecg_sr=240)
        last_hr = None
        for start in range(0, 240 * 6, 24):  # 6 s in 24-sample batches
            batch = _ecg_spikes(start, 24)
            for frame in proc.handle({"kind": "ecg", "raw": batch, "leadsOff": False}):
                if frame["type"] == "status" and frame["status"]["hr"] is not None:
                    last_hr = frame["status"]["hr"]
        assert last_hr is not None and 72 <= last_hr <= 78

    def test_leads_off_does_not_report_hr(self):
        proc = sb.StreamProcessor(ecg_sr=240)
        # First build up a good buffer...
        for start in range(0, 240 * 3, 24):
            proc.handle({"kind": "ecg", "raw": _ecg_spikes(start, 24), "leadsOff": False})
        # ...then leads come off: no HR should be reported on that event.
        frames = proc.handle({"kind": "ecg", "raw": [0.0] * 24, "leadsOff": True})
        assert all(
            f.get("status", {}).get("hr") is None for f in frames if f["type"] == "status"
        )


class TestEventToFrame:
    def test_heartbeat_event_becomes_connected_status_frame(self):
        frame = sb.event_to_frame({"kind": "heartbeat", "uptime": 12})
        assert frame["type"] == "status"
        assert frame["status"]["connected"] is True
        assert frame["status"]["uptime"] == 12

    def test_status_frame_carries_null_sensor_fields_in_phase2(self):
        # ESP32 sends no sensor data yet; the dashboard reads these keys and
        # tolerates null, so they must be present and null (not missing).
        frame = sb.event_to_frame({"kind": "heartbeat", "uptime": 1})
        s = frame["status"]
        for key in ("rssi", "battery", "hr", "spo2", "temp"):
            assert key in s
            assert s[key] is None

    def test_temp_event_becomes_status_frame_with_temp(self):
        frame = sb.event_to_frame({"kind": "temp", "value": 36.73})
        assert frame["type"] == "status"
        assert frame["status"]["connected"] is True
        assert frame["status"]["temp"] == 36.73

    def test_temp_frame_nulls_other_sensor_fields(self):
        # The dashboard ignores null fields, so a temp update must not clobber
        # hr/spo2 (which arrive on separate PPG/ECG frames in later phases).
        s = sb.event_to_frame({"kind": "temp", "value": 36.5})["status"]
        for key in ("hr", "spo2", "rssi", "battery"):
            assert s[key] is None

    def test_unknown_event_returns_none(self):
        assert sb.event_to_frame({"kind": "banana"}) is None


class TestFramesFromLines:
    """End-to-end (parse -> translate) over a line stream, no hardware needed."""

    def test_yields_one_frame_per_valid_line_and_skips_garbage(self):
        lines = [
            '{"type":"heartbeat","uptime":1}',
            "boot garbage ~~~ not json",
            "",
            "   ",
            '{"type":"heartbeat","uptime":2}',
        ]
        frames = list(sb.frames_from_lines(lines))
        assert len(frames) == 2
        assert all(f["type"] == "status" for f in frames)
        assert [f["status"]["uptime"] for f in frames] == [1, 2]

    def test_empty_stream_yields_nothing(self):
        assert list(sb.frames_from_lines([])) == []


class TestLineAssembler:
    """BLE notifications arrive in arbitrary byte chunks; lines must be
    reassembled on '\\n' boundaries before parsing (same as the serial reader)."""

    def test_single_complete_line(self):
        la = sb.LineAssembler()
        assert la.feed(b'{"type":"temp","value":36.5}\n') == ['{"type":"temp","value":36.5}']

    def test_partial_then_completed(self):
        la = sb.LineAssembler()
        assert la.feed(b'{"type":"te') == []
        assert la.feed(b'mp","value":36.5}\n') == ['{"type":"temp","value":36.5}']

    def test_multiple_lines_in_one_chunk(self):
        la = sb.LineAssembler()
        assert la.feed(b'a\nb\nc\n') == ['a', 'b', 'c']

    def test_remainder_held_across_chunks(self):
        la = sb.LineAssembler()
        assert la.feed(b'aaa\nbb') == ['aaa']
        assert la.feed(b'b\n') == ['bbb']

    def test_strips_trailing_carriage_return(self):
        la = sb.LineAssembler()
        assert la.feed(b'hello\r\n') == ['hello']

    def test_no_newline_yields_nothing(self):
        la = sb.LineAssembler()
        assert la.feed(b'partial') == []


class TestDisconnectedFrame:
    def test_disconnected_frame_reports_not_connected(self):
        frame = sb.disconnected_frame()
        assert frame["type"] == "status"
        assert frame["status"]["connected"] is False

    def test_disconnected_frame_nulls_all_sensor_fields(self):
        s = sb.disconnected_frame()["status"]
        for key in ("rssi", "battery", "hr", "spo2", "temp"):
            assert s[key] is None
