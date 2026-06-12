"""Tests for the raw-data recorder (server-side capture of ESP32 lines)."""
import json

from recorder import Recorder


def test_records_lines_as_timestamped_jsonl(tmp_path):
    p = tmp_path / "rec.jsonl"
    r = Recorder(str(p))
    r.record('{"type":"temp","value":36.5}', t=100.0)
    r.record('{"type":"ecg","raw":[1,2,3],"leadsOff":false}', t=100.1)
    r.close()

    lines = p.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    a, b = json.loads(lines[0]), json.loads(lines[1])
    assert a["t"] == 100.0
    assert json.loads(a["line"])["type"] == "temp"          # raw line preserved verbatim
    assert b["line"] == '{"type":"ecg","raw":[1,2,3],"leadsOff":false}'


def test_creates_parent_directory(tmp_path):
    p = tmp_path / "sub" / "deep" / "rec.jsonl"
    Recorder(str(p)).close()
    assert (tmp_path / "sub" / "deep").is_dir()


def test_count_tracks_records(tmp_path):
    r = Recorder(str(tmp_path / "rec.jsonl"))
    for i in range(5):
        r.record('{"type":"heartbeat"}', t=float(i))
    assert r.count == 5
    r.close()
