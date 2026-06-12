"""Raw-data recorder — captures each ESP32 line (verbatim, pre-filter) to a
JSONL file so a session can be analysed or replayed offline.

Each output line is `{"t": <epoch_seconds>, "line": <raw ESP32 line>}`. The raw
line is kept verbatim (lossless), so heartbeat/temp/ppg/ecg are all preserved
exactly as the device sent them. Convert to CSV with tools/jsonl_to_csv.py.

Enable at runtime via env: RECORD=on (RECORD_DIR sets the folder, default
./recordings). See make_recorder().
"""
import json
import os
import time


class Recorder:
    def __init__(self, path):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._f = open(path, "a", encoding="utf-8")
        self.count = 0

    def record(self, line, t=None):
        """Append one raw line with a receive timestamp."""
        if t is None:
            t = time.time()
        self._f.write(json.dumps({"t": round(t, 3), "line": line}, ensure_ascii=False) + "\n")
        self._f.flush()  # flush per line so a crash/unplug doesn't lose the tail
        self.count += 1

    def close(self):
        try:
            self._f.close()
        except Exception:
            pass


def make_recorder():
    """Build a Recorder from env, or None if recording is off.

    RECORD       on/1/true enables recording (default off)
    RECORD_DIR   output folder (default ./recordings)
    Filename: session_<YYYYmmdd_HHMMSS>.jsonl
    """
    flag = os.environ.get("RECORD", "").strip().lower()
    if flag in ("", "0", "off", "false", "no"):
        return None
    folder = os.environ.get("RECORD_DIR", "recordings")
    name = "session_" + time.strftime("%Y%m%d_%H%M%S") + ".jsonl"
    return Recorder(os.path.join(folder, name))
