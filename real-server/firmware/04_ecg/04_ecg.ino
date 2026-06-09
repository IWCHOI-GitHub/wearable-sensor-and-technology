/*
 * Phase 5 — ECG (AD8232)
 * ----------------------
 * Streams raw ECG ADC samples; the SERVER detects R-peaks and derives heart
 * rate. Also reports leads-off so the server can suppress bogus HR.
 *
 * Board:  ESP32 dev board (Arduino IDE + ESP32 board package)
 * Sensor: AD8232 single-lead ECG front-end (analog out)
 * Wiring: 3.3V->3V3  GND->GND  OUTPUT->GPIO34  LO-->GPIO33  LO+->GPIO32  SDN->3V3
 *         (GPIO34 is ADC1_CH6, input-only; ADC1 works while Wi-Fi is on.)
 * Serial: 115200 baud
 *
 * Output: batched raw samples at ~240 Hz (24 per line):
 *   {"type":"ecg","raw":[...24...],"leadsOff":false}
 *
 * Leads-off: the AD8232 drives LO+ or LO- HIGH when an electrode is detached.
 * Electrode placement (Einthoven-ish): RA -> right arm, LA -> left arm,
 * RL (reference) -> leg or hip. PQRST appears best across the two arms.
 */

static const int PIN_ECG = 34;   // ADC1_CH6 (input-only)
static const int PIN_LO_MINUS = 33;
static const int PIN_LO_PLUS = 32;

// Electrode mode: 1 = 2-electrode (watch-style, no RL reference -> DC leads-off is
// unreliable, so it's disabled and the channel is always sampled; expect a noisier
// trace without right-leg drive). 0 = 3-electrode (RA/LA/RL).
#define TWO_ELECTRODE 1

static const int SAMPLE_RATE = 240;
static const int BATCH = 24;                       // samples per serial line
static const unsigned long SAMPLE_US = 1000000UL / SAMPLE_RATE;  // ~4167 us

void setup() {
  Serial.begin(115200);
  pinMode(PIN_LO_MINUS, INPUT);
  pinMode(PIN_LO_PLUS, INPUT);
  // ESP32 ADC: 12-bit (0-4095). 11 dB attenuation -> ~0..3.3 V full scale.
  analogReadResolution(12);
  analogSetPinAttenuation(PIN_ECG, ADC_11db);
}

void loop() {
  int buf[BATCH];
  bool leadsOff = false;
  // Persist the sampling deadline across batches so the ~14 ms serial transmit
  // and loop overhead are absorbed by the schedule (otherwise the effective
  // rate drifts below 240 Hz and the server's HR reads off by ~10%).
  static unsigned long next = 0;
  static bool paced = false;
  if (!paced) { next = micros(); paced = true; }

  for (int i = 0; i < BATCH; i++) {
    // Pace samples to ~240 Hz without drifting.
    while ((long)(micros() - next) < 0) { /* spin */ }
    next += SAMPLE_US;

#if TWO_ELECTRODE
    buf[i] = analogRead(PIN_ECG);   // 2-electrode: ignore DC leads-off, always sample
#else
    if (digitalRead(PIN_LO_PLUS) == HIGH || digitalRead(PIN_LO_MINUS) == HIGH) {
      leadsOff = true;
      buf[i] = 0;
    } else {
      buf[i] = analogRead(PIN_ECG);
    }
#endif
  }

  Serial.print("{\"type\":\"ecg\",\"raw\":[");
  for (int i = 0; i < BATCH; i++) {
    Serial.print(buf[i]);
    if (i < BATCH - 1) Serial.print(',');
  }
  Serial.print("],\"leadsOff\":");
  Serial.print(leadsOff ? "true" : "false");
  Serial.println("}");
}
