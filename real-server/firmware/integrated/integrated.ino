/*
 * Integrated firmware — Temperature + PPG + ECG on one ESP32.
 * -----------------------------------------------------------
 * Reads all three sensors in one non-blocking loop and streams each as its own
 * JSON line. The server already understands temp/ppg/ecg, so this drives the
 * full dashboard at once.
 *
 * ROBUST TO MISSING SENSORS: if a sensor isn't wired, its data is simply
 * skipped — the others still work. (e.g. temp+ECG run fine with no MAX30102.)
 *
 * Pins (same as the per-sensor sketches):
 *   MAX30205 temp : I2C 0x48  SDA=GPIO19 SCL=GPIO18  A0/A1/A2=GND
 *   MAX30102 ppg  : I2C 0x57  SDA=GPIO19 SCL=GPIO18  INT=GPIO21 (shared I2C bus)
 *   AD8232  ecg   : OUTPUT=GPIO34  LO-=GPIO33  LO+=GPIO32  SDN=3V3
 * Library: SparkFun MAX3010x (for PPG). Serial: 115200.
 *
 * Rates: ECG 240 Hz (24/batch), PPG 100 Hz (10/batch), temp 1 Hz.
 */
#include <Wire.h>
#include "MAX30105.h"

// ---- pins ----
static const int SDA_PIN = 19;
static const int SCL_PIN = 18;
static const int PIN_ECG = 34;
static const int PIN_LO_MINUS = 33;
static const int PIN_LO_PLUS  = 32;

// ---- MAX30205 (temp) ----
static const uint8_t MAX30205_ADDR = 0x48;
static const uint8_t REG_TEMPERATURE = 0x00;

// Electrode mode: 1 = 2-electrode (watch-style, no RL reference -> DC leads-off is
// unreliable, so it's disabled and the channel is always sampled; expect a noisier
// trace without right-leg drive). 0 = 3-electrode (RA/LA/RL).
#define TWO_ELECTRODE 1

// ---- timing ----
static const int ECG_RATE = 240;
static const int ECG_BATCH = 24;
static const unsigned long ECG_PERIOD_US = 1000000UL / ECG_RATE;
static const int PPG_BATCH = 10;

MAX30105 ppg;
bool ppgReady = false;

int  ecgBuf[ECG_BATCH];
int  ecgCount = 0;
bool ecgLeadsOff = false;
unsigned long ecgNext = 0;
bool ecgPaced = false;

uint32_t irBuf[PPG_BATCH], redBuf[PPG_BATCH];
int  ppgCount = 0;
unsigned long ppgPollLast = 0;

unsigned long tempLast = 0;

void setup() {
  Serial.setTxBufferSize(1024);   // headroom so prints don't stall ECG sampling
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);
  delay(200);

  // ECG (analog)
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_ECG, ADC_11db);
  pinMode(PIN_LO_PLUS, INPUT);
  pinMode(PIN_LO_MINUS, INPUT);

  // PPG (I2C) — optional; if absent, ppgReady stays false and PPG is skipped
  if (ppg.begin(Wire, I2C_SPEED_FAST)) {
    ppg.setup(0x1F, 1, 2, 100, 411, 4096);  // sampleAverage=1 -> 100 Hz FIFO
    ppgReady = true;
  }
}

bool readTempC(float &out) {
  Wire.beginTransmission(MAX30205_ADDR);
  Wire.write(REG_TEMPERATURE);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)MAX30205_ADDR, 2) != 2) return false;
  uint8_t msb = Wire.read();
  uint8_t lsb = Wire.read();
  int16_t raw = (int16_t)((msb << 8) | lsb);
  out = raw * 0.00390625f;                    // raw / 256 degC
  return true;
}

void emitEcg() {
  Serial.print("{\"type\":\"ecg\",\"raw\":[");
  for (int i = 0; i < ECG_BATCH; i++) {
    Serial.print(ecgBuf[i]);
    if (i < ECG_BATCH - 1) Serial.print(',');
  }
  Serial.print("],\"leadsOff\":");
  Serial.print(ecgLeadsOff ? "true" : "false");
  Serial.println("}");
}

void emitPpg() {
  Serial.print("{\"type\":\"ppg\",\"ir\":[");
  for (int i = 0; i < PPG_BATCH; i++) {
    Serial.print(irBuf[i]);
    if (i < PPG_BATCH - 1) Serial.print(',');
  }
  Serial.print("],\"red\":[");
  for (int i = 0; i < PPG_BATCH; i++) {
    Serial.print(redBuf[i]);
    if (i < PPG_BATCH - 1) Serial.print(',');
  }
  Serial.println("]}");
}

void emitTemp(float t) {
  Serial.print("{\"type\":\"temp\",\"value\":");
  Serial.print(t, 2);
  Serial.println("}");
}

void loop() {
  if (!ecgPaced) { ecgNext = micros(); ecgPaced = true; }
  unsigned long nowUs = micros();
  unsigned long nowMs = millis();

  // --- ECG @ 240 Hz (static deadline absorbs serial/I2C time) ---
  if ((long)(nowUs - ecgNext) >= 0) {
    ecgNext += ECG_PERIOD_US;
#if TWO_ELECTRODE
    bool lo = false;   // 2-electrode (no RL ref): DC leads-off unreliable, always sample
#else
    bool lo = (digitalRead(PIN_LO_PLUS) == HIGH || digitalRead(PIN_LO_MINUS) == HIGH);
#endif
    if (lo) ecgLeadsOff = true;
    ecgBuf[ecgCount++] = lo ? 0 : analogRead(PIN_ECG);
    if (ecgCount >= ECG_BATCH) {
      emitEcg();
      ecgCount = 0;
      ecgLeadsOff = false;
    }
  }

  // --- PPG: poll FIFO ~every 5 ms, emit a 10-sample batch ---
  if (ppgReady && (nowMs - ppgPollLast >= 5)) {
    ppgPollLast = nowMs;
    ppg.check();
    while (ppg.available() && ppgCount < PPG_BATCH) {
      irBuf[ppgCount]  = ppg.getFIFOIR();
      redBuf[ppgCount] = ppg.getFIFORed();
      ppg.nextSample();
      ppgCount++;
    }
    if (ppgCount >= PPG_BATCH) {
      emitPpg();
      ppgCount = 0;
    }
  }

  // --- Temp @ 1 Hz ---
  if (nowMs - tempLast >= 1000) {
    tempLast = nowMs;
    float t;
    if (readTempC(t)) emitTemp(t);
  }
}
