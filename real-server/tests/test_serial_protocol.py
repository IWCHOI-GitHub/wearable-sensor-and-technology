"""Tests for the ESP32 serial protocol parsing/translation (Phase 2: heartbeat).

The serial line layer must be robust to garbage: real serial ports emit
boot noise and partial lines, so anything malformed must be dropped, not crash.
"""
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


class TestDisconnectedFrame:
    def test_disconnected_frame_reports_not_connected(self):
        frame = sb.disconnected_frame()
        assert frame["type"] == "status"
        assert frame["status"]["connected"] is False

    def test_disconnected_frame_nulls_all_sensor_fields(self):
        s = sb.disconnected_frame()["status"]
        for key in ("rssi", "battery", "hr", "spo2", "temp"):
            assert s[key] is None
