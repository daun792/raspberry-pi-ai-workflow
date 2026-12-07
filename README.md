# Raspberry Pi AI Workflow

카메라 영상과 텍스트·음성을 받아 PC와 Raspberry Pi가 함께 상황을 해석하고 OLED·LED로 방향을 표시하는 AI 연동 프로젝트입니다.

## 한눈에 보기

| 구분 | 내용 |
| --- | --- |
| 입력 | Pi 카메라, PTT 음성, 텍스트, 손 제스처 |
| PC | Python · FastAPI, YOLO, VLM, 웹 대시보드 |
| 기기 | Raspberry Pi 5, Whisper, Qwen3, GPIO LED, SPI OLED |
| 결과 | 실기기 연동 관찰 및 모의 객체를 포함한 로컬 회귀 검사 기록 |

기존 AI 코어 2회차의 PC 기능을 바탕으로 기기 서버, 음성 입력 및 기기 추론 경로를 통합한 교육 프로젝트입니다. **실제 로봇 구동은 포함하지 않습니다.**

## 동작 흐름

```mermaid
flowchart LR
    I["카메라 · 음성 · 텍스트"] --> P["PC 대시보드 / FastAPI"]
    P <--> D["Raspberry Pi 기기 서버"]
    D --> M["Whisper / 기기 LLM"]
    M --> P
    P --> R["도구 선택 결과 검증 · 방향 규칙"]
    R --> D
    D --> O["OLED · LED"]
```

## 구현에서 살펴볼 부분

- **음성 이벤트 전달:** 기기에서 세션과 순번을 부여한 이벤트를 보관하고, PC는 커서로 가져오며 화면은 입력을 순서대로 처리합니다. 세션 변경과 보관 범위 초과를 별도로 표시합니다. [기기 음성 처리](core_pjt/device_voice.py) · [기기 클라이언트](core_pjt/device_client.py)
- **모델 응답 검증:** 모델의 도구 선택 결과를 그대로 출력하지 않고 방향 근거와 이전 대화에 관한 규칙을 적용합니다. [워크플로](core_pjt/workflow.py)
- **기기 출력:** 카메라 스트림과 음성 인식 결과를 제공하고, 요청에 따라 GPIO LED와 OLED를 제어합니다. [기기 서버](core_pjt/device_server.py)
- **검증 범위:** 2026-11-22 실기기 관찰과 로컬 회귀 검사 기록이 있습니다. 하드웨어를 모의한 검사, 실제 장치 관찰, 이전 코드 기준선은 아래 원본 기록에서 구분합니다.

## 원본 설명과 재현 안내

아래는 제출 당시의 상세 문서입니다. 실행 환경, 모델 준비, 장치 배선, 검사 결과 및 제약을 포함합니다.

---


# AI 코어 프로젝트 3회차 — 라즈베리파이 연동 AI 워크플로

카메라 영상과 텍스트·음성 질문을 이용해 사용자의 의도를 판단하고, 그 결과를 라즈베리파이의 OLED와 LED로 전달하는 AI 워크플로를 구현했다. 기존 2회차의 PC 대시보드, 객체 인식, 장면 설명, 도구 선택 및 격자 시뮬레이터를 유지하면서 라즈베리파이 5의 카메라·음성 입력·방향 출력과 온디바이스 언어 모델을 통합했다.

사용자는 대시보드에서 기기를 등록한 뒤 텍스트를 입력하거나 PTT 버튼을 눌러 말할 수 있다. PC는 카메라 프레임을 분석하고 기기 LLM의 도구 선택 결과에 방향 근거와 대화 규칙을 적용한다. 이동 요청은 OLED에 방향을 표시하고 좌우 이동 시 해당 LED를 점멸한다. 실제 로봇을 구동하는 기능은 포함하지 않는다.

## 개발 범위와 주요 결과

| 개발 영역 | 구현 내용 |
|---|---|
| 기기 연동 | 기기 이름·IP 등록, MJPEG 카메라 스트림, GPIO LED, SPI OLED 기기 서버와 PC 중계 API 구성 |
| 음성 입력 | PTT 녹음, Whisper 음성 인식, 순서 기반 음성 이벤트 조회 및 대시보드 자동 입력 연결 |
| 온디바이스 추론 | 기기 탭의 텍스트·음성 질문을 Pi의 Qwen3-1.7B에 전달하고 PC에서 공통 규칙 적용 |
| 도구 실행 | `move` 방향 출력, `describe` 답변, `ask` 되묻기 및 연속 이동 처리 |
| 장애 처리 | 영상·음성·LLM 상태 표시, 기기 연결 오류 안내, 오류 시 대화 맥락 보존 및 로컬 PC 경로 분리 |
| 검증 | 기존 API 기준선과 기기 HTTP·음성·방향 시나리오를 실행하고 번호별 자동·수동 결과와 근거를 기록 |

라즈베리파이 연결 환경에서 영상·음성 입력, 추론, 방향 출력 등 전체 기능의 동작을 사용자가 직접 확인했다. 현재 코드의 로컬 회귀 검사에서는 Python 검사 194건과 브라우저 검사 5건이 통과했으며, 실제 VLM에 이미지 두 장을 입력한 장면 설명은 형식 조건을 만족했다. 이전 버전에서 실행한 API 검사 결과는 아래 검증 결과에 구분해 기록했다.

## 시스템 구성

```mermaid
flowchart TD
    User["사용자: 텍스트 · PTT 음성"] --> UI["PC 대시보드"]
    Camera["Pi 카메라"] --> Device["Pi 기기 서버"]
    User --> Device
    Device -->|"영상 · 음성"| PC["PC 워크플로 서버"]
    UI --> PC
    PC -->|"기기 질문"| Model["Pi Qwen3-1.7B"]
    Model --> PC
    PC -->|"규칙 적용 결과"| UI
    UI -->|"출력 요청"| PC
    PC -->|"방향 중계"| Device
    Device --> Output["OLED · 좌우 LED"]
```

| 구성 | 주요 기술 | 담당 역할 |
|---|---|---|
| PC 웹 화면 | HTML, JavaScript, MediaPipe | 로컬 PC·기기 탭, 영상 캡처, 제스처 인식, 질문 및 기기 출력 요청 |
| PC API | Python, FastAPI, Uvicorn | YOLO·VLM 인식, Pi API 중계, 도구 결과 검증 및 방향 규칙 적용 |
| PC 모델 | YOLO11n, Qwen2.5-VL-3B, Qwen3-4B | 객체 인식, 장면 설명, 로컬 PC 탭 도구 선택 |
| Pi 기기 서버 | Python `http.server`, Picamera2, gpiozero, luma.oled | 카메라 스트림, LED·OLED 출력, 음성·추론 API |
| Pi 음성·모델 | ALSA, whisper.cpp, llama-cpp-python, Qwen3-1.7B | PTT 녹음·음성 인식과 기기 탭 도구 선택 |

대화 이력은 브라우저의 탭별 상태로 관리하고 각 요청에 포함한다. 별도의 데이터베이스나 대화 영구 저장 기능은 사용하지 않는다. 기기 탭은 물리 출력을 사용하고, 8×8 시뮬레이터는 로컬 PC 탭의 이동 결과를 표시한다.

Pi는 인식 결과를 세션별 순번과 함께 최근 128건까지 보관한다. PC는 소비하지 않는 이벤트 API를 커서와 페이지 단위로 읽고, 대시보드는 처리 중 수신한 발화를 FIFO 순서대로 전송한다. 누락·버퍼 초과 또는 세션 변경은 화면에 표시한다. 이벤트 API를 제공하지 않는 구형 기기는 기존 최신값 조회 방식으로 대체된다.

### 요청 처리 흐름

1. Pi 카메라의 영상을 PC가 중계하고, 기기 탭은 현재 프레임을 캡처한다.
2. PC에서 YOLO 객체 인식과 VLM 장면 설명을 수행하고, 브라우저에서 MediaPipe 손 방향을 확인한다.
3. 텍스트 또는 PTT 음성 인식 결과를 입력으로 사용한다. 로컬 PC 탭은 PC LLM을, 기기 탭은 Pi LLM을 통해 도구를 선택한다.
4. PC의 `parse_tool_call`과 `apply_rules`가 도구 형식, 방향 근거, 칸 수 및 되묻기 맥락을 확인한다. 명확한 방향이 없으면 `ask`로 되묻는다.
5. `move`는 OLED 방향 표시와 좌우 LED 점멸로 이어진다. `describe`는 답변을 표시하고, `ask`는 후속 입력을 기다린다. 연속 이동은 요청 순서대로 출력한다.

기기 LLM의 원문은 그대로 실행하지 않는다. PC에서 사용자 질문·이전 질문·손 제스처를 방향 근거로 확인하고, 모델이 제안한 방향은 사용자가 수락하기 전까지 이동하지 않는다. `ask`에 칸 수가 없는 후속 방향 답변도 기본 한 칸으로 처리한다. 기기 탭 이동 답변은 실물 출력에 맞춰 칸 수 없이 표시한다. A4 장면 설명은 한국어 2~3문장과 장애물 표기를 검사하며 형식 불일치 시 한 번 더 생성하고, 두 번 모두 실패하면 `500 vlm_failed`를 반환한다.

## API 구성

### PC 대시보드 API

| 번호 | 메서드·경로 | 역할 |
|---|---|---|
| A1 | `GET /` | 대시보드 화면 제공 |
| A2 | `GET /mediapipe/...` | 브라우저 제스처 인식 자산 제공 |
| A3 | `POST /api/yolo-detect` | JPEG 입력의 객체 인식 결과 반환 |
| A4 | `POST /api/vlm-describe` | JPEG 입력의 장면 설명 반환 |
| A5 | `POST /api/llm-answer` | 입력 출처에 따라 PC 또는 Pi에서 도구 선택 후 PC 규칙 적용 |
| A6 | `GET /api/camera-stream?ip=...` | Pi MJPEG 영상 중계 |
| A7 | `POST /api/robot-signal` | 좌우 방향을 GPIO 핀으로 변환해 LED 요청 중계 |
| A8 | `POST /api/oled-display` | 이동 방향을 OLED 표시 문자열로 변환해 요청 중계 |
| A9 | `GET /api/voice-poll?ip=...` | Pi의 최신 음성 인식 결과 중계 |
| A10 | `GET /api/voice-events?ip=...&after=...&session_id=...` | 순번 이후 음성 이벤트 중계. 기존 A9와 별도로 추가한 확장 API |

### 라즈베리파이 기기 API

| 번호 | 메서드·경로 | 역할 |
|---|---|---|
| D1 | `GET /stream.mjpg` | 640×480 MJPEG 카메라 스트림 |
| D2 | `GET /gpio-blink?pin=...` | 요청받은 GPIO 17 또는 27을 세 번 점멸 |
| D3 | `GET /oled-display?text=...` | 전달받은 문자열을 OLED에 표시 |
| D4 | `GET /voice-text` | 최신 음성 인식 결과 `{seq, text}` 조회 |
| D5 | `POST /llm-infer` | 사용자 입력과 이력을 받아 `{tool, args, message}` 반환 |
| D6 | `GET /voice-events?after=...&session_id=...` | 세션과 커서 이후의 음성 이벤트·페이지·누락 상태 조회. D4와 별도의 확장 API |

Pi는 센서 입력과 출력 및 기기 LLM 추론을 담당한다. 방향별 핀·문자열 매핑과 공통 판단 규칙은 PC에서 처리한다. OLED는 SPI 단방향 통신이므로 서버가 `shown`을 반환하더라도 실제 화면 표시 여부는 별도로 확인해야 한다.

## 하드웨어 연결

GPIO는 BCM 번호를 사용하며, 아래 표의 물리 핀 번호와 구분한다. OLED는 SSD1306 128×64 SPI 구성을 기준으로 한다.

| 장치 | 신호 | GPIO BCM | Pi 물리 핀 |
|---|---|---:|---:|
| 오른쪽 LED | 제어 | 17 | 11 |
| 왼쪽 LED | 제어 | 27 | 13 |
| PTT 버튼 | 제어 / GND | 23 / GND | 16 / 14 |
| OLED | DIN / CLK / CS | 10 / 11 / 8 | 19 / 23 / 24 |
| OLED | DC / RST | 25 / 22 | 22 / 15 |
| OLED | 3.3V / GND | — | 17 / 20 |
| I²S 마이크 | BCLK / LRCLK / DOUT | 18 / 19 / 20 | 12 / 35 / 38 |
| I²S 마이크 | 3.3V / GND | — | 1 / 9 |

표의 전원·GND 핀은 강의의 최종 배선 기준이다. 배선은 Pi를 종료하고 전원을 분리한 뒤 진행하며, OLED와 마이크의 지원 전압 및 핀 이름을 확인한다. 물리 17번 전원 핀과 오른쪽 LED의 GPIO 17은 서로 다르다.

## 실행 환경 및 설치

- PC: Windows, 명세 기준 Python 3.12, 웹 브라우저와 카메라. 이번 실제 검사에 사용한 PC 가상환경은 Python 3.11.9이며 Python 3.12에서의 별도 검증은 수행하지 않았다.
- 기기: Raspberry Pi 5, Raspberry Pi OS, 카메라, SPI OLED, LED 2개, PTT 버튼, I²S 마이크
- PC와 Pi가 서로 접근할 수 있는 사설 네트워크. 기기 서버는 HTTP 인증을 제공하지 않는다.

### PC 준비 및 실행

PowerShell에서 프로젝트 폴더를 열고 의존성을 설치한다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`yolo11n.pt`와 `models/gesture_recognizer.task`는 프로젝트에 포함한다. 대용량 모델 세 파일은 `models/`에 별도로 준비한다.

```powershell
.\.venv\Scripts\python.exe -m pip install huggingface_hub
.\.venv\Scripts\hf.exe download ggml-org/Qwen2.5-VL-3B-Instruct-GGUF Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf --local-dir models
.\.venv\Scripts\hf.exe download ggml-org/Qwen2.5-VL-3B-Instruct-GGUF mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf --local-dir models
.\.venv\Scripts\hf.exe download Qwen/Qwen3-4B-GGUF Qwen3-4B-Q4_K_M.gguf --local-dir models
```

서버를 실행한 뒤 PC 브라우저에서 `http://127.0.0.1:8034/`를 연다.

```powershell
.\.venv\Scripts\python.exe -m core_pjt workflow --host 127.0.0.1 --port 8034
```

### Pi 준비 및 실행

PC에서 Pi 계정과 IP를 지정해 `core_pjt`를 복사한다.

```powershell
$PiTarget = 'pi@<Pi-IP>'
ssh $PiTarget 'mkdir -p ~/ai-core-3'
scp -r .\core_pjt "${PiTarget}:~/ai-core-3/"
```

Pi에서 필요한 OS 패키지를 설치하고 `sudo raspi-config`의 **Interface Options → SPI**를 활성화한다. 필요하면 재부팅한 뒤 `ls /dev/spidev0.0`으로 SPI 장치를 확인한다.

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip python3-picamera2 python3-gpiozero python3-lgpio python3-dev python3-pil alsa-utils git cmake build-essential
cd ~/ai-core-3
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install luma.oled Pillow llama-cpp-python
```

강의의 I²S 마이크 구성은 `/boot/firmware/config.txt`에서 `dtparam=i2s=on`과 `dtoverlay=googlevoicehat-soundcard`를 사용한다. Pi OS와 마이크 모델에 맞는 설정인지 확인하고, 변경했다면 재부팅한 뒤 `arecord -l`로 입력 장치를 확인한다. 다음은 Whisper와 기기 LLM을 기본 경로에 준비하는 예시다.

```bash
cd ~
git clone https://github.com/ggml-org/whisper.cpp.git
cmake -S whisper.cpp -B whisper.cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build whisper.cpp/build --config Release -j 4
bash whisper.cpp/models/download-ggml-model.sh base
mkdir -p ~/models
curl -fL -o ~/models/Qwen3-1.7B-Q4_K_M.gguf https://huggingface.co/ggml-org/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf
```

모델이나 마이크가 다른 경로에 있다면 기기 서버 실행 전에 지정한다.

```bash
export DEVICE_PTT_PIN=23
export DEVICE_ALSA_DEVICE='plughw:CARD=sndrpigooglevoi,DEV=0'
export DEVICE_WHISPER_BIN="$HOME/whisper.cpp/build/bin/whisper-cli"
export DEVICE_WHISPER_MODEL="$HOME/whisper.cpp/models/ggml-base.bin"
export DEVICE_LLM_MODEL="$HOME/models/Qwen3-1.7B-Q4_K_M.gguf"
```

기기 서버를 실행한다.

```bash
cd ~/ai-core-3
.venv/bin/python -m core_pjt.device_server --host 0.0.0.0 --port 8080
```

PC 대시보드 **연동** 화면에서 Pi의 IP를 등록하고 **대시보드**의 기기 탭을 연다. 실측에 사용한 IP는 `172.30.1.98`이며, 다른 네트워크에서는 Pi의 실제 주소로 변경한다. 첫 기기 LLM 요청은 모델 로딩으로 시간이 걸릴 수 있다.

## 검증 결과

### 실기기 동작 확인

2026-11-22 Raspberry Pi와 PC 대시보드를 연결하여 전체 기능이 동작하는 것을 사용자가 직접 확인했다. PC의 실제 Python 버전은 3.11.9다. 다음은 이전 점검에서 확인한 주요 시나리오다.

| 항목 | 확인 결과 |
|---|---|
| 영상 | Pi MJPEG 직접 접속과 PC 대시보드 기기 탭에서 영상 표시 확인 |
| 마이크·음성 | 마이크 장치 인식 및 녹음 확인. Whisper가 “오른쪽으로 두 칸 가”를 동일하게 인식했고 PTT 음성 요청도 처리 |
| 방향 출력 | OLED `LEFT`, `RIGHT`, `UP`, `DOWN` 표시 확인. 좌우 명령의 해당 LED 점멸과 상하 명령의 LED 미점멸 확인 |
| 연속 이동 | `오른쪽으로 2칸 가고 위로 1칸 가` 요청에서 OLED `RIGHT → UP` 순서와 오른쪽 단계의 LED 점멸 확인 |
| 되묻기 | 음성으로 방향 제안을 받은 뒤 음성으로 수락하는 흐름과, 텍스트 되묻기 뒤 음성으로 방향을 답하는 흐름 확인 |
| 장애 격리 | Pi 서버 중지 시 영상·음성 연결 끊김 안내, 로컬 PC 탭의 답변, Pi 재시작 후 영상 재연결 확인 |

현재 코드의 전체 기능에 대한 확인은 사용자의 실기기 관찰 결과다. 아래 자동 검사에는 음성 출처값이나 합성 대화 이력을 사용하는 사례가 있으므로 실제 PTT 발화 관찰과 구분한다.

### 자동 검사 및 증거

| 검사 | 결과 | 범위 |
|---|---:|---|
| 기존 PC API 기준선 | 43/43 | 수정 전 코드의 2회차 원본 API 기준선 |
| 기존 확장 검사 | 236/236 | 수정 전 코드의 형식·행동·입력 검사. 장면 내용 품질 관찰 5건은 점수에서 제외 |
| PC 빠른 검사 | 30/30 + 오류 응답 9/9 | 기존 API 일부·입력 검증 및 400/502 응답 |
| Pi 기본 HTTP 검사 | 실행된 항목 PASS | 카메라·LED·OLED·음성 응답 형식과 기기 LLM 경로 |
| Pi 추가 API 시나리오 | 4/4 | 같은 이동 입력의 device/voice 비교, 합성 되묻기 이력의 두 칸 유지, 연속 이동 응답 |
| Pi 오류 응답 | 4/4 | 잘못된 LED 핀, 빈 OLED 문구, 잘못된 JSON, 빈 LLM 입력의 400 응답 |
| PC 단위·화면 검사 | 이전 작업 단계에서 선택한 Python 검사 122개, 브라우저 검사 16개 통과 | 하드웨어 및 화면 요청은 모의 객체를 포함 |
| 수정 후 A4 형식 확인 | 2/2 | 실제 VLM을 사용해 제공 이미지 두 장으로 A4 라우트를 직접 호출한 결과. 실제 HTTP 네트워크 호출이나 전체 장면 정확도 평가는 아님 |
| 수정 후 로컬 회귀 검사 | Python 194개·브라우저 검사 5개 실행 모두 통과 | 기기 통신과 화면 입력은 모의 객체를 포함하며 실제 Pi 통합 검사는 별도 |

실행 증거는 다음 경로에 보관한다.

- 빠른 검사: [`output/round3-20261122-195636-935597/`](output/round3-20261122-195636-935597/)
- 기존 전체 검사와 Pi 기본 HTTP: [`output/round3-20261122-195938-848299/`](output/round3-20261122-195938-848299/)
- 추가 API 시나리오: [`output/round3-20261122-201715-331936/`](output/round3-20261122-201715-331936/)
- Pi 오류 응답: [`output/round3-20261122-202421-614209/`](output/round3-20261122-202421-614209/)
- 수정 후 A4 직접 호출: [`output/vlm_endpoint_20261122_2examples.json`](output/vlm_endpoint_20261122_2examples.json)
- 수정 후 로컬 회귀 검사: [`output/revision-validation-20261122-212905/`](output/revision-validation-20261122-212905/)

검증기를 실행할 때마다 새 결과 폴더가 생성된다.

```powershell
.\.venv\Scripts\python.exe scripts\round3_api_verify.py --url http://127.0.0.1:8034 --quick
.\.venv\Scripts\python.exe scripts\round3_api_verify.py --url http://127.0.0.1:8034 --device 172.30.1.98
.\.venv\Scripts\python.exe scripts\round3_api_verify.py --url http://127.0.0.1:8034 --device 172.30.1.98 --scenarios-only
.\.venv\Scripts\python.exe scripts\round3_api_verify.py --device 172.30.1.98 --device-contracts-only
```

전체 `--device` 검사는 실제 LED를 점멸하고 OLED 출력을 요청하며 모델 추론을 포함한다. `--scenarios-only`는 합성 API 시나리오, `--device-contracts-only`는 기기 오류 응답만 검사한다. 결과에는 A1~A9·D1~D5·R1~R10 번호별 상태와 세부 검사 범위가 기록된다. 수동 근거를 제공하지 않은 물리 관찰·시나리오는 `SKIP`으로 남는다. 종료 코드 0은 실행된 검사에 실패가 없다는 뜻이며, `SKIP` 항목까지 통과했다는 의미는 아니다.

실물 관찰을 검증기 결과에 함께 기록하려면 `--write-manual-template`으로 관찰 양식을 만든 뒤 실제 관찰 내용과 근거 파일을 기입하고 `--manual-evidence` 옵션으로 전달한다. 검증기는 근거 파일을 결과 폴더에 복사하고 SHA-256을 기록한다.

## 운영 및 검증상 제약

- **음성 이벤트 보관:** Pi의 이벤트 이력은 최근 128건으로 제한된다. 장시간 미수신 등으로 보관 범위를 초과하면 이전 발화는 복구할 수 없으며 누락 상태를 알린다. 너무 큰 인식 결과는 명령을 임의로 잘라 실행하지 않고 누락으로 처리한다.
- **연결 및 세션 경계:** 처음 연결할 때 이미 기록된 음성은 이전 명령의 재실행을 막기 위해 자동 재생하지 않는다. Pi 세션이 재시작되면 이전 세션의 대기·처리 중 발화는 취소될 수 있으며, 새 세션 첫 관측 이전의 발화도 자동 재생하지 않는다. 해당 상황은 화면에 안내한다.
- **구형 Pi 호환:** 기기 서버가 D6 이벤트 API를 지원하지 않으면 A9 최신값 조회로 전환한다. 이 방식은 폴링 간 여러 발화가 생기면 중간 결과가 유실될 수 있다.
- **장면 설명:** A4는 형식을 두 번 검사하고 두 번 모두 실패하면 오류를 반환한다. 실제 VLM 이미지 두 건의 형식 확인은 전체 장면 설명의 정확도나 모든 입력의 성공률을 의미하지 않는다.
- **검증 범위:** 현재 코드의 전체 기능은 사용자가 실기기에서 직접 확인했다. 이전 버전의 236개 자동 검사와 현재 코드의 번호별 전체 자동 검사 결과는 구분하며, 후자의 결과 파일은 확보되지 않았다.
- **재현 환경:** 대용량 GGUF 모델과 Python 가상환경은 포함하지 않는다. Pi OS·마이크 장치명·GPIO 권한에 따라 설치 설정을 조정해야 한다.

## 프로젝트 구조

```text
AI_Core_3/
├── core_pjt/                  PC·Pi 서버, 인식 및 워크플로
│   └── web/workflow.html      대시보드 화면
├── models/                    제스처 모델 및 별도 준비할 GGUF 모델
├── scripts/                   API 검증과 실행 보조 스크립트
├── tests/                     Python·브라우저 검사
├── output/                    실제 API 검사 결과
├── source/                    기존 제공 샘플 및 웹 자산
├── requirements.txt           PC 의존성
└── yolo11n.pt                 YOLO 가중치
```

`source/2회차_web/mediapipe/`는 대시보드의 손 제스처 인식에 필요한 실행 자산이며, `source/2회차_day1/`과 `source/2회차_day2/`의 샘플 이미지는 API 검증에 사용한다.
