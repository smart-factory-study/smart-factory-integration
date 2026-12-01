# 04 계약 준수 검사 (K-01~K-13)

> 목적: 검증 실행 중 관찰한 MQTT 메시지, 볼륨 파일, 실행 정의가 Shared 계약을 지키는지 판정하는 규칙을 정한다.
> 읽어야 할 때: `contract.py`·`jpeg.py`(INT-4), 계약을 새 commit으로 바꿀 때(`02-composition.md` 6절).
> 기준: Shared `cb6dc3cc6900e9f129b2a06688c5e5e5f75fd0b8`의 `docs/INTERFACES.md`, `docs/CONVENTIONS.md`(= `contract.py` `CONTRACT_REF`). 아래 표는 그 본문을 검사 규칙으로 옮긴 것이다. 본문과 다르면 Shared가 맞고 이 파일과 코드를 고친다.

## 1. 적용 범위

- 관찰기가 실행 동안 받은 모든 메시지(구간 A~E와 준비 단계)에 적용한다. 메시지 하나라도 어기면 그 검사는 실패하고, `detail`에 처음 5건(Topic, 수신 순번, 이유)과 총 건수를 적는다.
- 멱등성·중복 제거·재전송·순서 보장은 검사하지 않는다(Shared ARCHITECTURE 3.2·12절). QoS 1 중복 수신(내용이 같은 메시지)은 실패가 아니라 `warnings`에 센다.
- 검사 대상 Interface(모두 확정, `schema_version` 1):

| Interface | Topic | 생산자 | QoS | retain |
|---|---|---|---|---|
| Sensor Vibration | `factory/sensor/<sensor_id>/vibration` | factory-simulator | 0 | false |
| Product Created | `factory/product/created` | factory-simulator | 1 | false |
| PdM Result | `factory/pdm/result` | predictive-maintenance | 1 | false |
| PdM Spectrum | `factory/pdm/spectrum` | predictive-maintenance | 0 | false |
| Vision Result | `factory/vision/result` | vision-inspection | 1 | false |
| Alarm Event | `factory/alarm/event` | factory-operations | 1 | false |
| Conveyor Control | `factory/control/conveyor` | factory-operations | 1 | false |
| Line Status | `factory/line/status` | factory-simulator | 1 | true |

## 2. 검사 목록

| ID | 검사 | 통과 조건 |
|---|---|---|
| K-01 | Topic 이름 | 받은 모든 Topic이 위 표의 여덟 형태 중 하나다(`<sensor_id>`는 K-05 정규식). 다른 Topic이 하나라도 있으면 실패. Topic에 `simulator` 등 내부 구현 이름이 없다(표 밖이므로 같은 규칙으로 걸린다) |
| K-02 | 인코딩과 버전 | 모든 Payload가 UTF-8 JSON 객체이고 `schema_version`이 정수 1이다(bool 제외) |
| K-03 | 필드·타입·열거값 | 3절 Interface별 표. 필수 필드가 있고 타입·범위·열거값이 맞다. 모르는 필드는 허용한다(CONVENTIONS) |
| K-04 | Timestamp 형식 | 3절 표에서 "ts"로 표시한 모든 필드가 `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$`이고 실제 날짜로 읽힌다. Conveyor Control `timestamp`도 생산자 표준(3자리)으로 검사한다(simulator가 0~6자리를 받는 것은 수신 관용이다) |
| K-05 | ID | `sensor_id` `^[a-z][a-z0-9_]{0,31}$`이고 Sensor Vibration Topic의 경로 값과 Payload 값이 같다. `product_id` `^P-[0-9]{8}$`. 먼저 같은 Payload의 반복 수신(QoS 1 중복)을 하나로 합쳐 `warnings`에 센 뒤: 내용이 다른 Product Created 사이에 같은 `product_id`가 없고, 각 `product_id`의 첫 수신 순서대로 번호가 커진다(빈 번호 허용). `alarm_id` 소문자 UUID4 `^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$`, 서로 다름. `command_id` 1~64자. Sensor Vibration `seq`는 같은 `sensor_id`에서 수신 순서대로 커진다(감소 = simulator 재기동이며 검증 중에는 없어야 한다) |
| K-06 | Interface 안의 값 관계 | 4절 |
| K-07 | Interface 사이의 보존·대응 | 5절 |
| K-08 | Ground Truth 미포함 | 6절 |
| K-09 | Image Reference 경로 | Product Created·Vision Result `image_path`가 `products/<product_id>.jpg`와 같다(상대 경로, `/`로 시작하지 않음, `..` 없음, 파일 이름이 점으로 시작하지 않음). Vision Result `gradcam_path`는 null 또는 `gradcam/<product_id>.jpg` |
| K-10 | 이미지·Ground Truth 기록 완료 | 받은 모든 Product Created에 대해: `/data/<image_path>`가 있고 JPEG 구조 확인(7절)을 통과하며 640 × 640이다. `/data/ground_truth/products.jsonl`의 `\n`으로 끝난 줄 중 같은 `product_id` 줄이 정확히 하나 있고, 그 줄의 `timestamp`·`image_path`가 Product Created와 같다. 확인은 구간 끝에 한다(이벤트 수신 "시점"의 원자성 자체는 simulator 자체 테스트가 근거, simulator C-04) |
| K-11 | Conveyor Control 결과 | 받은 모든 Conveyor Control에 대해 2초 안에 Line Status `last_command.command_id`가 같고 `source == "mqtt"`, `result`가 `APPLIED`·`NO_CHANGE` 중 하나인 메시지가 온다(`REJECTED`면 실패) |
| K-12 | 실행 정의 | `02-composition.md` 7절 S-3을 검증 실행에 쓴 조합으로 다시 확인한다: DB 연결 정보는 `factory-operations`에만, Image Storage 쓰기는 `factory-simulator`만, named volume, 호스트 노출은 `127.0.0.1`만 |
| K-13 | QoS·retain | 받은 메시지의 QoS가 1절 표의 QoS와 같다(관찰기는 QoS 1로 구독하므로 받은 QoS = 발행 QoS). 실행 끝에 새 client가 `factory/#`을 구독해 3초 동안 받은 retained 메시지는 `factory/line/status` 하나뿐이고 그 `online`이 true다 |

## 3. Interface별 필드 (K-03, K-04)

"ts"는 K-04 대상. 수는 JSON number(bool 제외), 정수는 JSON 정수(bool 제외)다. "4자리"는 `abs(v·10⁴ − round(v·10⁴)) < 1e-6`.

| Interface | 필드와 조건 |
|---|---|
| Sensor Vibration | `sensor_id` str, `timestamp` ts, `seq` 정수 ≥ 0, `sample_rate_hz` 정수 == 10000, `rpm` 수 ≥ 0, `temperature` 수, `vibration_x/y/z` 길이 1000 배열, 원소는 유한한 수이고 4자리 |
| Product Created | `product_id` str, `timestamp` ts, `image_path` str |
| PdM Result | `sensor_id` str, `timestamp` ts, `window_start` ts, `anomaly_score` 수 0~1이고 4자리, `health_index` 정수 0~100, `state` ∈ {`NORMAL`, `CAUTION`, `WARNING`, `CRITICAL`}, `model_version`은 있으면 str |
| PdM Spectrum | `sensor_id` str, `timestamp` ts, `window_start` ts, `rpm` 수 > 0, `freq_step_hz` 수 > 0, `rot_hz`·`bpfo_hz`·`bpfi_hz` 수, `spectrum_x/y/z`·`envelope_x/y/z` 배열(원소는 유한한 0 이상의 수) |
| Vision Result | 필수 키 9개(`schema_version` 포함)가 모두 있다(값이 null이어도, Shared "값이 없는 필드도 키는 남긴다"): `product_id` str, `timestamp` ts, `defect` bool, `defect_type` null 또는 ∈ {`scratch`, `dent`, `contamination`}, `confidence` null 또는 0~1 수, `bbox` null 또는 정수 4개, `image_path` str, `gradcam_path` null 또는 str. `judgement_source`는 선택 str |
| Alarm Event | `alarm_id` str, `timestamp` ts, `raised_at` ts, `sensor_id` str, `severity` ∈ {`WARNING`, `CRITICAL`}, `previous_state` null 또는 Equipment State 네 값, `health_index` 정수 0~100, `anomaly_score` 수 |
| Conveyor Control | `command` ∈ {`START`, `STOP`}, `command_id` str, `timestamp` ts, `reason`은 있으면 200자 이하 str |
| Line Status | `online` bool. false면 키가 `schema_version`, `online` 둘뿐이다. true면 `timestamp` ts, `conveyor` ∈ {`RUNNING`, `STOPPED`}, `fault_level` 정수 0~10, `motor_rpm` 수 ≥ 0, `sensor_id` str, `production_active` bool, `products` 객체(`spawned`·`created`·`expired`·`in_flight` 정수 ≥ 0, `last_product_id` null 또는 str), `last_command` null 또는 객체(`command`, `command_id`, `source` ∈ {`mqtt`, `local`}, `received_at` ts 또는 null, `result` ∈ {`APPLIED`, `NO_CHANGE`, `REJECTED`}, `reason`, `error` 키가 있다. 거부된 명령은 알 수 없는 값이 null) |

## 4. Interface 안의 값 관계 (K-06)

| Interface | 관계 |
|---|---|
| PdM Result | `state`가 `health_index` 구간과 같다: 80~100 `NORMAL`, 60~79 `CAUTION`, 40~59 `WARNING`, 0~39 `CRITICAL`(Shared ARCHITECTURE 4.2). `window_start < timestamp`. `floor(100·(1 − anomaly_score)) − 1 ≤ health_index ≤ floor(100·(1 − anomaly_score)) + 1`(반올림 전 값으로 계산하므로 최대 1 차이) |
| PdM Spectrum | 배열 6개의 길이가 모두 `floor(500 / freq_step_hz) + 1`이다 |
| Vision Result | `defect`가 false면 `defect_type`이 null, true면 null이 아니다. 모델 판정(Shared ARCHITECTURE 4.3): `defect`가 true면 `confidence`·`bbox`가 null이 아니고, false면 둘 다 null. `judgement_source`가 있으면 `YOLOV8`(통합 구성은 하위 호환 pass-through를 쓰지 않는다) |
| Alarm Event | `previous_state`가 null이 아니면 심각도 순서(`NORMAL` < `CAUTION` < `WARNING` < `CRITICAL`)에서 `severity`보다 낮다 |
| Line Status | `conveyor == "STOPPED"`이면 `motor_rpm == 0` |

## 5. Interface 사이의 보존·대응 (K-07)

| 대상 | 규칙 |
|---|---|
| Vision Result ↔ Product Created | 같은 `product_id`의 Product Created를 받았고 `timestamp`·`image_path`가 같다(Shared ARCHITECTURE 9·17절 timestamp 보존) |
| PdM Result ↔ Sensor Vibration | 같은 `sensor_id`에서 `timestamp − 100 ms`인 chunk(윈도우 마지막 chunk)와 `window_start`인 chunk(첫 chunk)를 받았고, 두 chunk의 `seq` 차가 `(timestamp − window_start)/100 ms − 1`이다(연속 chunk). 관찰기가 그 구간에서 Sensor Vibration을 놓친 경우(자기 `seq` 공백)는 생산자 위반이 아니라 관찰 공백이므로 판정에서 빼고 `warnings`에 센다. Sensor Vibration과 PdM Spectrum은 QoS 0이라 구독자마다 유실이 다를 수 있다(Shared INTERFACES Interface 목록). 이 검사는 관찰기가 받은 메시지 사이의 관계만 본다 |
| PdM Spectrum ↔ PdM Result | 같은 (`sensor_id`, `timestamp`)의 PdM Result를 받았고 `window_start`가 같다. 도착 순서는 보지 않는다 |
| Alarm Event ↔ PdM Result | 같은 (`sensor_id`, `timestamp`)의 PdM Result를 받았고 그 결과의 `state == severity`, `health_index`·`anomaly_score`가 같다 |
| Conveyor Control ↔ Line Status | K-11 |

## 6. Ground Truth 미포함 (K-08)

Ground Truth 필드(Shared INTERFACES Ground Truth 표): `image_size`, `spawned_at`, `fault_level`, `severity`, `defect_probability`, `defect`, `defect_type`, `bbox`, `defect_params`, `render_seed`. Payload 최상위 키에 이 이름이 있으면 실패다. 예외(Shared INTERFACES Vision Result·Alarm Event·Line Status):

| Interface | 허용 |
|---|---|
| Vision Result | `defect`, `defect_type`, `bbox`(Vision Result 자신의 필드. 모델 판정 값, K-06) |
| Alarm Event | `severity`가 문자열일 때(Equipment State). 숫자면 Ground Truth `severity`이므로 실패 |
| Line Status | `fault_level`(Dashboard·평가용 상태 필드) |
| 나머지 다섯 Interface | 없음 |

## 7. JPEG 구조 확인 (K-10, `jpeg.py`)

Pillow 없이 바이트로 확인한다(`DECISIONS.md` D-22): 처음 2바이트 `FF D8`, 마지막 2바이트 `FF D9`, 마커를 따라가다 SOF0(`FF C0`) 또는 SOF2(`FF C2`)를 만나 높이·너비(각 2바이트 빅엔디언)를 읽는다. SOS(`FF DA`) 전에 SOF가 없거나 세그먼트 길이가 파일을 넘으면 실패. 반환값 `(width, height)`.

## 8. 테스트 데이터

`tests/fixtures/`에 Shared `cb6dc3c` INTERFACES의 예시 JSON 여덟 개를 둔다. Sensor Vibration과 PdM Spectrum 예시의 배열에는 설명 문자열(`"… 1000개"`, `"… 501개"`)이 있어 그대로 쓸 수 없으므로, 원문의 스칼라 필드와 seed 고정 난수 배열(4자리, Spectrum은 0 이상)로 만든 파일을 쓴다. Shared가 "거부해야 할 예"로 적은 Payload(PdM Result, PdM Spectrum, Alarm Event)도 fixture로 두고 해당 K 검사가 실패하는지 확인한다(`06-verification.md` 2절).
