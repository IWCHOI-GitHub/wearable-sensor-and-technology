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
 * Output: batched raw samples, 10 samples per line at 100 Hz:
 *   {"type":"ppg","ir":[...10...],"red":[...10...]}
 *
 * Sample rate: setup() uses sampleAverage=1 so the FIFO output rate equals the
 *   ADC sample rate (100 Hz), matching the server's ppg_sr=100. (sampleAverage>1
 *   would divide the output rate, e.g. avg=4 -> 25 Hz, and skew HR/SpO2.)
 *
 * FIFO read: pair available()/nextSample() with the TAIL accessors
 *   getFIFOIR()/getFIFORed(). getIR()/getRed() return the newest (head) sample
 *   and would alias/repeat data when more than one sample is buffered.
 *
 * Notes:
 *  - Best signal at a finger (transmissive). Wrist PPG is weak; SpO2 needs finger/ear.
 *  - INT is wired for future use; this sketch polls the FIFO instead.
 */
#include <Wire.h>
#include "MAX30105.h"   // SparkFun MAX3010x library (covers MAX30102)

static const int SDA_PIN = 19;
static const int SCL_PIN = 22;
static const int BATCH = 10;                 // samples per serial line
static const int SAMPLE_RATE = 100;          // Hz; with sampleAverage=1 this is the FIFO rate
static const unsigned long STALL_MS = 500;   // give up on a batch if the sensor goes quiet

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
    // ledBrightness, sampleAverage(=1 -> no rate division), ledMode(2=Red+IR),
    // sampleRate(100 Hz), pulseWidth(411us), adcRange(4096)
    sensor.setup(0x1F, 1, 2, SAMPLE_RATE, 411, 4096);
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

  // Collect one batch from the FIFO using tail accessors that pair with
  // nextSample(). Bail out (keeping the link alive) if the sensor stalls.
  uint32_t irBuf[BATCH];
  uint32_t redBuf[BATCH];
  int i = 0;
  unsigned long t0 = millis();
  while (i < BATCH) {
    sensor.check();                       // pull any new FIFO data over I2C
    while (sensor.available() && i < BATCH) {
      irBuf[i]  = sensor.getFIFOIR();     // TAIL sample (pairs with nextSample)
      redBuf[i] = sensor.getFIFORed();
      sensor.nextSample();
      i++;
    }
    if (millis() - t0 > STALL_MS) {       // sensor went quiet -> don't wedge
      sendHeartbeat();
      return;
    }
  }

  Serial.print("{\"type\":\"ppg\",\"ir\":[");
  for (int k = 0; k < BATCH; k++) {
    Serial.print(irBuf[k]);
    if (k < BATCH - 1) Serial.print(',');
  }
  Serial.print("],\"red\":[");
  for (int k = 0; k < BATCH; k++) {
    Serial.print(redBuf[k]);
    if (k < BATCH - 1) Serial.print(',');
  }
  Serial.println("]}");
}
