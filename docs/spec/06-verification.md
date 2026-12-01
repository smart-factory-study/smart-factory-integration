# 06 검증

> 목적: 검증 도구 자체의 테스트 전략, 과제 성능 기준(P-1~P-4)의 측정·판정 방법, `agent/config.yaml` `verify` 명령과 추가 시점, CI, 사람 확인 목록, PLAN 반영 규칙을 정한다.
> 읽어야 할 때: 모든 구현 task의 acceptance를 정할 때, verify를 추가할 때, INT-6(성능), 사람 task(HUM-1).

## 1. 원칙

- task acceptance는 `command`·`artifact`·`metric`만 쓴다. 사람 확인은 6절 목록으로 모아 마지막 milestone(M5, `DECISIONS.md` D-27)의 사람 task에서 한 번 한다(`DECISIONS.md` D-03).
- 판정 로직은 기록된 메시지·조회 결과를 받는 순수 함수라 Docker 없이 단위 테스트한다(2절). 실제 스택을 띄우는 것은 `make e2e-functional`·`make e2e`뿐이다.
- Docker·`gh`·네트워크가 없으면 해당 명령은 **실패**한다. 건너뛰어 통과로 만들지 않는다(pytest `skip` 금지).
- 이 맥에서 확인한 도구(2026-09-27): Python 3.12.13(venv·pip, uv 없음), Docker 28.3.0 + Compose v2.38.1-desktop.1(arm64, VM 8 CPU·약 3.8 GiB), GNU Make 3.81, `gh` 2.20.2, `jq` 1.7.1, Node 23.11(쓰지 않음), `codex-cli` 0.155.0-alpha.16.4. 호스트에 `mosquitto`·`psql`은 없다(컨테이너 안의 것을 쓴다).

## 2. 단위 테스트 (`make test`)

`tests/`(pytest, `03-harness.md` 2절 설정). Docker·네트워크를 쓰지 않는다. subprocess를 부르는 부분(`stack.py`, `probes.py`, `candidate`)은 실행 함수를 주입해 인자 목록만 확인한다.

| 파일 | 확인 |
|---|---|
| `test_timefmt.py` | CONVENTIONS 정규식 통과·거부(`…13Z`, `…13.4Z`, `+00:00`), `parse_ms`·`iso_ms` 왕복, 밀리초 미만 버림 |
| `test_composition.py` | 올바른 예가 통과, R-1~R-3 위반(이름 순서, 저장소, 짧은 SHA, digest, 계약 불일치)마다 이유와 함께 실패, `composition.env` 네 줄, `candidate`가 주입한 `gh` 응답으로 1절 형식을 쓴다 |
| `test_contract.py` | Shared `cb6dc3c` 예시 여덟 개가 K-02~K-09를 통과한다(Sensor·Spectrum은 `04-contract.md` 8절의 생성 fixture). Shared의 거부 예시(PdM Result 소문자 `state`·밀리초 없음, PdM Spectrum `envelope_z` 없음·길이 500·`freq_step_hz: 0`, Alarm Event `severity: "CAUTION"`·`alarm_id` 없음)가 해당 K로 실패한다. 필드 하나씩 빼기·타입 바꾸기. K-08: Product Created에 `fault_level`, PdM Result에 `severity: 0.7`, Alarm Event `severity: 0.7`(숫자)이 실패하고 Alarm Event `severity: "CRITICAL"`, Line Status `fault_level`, Vision Result `defect`가 통과. K-01 미등록 Topic, K-05 `product_id` 중복·감소·UUID 형식, K-06 HI 구간(79/80, 59/60, 39/40)과 `anomaly_score` 관계, K-07 PR ↔ chunk 대응(합성 스트림, 관찰기 공백은 제외·warning), Vision ↔ Product Created `timestamp` 불일치, K-11 명령 뒤 2.1초에 온 LS는 실패, K-13 QoS 불일치와 여분 retained |
| `test_jpeg.py` | 손으로 만든 최소 JPEG 바이트(SOI, APP0, SOF0 640×640, SOS, EOI)가 `(640, 640)`. SOF2도 읽음. SOI 없음, EOI 없음, SOF 없음, 세그먼트 길이 초과가 실패 |
| `test_scenarios.py` | 합성 메시지 타임라인으로 E1.1~E1.3 개수 경계, E2.4 2.0초/2.1초, E2.7 `previous_state` 계산(NORMAL → CAUTION → WARNING), E3.2~E3.5 제한 시간 경계, E3.6 `window_start` 경계, E3.11 900 ms·−100 ms 경계, EE.4 |
| `test_perf.py` | P-1: `latency_report` JSON과 수신 수로 통과·실패(최댓값 100.0은 통과, 100.001 실패, `rc_nonzero` 1 실패, 개수 부족 실패, 구간 E 589개 실패). P-3: 이벤트 종류마다 반영 조건(3.3절 표), `D` 계산, `r_max` 0.5 경계, 10초 안에 반영 안 됨 → 실패. P-2: `metrics.json` 예시(PdM 05 7절 형식)로 0.80 경계와 `model_version` 불일치. P-4 백분위(nearest-rank) |
| `test_report.py` | `result`가 모든 check 통과일 때만 `pass`, `aborted`면 `fail`. VALIDATION 절 렌더링(자리표시 포함). `record` 거부: `mode: functional`, `integration_dirty: true`, `composition` 불일치, `result: fail` |
| `test_static.py` | 임시 폴더로 S-1 불일치, S-3 위반(합성 `config --format json`: vision이 쓰기 마운트, 다른 서비스에 `DATABASE_URL`, `0.0.0.0` 포트, bind mount), S-5(결과 파일 없음, 자리표시 남음)가 실패. docker 호출은 주입 |
| `test_stack.py` | compose 인자 순서(`--project-directory`, `-f`, `-p`, `.env` 있을 때만 `--env-file .env`, 그다음 `.work/composition.env`), 포트 환경 변수, 포트 확인(테스트가 연 소켓 → 사용 중) |

## 3. 과제 성능 기준 (Shared ARCHITECTURE 2절)

Vision `mAP@0.5`, Vision `20 FPS`는 Vision이 별도 평가 데이터로 측정한다(Shared ISSUE-41b0b91f 채택 조건, vision-inspection `docs/MODEL.md`). 검증 실행의 제품 이미지는 fake renderer 회색 단색이라 여기서 재지 않는다. 아래 셋과 참고값 하나를 검증 실행에서 판정한다.

### 3.1 P-1 PdM Inference 100 ms (통합 환경)

| 항목 | 값 |
|---|---|
| 구간 | 윈도우 마지막 Sensor Vibration 수신(PdM `on_message` 진입) → 그 윈도우 PdM Result `publish()` 반환(Shared 2절, PdM A-05·06 6절 `latency_ms`) |
| 환경 | 시스템 스택 전체(네 Component + Mosquitto + DB), 실제 simulator 입력, 구간 A~E 동안 제품 흐름·Dashboard 폴링·DB 기록이 함께 돈다 |
| 수집 | 실행 끝(스택을 내리기 전) `03-harness.md` 5절의 PdM 로그 → `python -m pdm.latency_report` |
| 판정 | `max_ms ≤ 100.0`, `over_100ms == 0`, `rc_nonzero == 0`, `count ≥` 관찰기가 받은 서로 다른 PR (`sensor_id`, `timestamp`) 수(모든 결과에 측정 줄이 있다). `full`이면 추가로 구간 E(`t_E0` 뒤 첫 LS의 `timestamp`부터 `t_E0 + 300초` 뒤 첫 LS의 `timestamp`까지)에 `timestamp`가 드는 PR이 590개 이상(기대 약 599개) |
| 기록 | `metrics.P-1`: `latency_report` 출력 전체, 구간 E PR 수, 기대 대비 누락 수 |

- 판정 값은 PdM이 재는 Component 지표다(Shared 2절 정의). Broker를 거친 수신 기준 값은 P-4 참고값으로만 둔다(`DECISIONS.md` D-15).

### 3.2 P-2 PdM F1 ≥ 0.80 (수집)

- integration은 산출하지 않고 수집한다(Shared 19.1 "담당하지 않음").
- 출처: 조합에 고정한 predictive-maintenance commit의 `models/v1/report/metrics.json`(fetch가 `.work/src/predictive-maintenance/`에 checkout한 파일, PdM 05 7절). 이 파일은 PdM의 `make eval`(`--check`)이 같은 commit에서 다시 계산해 확인하는 값이다(PdM C-02).
- 판정: 파일이 있고 `binary.f1 ≥ 0.80`, `binary.positive == "fault_level >= 5"`(조율 C-13), `model_version`이 실행 중 받은 모든 PR의 `model_version`과 같다(실행한 이미지의 모델이 평가한 모델과 같은지).
- 기록: `metrics.P-2`: `binary`(tp, fp, fn, tn, precision, recall, f1), `four_class.macro_f1`, `test_dataset`, 파일 경로와 commit.

### 3.3 P-3 Dashboard 5초 이내 갱신

operations 08 4.1절 방법을 시스템 스택에 그대로 쓴다(operations A-10). 자동으로 재는 것은 "스냅숏 API 반영 시간 + polling 간격 + 응답 시간"이고 브라우저 렌더링은 예산 `R`로 더한다. 따라서 화면 기준 5초의 판정은 P-3 자동 통과와 사람 확인 M-07(렌더링 200 ms 미만)을 **함께** 만족할 때다. `VALIDATION.md`에는 P-3을 "API 반영 + 렌더링 예산"으로 적는다.

- 관찰기가 이벤트 E를 받은 시각 `t_rx(E)`(단조 시각)를 기록한다.
- 스냅숏 폴러가 `GET http://127.0.0.1:28080/api/snapshot`을 0.2초 간격(요청 시작 기준, 이전 요청이 끝난 뒤)으로 부르고, 응답 시간 `r`(요청 시작 → 본문 수신 끝)을 모두 기록한다. 응답을 받은 시각에 E의 반영 조건이 처음 참이 된 시각을 `t_seen(E)`로 둔다.
- `D(E) = t_seen(E) − t_rx(E) + P + r_max + R`, `P = 1.0`초(브라우저 polling 간격, operations `POLL_INTERVAL_MS`), `r_max` = 실행 중 `r`의 최댓값, `R = 0.2`초(렌더링 예산. 자동으로 재지 않고 6절 M-07과 operations HUM-1 M-02에서 사람이 확인한다).
- 판정: 모든 E에 대해 `max D ≤ 5.0`초, `r_max ≤ 0.5`초, 그리고 `t_rx(E)` 뒤 10초 안에 반영되지 않은 E가 없다(있으면 `D = ∞`로 실패).
- 대상 구간: 스냅숏 폴러 시작(`03-harness.md` 4절 8단계)부터 마지막 구간 끝까지(`functional`은 A~D, `full`은 A~E).

| 이벤트 E | 반영 조건(스냅숏) |
|---|---|
| LS 중 `fault_level`이 직전 LS와 다른 것 | `line.timestamp ≥ E.timestamp` |
| PdM Result | `pdm.timestamp ≥ E.timestamp` |
| PdM Spectrum | `spectrum.timestamp ≥ E.timestamp` |
| Sensor Vibration | `vibration.timestamp ≥ E.timestamp` |
| Vision Result | `inspections`에 `E.product_id`가 있고 `production.inspected`가 E를 받기 직전 스냅숏의 값보다 크다(operations 08 4.1절) |
| Alarm Event | `alarms`에 `E.alarm_id`가 있다 |
| LS 중 `last_command.command_id`가 새로 나타나고 `result`가 있는 것 | `controls`에 같은 `command_id`가 있고 `result`가 null이 아니다 |

- timestamp 비교는 문자열이 아니라 `parse_ms` 값으로 한다.
- 기록: `metrics.P-3`: 이벤트 종류별 개수·p50·p95·max `D`, `r_max`, 스냅숏 수, 최악 이벤트 3개.

### 3.4 P-4 참고값 (판정 없음)

| 값 | 정의 | 범위 |
|---|---|---|
| PdM 통합 지연 | `t(PR) − t(chunk)`, chunk = 같은 센서 `timestamp == PR.ts − 100 ms`(PdM A-05의 "통합 지표") | 구간 E |
| Vision 지연 | `t(Vision Result) − t(Product Created)`(같은 `product_id`) | 실행 전체 |
| Interlock 지연 | `t(S) − t(R)`(E3.4), `t(LSs) − t(S)`(E3.5) | 구간 C |

p50·p95·max(nearest-rank, ms, 소수 1자리)를 `metrics.P-4`와 `VALIDATION.md`에 기록한다. `mode: functional`에는 PdM 통합 지연이 없다.

## 4. verify 명령과 추가 시점

각 영역을 처음 만드는 task가 `agent/config.yaml`의 `verify`에 아래 명령을 그대로 추가한다(`DECISIONS.md` D-05). 먼저 실제로 실행해 통과를 확인한다.

| 순서 | 추가하는 task | 항목 |
|---|---|---|
| 기존 | BOOT-1 (plan 단계) | `{name: agent-files, run: "python3 agent/core/tools/validate.py"}` |
| 1 | INT-2 | `{name: unit, run: "make test"}` |
| 2 | INT-3A | `{name: static, run: "make static"}` |
| 3 | INT-8 | `{name: e2e, run: "make e2e-functional"}` |

- 전제: Docker Desktop 실행, `gh auth` 로그인(`HUMAN.md` H-1). `e2e`는 `COMPOSITION.json`을 쓰므로 INT-7(첫 조합) merge 뒤 INT-8이 추가한다. 처음에는 네 이미지 빌드로 10분 이상 걸릴 수 있고 이후 약 4분이다(`check_timeout` 1800초 안).
- `make e2e`(구간 E 포함 약 9분)는 공통 verify에 넣지 않는다. 조합 갱신 PR의 acceptance와 `record`의 입력으로만 쓴다.

## 5. CI

`.github/workflows/integration-static.yml`(INT-3A가 만든다. 템플릿 `validate-component.yml`은 그대로 둔다, `DECISIONS.md` D-19):

```yaml
name: Integration Static
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  static:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - run: make test
      - run: make static
```

- GitHub 호스팅 러너(ubuntu-latest)에는 Docker CLI와 Compose v2가 있어 S-2(`docker compose config`)가 돈다. 다른 private 저장소가 필요한 명령(fetch, e2e)은 CI에서 실행하지 않는다.
- merge 조건(조율 C-01): `Validate Component / validate`와 `Integration Static / static`이 통과. 조합 갱신 PR은 추가로 PR에 포함된 `validation/<run_id>.json`이 `make static` S-5를 통과한다.

## 6. 사람 확인 목록 (HUM-1)

준비: `make demo-up`, 맥북 Chrome 창 두 개를 가리지 않게 나란히(`http://localhost:8000`, `http://localhost:8080/?debug=1`), 터미널에 `make demo-watch`. `00-overview.md` 3절 시나리오를 시계를 보며 진행한다. 항목마다 통과/실패와 메모를 task 결과에 남긴다. 약 15분(준비 포함).

| ID | 확인 | 통과 기준 |
|---|---|---|
| M-01 | 준비 | `make demo-up`이 두 주소를 출력하고 두 화면이 5초 안에 뜬다 |
| M-02 | 0:00 흐름 | simulator에서 칩이 2초마다 투입·캡처된다. Dashboard가 `RUNNING`·`NORMAL`, 진동·FFT Spectrum이 매초 움직이고 최근 검사가 늘어난다 |
| M-03 | Fault Level 3 | 5초 안에 `CAUTION`(`NORMAL`과 섞여도 통과), Alarm 없음 |
| M-04 | Fault Level 6 | 5초 안에 `WARNING`과 Alarm History `WARNING` 1건. 약 13초 뒤부터 결함 칩이 simulator 썸네일과 Dashboard 검사 결과에 보이고, 2:30 전에 상관관계 칸에 계수가 나온다 |
| M-05 | Fault Level 9 | 슬라이더를 바꾼 뒤 약 3초 안에 simulator 칩·롤러가 멈추고(PdM 반응 1~1.6초 + Interlock), 5초 안에 Dashboard에 `STOPPED`, `CRITICAL` Alarm, Control History `INTERLOCK_CRITICAL`·`APPLIED`가 보인다(DB 요약 2초·polling 1초 주기라 화면은 Broker 이벤트보다 늦다). 곧 PdM 칸이 "마지막 판정"과 "라인 정지 중" |
| M-06 | 재가동 | Fault Level 0 뒤 Dashboard `START` → 확인 창 → 확인 → `OPERATOR_START`·`APPLIED`, simulator 재가동, 5초 안에 `NORMAL` |
| M-07 | 렌더링 시간 | 시연 동안 `?debug=1` 상단의 렌더링 시간이 200 ms 미만(P-3 `R`) |
| M-08 | 시간과 정리 | 시나리오가 5분 안에 끝나고, `make demo-watch`에 Line Status·Alarm·Control 메시지가 보였으며, `make demo-down` 뒤 `docker ps -aq --filter label=com.docker.compose.project=smart-factory`의 출력이 비어 있다 |

## 7. PLAN 반영 규칙

- acceptance 예:
  - INT-1: `{type: command, run: "test \"$(jq -r .contract_ref SHARED_CONFIG.json)\" = cb6dc3cc6900e9f129b2a06688c5e5e5f75fd0b8 && python3 agent/core/tools/validate.py --remote"}`
  - INT-4: `{type: command, run: "make test"}`와 테스트 파일 단위 명령(`.venv/bin/python -m pytest -q tests/test_contract.py`)
  - INT-5B: `{type: command, run: "make candidate && make e2e-functional COMPOSITION=.work/composition.candidate.json"}`
  - INT-6B: `{type: command, run: "make candidate && make e2e COMPOSITION=.work/composition.candidate.json"}`
  - INT-7: `{type: command, run: "make static"}`(S-5가 통과한 `full` 결과 파일과 조합의 일치를 확인), `{type: artifact, path: COMPOSITION.json}`, `{type: artifact, path: VALIDATION.md}`. `make e2e`는 task 안에서 실행해 `record`의 입력을 만든다(9분이라 acceptance 명령으로 다시 돌리지 않는다)
  - INT-8: verify에 `e2e`가 등록되었는지 확인하는 명령(`agent.py verify`가 뒤이어 verify `e2e`로 `make e2e-functional`을 실행하므로 acceptance에서 다시 돌리지 않는다, D-27), `{type: command, run: "! grep -q '모든 task는 회고' README.md"}`
- 사람 task는 M5(D-27)에 `owner: human`으로 하나 두고 acceptance는 `{type: manual, how: "docs/spec/06-verification.md 6절 M-01~M-08"}`다. 이 task만 manual을 쓴다.
- HUM-1 완료 기록(`agent.py`는 사람 task를 시작하지 않으므로 factory-simulator HUM-1·HUM-2 선례, simulator D-45·조율 C-18과 같은 방식): 책임자가 채팅으로 결과를 알리면 조율 agent의 요청을 받은 agent가 (1) `docs/reviews/HUM-1.md`에 확인 일시, 기준 main commit, 항목별 결과·메모, 원 보고 문장을 적고 (2) `agent/tasks/HUM-1.yaml`에 `status: done`, `commit`(확인 기준 main), `finished_at`, `checks`(M01~M08: pass)를 적어 PR 하나로 올린다. 실패 항목이 있으면 `status`를 done으로 두지 않고 수정 task를 추가한다. `python3 agent/core/tools/validate.py --remote`를 통과시킨다.
- 사람 task나 검증 실행에서 다른 Component의 결함이 나오면 integration을 고치지 않는다. 재현 근거를 남기고 조율 agent에 알린다(Shared MESSAGE는 요청이 있을 때, `02-composition.md` 4절).
- PR merge는 조율 agent가 CI 통과와 `finish` 통과 뒤에 한다(`DECISIONS.md` D-01).
