# 01 시스템 스택

> 목적: 시스템 `compose.yaml`, 서비스별 실행 값, Mosquitto 설정, DB와 DDL 적용, Image Storage 볼륨, 포트와 프로젝트 이름, 소스 checkout·빌드 위치, 시연 스택을 정한다.
> 읽어야 할 때: `compose.yaml`·`docker/`·`.env.example`을 만들거나 바꿀 때(INT-3), 스택을 띄우는 코드(`03-harness.md`)를 쓸 때, 시연 준비.

## 1. 서비스

서비스 이름은 Compose 기본 네트워크의 hostname이다. 이름과 값은 각 Component의 실행 조건을 그대로 옮긴 것이다(근거 열).

| 서비스 | 이미지 | 환경 변수 | 마운트 | 호스트 포트 | 기동 확인 | 근거 |
|---|---|---|---|---|---|---|
| `mosquitto` | `eclipse-mosquitto:2.1.2-alpine` | 없음 | `./docker/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro` | `127.0.0.1:${MQTT_HOST_PORT:-1883}:1883` | 없음(running) | simulator A-17, `docker/mosquitto.conf` |
| `db` | `timescale/timescaledb:2.30.1-pg17` | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`(4절) | DDL 한 파일(4절). 데이터는 이미지의 익명 볼륨 | 없음 | healthcheck `pg_isready -h 127.0.0.1` | operations A-08 |
| `factory-simulator` | `factory-simulator:${FACTORY_SIMULATOR_REV}` | `MQTT_URL=mqtt://mosquitto:1883`, `IMAGE_ROOT=/data` | `image-storage:/data`(쓰기) | `127.0.0.1:${FSIM_HOST_PORT:-8000}:8000` | 이미지 HEALTHCHECK(`/healthz`) | simulator A-17, 09-runtime |
| `predictive-maintenance` | `predictive-maintenance:${PREDICTIVE_MAINTENANCE_REV}` | `MQTT_URL=mqtt://mosquitto:1883` | 없음 | 없음 | 이미지 HEALTHCHECK(`python -m pdm.healthcheck`) | PdM A-06 |
| `vision-inspection` | `vision-inspection:${VISION_INSPECTION_REV}` | `MQTT_URL=mqtt://mosquitto:1883`, `IMAGE_ROOT=/data`, `VISION_MODEL_PATH=/models/best.pt`, `VISION_OPENVINO_PATH=/models/best_int8_openvino_model`, `YOLO_CONFIG_DIR=/tmp/ultralytics` | `image-storage:/data`(`gradcam/` 쓰기), 가중치 두 개 읽기 전용 bind(아래) | 없음 | 이미지 HEALTHCHECK(연결 파일) | vision V-04·V-05, 조율 C-16 |
| `factory-operations` | `factory-operations:${FACTORY_OPERATIONS_REV}` | `MQTT_URL=mqtt://mosquitto:1883`, `DATABASE_URL`(4절), `IMAGE_ROOT=/data` | `image-storage:/data:ro` | `127.0.0.1:${FOPS_HOST_PORT:-8080}:8080` | 이미지 HEALTHCHECK(`/healthz`), 준비 `/readyz` | operations A-09 |

- 모든 서비스는 root로 실행하고(각 Component 기본값) `restart` 정책을 두지 않는다(기본 `"no"`). 실패는 드러나게 둔다(PdM A-06 권장).
- 이미지의 기본 `ENTRYPOINT`·`CMD`를 바꾸지 않는다.
- 선택 환경 변수(`LOG_LEVEL`, Topic 접두사, client id 등)는 주지 않는다. 모두 기본값(`factory` 접두사, 각 Component 이름의 client id)을 쓴다.
- DB 연결 정보는 `factory-operations`에만 준다. 다른 서비스에는 DB 관련 변수가 없다(K-12, Shared 4.4).
- `depends_on`: `factory-simulator`·`predictive-maintenance`·`vision-inspection` → `mosquitto`(started). `factory-operations` → `mosquitto`(started), `db`(`condition: service_healthy`). 모든 Component는 Broker가 늦게 떠도 재연결하므로 이것은 기동 순서를 줄이는 용도다.

## 2. `compose.yaml`

저장소 루트 `compose.yaml` 하나를 시연과 검증이 함께 쓴다. 전문:

```yaml
# 시스템 compose (docs/spec/01-stack.md). 직접 쓰지 말고 make 대상(03-harness.md 2절)으로 실행한다.
# *_REV 변수는 fetch가 만드는 .work/composition.env에서 온다.
name: smart-factory
services:
  mosquitto:
    image: eclipse-mosquitto:2.1.2-alpine
    volumes: ["./docker/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro"]
    ports: ["127.0.0.1:${MQTT_HOST_PORT:-1883}:1883"]
  db:
    image: timescale/timescaledb:2.30.1-pg17
    environment:
      POSTGRES_USER: ${DB_USER:-factory}
      POSTGRES_PASSWORD: ${DB_PASSWORD:-factory}
      POSTGRES_DB: ${DB_NAME:-factory}
    volumes:
      - ./.work/src/factory-operations/db/schema.sql:/docker-entrypoint-initdb.d/100_factory_operations.sql:ro
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U \"$$POSTGRES_USER\" -d \"$$POSTGRES_DB\""]
      interval: 2s
      timeout: 3s
      retries: 60
  factory-simulator:
    build:
      context: ./.work/src/factory-simulator
      args: {GIT_COMMIT: "${FACTORY_SIMULATOR_REV:?run make fetch}"}
    image: "factory-simulator:${FACTORY_SIMULATOR_REV:?run make fetch}"
    environment:
      MQTT_URL: mqtt://mosquitto:1883
      IMAGE_ROOT: /data
    ports: ["127.0.0.1:${FSIM_HOST_PORT:-8000}:8000"]
    volumes: ["image-storage:/data"]
    depends_on: [mosquitto]
  predictive-maintenance:
    build:
      context: ./.work/src/predictive-maintenance
      args: {GIT_COMMIT: "${PREDICTIVE_MAINTENANCE_REV:?run make fetch}"}
    image: "predictive-maintenance:${PREDICTIVE_MAINTENANCE_REV:?run make fetch}"
    environment:
      MQTT_URL: mqtt://mosquitto:1883
    depends_on: [mosquitto]
  vision-inspection:
    build:
      context: ./.work/src/vision-inspection
    image: "vision-inspection:${VISION_INSPECTION_REV:?run make fetch}"
    environment:
      MQTT_URL: mqtt://mosquitto:1883
      IMAGE_ROOT: /data
    volumes: ["image-storage:/data:ro"]
    depends_on: [mosquitto]
  factory-operations:
    build:
      context: ./.work/src/factory-operations
      args: {GIT_COMMIT: "${FACTORY_OPERATIONS_REV:?run make fetch}"}
    image: "factory-operations:${FACTORY_OPERATIONS_REV:?run make fetch}"
    environment:
      MQTT_URL: mqtt://mosquitto:1883
      DATABASE_URL: postgresql://${DB_USER:-factory}:${DB_PASSWORD:-factory}@db:5432/${DB_NAME:-factory}
      IMAGE_ROOT: /data
    ports: ["127.0.0.1:${FOPS_HOST_PORT:-8080}:8080"]
    volumes: ["image-storage:/data:ro"]
    depends_on:
      mosquitto: {condition: service_started}
      db: {condition: service_healthy}
volumes:
  image-storage: {}
```

- vision-inspection은 build 인자 `INSTALL_YOLO=1`, `INSTALL_OPENVINO=1`로 모델 판정 의존성을 넣는다(Shared ISSUE-41b0b91f, 계약 f338175). 이미지 태그는 commit을 쓴다.
- Vision 가중치는 저장소에 넣지 않는다. PyTorch 체크포인트(Grad-CAM)와 OpenVINO INT8 폴더(검출)를 읽기 전용 bind로 준다. 경로는 `.env`의 `VISION_WEIGHTS`·`VISION_OPENVINO_MODEL`, 없으면 `.work/models/best.pt`·`.work/models/best_int8_openvino_model`이다. `create_host_path: false`라 파일이 없으면 기동이 실패한다.
- `${VAR:?…}`는 변수가 없으면 compose 명령을 실패시킨다. `.work/composition.env` 없이 스택을 띄우지 못하게 하기 위해서다. 2026-09-27 이 맥(Compose v2.38.1)에서 빌드 context 폴더가 없어도 변수만 있으면 `docker compose config -q`가 통과하는 것을 확인했다(정적 검사가 이 성질을 쓴다, `02-composition.md` 7절).
- Image Storage는 Docker named volume `image-storage` 하나다. 호스트 폴더 bind mount를 쓰지 않는다(CONVENTIONS, simulator A-17). 쓰기는 simulator(`products/`, `ground_truth/`)와 vision-inspection(`gradcam/`만)이 한다(Shared INTERFACES Image Reference).

## 3. Mosquitto 설정

`docker/mosquitto.conf`(simulator `docker/mosquitto.conf`와 같은 내용):

```text
listener 1883
allow_anonymous true
persistence false
log_dest stdout
```

- 이미지 내장 `/mosquitto-no-auth.conf`는 쓰지 않는다. 2.1.2의 내장 파일은 HTTP API listener(9883)도 열기 때문이다(`DECISIONS.md` D-11). 익명·1883·영속 없음 조건은 같다.
- `persistence false`라 Broker를 다시 띄우면 retained Line Status도 사라진다. 검증은 매번 새 스택에서 시작하므로 문제없다.

## 4. DB와 DDL 적용

| 항목 | 값 |
|---|---|
| 구성 | TimescaleDB 컨테이너 하나, DB 하나, 스키마 `public`(조율 C-15, operations A-08) |
| 계정 | `DB_USER`·`DB_PASSWORD`·`DB_NAME` 기본 `factory`·`factory`·`factory`(toy 값, Shared 13절). 바꾸려면 저장소 루트 `.env`(commit 금지)에 적는다 |
| DDL | `COMPOSITION.json`에 고정한 factory-operations commit의 `db/schema.sql`(fetch가 `.work/src/factory-operations/`에 checkout한 파일)을 `/docker-entrypoint-initdb.d/100_factory_operations.sql`로 읽기 전용 마운트한다. 빈 데이터 디렉터리의 첫 기동 때 이미지의 TimescaleDB 초기화 스크립트 다음에 실행된다(operations A-08 권장 방식). integration은 DDL을 고치거나 따로 실행하지 않는다 |
| 준비 | `db` healthcheck(`pg_isready -h 127.0.0.1`. initdb 중 소켓만 여는 임시 서버를 준비로 오인하지 않는다). 스키마 적용 확인은 Operations `/readyz`(`schema_info` 버전 1 확인 포함, operations 05 3절)로 한다 |
| 호스트 노출 | 없다. 검증 조회는 컨테이너 안 `psql`로 한다(`03-harness.md` 5절) |
| 초기화 | 스택을 내릴 때 `docker compose down -v`로 Image Storage와 DB 익명 볼륨을 함께 지운다. 볼륨을 지우면 `product_id`가 1부터 다시 시작하므로 둘은 항상 같이 지운다(simulator A-09, Shared CONVENTIONS ID) |

DDL 적용이 실패하면(`db` 컨테이너 종료, `/readyz`가 60초 안에 200이 아님) 고치지 않고 실패로 기록한다(`02-composition.md` 5절).

## 5. 소스 checkout과 빌드

- 위치: 저장소 안 `.work/`(git 무시).
  - `.work/src/<component 이름>/`: 각 Component 저장소를 `COMPOSITION.json`의 commit으로 checkout한 작업 트리.
  - `.work/composition.env`: fetch가 쓰는 변수 파일(`FACTORY_SIMULATOR_REV=<40자리>` 등 네 줄).
  - `.work/runs/<run_id>/`: 검증 실행의 로그(`03-harness.md` 7절).
- fetch: 네트워크를 쓰는 git 명령은 모두 `git -c credential.helper= -c 'credential.helper=!gh auth git-credential' …`로 실행해 `gh` 인증만으로 private 저장소를 읽는다(시스템의 다른 credential helper 설정과 무관하게. 2026-09-27 이 맥에서 `ls-remote`로 확인). 폴더가 없으면 `git … clone --quiet https://github.com/<repository>.git .work/src/<name>`, 있으면 `git … -C .work/src/<name> fetch --quiet origin`. 이어서 `git checkout --quiet --force --detach <revision>`, `git clean -ffdxq`, `git rev-parse HEAD`가 `<revision>`과 같은지 확인한다. 루트 `Dockerfile`이 없거나 factory-operations에 `db/schema.sql`이 없으면 실패한다. `.work/src/`는 integration이 소유한 작업 사본이라 강제 checkout·clean을 해도 된다.
- 빌드: `docker compose … build`(네 Component). 이미지 태그는 `<name>:<revision 40자리>`다. 같은 태그가 있어도 build를 실행한다(Docker 캐시가 다시 쓴다).
- private 저장소 읽기는 이 맥의 `gh` 인증을 쓴다(`HUMAN.md` H-1). 레지스트리는 쓰지 않는다(`DECISIONS.md` D-08).

## 6. 프로젝트 이름과 포트

같은 `compose.yaml`을 두 용도로 띄운다. 호스트 포트는 환경 변수로 바꾼다. 검증 스택은 다른 Component의 개발·smoke compose(1883, 8000, 8080, 11883~11885, 18000)와 겹치지 않는 포트를 쓴다.

| 용도 | 프로젝트(`-p`) | `MQTT_HOST_PORT` | `FSIM_HOST_PORT` | `FOPS_HOST_PORT` |
|---|---|---|---|---|
| 시연(`make demo-*`) | `smart-factory` | 1883 | 8000 | 8080 |
| 검증(`make e2e*`) | `sf-e2e` | 21883 | 28000 | 28080 |

- 검증 도구는 자기 프로젝트(`sf-e2e`)를 `down -v`로 정리한 뒤 세 포트가 비어 있는지(`127.0.0.1`에 TCP 연결이 거부되는지) 확인하고, 쓰이고 있으면 무엇도 띄우지 않고 실패한다.
- 시연과 검증을 동시에 띄우지 않는다(맥 자원). 검증 도구는 `sf-e2e` 프로젝트만 정리하고 `smart-factory` 프로젝트는 건드리지 않는다.
- compose 명령은 항상 `docker compose --project-directory <저장소 루트> -f compose.yaml -p <프로젝트> [--env-file .env] --env-file .work/composition.env …` 형식으로 도구가 만든다(`.env`가 있을 때만 앞에 넣는다). 포트 변수는 프로세스 환경으로 주며 env 파일보다 우선한다. 예외: `.work/composition.env`가 없을 때의 `down -v`는 네 `*_REV`를 40자리 0으로 둔 `.work/composition.placeholder.env`를 대신 넘긴다(`DECISIONS.md` D-30).

## 7. 시연 스택

| 명령 | 하는 일 |
|---|---|
| `make demo-up` | `COMPOSITION.json`으로 fetch·build → `smart-factory` 프로젝트 `up -d --wait --wait-timeout 180` → `/readyz` 200까지 최대 60초 → 두 주소(`http://localhost:8000`, `http://localhost:8080`)를 출력 |
| `make demo-watch` | 6절 형식의 compose 명령(`.work/composition.env` 포함)으로 `-p smart-factory exec -T mosquitto mosquitto_sub -v -t factory/line/status -t factory/alarm/event -t factory/control/conveyor`. 도구의 `demo-watch` 명령이 만든다(`compose.yaml`의 `*_REV` 변수 때문에 env 파일 없는 compose 명령은 실패한다) |
| `make demo-down` | `smart-factory` 프로젝트 `down -v` |

- `COMPOSITION.json`이 아직 없으면(INT-7 전) `make demo-up COMPOSITION=.work/composition.candidate.json`으로 후보 조합을 쓴다(`02-composition.md` 3절).
- 시연 중 simulator 화면 창을 가리거나 다른 탭으로 숨기면 제품 투입이 멈춘다(simulator M-10·M-11). 두 창을 나란히 둔다.

## 8. 자원

이 맥: Apple M1, 메모리 8 GB, Docker Desktop VM 8 CPU·약 3.8 GiB(2026-09-27 `docker info`). 여섯 컨테이너를 함께 띄운 실제 메모리와 CPU는 첫 검증 실행에서 `docker stats --no-stream` 한 번으로 기록한다(`03-harness.md` 7절 `environment`). 메모리 부족으로 컨테이너가 종료되면(`OOMKilled`) 실패로 기록하고 조율 agent에 알린다. Docker Desktop 자원 변경은 사람이 한다.
