/*
 * Integrated firmware (BLE) — Temperature + PPG + ECG over Bluetooth LE.
 * ----------------------------------------------------------------------
 * Same sensor reading as firmware/integrated, but instead of USB Serial it
 * advertises a Nordic UART Service (NUS) and pushes the same newline-delimited
 * JSON via BLE notifications. The Mac (ble_bridge.py / bleak) connects as the
 * BLE central and relays to the phone over Wi-Fi — so the ESP32 runs untethered
 * on battery (USB only for power/charging).
 *
 * BLE: uses the ESP32 built-in BLE stack (no extra library to install).
 *   Device name : "WearableWatch"   (ble_bridge.py scans for this)
 *   Service     : 6E400001-... (NUS)
 *   TX char     : 6E400003-... (NOTIFY, ESP32 -> Mac)
 *
 * MTU/chunking: lines are sent in <=180-byte notification chunks. macOS
 *   CoreBluetooth negotiates a ~185-byte MTU by default, so most lines fit in
 *   one notification; the Mac's LineAssembler reassembles any that span two.
 *
 * Pins (same as integrated): temp MAX30205 0x48 SDA19/SCL18; ppg MAX30102 0x57
 *   SDA19/SCL18 INT21; ecg AD8232 OUTPUT34 LO-33 LO+32 SDN3V3.
 * Library: SparkFun MAX3010x (PPG).
 */
#include <Wire.h>
#include "MAX30105.h"
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

// ---- BLE (Nordic UART Service) ----
#define BLE_NAME    "WearableWatch"
#define SVC_UUID    "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
#define TX_UUID     "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"   // notify: ESP32 -> Mac
static const int BLE_CHUNK = 180;

BLECharacteristic *pTxChar = nullptr;
volatile bool bleConnected = false;

// ---- pins ----
static const int SDA_PIN = 19, SCL_PIN = 18;
static const int PIN_ECG = 34, PIN_LO_MINUS = 33, PIN_LO_PLUS = 32;
static const uint8_t MAX30205_ADDR = 0x48, REG_TEMPERATURE = 0x00;

// Electrode mode: 1 = 2-electrode (watch-style, no RL reference -> DC leads-off is
// unreliable, so it's disabled and the channel is always sampled; expect a noisier
// trace without right-leg drive). 0 = 3-electrode (RA/LA/RL).
#define TWO_ELECTRODE 1

// ---- timing ----
static const int ECG_RATE = 240, ECG_BATCH = 24;
static const unsigned long ECG_PERIOD_US = 1000000UL / ECG_RATE;
static const int PPG_BATCH = 10;

MAX30105 ppg;
bool ppgReady = false;

int ecgBuf[ECG_BATCH]; int ecgCount = 0; bool ecgLeadsOff = false;
unsigned long ecgNext = 0; bool ecgPaced = false;
uint32_t irBuf[PPG_BATCH], redBuf[PPG_BATCH]; int ppgCount = 0;
unsigned long ppgPollLast = 0, tempLast = 0;

class SrvCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer*) override { bleConnected = true; }
  void onDisconnect(BLEServer* s) override { bleConnected = false; s->startAdvertising(); }
};

// Send a buffer as one or more BLE notifications (line already ends in '\n').
void bleNotify(const char* data, int len) {
  if (!bleConnected || pTxChar == nullptr) return;
  int off = 0;
  while (off < len) {
    int n = (len - off < BLE_CHUNK) ? (len - off) : BLE_CHUNK;
    pTxChar->setValue((uint8_t*)(data + off), n);
    pTxChar->notify();
    off += n;
  }
}

void setup() {
  Serial.begin(115200);                 // status/debug only; data goes over BLE
  Wire.begin(SDA_PIN, SCL_PIN);
  delay(200);

  analogReadResolution(12);
  analogSetPinAttenuation(PIN_ECG, ADC_11db);
  pinMode(PIN_LO_PLUS, INPUT);
  pinMode(PIN_LO_MINUS, INPUT);

  if (ppg.begin(Wire, I2C_SPEED_FAST)) {
    ppg.setup(0x1F, 1, 2, 100, 411, 4096);   // avg=1 -> 100 Hz FIFO
    ppgReady = true;
  }

  // --- BLE peripheral ---
  BLEDevice::init(BLE_NAME);
  BLEServer *server = BLEDevice::createServer();
  server->setCallbacks(new SrvCallbacks());
  BLEService *svc = server->createService(SVC_UUID);
  pTxChar = svc->createCharacteristic(TX_UUID, BLECharacteristic::PROPERTY_NOTIFY);
  pTxChar->addDescriptor(new BLE2902());
  svc->start();
  BLEAdvertising *adv = BLEDevice::getAdvertising();
  adv->addServiceUUID(SVC_UUID);
  adv->setScanResponse(true);
  BLEDevice::startAdvertising();
  Serial.println("BLE advertising as " BLE_NAME);
}

bool readTempC(float &out) {
  Wire.beginTransmission(MAX30205_ADDR);
  Wire.write(REG_TEMPERATURE);
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom((int)MAX30205_ADDR, 2) != 2) return false;
  uint8_t msb = Wire.read(), lsb = Wire.read();
  int16_t raw = (int16_t)((msb << 8) | lsb);
  out = raw * 0.00390625f;
  return true;
}

void loop() {
  if (!ecgPaced) { ecgNext = micros(); ecgPaced = true; }
  unsigned long nowUs = micros(), nowMs = millis();
  char buf[320];
  int n;

  // --- ECG @ 240 Hz ---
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
      n = snprintf(buf, sizeof(buf), "{\"type\":\"ecg\",\"raw\":[");
      for (int i = 0; i < ECG_BATCH; i++)
        n += snprintf(buf + n, sizeof(buf) - n, "%d%s", ecgBuf[i], i < ECG_BATCH - 1 ? "," : "");
      n += snprintf(buf + n, sizeof(buf) - n, "],\"leadsOff\":%s}\n", ecgLeadsOff ? "true" : "false");
      bleNotify(buf, n);
      ecgCount = 0; ecgLeadsOff = false;
    }
  }

  // --- PPG: poll ~every 5 ms, emit a 10-sample batch ---
  if (ppgReady && (nowMs - ppgPollLast >= 5)) {
    ppgPollLast = nowMs;
    ppg.check();
    while (ppg.available() && ppgCount < PPG_BATCH) {
      irBuf[ppgCount] = ppg.getFIFOIR();
      redBuf[ppgCount] = ppg.getFIFORed();
      ppg.nextSample();
      ppgCount++;
    }
    if (ppgCount >= PPG_BATCH) {
      n = snprintf(buf, sizeof(buf), "{\"type\":\"ppg\",\"ir\":[");
      for (int i = 0; i < PPG_BATCH; i++)
        n += snprintf(buf + n, sizeof(buf) - n, "%u%s", (unsigned)irBuf[i], i < PPG_BATCH - 1 ? "," : "");
      n += snprintf(buf + n, sizeof(buf) - n, "],\"red\":[");
      for (int i = 0; i < PPG_BATCH; i++)
        n += snprintf(buf + n, sizeof(buf) - n, "%u%s", (unsigned)redBuf[i], i < PPG_BATCH - 1 ? "," : "");
      n += snprintf(buf + n, sizeof(buf) - n, "]}\n");
      bleNotify(buf, n);
      ppgCount = 0;
    }
  }

  // --- Temp @ 1 Hz ---
  if (nowMs - tempLast >= 1000) {
    tempLast = nowMs;
    float t;
    if (readTempC(t)) {
      n = snprintf(buf, sizeof(buf), "{\"type\":\"temp\",\"value\":%.2f}\n", t);
      bleNotify(buf, n);
    }
  }
}
