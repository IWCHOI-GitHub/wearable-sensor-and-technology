"""BLE bridge — Mac acts as the BLE central, connecting to the ESP32 peripheral.

The ESP32 advertises a Nordic UART Service (NUS) and pushes the same newline-
delimited JSON it used to send over USB serial, now via BLE notifications.
This module reassembles those notification chunks into lines (LineAssembler),
runs them through the same parser/StreamProcessor as the serial path, and hands
finished dashboard frames to a callback.

bleak is async, so this integrates directly into the server's asyncio loop
(no thread needed, unlike the blocking serial reader).

The pure line/parse/processing logic is unit-tested in tests/; the BLE I/O here
needs real hardware and is verified on the Mac.
"""
import asyncio

import serial_bridge as sb

# Nordic UART Service (de-facto "BLE serial"). The peripheral NOTIFIES on TX.
DEVICE_NAME = "WearableWatch"
NUS_SERVICE_UUID = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_TX_UUID = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"  # ESP32 -> Mac (notify)


async def stream_frames(on_frame, device_name=DEVICE_NAME, scan_timeout=15.0, recorder=None):
    """Connect to the ESP32 over BLE and call `await on_frame(frame)` per frame.

    Returns when the device disconnects; raises if it can't be found/connected
    (the server retries). on_frame is typically hub.broadcast.
    """
    from bleak import BleakClient, BleakScanner

    print(f" BLE: scanning for '{device_name}' ...")
    device = await BleakScanner.find_device_by_name(device_name, timeout=scan_timeout)
    if device is None:
        raise RuntimeError(
            f"BLE device '{device_name}' not found. Is the ESP32 powered and advertising? "
            "(Flash firmware/integrated_ble and keep it near the Mac.)"
        )

    assembler = sb.LineAssembler()
    processor = sb.make_stream_processor()
    queue: asyncio.Queue = asyncio.Queue()

    def on_notify(_characteristic, data: bytearray) -> None:
        # Runs in the event loop; reassemble -> parse -> frames, enqueue for the
        # async consumer below. Garbage chunks are dropped by parse_esp32_line.
        for line in assembler.feed(bytes(data)):
            if recorder is not None:
                recorder.record(line)  # capture raw line verbatim
            event = sb.parse_esp32_line(line)
            if event is None:
                continue
            for frame in processor.handle(event):
                queue.put_nowait(frame)

    async with BleakClient(device) as client:
        print(f" BLE: connected to {device_name} ({device.address})")
        await client.start_notify(NUS_TX_UUID, on_notify)
        try:
            while client.is_connected:
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    continue  # no data this second; loop checks is_connected
                await on_frame(frame)
        finally:
            try:
                await client.stop_notify(NUS_TX_UUID)
            except Exception:
                pass
    print(" BLE: disconnected")
