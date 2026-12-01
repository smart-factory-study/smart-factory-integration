# Integration (`integration`)

Smart Factory System의 Shared Infrastructure 실행 정의와 Component 조합·End-to-End 검증을 맡는 저장소다. 네 Runtime Component(factory-simulator, predictive-maintenance, vision-inspection, factory-operations)와 Mosquitto·TimescaleDB·Image Storage 볼륨을 루트 `compose.yaml` 하나로 띄우고, 검증을 통과한 조합을 `COMPOSITION.json`에 고정한다. 호스트 Python 검증 도구(`src/sf_integration/`)가 그 조합을 띄워 계약 준수(K-01~K-13), E2E-1~3, 과제 성능(P-1~P-4)을 자동 판정한다.

책임과 경계는 `docs/COMPONENT.md`, 구현 기준은 `docs/spec/`(먼저 `docs/spec/README.md`), 실행 순서는 `docs/plan/`에 있다.

## 필요한 것

- Docker Desktop 실행(Docker 28, Compose v2). VM 메모리 약 3.8 GiB로 여섯 컨테이너가 돈다. 부족하면(`OOMKilled`) 사람이 늘린다(`docs/spec/HUMAN.md`).
- `gh auth login`. 네 Component 저장소(`smart-factory-study` 조직)가 private이라 `gh auth git-credential`로 clone한다.
- Python 3.12(`make venv`가 버전을 확인한다), GNU Make. 첫 `make venv`와 첫 이미지 빌드에 인터넷.
- 호스트에 `mosquitto`·`psql`은 없어도 된다(컨테이너 안의 것을 쓴다).
- Vision 가중치 두 개(PyTorch `best.pt`, OpenVINO INT8 폴더). 저장소에는 없고 vision-inspection 릴리스 [`model-threejs-adaptation-v1`](https://github.com/smart-factory-study/smart-factory-vision-inspection/releases/tag/model-threejs-adaptation-v1)에 있다. 이 저장소 루트에서 받아 `.work/models/`에 풀면 `.env` 없이 쓰인다(다른 위치면 `.env`의 `VISION_WEIGHTS`·`VISION_OPENVINO_MODEL`, `.env.example`). 학습·평가 기록은 vision-inspection `docs/MODEL.md`.

  ```powershell
  gh release download model-threejs-adaptation-v1 -R smart-factory-study/smart-factory-vision-inspection -p "*.zip" -D .work
  Expand-Archive .work/vision-model-threejs-adaptation-v1.zip -DestinationPath .work/models -Force
  ```

  macOS·Linux는 두 번째 줄 대신 `unzip -o .work/vision-model-threejs-adaptation-v1.zip -d .work/models`.

## 명령

진입점은 `PYTHONPATH=src .venv/bin/python -m sf_integration <명령>`이고, 보통은 아래 `make` 대상을 쓴다(`docs/spec/03-harness.md` 2절). `COMPOSITION` 변수를 주지 않으면 `COMPOSITION.json`을 쓴다.

| 명령 | 하는 일 | 시간(이 맥, 이미지 캐시 있음) |
|---|---|---|
| `make venv` | `.venv`에 `paho-mqtt==2.1.0`, `pytest==9.1.1` 설치 | 첫 번만 |
| `make test` | 단위 테스트(Docker·네트워크 안 씀) | 수 초 |
| `make static` | compose 문법, K-12 정적 조건, 조합·계약·기록 일치(S-1~S-5) | 수 초 |
| `make candidate` | 네 Component `main`의 현재 commit으로 후보 조합 `.work/composition.candidate.json` 작성 | 수 초 |
| `make fetch`, `make build` | 조합의 revision을 `.work/src/`에 checkout, 이미지 빌드(프로젝트 `sf-e2e`) | 첫 빌드 10분 이상, 이후 수 초 |
| `make e2e-functional` | 검증 스택(`sf-e2e`, 포트 21883·28000·28080)으로 구간 A~D(E2E-1~3, 계약) 판정 | 약 2분 |
| `make e2e` | 구간 A~E(성능 300초 포함) 판정. 조합 기록의 근거 | 약 7분 |
| `make demo-up` | 시연 스택(`smart-factory`, 포트 1883·8000·8080) 기동 후 두 주소 출력 | 약 20초 |
| `make demo-watch` | Line Status·Alarm·Control 메시지를 터미널에 출력 | - |
| `make demo-scenario` | 시연 흐름(Fault Level 0 → 3 → 6 → 9, Interlock 정지, 0과 START로 재가동)을 자동 진행하고 구간마다 안내 출력 | 약 3분 |
| `make demo-down` | 시연 스택을 볼륨과 함께 내림 | 수 초 |

- 검증 실행마다 결과 파일 `.work/runs/<run_id>/result.json`과 컨테이너 로그가 남는다(git 무시). 끝나면 도구가 `sf-e2e` 스택을 내린다.
- 시연 스택과 검증 스택을 동시에 띄우지 않는다. 컨테이너·볼륨은 compose 프로젝트 이름으로만 정리한다.
- 선택 설정(DB 계정)은 `.env.example`을 `.env`로 복사해 고친다. 호스트 포트는 도구가 용도별로 준다.

## 시연

`make demo-up` 뒤 맥북 Chrome 창 두 개를 서로 가리지 않게 나란히 연다: simulator 화면 `http://localhost:8000`, Operations Dashboard `http://localhost:8080`. simulator 화면이 보이는 동안에만 제품이 투입된다. Fault Level 0 → 3 → 6 → 9(Interlock 정지) → 0과 Dashboard `START`로 재가동하는 약 5분 흐름이고, 터미널에는 `make demo-watch`를 띄운다. 시각별 조작과 보여 줄 것은 `docs/spec/00-overview.md` 3절. 끝나면 `make demo-down`.

Fault Level 조작을 손으로 하지 않으려면 두 화면을 연 뒤 `make demo-scenario`를 실행한다. simulator 화면이 열려 있지 않으면 시작하지 않고, 중단하거나 실패하면 Fault Level을 0으로 돌린다. 다른 포트의 스택은 `--sim`·`--ops`로 주소를 준다. `--warning-hold 150`처럼 Fault Level 6 구간을 늘리면 불량 검출 장면이 많아진다(불량 확률 약 17%).

## 검증 조합과 기록

- `COMPOSITION.json`: Shared 계약 commit 하나와 네 Component commit(40자리 SHA)의 묶음. main에는 `make e2e`를 통과한 조합만 있고, 시연(`make demo-up`)과 검증의 기본 입력이다.
- `validation/<run_id>.json`: 그 조합으로 통과한 `make e2e` 결과 파일 원본(검사별 판정, P-1~P-4 측정값, 환경).
- `VALIDATION.md`: 결과 파일의 사람용 요약. 최신 절이 위에 있고, 첫 절이 `COMPOSITION.json`과 같은 조합이어야 한다(`make static` S-5).

조합 갱신(Component의 새 main commit 반영, `contract_ref` 변경, 교차 Component 수정 확인)은 `agent/<task-id>` 브랜치 하나에서 한다(`docs/spec/02-composition.md` 4절):

1. `make candidate` 결과를 `COMPOSITION.json`에 쓰고 commit한다(작업 트리가 깨끗해야 기록할 수 있다).
2. `make e2e`를 실행한다.
3. 통과하면 `PYTHONPATH=src .venv/bin/python -m sf_integration record .work/runs/<run_id>/result.json`으로 `validation/`과 `VALIDATION.md`를 갱신하고, 절의 자리표시(연관 Shared Issue, 실패 시 복구)를 채운다.
4. `make static`, `python3 agent/core/tools/validate.py --remote` 뒤 PR. 조합 갱신 PR에는 조합과 기록만 담는다.

실패하면 `COMPOSITION.json`을 main에 올리지 않는다. main의 이전 조합이 복구 기준이다. 다른 Component의 결함은 이 저장소에서 고치지 않고 재현 근거(검사 ID, 조합, `detail`, 로그)를 남긴다.

## Agent 작업

Agent(Codex, Claude Code 등)는 `AGENTS.md`를 먼저 읽고 `agent/PLAN.yaml`의 task를 `python3 agent/core/tools/agent.py`(next → start → plan → execute → verify → finish)로 실행한다. 공통 검증 명령은 `agent/config.yaml`의 `verify`(`agent-files`, `unit`, `static`, `e2e` = `make e2e-functional`)이고, 스택을 띄우는 명령의 실행 허가와 PR 형식은 `docs/plan/README.md`에 있다. Shared 계약(`SHARED_CONFIG.json`의 `contract_ref`)과 Issue는 `agent/core/process/90-shared.md` 절차로 원격에서 읽는다.

CI(`.github/workflows/`)는 PR과 main push에서 `Validate Component / validate`(agent 파일 검사)와 `Integration Static / static`(`make test`, `make static`)을 실행한다. 다른 private 저장소를 checkout할 수 없어 조합 기동·E2E는 CI에서 돌리지 않는다.
