# Wearable Sensor & Technology — Smart Watch Prototype

HBL529 Final Project. ECG · PPG · Temperature를 측정하는 watch-form wearable 프로토타입과, 측정 데이터를 스마트폰/PC 브라우저로 실시간 표시하는 서버.

> **Final Demo**: 2026-06-16
> **Affiliation**: Korea University

## 저장소 구성

이 리포는 **두 개의 서버**로 나뉜다.

| 폴더 | 역할 | 상태 |
|---|---|---|
| [`demo-server/`](demo-server/) | **데모용 mock 서버** — 가상 데이터(합성 ECG/PPG/Temp)로 대시보드 UI를 시연. 하드웨어 없이 동작. | ✅ 동작 검증 완료 |
| [`real-server/`](real-server/) | **실제 구동 서버** — ESP32와 USB 시리얼(→추후 BLE)로 통신해 진짜 센서 데이터를 표시. | 🚧 단계적 구현 중 |

**핵심 설계 원칙**: 두 서버는 **동일한 WebSocket 프로토콜**과 **동일한 프론트엔드(`static/index.html`)** 를 공유한다. 따라서 데이터 소스(mock ↔ ESP32)만 바꾸면 UI는 그대로 재사용된다. demo-server에서 검증한 UI를 real-server가 그대로 물려받는 구조.

## 시스템 개요

```
[ESP32 + 센서 브레이크아웃]                   [real-server (Mac)]              [iPhone / Android]
  ECG (AD8232)                                                                  브라우저
  PPG (MAX30102)   ──USB 시리얼(→BLE)──▶   serial_bridge → WebSocket Hub  ──Wi-Fi──▶  ECG/PPG/Temp 그래프
  Temperature                                static/index.html 서빙                    + ESP32 상태
```

데모 서버는 위 그림에서 `ESP32 + serial_bridge` 자리를 mock 데이터 생성기로 대체한 것.

## 빠른 시작

### 데모 서버 (하드웨어 불필요)
```bash
cd demo-server
pip install -r requirements.txt
python server.py
# 터미널에 출력되는 QR / LAN URL을 폰으로 접속 (같은 Wi-Fi)
```

### 실제 서버 (ESP32 필요)
[`real-server/README.md`](real-server/README.md)의 단계별 빌드 가이드 참고.

## 개발 환경

- 서버 실행: **macOS** (Arduino IDE + Python)
- 프론트엔드: Vanilla JS + Canvas (외부 의존성 0)
- 백엔드: Python 3 + FastAPI + uvicorn

## 라이선스 / 비고

Korea University HBL529 coursework. 강의 녹음·교수 제공 PDF 등 저작권 자료는 이 저장소에 포함하지 않는다 (`.gitignore`로 미디어 파일 차단).
