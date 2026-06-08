/*
 * Phase 3 — Temperature (MAX30205)
 * --------------------------------
 * Adds a clinical-grade I2C temperature sensor on top of the Phase-2 heartbeat.
 * No signal processing: the MAX30205 outputs calibrated degC directly, so the
 * firmware just reads a register, scales it, and prints a JSON line.
 *
 * Board:  ESP32 dev board (Arduino IDE + ESP32 board package)
 * Sensor: MAX30205, I2C address 0x48 (A0/A1/A2 -> GND)
 * Wiring: VCC->3V3  GND->GND  SDA->GPIO19  SCL->GPIO18  A0/A1/A2->GND  (OS unconnected)
 * Serial: 115200 baud
 *
 * Output (1 Hz):
 *   {"type":"temp","value":36.73}      // server displays + plots this
 *   {"type":"heartbeat","ts":..,"uptime":..}   // keepalive if a read fails
 *
 * Datasheet facts used:
 *   - Temperature register = 0x00, 16-bit, 1 LSB = 0.00390625 degC (raw / 256).
 *   - On power-up the MAX30205 free-runs continuous conversions (config 0x01=0),
 *     so no configuration write is required to start reading.
 */
#include <Wire.h>

static const uint8_t MAX30205_ADDR = 0x48;
static const uint8_t REG_TEMPERATURE = 0x00;
static const int SDA_PIN = 19;
static const int SCL_PIN = 18;

// Optional calibration offset (degC). MAX30205 is factory-accurate to +-0.1 degC,
// so this is normally 0.0; adjust only if you reference against a thermometer.
static const float TEMP_CAL_OFFSET = 0.0f;

unsigned long bootMs = 0;

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);
  delay(200);
  bootMs = millis();
}

// Reads the 16-bit temperature register. Returns true on success.
bool readTemperatureC(float &outC) {
  Wire.beginTransmission(MAX30205_ADDR);
  Wire.write(REG_TEMPERATURE);
  if (Wire.endTransmission(false) != 0) {  // repeated start; non-zero = NACK/error
    return false;
  }
  if (Wire.requestFrom((int)MAX30205_ADDR, 2) != 2) {
    return false;
  }
  uint8_t msb = Wire.read();
  uint8_t lsb = Wire.read();
  int16_t raw = (int16_t)((msb << 8) | lsb);  // signed: handles sub-zero too
  outC = raw * 0.00390625f + TEMP_CAL_OFFSET;
  return true;
}

void sendHeartbeat() {
  unsigned long now = millis();
  Serial.print("{\"type\":\"heartbeat\",\"ts\":");
  Serial.print(now);
  Serial.print(",\"uptime\":");
  Serial.print((now - bootMs) / 1000UL);
  Serial.println("}");
}

void loop() {
  float tempC;
  if (readTemperatureC(tempC)) {
    Serial.print("{\"type\":\"temp\",\"value\":");
    Serial.print(tempC, 2);   // 2 decimal places
    Serial.println("}");
  } else {
    // Keep the dashboard "connected" even if the sensor read hiccups.
    sendHeartbeat();
  }
  delay(1000);  // 1 Hz
}
