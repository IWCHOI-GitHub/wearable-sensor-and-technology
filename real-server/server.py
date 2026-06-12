"""
Wearable Watch REAL server — streams live ESP32 data to browser clients.

Reuses the demo dashboard frontend and WebSocket protocol; the only difference
from demo-server is the data source: a real ESP32 over USB serial.

Data sources (env var SOURCE):
  serial      (default)  read the ESP32 over USB serial (autodetect port)
  serial_sim             synthetic heartbeat stream — no hardware, tests wiring

Other env vars: PORT (8000), SERIAL_PORT (override autodetect), BAUD (115200).
"""
import asyncio
import io
import json
import os
import socket
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List

import qrcode
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

import recorder as rec_mod
import serial_bridge as sb

# UTF-8 stdout so the QR (unicode half-blocks) prints on Windows cp949 terminals.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

STATIC_DIR = Path(__file__).parent / "static"
PORT = int(os.environ.get("PORT", "8000"))
SOURCE = os.environ.get("SOURCE", "serial").lower()      # serial | serial_sim | ble
SERIAL_PORT = os.environ.get("SERIAL_PORT")              # override autodetect
BAUD = int(os.environ.get("BAUD", "115200"))
BLE_NAME = os.environ.get("BLE_NAME", "WearableWatch")   # ESP32 BLE advertised name
HEARTBEAT_TIMEOUT_S = 3.0


# ---------- WebSocket hub (same as demo-server) ----------

class Hub:
    def __init__(self) -> None:
        self.clients: List[WebSocket] = []
        self.lock = asyncio.Lock()

    async def add(self, ws: WebSocket) -> None:
        async with self.lock:
            self.clients.append(ws)

    async def remove(self, ws: WebSocket) -> None:
        async with self.lock:
            if ws in self.clients:
                self.clients.remove(ws)

    async def broadcast(self, msg: dict) -> None:
        data = json.dumps(msg)
        async with self.lock:
            dead: List[WebSocket] = []
            for c in self.clients:
                try:
                    await c.send_text(data)
                except Exception:
                    dead.append(c)
            for d in dead:
                self.clients.remove(d)


hub = Hub()
_state = {"last_frame": 0.0, "connected": False}
_REC = None  # raw-data recorder (set in lifespan from env RECORD)


# ---------- data source ----------

def _line_source():
    """Return an iterable of raw ESP32 serial lines for the configured SOURCE."""
    if SOURCE == "serial_sim":
        print(" Source: serial_sim (synthetic heartbeat + temp + ppg + ecg, no hardware)")
        return sb.simulated_device_lines()
    port = SERIAL_PORT or sb.find_esp32_port()
    if not port:
        raise RuntimeError(
            "No ESP32 serial port found. Plug in the board, set SERIAL_PORT=..., "
            "or run with SOURCE=serial_sim to test without hardware."
        )
    print(f" Source: serial {port} @ {BAUD} baud")
    return sb.read_lines_from_serial(port, BAUD)


def _reader_thread(loop: asyncio.AbstractEventLoop) -> None:
    """Blocking read loop (serial is synchronous) → schedule broadcasts on the loop."""
    try:
        lines = _line_source()
        for frame in sb.frames_from_lines(lines, recorder=_REC):
            _state["last_frame"] = time.time()
            _state["connected"] = True
            asyncio.run_coroutine_threadsafe(hub.broadcast(frame), loop)
    except Exception as e:  # pragma: no cover - hardware/runtime errors
        print(f"[serial] reader stopped: {e}")


async def _on_frame(frame: dict) -> None:
    """Broadcast a frame and refresh the liveness state (used by the BLE path)."""
    _state["last_frame"] = time.time()
    _state["connected"] = True
    await hub.broadcast(frame)


async def _ble_runner() -> None:
    """Run the BLE bridge with auto-reconnect (asyncio-native, no thread)."""
    import ble_bridge
    while True:
        try:
            await ble_bridge.stream_frames(_on_frame, device_name=BLE_NAME, recorder=_REC)
        except Exception as e:
            print(f"[ble] {e}")
        await asyncio.sleep(3)  # retry / reconnect


async def _watchdog() -> None:
    """Flip the dashboard to 'disconnected' when frames stop arriving."""
    while True:
        await asyncio.sleep(1.0)
        if _state["connected"] and (time.time() - _state["last_frame"]) > HEARTBEAT_TIMEOUT_S:
            _state["connected"] = False
            await hub.broadcast(sb.disconnected_frame())


# ---------- app ----------

@asynccontextmanager
async def lifespan(_: FastAPI):
    global _REC
    loop = asyncio.get_running_loop()
    _REC = rec_mod.make_recorder()
    if _REC is not None:
        print(f" Recording raw data -> {_REC.path}")
    ble_task = None
    if SOURCE == "ble":
        print(f" Source: BLE (central -> ESP32 '{BLE_NAME}')")
        ble_task = asyncio.create_task(_ble_runner())
    else:
        threading.Thread(target=_reader_thread, args=(loop,), daemon=True).start()
    wd = asyncio.create_task(_watchdog())
    try:
        yield
    finally:
        wd.cancel()
        if ble_task:
            ble_task.cancel()
        if _REC is not None:
            print(f" Recorded {_REC.count} lines -> {_REC.path}")
            _REC.close()


app = FastAPI(title="Wearable Watch Real Server", lifespan=lifespan)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    await hub.add(ws)
    try:
        while True:
            await ws.receive_text()  # clients may ping; nothing to act on yet
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await hub.remove(ws)


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")


# ---------- LAN IP + QR banner (same as demo-server) ----------

def get_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except Exception:
        ip = "127.0.0.1"
    finally:
        s.close()
    return ip


def print_banner(url: str) -> None:
    print("\n" + "=" * 60)
    print(" WEARABLE WATCH REAL SERVER")
    print("=" * 60)
    print(f" Open on iPhone / Android (same Wi-Fi):  {url}")
    print("-" * 60)
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make()
    try:
        qr.print_ascii(invert=True)
    except UnicodeEncodeError:
        buf = io.StringIO()
        qr.print_ascii(out=buf, invert=True)
        try:
            sys.stdout.buffer.write(buf.getvalue().encode("utf-8"))
            sys.stdout.flush()
        except Exception:
            print("[QR rendering unavailable in this terminal — use the URL above]")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    import uvicorn
    ip = get_local_ip()
    url = f"http://{ip}:{PORT}"
    print_banner(url)
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
