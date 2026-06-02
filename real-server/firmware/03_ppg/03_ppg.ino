/*
 * Phase 4 — PPG / SpO2 (MAX30102)
 * -------------------------------
 * Streams raw IR + Red samples; the SERVER computes pulse rate (peak detection)
 * and SpO2 (ratio-of-ratios). Keeping DSP on the server makes it unit-testable.
 *
 * Board:  ESP32 dev board (Arduino IDE + ESP32 board package)
 * Sensor: MAX30102, I2C address 0x57
 * Library: "SparkFun MAX3010x Pulse and Proximity Sensor Library"
 *          (Arduino IDE → Library Manager → search "SparkFun MAX3010x")
 * Wiring: VIN->3V3  GND->GND  SDA->GPIO19  SCL->GPIO22  INT->GPIO27
 * Serial: 115200 baud
 *
 * Output: batched raw samples, ~10 samples per line at ~100 Hz:
 *   {"type":"ppg","ir":[...10...],"red":[...10...]}
 *
 * Notes:
 *  - Best signal at a finger (transmissive). Wrist PPG is weak; SpO2 needs finger/ear.
 *  - FIFO polling (no INT pin needed) keeps the sketch simple; INT is wired for
 *    future use but unused here.
 */
#include <Wire.h>
#include "MAX30105.h"   // SparkFun MAX3010x library (covers MAX30102)

static const int SDA_PIN = 19;
static const int SCL_PIN = 22;
static const int BATCH = 10;      // samples per serial line
static const int SAMPLE_RATE = 100;

MAX30105 sensor;
bool sensorReady = false;
unsigned long bootMs = 0;

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);
  delay(200);
  bootMs = millis();

  // 0x57 is the fixed MAX30102 address; the library uses it internally.
  if (sensor.begin(Wire, I2C_SPEED_FAST)) {
    // ledBrightness, sampleAverage, ledMode(2=Red+IR), sampleRate, pulseWidth, adcRange
    sensor.setup(0x1F, 4, 2, SAMPLE_RATE, 411, 4096);
    sensorReady = true;
  }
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
  if (!sensorReady) {
    sendHeartbeat();          // keep dashboard connected even if sensor missing
    delay(1000);
    return;
  }

  // Collect one batch of IR/Red samples, then emit as one JSON line.
  long irBuf[BATCH];
  long redBuf[BATCH];
  for (int i = 0; i < BATCH; i++) {
    sensor.check();                 // pull new data into the library FIFO
    while (!sensor.available()) {
      sensor.check();
    }
    irBuf[i]  = sensor.getIR();
    redBuf[i] = sensor.getRed();
    sensor.nextSample();
  }

  Serial.print("{\"type\":\"ppg\",\"ir\":[");
  for (int i = 0; i < BATCH; i++) {
    Serial.print(irBuf[i]);
    if (i < BATCH - 1) Serial.print(',');
  }
  Serial.print("],\"red\":[");
  for (int i = 0; i < BATCH; i++) {
    Serial.print(redBuf[i]);
    if (i < BATCH - 1) Serial.print(',');
  }
  Serial.println("]}");
}
