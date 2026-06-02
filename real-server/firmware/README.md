# firmware — ESP32 Arduino 스케치

ESP32 보드에 올리는 펌웨어. **Arduino IDE**(+ ESP32 board package)로 작성·컴파일하고 USB로 flash한다. (별도 Arduino Uno나 Raspberry Pi가 아니라, ESP32를 Arduino 프레임워크로 프로그래밍하는 것.)

> **하드웨어**: ESP32 dev board (강의 Lab Kit 제공, 블루투스 내장)
> **개발 도구**: Arduino IDE — Board "ESP32 Dev Module", 115200 baud
> **flash 방법**: USB 연결 → 보드/포트 선택 → Upload

## 펌웨어 단계 (서버 Phase와 1:1 대응)

| 폴더 | Phase | 내용 | 상태 |
|---|---|---|---|
| [`01_heartbeat/`](01_heartbeat/) | 2 | 센서 없음. 1Hz JSON heartbeat로 USB 시리얼 통신 확인 | ✅ 작성 완료 |
| `02_temp/` | 3 | + Temperature 센서 | ⬜ 부품번호 확인 후 작성 |
| `03_ppg/` | 4 | + PPG (MAX30102 등) | ⬜ 부품번호 확인 후 작성 |
| `04_ecg/` | 5 | + ECG (AD8232 등) | ⬜ 부품번호 확인 후 작성 |

**왜 02~04는 아직 비어 있나**: 센서 펌웨어는 실제 브레이크아웃 **부품번호와 Arduino 라이브러리**가 확정돼야 정확히 쓸 수 있다 (예: PPG가 MAX30102인지 MAX86150인지에 따라 라이브러리·레지스터가 다름). Lab Kit 부품 확인 후, 각 폴더에서 TDD로 서버 파서를 먼저 확장하고 펌웨어를 작성한다.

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
