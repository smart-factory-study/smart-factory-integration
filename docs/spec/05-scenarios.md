# 05 E2E 시나리오 (구간 A~E, E2E-1~3)

> 목적: 한 번의 검증 실행 안에서 주는 자극의 순서와 시간(구간 A~E), Shared ARCHITECTURE 7절 흐름의 단계별 판정과 제한 시간을 정한다.
> 읽어야 할 때: `scenarios.py`(INT-5, 구간 E는 INT-6), 판정 기준을 바꿀 때.

## 1. 표기와 공통 규칙

- `t(X)`: 관찰기가 메시지 X를 받은 단조 시각. `X.ts`: Payload `timestamp`. LS: Line Status(`online: true`). PR: PdM Result. 모든 조건은 `sensor_id == "motor01"`(Line Status `sensor_id`)의 메시지로 판정한다.
- "N초 안"은 기준 사건의 `t` 또는 HTTP 응답을 받은 단조 시각부터 잰다. 제한 시간이 지나면 그 단계와, 그 단계의 결과가 필요한 뒤 단계를 실패로 기록하고 **다음 구간으로 넘어가지 않고** 수집(`03-harness.md` 4절 10~13단계)으로 간다. 판정 근거가 없는 단계를 통과로 두지 않기 위해서다.
- DB 확인은 `03-harness.md` 5절의 재조회 방식(제한 5초)이다. 시간 비교는 SQL에서 `to_char("timestamp" AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')`로 Payload와 같은 문자열로 바꿔서 한다.
- 자극은 `03-harness.md` 5절 수단만 쓴다. 검증 도구는 MQTT로 발행하지 않는다.

## 2. 구간 순서

| 구간 | 흐름 | 자극 | 길이(대략) | 모드 |
|---|---|---|---|---|
| 준비 | — | 없음. `03-harness.md` 4절 4~8단계 | 1~2분 | 둘 다 |
| A | E2E-1 센서 흐름 (Shared 7.1) | Fault Level 0 유지, 20초 관찰 | 20초 | 둘 다 |
| B | E2E-2 검사 흐름 (Shared 7.2) + `WARNING` Alarm | Fault Level 6, fake renderer 제품 20개 | 약 50초 | 둘 다 |
| C | E2E-3 Interlock (Shared 7.3) | Fault Level 10 | 약 10초 | 둘 다 |
| D | E2E-3 재가동 | Fault Level 0, Operations `START` | 약 10초 | 둘 다 |
| E | 성능 구간(P-1, P-3, P-4) | fake renderer 제품 150개, Fault Level 0 → 3 → 6 | 300초 | `full`만 |

Fault Level을 고른 이유(PdM HI 목표 `100·(1 − (f/10)^1.3)`, 조율 C-19): 0 → HI 약 100(`NORMAL`), 6 → 약 48(`WARNING`, 경계 40·60에서 8 이상 떨어져 흔들리지 않는다), 10 → 0(`CRITICAL`). Fault Level 5(HI 59.4)는 경계에 붙어 있어 쓰지 않는다(PdM 00 3절). 구간 B를 6으로 두면 제품 불량(`defect: true`, simulator p ≈ 0.17)도 나와 pass-through 결함 정보가 실제로 흐르는지 볼 수 있고 `WARNING` Alarm도 한 번 확인된다(`DECISIONS.md` D-14).

## 3. 구간 A — E2E-1 센서 흐름

Fault Level 0에서 20초 동안 관찰한다(준비 단계에서 이미 0이다).

| ID | 판정 | 제한 |
|---|---|---|
| E1.1 | 구간 동안 Sensor Vibration 190~210개, 관찰기 기준 `seq` 공백 합계 2 이하 | 20초 |
| E1.2 | 구간 동안 PR 38~42개, 모두 `state == NORMAL`. 각 PR의 `timestamp − window_start`가 1,000 ± 2 ms, 이웃한 PR의 `timestamp` 차가 500 ± 2 ms | 20초 |
| E1.3 | 구간 동안 PdM Spectrum 18~22개 | 20초 |
| E1.4 | DB `sensor_chunk`: 구간 시간 범위의 행이 190개 이상이고, 관찰기도 받은 chunk와 겹치는 행은 `seq`가 같으며, 모든 행의 `fault_level == 0`(Line Status as-of join, Shared INTERFACES Sensor Vibration). 관찰기와 Operations는 서로 다른 QoS 0 구독자라 수신 집합이 다를 수 있으므로 집합 일치는 요구하지 않고, 관찰기만 받은 chunk 수와 DB에만 있는 행 수를 `measured`에 둔다 | 구간 끝 + 5초 |
| E1.5 | DB `equipment_state`: 구간의 모든 PR에 대해 같은 (`sensor_id`, `timestamp`) 행이 있고 `state`·`health_index`가 같으며 `anomaly_score` 차가 1e-9 이하 | 구간 끝 + 5초 |

- Dashboard 반영은 P-3이 모든 구간에서 잰다(`06-verification.md` 3절).
- 조회: `SELECT <ts 문자열> AS ts, seq, fault_level FROM sensor_chunk WHERE sensor_id = 'motor01' AND "timestamp" BETWEEN '<구간 첫 chunk ts>' AND '<마지막 chunk ts>'`, `SELECT <ts> AS ts, state, health_index, anomaly_score FROM equipment_state WHERE sensor_id = 'motor01' AND "timestamp" BETWEEN …`(operations A-08).

## 4. 구간 B — E2E-2 검사 흐름

| ID | 판정 | 제한 |
|---|---|---|
| E2.1 | `PUT /api/fault-level {"value": 6}`이 200이고, 그 뒤 LS `fault_level == 6`을 받는다(이 LS를 `LS6`) | 2초 |
| E2.2 | `LS6` 뒤 fake renderer `--count 20 --timeout 90`이 종료 코드 0, `product_ids` 20개 | 90초 |
| E2.3 | 20개 `product_id` 각각의 Product Created를 받았고, 구간 동안 그 밖의 Product Created는 없다 | fake renderer 종료 + 2초 |
| E2.4 | 실행 전체에서 받은 모든 Product Created에 대해 같은 `product_id`의 Vision Result를 받고 `t(Vision Result) ≤ t(Product Created) + 2초`다(vision C-07 상한과 같다). 짝짓기는 `product_id`로 하고 수신 순서는 보지 않는다(Topic 사이 순서 비보장. Vision Result가 먼저 와도 통과, 지연은 0으로 센다). 구간 B의 지연 p50·max를 `measured`에 둔다 | 2초 |
| E2.5 | 구간 B의 각 제품에 Vision Result와 `ground_truth/products.jsonl` 줄이 있고, Vision Result `judgement_source`가 `YOLOV8`이다. 모델 판정이므로 값은 비교하지 않는다(Shared ISSUE-41b0b91f. fake renderer 이미지는 회색 단색). `defect: true` 개수와 정답과 같은 수를 `measured`에 둔다(판정 기준 아님. 정확도는 Vision 별도 평가 mAP@0.5) | 구간 끝 + 2초 |
| E2.6 | DB `product`·`inspection`: 20개 각각 행이 하나씩 있고, `inspection`의 `timestamp`·`image_path`·`defect`·`defect_type`·`bbox`·`judgement_source`가 Vision Result와 같고 `confidence`가 Vision Result와 1e-6 안에서 같다(DB `real`). `health_index_at_time`이 null이 아니고, `pdm_timestamp_at_time`이 `[timestamp − 5초, timestamp]` 안이며, 그 시각의 PR(관찰기가 받은 것)의 `health_index`와 같다(operations 04 1절 결합 규칙) | 구간 끝 + 5초 |
| E2.7 | `WARNING` Alarm: `LS6` 뒤 처음 받은 `state ∈ {WARNING, CRITICAL}`인 PR을 `W`라 할 때 `W.state == WARNING`이다. `W.ts`와 같은 `timestamp`, `severity == WARNING`, `previous_state`가 `W` 직전 PR(같은 센서, `timestamp` 순)의 `state`인 Alarm Event를 `t(W)` 뒤 2초 안에 받는다. 구간 B의 Alarm Event는 이것 하나뿐이고 `CRITICAL` PR은 없다 | `LS6` 뒤 5초 안에 `W`, 그 뒤 2초 |
| E2.8 | DB `alarm`: E2.7 Alarm Event의 `alarm_id` 행이 있고 `severity == 'WARNING'` | 5초 |

- 조회: `SELECT product_id, <ts> AS ts, image_path, defect, defect_type, confidence, bbox, judgement_source, health_index_at_time, <pdm_timestamp_at_time ts> AS pdm_ts FROM inspection WHERE product_id IN (…)`, `SELECT product_id FROM product WHERE product_id IN (…)`, `SELECT alarm_id::text, severity FROM alarm WHERE alarm_id = '<id>'`.
- fake renderer는 회색 단색 이미지를 올리므로 이 흐름은 메시지·파일·기록 흐름만 검증한다. 실제 렌더링 품질은 대상이 아니다(simulator 10-verification 3.6절).

## 5. 구간 C — E2E-3 Interlock

| ID | 판정 | 제한 |
|---|---|---|
| E3.1 | `PUT /api/fault-level {"value": 10}` 200, LS `fault_level == 10`(`LS10`)을 받는다 | 2초 |
| E3.2 | `LS10` 뒤 처음 받은 `state == CRITICAL` PR(`R`)이 있다 | `t(LS10)` + 5초 |
| E3.3 | `R.ts`와 같은 `timestamp`, `severity == CRITICAL`, `previous_state`가 `R` 직전 PR의 `state`인 Alarm Event를 받는다. 구간 C의 `CRITICAL` Alarm Event는 이것 하나다 | `t(R)` + 2초 |
| E3.4 | `command == STOP`, `reason == INTERLOCK_CRITICAL`인 Conveyor Control(`S`)을 받는다 | `t(R)` + 2초 |
| E3.5 | `last_command.command_id == S.command_id`, `source == mqtt`, `result == APPLIED`, `reason == INTERLOCK_CRITICAL`, `conveyor == STOPPED`, `motor_rpm == 0`인 LS(`LSs`)를 받는다. `conveyor`만 보지 않는다(로컬 정지·이전 정지와 구분) | `t(S)` + 2초 |
| E3.6 | 정지 중 미발행: `t(LSs)` 뒤 3초 동안 `window_start ≥ LSs.ts`인 PR과 PdM Spectrum을 받지 않는다(Shared INTERFACES PdM Result "발행하지 않는 조건" 1) | 3초 관찰 |
| E3.7 | DB `control`: `command_id = S.command_id` 행이 `origin = 'operations'`, `command = 'STOP'`, `reason = 'INTERLOCK_CRITICAL'`, `result = 'APPLIED'`, `trigger_timestamp = R.ts`. DB `alarm`: E3.3의 `alarm_id` 행, `severity = 'CRITICAL'` | 5초 |

- E3.4의 2초는 factory-operations 제안(operations A-11)을 받은 값이다. Operations Component 테스트는 Broker 왕복을 포함해 1.0초 이내를 요구하므로(operations C-05) 시스템 환경의 여유를 1초 둔다(`DECISIONS.md` D-13).
- 다른 제한의 근거: E3.2 5초 = PdM 반응 1.0~1.6초(PdM A-01) + 여유, E3.5 2초 = simulator 0.5초(simulator C-05) + 여유, E3.3 2초 = E3.4와 같은 경로.

## 6. 구간 D — E2E-3 재가동

| ID | 판정 | 제한 |
|---|---|---|
| E3.8 | `PUT /api/fault-level {"value": 0}` 200과 LS `fault_level == 0`, 이어서 `POST /api/conveyor {"command":"START"}`가 202이고 응답 `command_id`(`T`)가 있다 | 각 2초 |
| E3.9 | `command_id == T`, `command == START`, `reason == OPERATOR_START`인 Conveyor Control을 받는다 | POST 응답 + 2초 |
| E3.10 | `last_command.command_id == T`, `result == APPLIED`, `conveyor == RUNNING`인 LS(`LSr`)를 받는다 | E3.9 메시지 + 2초 |
| E3.11 | `t(LSr)` 뒤 받은 PR 중 `window_start ≥ LSr.ts − 100 ms`인 첫 PR(재가동 뒤 윈도우)이 있고 `timestamp ≥ LSr.ts + 900 ms`, `state == NORMAL`이다. 그보다 이른 `window_start`의 PR이 `t(LSr)` 뒤 늦게 도착하면 실패가 아니라 `warnings`에 적는다(E3.12가 정지 구간 윈도우를 따로 본다)(재가동 뒤 첫 결과는 재가동 chunk + 1초, 재가동 chunk `timestamp`는 LS보다 수 ms 이를 수 있다. PdM A-03) | `t(LSr)` + 5초 |
| E3.12 | 구간 D에 Alarm Event가 없고, `window_start`가 `[LSs.ts, LSr.ts − 100 ms]`에 드는 PR이 실행 전체에 없다 | 구간 끝 |
| E3.13 | DB `control`: `command_id = T` 행이 `origin = 'operations'`, `command = 'START'`, `reason = 'OPERATOR_START'`, `result = 'APPLIED'` | 5초 |

## 7. 구간 E — 성능 구간 (`full`만)

- 시작 시각을 `t_E0`로 둔다(구간 D 판정이 끝난 직후, Fault Level 0, `RUNNING`).
- `t_E0`에 fake renderer `--count 150 --timeout 330`을 백그라운드로 시작한다(제품 2초마다, 약 300초).
- `t_E0 + 100초`에 `PUT {"value": 3}`, `t_E0 + 200초`에 `PUT {"value": 6}`. 각 PUT 뒤 LS 반영 2초(E2.1과 같은 방식, 검사 ID `EE.1`, `EE.2`).
- 측정 구간과 흐름 구간을 나눈다. **측정 구간**은 `[t_E0, t_E0 + 300초]`이고 P-1 개수(`06-verification.md` 3.1절)만 이 구간으로 센다. **흐름 구간**은 `t_E0`부터 fake renderer 종료까지다: 종료 코드 0, `product_ids` 150개(`EE.3`, 제한 `t_E0 + 330초`). 마지막 제품과 그 Vision Result가 300초 뒤에 와도 된다(E2.4는 그대로 적용). 구간 E는 흐름 구간이 끝난 뒤(늦어도 `t_E0 + 332초`) 닫는다.
- 구간 E의 흐름은 K 검사와 E2.4가 계속 판정한다. `CRITICAL`이 나오면 안 된다(`EE.4`: 구간 E에 `CRITICAL` PR과 Conveyor Control이 없다. Interlock이 걸리면 성능 구간 윈도우가 끊기기 때문이다).
- 구간 E에서 쓰는 성능 판정(P-1 개수, P-3, P-4)은 `06-verification.md` 3절.
