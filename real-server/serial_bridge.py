"""ESP32 serial protocol parsing/translation.

Pure functions here are unit-tested (see tests/). The actual serial I/O glue
(opening the port, the read loop) is added on top and kept thin, delegating to
these functions.
"""
import itertools
import json
import math
import time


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

    return None


def disconnected_frame():
    """Status frame telling the dashboard the ESP32 link is down.

    Emitted by the server's watchdog when heartbeats stop arriving.
    """
    return _status_frame(connected=False)


def frames_from_lines(lines):
    """Run a stream of raw serial lines through parse -> translate.

    Yields one dashboard frame per recognised line; silently drops garbage.
    `lines` is any iterable of strings, so this is fully testable without a
    serial port (the pyserial-specific line iterator is built separately).
    """
    for line in lines:
        event = parse_esp32_line(line)
        if event is None:
            continue
        frame = event_to_frame(event)
        if frame is not None:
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


def simulated_device_lines(period_s=1.0, count=None):
    """Synthetic ESP32 stream (heartbeat + temp) for hardware-free testing.

    Lets the dashboard show a moving temperature without an MAX30205 wired up.
    As later phases land, PPG/ECG lines will be added here too.
    """
    counter = itertools.count() if count is None else iter(range(count))
    for i in counter:
        ts = int(i * period_s * 1000)
        yield json.dumps({"type": "heartbeat", "ts": ts, "uptime": i})
        temp = round(36.6 + 0.2 * math.sin(i / 5.0), 2)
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
    """Translate a parsed event into a dashboard WebSocket frame, or None."""
    kind = event.get("kind")
    if kind == "heartbeat":
        return _status_frame(uptime=event.get("uptime", 0))
    if kind == "temp":
        return _status_frame(temp=event["value"])
    return None
