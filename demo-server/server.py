"""
Wearable Watch Demo Server (Final Project mock-up).

Streams synthetic ECG / PPG / Temperature / ESP32 status to browser clients
on the same Wi-Fi via WebSocket. Replace mock generator with a BLE bridge
once the real ESP32 firmware is ready.
"""

import asyncio
import io
import json
import math
import random
import socket
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List

import qrcode
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

# Windows Korean terminals default to cp949 which can't encode the unicode
# half-block characters in the QR. Force stdout to UTF-8 when possible.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

STATIC_DIR = Path(__file__).parent / "static"
PORT = 8000

# ---------- mock data generators ----------

HR_BPM = 72
ECG_SR = 240          # Hz (12 samples per 20Hz tick)
PPG_SR = 100          # Hz (5 samples per 20Hz tick)
TICK_HZ = 20
TICK_DT = 1.0 / TICK_HZ
ECG_PER_TICK = ECG_SR // TICK_HZ
PPG_PER_TICK = PPG_SR // TICK_HZ


def _gauss(x: float, mu: float, sigma: float, amp: float) -> float:
    return amp * math.exp(-((x - mu) ** 2) / (2 * sigma * sigma))


def ecg_sample(t: float, hr: float = HR_BPM) -> float:
    """Synthesise an ECG sample at time t (seconds) — PQRST as Gaussian sum."""
    period = 60.0 / hr
    phase = (t % period) / period
    v = 0.0
    v += _gauss(phase, 0.10, 0.025,  0.15)   # P
    v += _gauss(phase, 0.16, 0.010, -0.10)   # Q
    v += _gauss(phase, 0.18, 0.010,  1.20)   # R
    v += _gauss(phase, 0.20, 0.010, -0.25)   # S
    v += _gauss(phase, 0.34, 0.040,  0.35)   # T
    v += random.uniform(-0.02, 0.02)         # baseline noise
    return v


def ppg_sample(t: float, hr: float = HR_BPM) -> float:
    """Asymmetric pulse: fast rise then slow exponential decay, plus drift."""
    period = 60.0 / hr
    phase = (t % period) / period
    if phase < 0.18:
        v = math.sin((phase / 0.18) * math.pi / 2)
    else:
        v = math.exp(-(phase - 0.18) * 3.5)
    v += 0.04 * math.sin(2 * math.pi * 0.2 * t)
    v += random.uniform(-0.01, 0.01)
    return v


_temp = {"value": 36.5}
def temp_sample() -> float:
    v = _temp["value"] + random.uniform(-0.02, 0.02)
    v = max(36.0, min(37.2, v))
    _temp["value"] = round(v, 2)
    return _temp["value"]


_status = {"battery": 87.0, "disconnect_until": 0.0}

def trigger_disconnect(seconds: float = 4.0) -> None:
    _status["disconnect_until"] = time.time() + seconds


def is_connected() -> bool:
    return time.time() >= _status["disconnect_until"]


def status_payload() -> dict:
    connected = is_connected()
    _status["battery"] = max(15.0, _status["battery"] - random.uniform(0, 0.003))
    return {
        "connected": connected,
        "rssi": -52 + random.randint(-10, 10) if connected else None,
        "battery": round(_status["battery"], 1),
        "hr": HR_BPM + random.randint(-2, 2) if connected else None,
        "spo2": 97 + random.randint(0, 2) if connected else None,
        "temp": _temp["value"] if connected else None,
    }


# ---------- WebSocket hub ----------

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


# ---------- background broadcaster ----------

async def broadcaster() -> None:
    ecg_t = 0.0
    ppg_t = 0.0
    tick = 0
    while True:
        await asyncio.sleep(TICK_DT)
        now = time.time()
        connected = is_connected()

        if connected:
            ecg_block = []
            for _ in range(ECG_PER_TICK):
                ecg_block.append(round(ecg_sample(ecg_t), 4))
                ecg_t += 1.0 / ECG_SR
            ppg_block = []
            for _ in range(PPG_PER_TICK):
                ppg_block.append(round(ppg_sample(ppg_t), 4))
                ppg_t += 1.0 / PPG_SR
            await hub.broadcast({
                "type": "wave",
                "ecg": ecg_block,
                "ppg": ppg_block,
                "ts": now,
            })
        else:
            # advance time even while disconnected so reconnect looks smooth
            ecg_t += ECG_PER_TICK / ECG_SR
            ppg_t += PPG_PER_TICK / PPG_SR

        if tick % TICK_HZ == 0:
            if connected:
                temp_sample()
            await hub.broadcast({
                "type": "status",
                "status": status_payload(),
                "ts": now,
            })

        tick += 1


# ---------- app ----------

@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(broadcaster())
    try:
        yield
    finally:
        task.cancel()

app = FastAPI(title="Wearable Watch Demo Server", lifespan=lifespan)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    await hub.add(ws)
    try:
        while True:
            msg = await ws.receive_text()
            try:
                payload = json.loads(msg)
            except json.JSONDecodeError:
                continue
            if payload.get("action") == "inject_disconnect":
                trigger_disconnect(4.0)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        await hub.remove(ws)


# Mount static files last so /ws is matched first
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")


# ---------- LAN IP + QR banner ----------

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
    print(" WEARABLE WATCH DEMO SERVER")
    print("=" * 60)
    print(f" Open on iPhone / Android (same Wi-Fi):  {url}")
    print("-" * 60)
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make()
    try:
        qr.print_ascii(invert=True)
    except UnicodeEncodeError:
        # Fallback: render to buffer then write bytes directly to stdout.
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
