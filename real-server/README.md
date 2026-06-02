# real-server — 실제 ESP32 구동 서버

ESP32와 통신해 **진짜 센서 데이터**를 받아 브라우저로 실시간 표시하는 서버. [`demo-server/`](../demo-server/)의 mock 데이터 생성기를 실제 하드웨어 데이터 소스로 교체한 버전.

> **상태**: 🚧 단계적 구현 중. **Phase 2(통신)·Phase 3(온도) 완료** — Python은 하드웨어 없이 검증됨(`SOURCE=serial_sim`), 펌웨어는 Mac에서 flash 대기. 다음은 Phase 4(PPG).
> **실행 환경**: macOS (Arduino IDE + Python). ESP32를 USB로 연결하고 시작.

### 확정 사항 (부품·배선)
- 온도 **MAX30205** (I2C 0x48), PPG **MAX30102** (I2C 0x57), ECG **AD8232** (아날로그 GPIO34). 배선표는 [`firmware/README.md`](firmware/README.md).
- **신호처리는 서버에서**: 펌웨어는 raw 샘플만 전송, HR/SpO2/R-peak는 `serial_bridge.py`에서 계산 → 단위테스트로 검증. (온도는 MAX30205가 calibrated °C를 직접 출력하므로 처리 불필요.)

## 설계 원칙

1. **데모 자산 재사용** — WebSocket 프로토콜과 `static/index.html`(대시보드)은 demo-server 것을 그대로 사용. 바뀌는 건 데이터 소스뿐.
2. **점진적 통합** — 센서를 한 번에 다 붙이지 않는다. 연결만 → Temp → PPG → ECG 순으로 하나씩 추가하며 매 단계 검증.
3. **유선 먼저, 무선 나중** — 먼저 USB 시리얼로 통신을 확립하고, 마지막에 BLE 무선으로 전환.

## 타깃 구조 (구현 완료 시)

```
real-server/
├── server.py            # FastAPI + WebSocket Hub + 데이터 소스 스위치 (SOURCE=serial|ble)
├── serial_bridge.py     # pyserial — ESP32 USB 시리얼 라인(JSON) 읽어 Hub로 broadcast
├── ble_bridge.py        # bleak — BLE GATT notification 읽기 (Phase 6)
├── static/index.html    # demo-server에서 복사 (공유 프론트엔드)
├── requirements.txt     # fastapi, uvicorn, pyserial, (bleak)
└── firmware/            # ESP32 Arduino 스케치
    ├── 01_heartbeat/    # 통신 확인용 (센서 없음)
    ├── 02_temp/         # + Temperature
    ├── 03_ppg/          # + PPG
    └── 04_ecg/          # + ECG
```

## 단계별 빌드 플랜

### Phase 2 — ESP32 ↔ Mac USB 시리얼: 연결만 (센서 0개) ✅
ESP32가 1Hz로 `{"type":"heartbeat","ts":...,"uptime":...}` JSON 한 줄씩 `Serial.println`.
서버는 `serial_bridge.py`(pyserial)로 `/dev/cu.usbmodem*`을 자동 탐색해 라인을 읽고 Hub로 broadcast.
- **검증**: 대시보드 상단 상태가 "ESP32 Connected"로 갱신. heartbeat 끊기면 3초 뒤 watchdog이 "Disconnected"로 전환.
- **완료**: 파서/watchdog 단위테스트 + `serial_sim` end-to-end 통과. 펌웨어 `firmware/01_heartbeat`.

### Phase 3 — Temperature (MAX30205, signal processing 불필요) ✅
MAX30205(I2C 0x48)를 SDA19/SCL22에 연결 → 펌웨어가 온도 register(0x00)를 읽어 `{"type":"temp","value":36.73}`를 1Hz 전송. MAX30205는 calibrated °C를 직접 출력(±0.1°C)하므로 raw 변환만 필요(`raw/256`).
- **검증**: 손가락 접촉/해제에 따라 Temp 그래프가 실제로 움직임. (Mac에서 flash 후 확인)
- **완료**: temp 파서 단위테스트 + `serial_sim`(heartbeat+temp) end-to-end 통과. 펌웨어 `firmware/02_temp`.

### Phase 4 — PPG (waveform + SpO2)
PPG breakout(MAX30102 등) I2C 연결 → 100Hz 샘플링, 배치 전송. HR(peak detection) + SpO2(Red/IR ratio) 추출.
- **검증**: 대시보드 PPG에 실제 펄스파형, HR 60~100 bpm, SpO2 95%+.

### Phase 5 — ECG (PQRST)
ECG breakout(AD8232 등) + 양손 전극 → 240Hz 샘플링, 배치 전송. R-peak detection으로 HR 추출.
- **검증**: 대시보드 ECG에 PQRST 모양. PPG HR과 ±3 bpm 이내 일치.

### Phase 6 — BLE 무선 전환 (선택, 마지막)
USB 제거 → 배터리 + BLE. `serial_bridge.py`를 `ble_bridge.py`(bleak)로 교체. 프로토콜·프론트엔드 그대로.
- **주의**: iOS Safari는 Web Bluetooth 미지원. 그래서 "ESP32→BLE→Mac→WebSocket→폰 브라우저" 중계 구조 유지 (폰이 직접 BLE 안 함).
- **검증**: 배터리 전원만으로 동작, 데모 영상 사전 녹화.

## 통신 프로토콜 (demo-server와 동일)

서버 → 클라이언트:
```jsonc
// wave 프레임 (20Hz, ECG/PPG 배치)
{ "type": "wave", "ecg": [...], "ppg": [...], "ts": 1234567890.1 }
// status 프레임 (1Hz)
{ "type": "status", "status": {"connected": true, "rssi": -53, "battery": 86, "hr": 70, "spo2": 99, "temp": 36.5}, "ts": ... }
```

ESP32 → 서버 (USB 시리얼, 줄 단위 JSON):
```jsonc
{"type":"heartbeat","ts":12345,"uptime":12}   // Phase 2 ✅ 확정
{"type":"temp","value":36.73}                   // Phase 3 ✅ 확정
{"type":"ppg","ir":[...],"red":[...]}           // Phase 4 (초안)
{"type":"ecg","raw":[...],"leadsOff":false}     // Phase 5 (초안)
```

> heartbeat·temp 포맷은 구현·검증 완료. ppg·ecg는 Phase 4~5에서 TDD로 파서를 확장하며 확정.
