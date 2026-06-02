/*
 * Phase 2 — Heartbeat (no sensors)
 * ---------------------------------
 * Goal: prove the ESP32 <-> Mac USB serial link and that the server shows
 * "ESP32 Connected". No sensors are wired yet.
 *
 * Board:  ESP32 dev board (programmed via the Arduino IDE + ESP32 board package)
 * Wiring: none — just the USB cable
 * Serial: 115200 baud (must match the server's BAUD)
 *
 * Output: one JSON line per second, exactly what serial_bridge.parse_esp32_line
 *         expects:
 *           {"type":"heartbeat","ts":<millis>,"uptime":<seconds>}
 *
 * Flash & verify:
 *   1. Arduino IDE → Tools → Board → "ESP32 Dev Module"
 *   2. Tools → Port → (the ESP32 port)
 *   3. Upload, then open Serial Monitor @ 115200 → you should see heartbeat lines
 *   4. Close Serial Monitor, then run the server:  python server.py
 *      (the server needs the port; only one program can hold it at a time)
 */

unsigned long bootMs = 0;

void setup() {
  Serial.begin(115200);
  // Give the USB CDC/serial a moment to come up before the first print.
  delay(200);
  bootMs = millis();
}

void loop() {
  unsigned long now = millis();
  unsigned long uptimeSec = (now - bootMs) / 1000UL;

  // Build the JSON line. Kept as explicit prints to avoid any library deps.
  Serial.print("{\"type\":\"heartbeat\",\"ts\":");
  Serial.print(now);
  Serial.print(",\"uptime\":");
  Serial.print(uptimeSec);
  Serial.println("}");

  delay(1000);  // 1 Hz heartbeat
}
