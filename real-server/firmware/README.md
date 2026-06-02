# firmware — ESP32 Arduino 스케치

ESP32 보드에 올리는 펌웨어. **Arduino IDE**(+ ESP32 board package)로 작성·컴파일하고 USB로 flash한다. (별도 Arduino Uno나 Raspberry Pi가 아니라, ESP32를 Arduino 프레임워크로 프로그래밍하는 것.)

> **하드웨어**: ESP32 dev board (강의 Lab Kit 제공, 블루투스 내장)
> **개발 도구**: Arduino IDE — Board "ESP32 Dev Module", 115200 baud
> **flash 방법**: USB 연결 → 보드/포트 선택 → Upload

## 펌웨어 단계 (서버 Phase와 1:1 대응)

| 폴더 | Phase | 센서 | 인터페이스 | 상태 |
|---|---|---|---|---|
| [`01_heartbeat/`](01_heartbeat/) | 2 | 없음 (통신 확인) | USB serial | ✅ 작성 완료 (flash 대기) |
| [`02_temp/`](02_temp/) | 3 | **MAX30205** | I2C `0x48` | ✅ 작성 완료 (flash 대기) |
| [`03_ppg/`](03_ppg/) | 4 | **MAX30102** | I2C `0x57` | ✅ 작성 완료 (flash 대기) |
| [`04_ecg/`](04_ecg/) | 5 | **AD8232** | 아날로그 ADC (GPIO34) | ✅ 작성 완료 (flash 대기) |

### 확정된 배선 (ESP32)

```
MAX30205 (온도, I2C 0x48)      MAX30102 (PPG, I2C 0x57)      AD8232 (ECG, 아날로그)
  VCC -> 3V3                     VIN -> 3V3                    3.3V   -> 3V3
  GND -> GND                     GND -> GND                    GND    -> GND
  SDA -> GPIO19                  SDA -> GPIO19                 OUTPUT -> GPIO34 (ADC1_CH6, input-only)
  SCL -> GPIO22                  SCL -> GPIO22                 LO-    -> GPIO32
  A0/A1/A2 -> GND (주소 0x48)    INT -> GPIO27                 LO+    -> GPIO33
  OS  -> 미연결                  IRD/RD -> 미연결              SDN    -> 3V3 (항상 ON)
```

- MAX30205·MAX30102는 **같은 I2C 버스(SDA19/SCL22)** 공유 — 주소가 달라(0x48/0x57) 충돌 없음.
- AD8232 OUTPUT은 ESP32 **ADC1**(GPIO34)에 연결 — Wi-Fi 켜져도 ADC1은 정상 동작 (ADC2는 Wi-Fi와 충돌하므로 회피).

**작성 방식**: 각 센서마다 TDD로 서버 파서·신호처리(`serial_bridge.py`, `signal_processing.py`)를 먼저 확장하고(RED→GREEN) 펌웨어를 작성했다. PPG/ECG는 raw 샘플만 전송하고 HR/SpO2/R-peak는 서버에서 계산 → 합성 신호로 단위테스트 검증 완료 (HR 72bpm, SpO2 98.8% 등).

> ⚠️ 펌웨어(.ino)는 **실제 하드웨어에 flash하기 전까지 완전히 검증되지 않았다**. Mac에서 ESP32에 올려 Serial Monitor로 raw 출력을 먼저 확인할 것.

### 코드 리뷰 (적대적, 6명 독립 리뷰어)

flash 불가 환경이라 다각도 코드 리뷰로 검증 → 발견된 high-confidence 버그 수정 완료:

| 스케치 | 버그 | 수정 |
|---|---|---|
| `03_ppg` | `getIR/getRed`(head) + `nextSample`(tail) 혼용 → 샘플 반복/IR·Red 정렬 깨짐 | `getFIFOIR/getFIFORed` 사용 |
| `03_ppg` | `sampleAverage=4` → 실효 25Hz (서버는 100Hz 가정) | `sampleAverage=1` → 100Hz |
| `03_ppg` | `while(!available())` 무한 락업 (센서 정지 시 heartbeat도 끊김) | 500ms 타임아웃 + heartbeat fallback |
| `04_ecg` | 페이싱 `next` 매 loop 리셋 → 시리얼 전송시간 미흡수 → 실효 ~218Hz | `static`으로 deadline 유지 |

온도(MAX30205 I2C), ECG ADC API(GPIO34/attenuation), 4종 JSON 프로토콜 일관성은 **결함 없음** 확인.

## 시리얼 프로토콜 (펌웨어 → 서버, 줄 단위 JSON @ 115200)

```jsonc
{"type":"heartbeat","ts":12345,"uptime":12}        // Phase 2 ✅
{"type":"temp","value":36.7}                         // Phase 3 (초안)
{"type":"ppg","ir":[...],"red":[...]}                // Phase 4 (초안)
{"type":"ecg","raw":[...]}                            // Phase 5 (초안)
```

서버 쪽 파서: [`../serial_bridge.py`](../serial_bridge.py) (`parse_esp32_line`). 새 메시지 타입을 추가할 때는 먼저 [`../tests/test_serial_protocol.py`](../tests/test_serial_protocol.py)에 테스트를 쓰고(RED) → 파서 확장(GREEN) → 펌웨어 작성 순서로.

## Phase 2 검증 절차

1. `01_heartbeat/01_heartbeat.ino`를 ESP32에 flash
2. Serial Monitor(115200)에서 `{"type":"heartbeat",...}` 라인이 1초마다 보이는지 확인
3. **Serial Monitor를 닫고** (포트는 한 프로그램만 점유 가능) 서버 실행:
   ```bash
   cd ..            # real-server/
   python server.py # SOURCE 기본값 = serial (포트 자동탐지)
   ```
4. 폰 브라우저에서 대시보드 상단이 **"ESP32 Connected"** 로 바뀌면 성공.
   - 그래프는 비어 있음이 정상 (센서가 없으니까 — Phase 3부터 채워짐)
   - ESP32 USB를 뽑으면 3초 뒤 "Disconnected"로 바뀜 (watchdog)

> 하드웨어 없이 서버 배선만 확인하려면: `SOURCE=serial_sim python server.py`
