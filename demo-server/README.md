# Wearable Watch — Demo Server (Mock Data)

Final Project 앱 사이드 mock-up. PC를 로컬 서버로 띄우고, iPhone/Android에서 같은 Wi-Fi로 접속해 ECG · PPG · Temperature 그래프와 ESP32 BLE 상태를 실시간으로 본다. 실제 ESP32 펌웨어가 준비되면 `server.py`의 mock generator만 BLE bridge로 교체하면 된다.

## 설치 (한 번만)

```powershell
cd "G:\111_PhD_Coursework\3학기_수업_2026-01\WEARABLE SENSOR AND TECHNOLOGY\Final_Project\demo_server"
pip install -r requirements.txt
```

## 실행

```powershell
python server.py
```

터미널에 LAN IP와 QR 코드가 출력된다. 휴대폰 카메라로 QR 스캔 → Safari/Chrome에서 자동으로 페이지 열림.

직접 URL 입력하려면: `http://<PC의 LAN IP>:8000` (예: `http://192.168.0.15:8000`).

## 데모 인터랙션

- **"Inject Disconnect (4s)"** 버튼: ESP32 BLE 연결이 4초간 끊긴 상황을 시뮬레이션. 상태 표시(녹→적), 그래프 stale 처리, 자동 재연결까지 한 번에 보여줄 수 있음.

## 트러블슈팅

### 1. 휴대폰에서 페이지가 안 열림
- PC와 휴대폰이 **같은 Wi-Fi**에 있는지 확인. 회사/학교망에서는 client isolation으로 차단되는 경우 흔함 → 핫스팟이나 가정용 공유기 권장.
- PC 방화벽이 8000 포트를 막을 수 있음. Windows Defender Firewall에서 Python 인바운드 허용 또는 일시 비활성화로 확인.

### 2. LAN IP 확인 (수동)
```powershell
ipconfig | findstr IPv4
```
`192.168.x.x` 또는 `10.x.x.x` 같은 사설 IP 사용.

### 3. 포트 변경
`server.py` 상단의 `PORT = 8000`을 수정.

### 4. 그래프가 안 움직임
브라우저 콘솔(개발자도구)에서 WebSocket 에러 확인. 보통 방화벽이나 다른 Wi-Fi 문제.

## 파일 구조

```
demo_server/
├── server.py            # FastAPI + WebSocket + mock data generator
├── static/
│   └── index.html       # 모바일 대시보드 (Vanilla JS + Canvas)
├── requirements.txt
└── README.md
```

## 추후 실제 ESP32 연결 시

`server.py`의 `broadcaster()` 안에서 `ecg_sample()` / `ppg_sample()` / `temp_sample()` 호출 부분을 BLE notification 큐에서 꺼내오는 코드로 교체하면 끝. WebSocket 프로토콜과 프론트엔드는 그대로.
