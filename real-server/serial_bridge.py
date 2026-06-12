"""ESP32 serial protocol parsing/translation.

Pure functions here are unit-tested (see tests/). The actual serial I/O glue
(opening the port, the read loop) is added on top and kept thin, delegating to
these functions.
"""
import itertools
import json
import math
import os
import time
from collections import deque

import signal_processing as sp


def parse_esp32_line(line: str):
    """Parse one line of ESP32 serial output into a normalised event.

    Returns a dict like {"kind": "heartbeat", "uptime": 12}, or None for
    anything malformed/unrecognised (serial ports emit boot noise and partial
    lines, so dropping garbage is required, not optional).
    """
    if not line or not line.strip():
        return None
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None

    msg_type = obj.get("type")

    if msg_type == "heartbeat":
        try:
            uptime = int(obj.get("uptime", 0))
        except (TypeError, ValueError):
            uptime = 0
        return {"kind": "heartbeat", "uptime": uptime}

    if msg_type == "temp":
        if "value" not in obj:
            return None
        try:
            value = float(obj["value"])
        except (TypeError, ValueError):
            return None
        return {"kind": "temp", "value": value}

    if msg_type == "ppg":
        ir = _as_float_list(obj.get("ir"))
        red = _as_float_list(obj.get("red"))
        if ir is None or red is None or not ir or not red:
            return None
        return {"kind": "ppg", "ir": ir, "red": red}

    if msg_type == "ecg":
        raw = _as_float_list(obj.get("raw"))
        if raw is None or not raw:
            return None
        return {"kind": "ecg", "raw": raw, "leadsOff": bool(obj.get("leadsOff", False))}

    return None


def _as_float_list(value):
    """Coerce a JSON value to a list of floats, or None if it isn't one."""
    if not isinstance(value, list):
        return None
    try:
        return [float(x) for x in value]
    except (TypeError, ValueError):
        return None


class LineAssembler:
    """Reassemble newline-delimited lines from arbitrary byte chunks.

    BLE notifications arrive in MTU-sized pieces that don't respect line
    boundaries, so the bridge feeds raw chunks here and gets back complete
    lines. Decoding is lenient (boot noise isn't valid UTF-8); parse_esp32_line
    drops anything malformed downstream.
    """

    def __init__(self):
        self._buf = ""

    def feed(self, data: bytes):
        self._buf += data.decode("utf-8", errors="replace")
        parts = self._buf.split("\n")
        self._buf = parts.pop()  # trailing element is the incomplete remainder
        return [p.rstrip("\r") for p in parts]


def disconnected_frame():
    """Status frame telling the dashboard the ESP32 link is down.

    Emitted by the server's watchdog when heartbeats stop arriving.
    """
    return _status_frame(connected=False)


def _env_truthy(name, default=False):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() not in ("0", "off", "false", "no", "")


def _env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def make_stream_processor():
    """Build a StreamProcessor configured from env vars (the runtime 'hooks').

    ECG filter (all optional; only used when ECG_FILTER is on):
      ECG_FILTER    on/off  toggle ECG cleanup (default off)
      ECG_NOTCH_HZ  60      mains notch frequency (Korea 60, EU 50)
      ECG_LP_HZ     40      low-pass cutoff — LOWER = stronger high-freq removal
      ECG_HP_HZ     0.5     high-pass cutoff — HIGHER = more baseline removal
      ECG_NOTCH_Q   30      notch sharpness — LOWER = wider mains rejection

    HR display stabilisation (on by default — median smoothing + throttle):
      HR_SMOOTH_SEC 5       median window for HR (rejects T-wave/noise outliers);
                            0 disables (raw per-batch HR)
      HR_UPDATE_SEC 1       how often the HR number is updated (seconds)
    """
    return StreamProcessor(
        ecg_filter=_env_truthy("ECG_FILTER", False),
        notch_hz=_env_float("ECG_NOTCH_HZ", 60.0),
        lp_hz=_env_float("ECG_LP_HZ", 40.0),
        hp_hz=_env_float("ECG_HP_HZ", 0.5),
        notch_q=_env_float("ECG_NOTCH_Q", 30.0),
        hr_smooth_sec=_env_float("HR_SMOOTH_SEC", 5.0),
        hr_update_sec=_env_float("HR_UPDATE_SEC", 1.0),
    )


def frames_from_lines(lines, processor=None, recorder=None):
    """Run a stream of raw serial lines through parse -> StreamProcessor.

    Yields dashboard frames; silently drops garbage. `lines` is any iterable of
    strings, so this is fully testable without a serial port (the pyserial line
    iterator is built separately). A StreamProcessor instance can be injected to
    preserve buffer state across calls.
    """
    proc = processor if processor is not None else make_stream_processor()
    for line in lines:
        if recorder is not None:
            recorder.record(line)  # capture raw line verbatim (incl. boot noise)
        event = parse_esp32_line(line)
        if event is None:
            continue
        for frame in proc.handle(event):
            yield frame


# --------------------------------------------------------------------------
# Hardware I/O glue (NOT unit-tested — requires a real serial port / ESP32).
# Kept thin: all logic lives in the pure functions above.
# --------------------------------------------------------------------------

# USB-serial chip descriptions commonly seen on ESP32 dev boards.
_ESP32_HINTS = (
    "cp210", "ch340", "ch910", "silicon labs", "wch",
    "usb serial", "usbserial", "wchusbserial", "esp32", "uart",
)


def find_esp32_port():
    """Best-effort autodetect of the ESP32 serial port. Returns device str or None."""
    from serial.tools import list_ports
    for p in list_ports.comports():
        blob = " ".join(
            str(x) for x in (p.description, p.manufacturer, p.product, p.device)
            if x
        ).lower()
        if any(hint in blob for hint in _ESP32_HINTS):
            return p.device
    return None


def read_lines_from_serial(port, baud=115200):
    """Yield decoded, stripped lines from a serial port forever.

    The boundary between bytes and our pure parser. Decoding is lenient because
    boot noise is not valid UTF-8; parse_esp32_line drops anything malformed.
    """
    import serial
    with serial.Serial(port, baud, timeout=1) as ser:
        while True:
            raw = ser.readline()
            if not raw:
                continue  # read timeout, no data
            yield raw.decode("utf-8", errors="replace").strip()


def simulated_heartbeat_lines(period_s=1.0, count=None):
    """Synthetic ESP32 heartbeat line stream for hardware-free wiring tests.

    Mimics what the Phase-2 firmware prints, once per `period_s`. `count=None`
    runs forever; pass an int to bound it (used by tests/smoke checks).
    """
    counter = itertools.count() if count is None else iter(range(count))
    for i in counter:
        yield json.dumps({"type": "heartbeat", "ts": int(i * period_s * 1000), "uptime": i})
        time.sleep(period_s)


def simulated_device_lines(period_s=0.1, count=None):
    """Synthetic ESP32 stream (heartbeat + temp + ppg) for hardware-free testing.

    Ticks at 10 Hz: each tick emits a 10-sample PPG batch (= 100 Hz, ~72 bpm with
    a large IR DC like the real MAX30102). Heartbeat + temperature are emitted
    once per second. Lets the full dashboard run with no hardware wired up.
    """
    fs_ppg = 100
    hr_hz = 1.2  # 72 bpm
    ecg_period = int(240 * 60 / 72)  # R-peak spacing at 240 Hz, 72 bpm
    counter = itertools.count() if count is None else iter(range(count))
    for i in counter:
        ir, red = [], []
        for k in range(10):
            t = (i * 10 + k) / fs_ppg
            wave = math.sin(2 * math.pi * hr_hz * t)
            ir.append(round(50000 + 500 * wave, 1))
            red.append(round(40000 + 180 * wave, 1))
        yield json.dumps({"type": "ppg", "ir": ir, "red": red})

        ecg = []
        for k in range(24):  # 24 samples per tick = 240 Hz
            idx = i * 24 + k
            ecg.append(1.0 if (idx % ecg_period) == 0 else round(0.02 * math.sin(idx / 6.0), 3))
        yield json.dumps({"type": "ecg", "raw": ecg, "leadsOff": False})

        if i % 10 == 0:  # once per second
            yield json.dumps({"type": "heartbeat", "ts": int(i * period_s * 1000), "uptime": i // 10})
            temp = round(36.6 + 0.2 * math.sin(i / 50.0), 2)
            yield json.dumps({"type": "temp", "value": temp})
        time.sleep(period_s)


def _status_frame(connected=True, **fields):
    """Build a full status frame. Unspecified sensor fields are null so the
    dashboard (which ignores null fields) never clobbers values from other
    message types."""
    status = {
        "connected": connected,
        "uptime": None,
        "rssi": None,
        "battery": None,
        "hr": None,
        "spo2": None,
        "temp": None,
    }
    status.update(fields)
    return {"type": "status", "status": status}


def event_to_frame(event: dict):
    """Translate a stateless event (heartbeat/temp) into a frame, or None."""
    kind = event.get("kind")
    if kind == "heartbeat":
        return _status_frame(uptime=event.get("uptime", 0))
    if kind == "temp":
        return _status_frame(temp=event["value"])
    return None


class StreamProcessor:
    """Turns a stream of parsed events into dashboard frames, holding the state
    that waveform processing needs (rolling PPG/ECG buffers for HR/SpO2).

    Stateless events (heartbeat/temp) delegate to event_to_frame. Waveform
    events append to the buffer, emit a wave frame for display, and — once
    there's enough signal — a status frame with the derived vitals.
    """

    def __init__(self, ppg_sr=100, ecg_sr=240, buffer_seconds=5,
                 ecg_filter=False, notch_hz=60.0, hp_hz=0.5, lp_hz=40.0, notch_q=30.0,
                 hr_smooth_sec=0.0, hr_update_sec=1.0):
        self.ppg_sr = ppg_sr
        self.ecg_sr = ecg_sr
        self.ppg_ir = deque(maxlen=ppg_sr * buffer_seconds)
        self.ppg_red = deque(maxlen=ppg_sr * buffer_seconds)
        self.ecg = deque(maxlen=ecg_sr * buffer_seconds)
        # Optional ECG cleanup (off by default so the clean synthetic sim and the
        # unit tests are unchanged; enabled at runtime via the ECG_FILTER env).
        # Strength tunable via hp_hz / lp_hz / notch_q (see make_stream_processor).
        self._ecg_filter = (
            sp.EcgFilter(ecg_sr, notch_hz, hp_hz=hp_hz, lp_hz=lp_hz, notch_q=notch_q)
            if ecg_filter else None
        )
        # Optional HR smoothing/throttle (off by default in the class so existing
        # tests see raw per-batch HR; enabled at runtime via HR_SMOOTH_SEC). The
        # displayed HR becomes a median over a window, emitted once per update_sec.
        # HR comes from ECG (gold standard, Pan-Tompkins); PPG supplies SpO2.
        # Both are median-smoothed + throttled when enabled.
        if hr_smooth_sec and hr_smooth_sec > 0:
            self._ecg_hr = sp.HrMonitor(hr_smooth_sec, hr_update_sec)
            self._ppg_spo2 = sp.HrMonitor(hr_smooth_sec, hr_update_sec)
        else:
            self._ecg_hr = self._ppg_spo2 = None

    def handle(self, event):
        """Return a list of frames (0, 1 or 2) for one parsed event."""
        kind = event.get("kind")

        if kind in ("heartbeat", "temp"):
            frame = event_to_frame(event)
            return [frame] if frame else []

        if kind == "ppg":
            self.ppg_ir.extend(event["ir"])
            self.ppg_red.extend(event["red"])
            frames = [{"type": "wave", "ppg": event["ir"]}]
            spo2 = sp.compute_spo2(list(self.ppg_ir), list(self.ppg_red))
            # PPG -> SpO2 only (HR is taken from ECG). Smooth/throttle when enabled.
            if self._ppg_spo2 is not None:
                self._ppg_spo2.update(spo2, len(event["ir"]) / self.ppg_sr)
                if self._ppg_spo2.due():
                    sv = self._ppg_spo2.emit()
                    if sv is not None:
                        frames.append(_status_frame(spo2=sv))
            elif spo2 is not None:
                frames.append(_status_frame(spo2=spo2))
            return frames

        if kind == "ecg":
            # Always show the trace; but leads-off data is meaningless for HR,
            # so drop the buffer and report nothing rather than a bogus rate.
            if event.get("leadsOff"):
                self.ecg.clear()
                return [{"type": "wave", "ecg": event["raw"]}]
            raw = event["raw"]
            if self._ecg_filter is not None:
                raw = self._ecg_filter.process_batch(raw)  # clean before display + HR
            self.ecg.extend(raw)
            frames = [{"type": "wave", "ecg": raw}]
            hr = sp.estimate_hr_ecg(list(self.ecg), self.ecg_sr)  # Pan-Tompkins QRS
            if self._ecg_hr is not None:
                self._ecg_hr.update(hr, len(raw) / self.ecg_sr)
                if self._ecg_hr.due():
                    shr = self._ecg_hr.emit()
                    if shr is not None:
                        frames.append(_status_frame(hr=shr))
            elif hr is not None:
                frames.append(_status_frame(hr=hr))
            return frames

        return []
