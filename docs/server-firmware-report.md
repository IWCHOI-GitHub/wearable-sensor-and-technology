# [내부 공유용] 서버·펌웨어 파트 정리 — 최종보고서 핸드오프

> **용도**: 최종보고서 취합 담당에게 넘기는 **내부 공유 초안**입니다. 제출용 최종본이 아닙니다.
> **작성 범위**: 제가 담당한 **소프트웨어(펌웨어·서버·신호처리·무선통신·웹 대시보드·테스트)** 부분만 상세히 정리했습니다. 전체 시스템은 맥락용으로 간략히만 적었고, **회로·하드웨어 구성과 하우징·통합은 다른 팀원 담당이라 제외**했습니다.
> **소속**: Korea University · HBL529 Wearable Sensor and Technology

---

# Part A. 전체 시스템 개요 (간략)

## A1. 한 줄 요약
ECG·PPG·체온을 측정하는 **웨어러블 스마트워치** 프로토타입. ESP32가 센서를 읽어 무선으로 보내고, 스마트폰 브라우저에서 실시간 파형·심박·SpO2·체온을 표시한다.

**시스템 구조 (3-tier)**
```
[ESP32 + 센서]            [Mac (Python 서버)]                 [스마트폰 브라우저]
 ECG / PPG / 체온  ──BLE──▶  데이터 수신 + 신호처리   ──Wi-Fi(WebSocket)──▶  실시간 대시보드
 (펌웨어)                    (서버, 중계)                        (웹, 무설치)
```

## A2. 팀 역할 분담
| 영역 | 담당 | 본 문서 범위 |
|---|---|---|
| **펌웨어(소프트웨어)·서버·신호처리·무선통신·웹 대시보드·테스트** | **본인** | ✅ 상세 (Part B) |
| 회로·하드웨어 구성 (배선·전기 설계·조립) | 타 팀원 | ❌ 본인 기여 아님 |
| 하우징 (3D 설계·출력) | 타 팀원 | ❌ |
| 통합·데모 | 타 팀원 | ❌ |

## A3. 하드웨어 구성 (참고용 — 회로/배선은 본인 담당 아님)
> 아래는 펌웨어가 동작하는 전제 조건일 뿐이며, **회로 설계·배선·조립은 본인 기여가 아닙니다.** 취합 시 하드웨어 담당 팀원의 내용으로 채워주세요.

| 센서 | 부품 | 인터페이스 | 비고 |
|---|---|---|---|
| 체온 | MAX30205 | I2C `0x48` | clinical-grade |
| PPG/SpO2 | MAX30102 | I2C `0x57` | IR+Red |
| ECG | AD8232 | 아날로그(ADC) | single-lead |

참고 핀맵: I2C 공유 버스(SDA=GPIO19, SCL=GPIO18, 주소 달라 충돌 없음), MAX30102 INT=GPIO21, AD8232 OUTPUT=GPIO34(ADC1), LO-=GPIO33 / LO+=GPIO32, SDN=3V3.

---

# Part B. 본인 담당 상세 (서버·펌웨어 소프트웨어)

## B1. 시스템 아키텍처 & 모듈 설계 — *System Integration*

서버는 **데이터 소스를 환경변수 `SOURCE`로 교체**할 수 있게 설계했다:
- `serial` — ESP32 USB 시리얼 (포트 자동탐지)
- `serial_sim` — 합성 데이터 (하드웨어 없이 전체 대시보드 시연/테스트)
- `ble` — Bluetooth LE 무선

**핵심 설계 원칙**: 데이터 소스(USB↔BLE↔시뮬)를 바꿔도 **이후 파이프라인(파싱→신호처리→WebSocket)과 웹 프론트엔드는 그대로 공유**된다. 통신 방식과 무관하게 같은 대시보드가 동작 → 통합·확장이 쉬운 모듈식 구조.

기술 스택: Python · FastAPI · uvicorn · WebSocket · (BLE는 bleak).

## B2. 펌웨어 (소프트웨어) — *Data Acquisition / Design Rationale*

> 펌웨어 **코드**만 다룸. 전극 배선·회로는 하드웨어 담당.

- **단계적 bring-up**: `01_heartbeat → 02_temp → 03_ppg → 04_ecg → integrated → integrated_ble`. 센서를 한 번에 붙이지 않고 **하나씩 펌웨어로 검증한 뒤 통합**. 문제를 한 번에 하나씩만 마주하도록 한 방법론.
- **샘플레이트/배치**: ECG 240 Hz(24개/배치), PPG 100 Hz(10개/배치), 체온 1 Hz.
- **비차단 스케줄러**: 통합 펌웨어에서 세 센서를 한 루프에서 인터리빙. ECG 240 Hz는 `micros()` **static-deadline** 페이싱으로 시리얼 전송 시간을 흡수 → 실효 240 Hz 유지(미적용 시 ~218 Hz로 드리프트).
- **★ 핵심 결정 "raw 전송 + 서버 신호처리"**: 펌웨어는 원시 샘플만 보내고 HR/SpO2/R-peak는 서버에서 계산. ① 펌웨어 단순화 ② **신호처리를 단위테스트로 검증 가능** ③ 무선 패킷 유실에도 강건(깨진 줄은 서버 파서가 폐기).
- **2-전극 토글(`TWO_ELECTRODE`)**: 펌웨어 옵션 한 줄로 2-전극(워치형) / 3-전극 전환. (전극 배선 자체는 하드웨어 담당)
- **강건성**: 부팅 노이즈/깨진 JSON 자동 폐기, 센서 미연결 시 나머지 센서만 동작, PPG FIFO stall 시 타임아웃 후 keepalive.

## B3. 신호처리 — *Signal Processing / Data*

| 항목 | 방법 |
|---|---|
| **심박(HR)** | DC-robust peak detection (임계 `mean + 0.25·(max−mean)`), 피크 간격 **중앙값** → bpm, 40~200 bpm 클램프 |
| **SpO2** | ratio-of-ratios: `R = (AC_red/DC_red) / (AC_ir/DC_ir)`, `SpO2 ≈ 110 − 25·R`, 70~100% 클램프 |
| **ECG HR** | 동일 peak detector로 R-peak 검출 → HR |

> **구현 현황**: 체온·PPG·ECG **세 센서 모두 실제 하드웨어로 동작 확인 완료.**

**(1) 합성 신호 검증 — 알고리즘이 맞게 동작하는지 (단위테스트)**
| 지표 | 결과 | 기대 |
|---|---|---|
| PPG HR | 72.3 bpm | 72 bpm (입력 주파수) |
| SpO2 | 98.8 % | 공식과 일치 |
| ECG R-peak HR | PPG HR과 일치 | 교차검증 |

**(2) 실측 검증 — 실제 센서 (★ 오늘 측정해서 채울 것)**
| 지표 | 측정값 | 참조값(있으면) |
|---|---|---|
| PPG HR | ___ bpm | 안정 시 심박 ___ |
| SpO2 | ___ % | 시판 산소포화도계 ___ |
| 체온 | ___ °C | 체온계 ___ |
| ECG HR (R-peak) | ___ bpm | 같은 시점 PPG HR ___ |

> 합성 검증 = 알고리즘이 옳다는 증거, 실측 = 실제 디바이스가 동작한다는 증거. **둘 다 제시하면 보고서 설득력이 가장 큼.** 강의 가이드상 정확도(골드스탠다드 비교)는 목표가 아니며 "합리적 값 산출" 확인이면 충분.

## B4. 무선통신 — *Wireless Communication*

- **USB 시리얼**(bring-up 단계, `SOURCE=serial`)로 먼저 통신 확립 → **BLE 무선**(`SOURCE=ble`)으로 전환, 배터리/보조배터리로 untethered 동작.
- **BLE 프로토콜**: Nordic UART Service(NUS), ESP32 **내장 BLE**(라이브러리 설치 불필요). TX 특성으로 notify.
  - Service `6E400001-…`, TX `6E400003-…`, 디바이스명 `WearableWatch`.
- **청크/재조립**: BLE notification은 MTU 단위(≈180B)로 쪼개져 옴 → Mac에서 `LineAssembler`가 `\n` 기준으로 줄 재조립 후 파싱. (시리얼 경로와 동일 로직 재사용)
- **안전**: 몸에 부착 시 배터리/USB 전원만 사용(벽 콘센트 직결 금지) — 강의 안전수칙.

## B5. 웹 대시보드 — *Wireless Display + UI*

- **네이티브 앱 아님.** 서버가 서빙하는 HTML 대시보드를 **폰 브라우저로 접속**(iOS Safari + Android Chrome, **설치 불필요**).
- Canvas 기반 **실시간 파형 플롯**(ECG/PPG/체온), WebSocket 클라이언트, 상태바(연결/HR/SpO2/체온), 버튼.
- 접속: 서버 실행 시 QR/URL 출력 → 같은 Wi-Fi에서 스캔.
- **"Interface(App)" 요구 충족**: BLE 센서 검색·연결은 Mac(자동 스캔)이, 표시·조작은 웹 대시보드가 담당.
- **향후 예정**: 대시보드 **디자인 테마 3종(Clinical Monitor / Modern Watch / Paper ECG) 사용자 선택 기능**, 그래프 갱신속도·플롯 창 길이·테마를 **config 파라미터로 분리**(디바이스 확보 후 코드 수정 없이 튜닝).

**WebSocket 프레임(서버→브라우저)**
```jsonc
// 파형 프레임
{ "type":"wave", "ecg":[...] }          // 또는 "ppg":[...]
// 상태 프레임
{ "type":"status", "status":{ "connected":true, "hr":72, "spo2":98, "temp":36.7,
                              "rssi":null, "battery":null, "uptime":12 } }
```

**ESP32→서버 JSON (시리얼/BLE 공통)**
```jsonc
{"type":"heartbeat","ts":12345,"uptime":12}
{"type":"temp","value":36.73}
{"type":"ppg","ir":[...],"red":[...]}
{"type":"ecg","raw":[...],"leadsOff":false}
```

## B6. 엔지니어링 품질 — *Design Rationale (차별화)*

- **TDD**: 파서 견고성(부팅 garbage 내성) + 신호처리 검증으로 **단위테스트 42개**, 모두 통과. RED→GREEN 순서로 작성.
- **적대적 코드 리뷰**: flash 전 검증 불가한 펌웨어를 다각도 리뷰로 점검 → **실제 버그 4건 발견·수정**:
  | 버그 | 수정 |
  |---|---|
  | PPG가 `getIR/getRed`(최신값) + `nextSample`(tail) 혼용 → 샘플 반복/정렬 깨짐 | `getFIFOIR/getFIFORed`로 |
  | `sampleAverage=4` → 실효 25Hz(서버는 100Hz 가정) | `sampleAverage=1` |
  | PPG FIFO `while(!available())` 무한 대기 | 타임아웃 + keepalive |
  | ECG 페이싱 `next` 매 루프 리셋 → ~218Hz 드리프트 | `static`으로 deadline 유지 |
- **버전관리**: GitHub 비공개 저장소, 단계별 커밋 이력.

## B7. Limitations & Future Work — *Limitations (강의 필수 항목)*

- **현재 한계 — 폰이 ESP32에 직접 연결하지 못하고 Mac(맥북)을 반드시 경유함.** BLE 데이터를 Mac이 받아 Wi-Fi(WebSocket)로 폰에 중계하는 구조.
- **왜 이 방식인가 (근거)**: iOS Safari는 **Web Bluetooth를 지원하지 않아** 브라우저가 BLE에 직접 붙을 수 없다. **iPhone·Android 모두에서 조회 가능하도록 호환성**을 확보하기 위해, 폰은 무설치 웹으로 두고 Mac이 BLE 중계를 맡는 방식을 택했다.
- **향후 해결**: **네이티브 앱**을 실제로 구현하면 앱이 BLE를 직접 처리할 수 있어 **Mac 중계가 불필요**해진다.
- **ECG 노이즈**: 워치형 **2-전극(기준전극 RL 없이 GND 바이어스)** 구성이라 공통모드(50/60Hz) 잡음이 커 ECG 파형 정확도가 떨어진다. → 향후 **서버측 대역통과(~0.5–40Hz)+전원 노치 필터** 또는 **정식 3-전극/우다리 구동(RLD)**으로 개선 가능. 대시보드 갱신 주기도 다소 빨라 **가독성 튜닝 여지**.
- **기타 한계**: 정확도는 골드스탠다드와 비교하지 않음(강의 가이드상 허용) · BLE MTU·전송률은 추가 튜닝 여지.

---

# (취합 담당 참고) 다른 팀원 섹션 — 자리표시

아래는 본인 담당이 아니므로 해당 팀원이 채워주세요:
- **회로·하드웨어 구성**: 센서 배선/전기 설계/조립.
- **하우징(3D)**: sealing, PPG optical window, 3D 프린트, 폼팩터.
- **통합·데모**: end-to-end 통합 검증, 데모 영상.

---

# 강의 final 가이드 매핑

| 가이드 요구 (발표) | 본 문서 대응 |
|---|---|
| System overview | A1, B1 |
| Design rationale | B1·B2·B4·B6 전반 |
| Data | B3 (검증 수치) |
| **Limitations** | **B7** |
| Demo | 통합 담당 |

> 보고서 권장 분량 4~6p 중, 본인 파트(Part B)가 핵심 분량을 차지. 검토 후 슬라이드(6~7장: 아키텍처/펌웨어/신호처리/무선/대시보드/품질/limitations)로 변환 예정.
