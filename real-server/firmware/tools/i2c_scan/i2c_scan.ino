/*
 * I2C bus scanner — DIAGNOSTIC TOOL (not part of the watch firmware).
 * --------------------------------------------------------------------
 * Flash this when an I2C sensor (MAX30205 temp @0x48, MAX30102 PPG @0x57)
 * isn't responding. It reports every address that ACKs on the bus, so you can
 * tell a wiring/pin problem (nothing found) from an address problem (wrong
 * address found) from a working bus (0x48 / 0x57 found).
 *
 * Uses the SAME pins as the sensor firmware: SDA=GPIO19, SCL=GPIO18.
 * Open Serial Monitor at 115200.
 *
 * Interpreting the result:
 *   - "0x48" found        -> MAX30205 alive & addressed right (temp read issue is elsewhere)
 *   - "0x57" found        -> MAX30102 alive
 *   - nothing found       -> bus/pin/power problem (SCL pin? SDA/SCL swap? VCC=3V3? GND? pull-ups?)
 *   - some OTHER address   -> A0/A1/A2 not all tied to GND (changes the address)
 */
#include <Wire.h>

static const int SDA_PIN = 19;
static const int SCL_PIN = 18;

void setup() {
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);
  delay(300);
  Serial.println();
  Serial.println("I2C scanner — SDA=GPIO19, SCL=GPIO18");
}

void loop() {
  Serial.println("Scanning 0x01..0x7E ...");
  int found = 0;
  for (uint8_t addr = 1; addr < 127; addr++) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      Serial.print("  device at 0x");
      if (addr < 16) Serial.print('0');
      Serial.println(addr, HEX);
      found++;
    }
  }
  if (found == 0) {
    Serial.println("  NONE found -> check SCL pin / SDA-SCL swap / VCC=3V3 / GND / pull-ups");
  } else {
    Serial.print("  total: ");
    Serial.println(found);
  }
  Serial.println();
  delay(2000);
}
