# 02 조합 고정, 기록, 계약 채택, 정적 검사

> 목적: `COMPOSITION.json` 형식과 이 저장소의 추가 규칙, 후보 조합, 조합 갱신 절차, `VALIDATION.md` 형식, `contract_ref` 채택, 정적 검사(`make static`)를 정한다.
> 읽어야 할 때: 조합을 만들거나 바꿀 때(INT-7과 이후 갱신), 계약을 채택할 때(INT-1), 정적 검사·CI를 만들 때(INT-3).

## 1. `COMPOSITION.json`

위치는 저장소 루트(validate.py가 검사). 형식은 `agent/core/tools/validate.py`의 `validate_composition`이 정한다: 최상위 키 `shared_contract`, `components`만, `shared_contract`는 `repository`·`revision`(전체 commit SHA), 각 component는 `name`·`repository`·`revision`만, `name` 중복 불가, `COMPOSITION.json`이 있으면 `VALIDATION.md`도 있어야 하고 `--base` 검사에서 `COMPOSITION.json`이 바뀌면 `VALIDATION.md`도 바뀌어야 한다.

이 저장소의 추가 규칙(`make static`과 검증 도구가 검사한다):

| 규칙 | 내용 |
|---|---|
| R-1 | `components`는 아래 표의 네 개를 이 순서로 가진다. `name`과 `repository`가 표와 같다 |
| R-2 | `revision`은 전체 40자리 commit SHA다(이미지 digest는 쓰지 않는다, `DECISIONS.md` D-08) |
| R-3 | `shared_contract.repository`는 `SHARED_CONFIG.json`의 `repository`, `shared_contract.revision`은 `SHARED_CONFIG.json`의 `contract_ref`와 같다 |
| R-4 | Infra 이미지(Mosquitto, TimescaleDB)는 넣지 않는다. `compose.yaml`의 고정 태그가 기준이고 실행한 digest는 결과 파일에 남는다 |

| `name` (Shared 19절) | `repository` |
|---|---|
| `factory-simulator` | `smart-factory-study/smart-factory-simulator` |
| `predictive-maintenance` | `smart-factory-study/smart-factory-pdm` |
| `vision-inspection` | `smart-factory-study/smart-factory-vision-inspection` |
| `factory-operations` | `smart-factory-study/smart-factory-operations` |

예:

```json
{
  "shared_contract": {
    "repository": "smart-factory-study/smart-factory-shared-repository",
    "revision": "f33817571b377dfeeb843d5d5dc49f5f4a55b3ea"
  },
  "components": [
    {"name": "factory-simulator", "repository": "smart-factory-study/smart-factory-simulator", "revision": "<40자리>"},
    {"name": "predictive-maintenance", "repository": "smart-factory-study/smart-factory-pdm", "revision": "<40자리>"},
    {"name": "vision-inspection", "repository": "smart-factory-study/smart-factory-vision-inspection", "revision": "<40자리>"},
    {"name": "factory-operations", "repository": "smart-factory-study/smart-factory-operations", "revision": "<40자리>"}
  ]
}
```

- JSON은 2칸 들여쓰기, 키 순서는 위와 같고 파일 끝에 줄바꿈 하나. 도구가 쓰는 형식이다.
- main의 `COMPOSITION.json`에는 **`make e2e`를 통과한 조합만** 있다. 그래서 main의 이 파일 이력이 복구 지점 목록이다(Shared 19절 "복구 방법").

## 2. 조합을 만드는 방법

- 새 조합은 보통 각 Component `main`의 현재 commit이다. `python -m sf_integration candidate --out <파일>`이 `gh api repos/<repository>/commits/main --jq .sha`로 네 commit을 읽고, `shared_contract`는 `SHARED_CONFIG.json`에서 채워 1절 형식으로 쓴다.
- 특정 Component만 바꿀 때는 그 항목의 `revision`만 바꾼다.
- 조합에 넣을 commit은 각 Component `main`에 merge된 commit이어야 한다(조율 C-00 "완료는 main"). 검증 도구는 fetch 때 `git merge-base --is-ancestor <revision> origin/main`이 참인지 확인하고 아니면 실패한다.

## 3. 후보 조합

`COMPOSITION.json`을 만들기 전(INT-3~INT-6)이나 새 조합을 시험할 때는 `.work/composition.candidate.json`(git 무시)을 쓴다.

```sh
make candidate                                            # .work/composition.candidate.json 작성
make e2e-functional COMPOSITION=.work/composition.candidate.json
```

- 후보 조합으로 만든 결과는 `.work/runs/<run_id>/result.json`에만 남고 `validation/`에 기록할 수 없다(`record`가 거부한다, 5절).
- Makefile 변수 `COMPOSITION`의 기본값은 `COMPOSITION.json`이다.

## 4. 조합 갱신 절차

트리거: Component의 새 main commit을 조합에 넣을 때, `contract_ref`를 바꿀 때, 교차 Component 문제의 수정을 확인할 때.

1. `agent/<task-id>` 브랜치에서 `make candidate`(또는 해당 항목만 수정)로 후보를 만들고 `COMPOSITION.json`에 쓴다.
2. `make e2e`(성능 구간 포함)를 실행한다.
3. 통과하면 `python -m sf_integration record .work/runs/<run_id>/result.json`(5절)으로 `validation/<run_id>.json`과 `VALIDATION.md`를 갱신한다.
4. `python3 agent/core/tools/validate.py --remote`, `make static`을 통과시킨 뒤 commit·PR. PR 하나는 조합 갱신 하나만 담는다. Component 구현 변경이나 검증 도구 변경을 섞지 않는다(Shared 19.1).
5. 조율 agent가 CI와 PR의 결과 기록을 확인하고 merge한다(조율 C-01·C-10). merge된 조합이 새 검증 조합이다.

실패하면:

- `COMPOSITION.json`을 main에 올리지 않는다. main의 이전 조합이 그대로 복구 기준이다.
- PR(또는 task 결과)에 실패한 검사 ID, `result.json`의 해당 `detail`, 재현 명령(`make e2e COMPOSITION=…`)을 적는다.
- 원인이 다른 Component나 계약이면 그 저장소를 고치지 않고 `90-shared.md` 5절로 Shared MESSAGE를 게시한다(재현 근거: 실패 검사, 조합, 로그 발췌). 게시는 사용자(조율 agent)의 요청이 있을 때 한다(`AGENTS.md` Shared 절).

## 5. 기록: `validation/`과 `VALIDATION.md`

`python -m sf_integration record <result.json>`:

1. 입력 결과 파일의 `composition`이 현재 `COMPOSITION.json` 내용과 같고, `mode`가 `full`, `result`가 `pass`, `integration_dirty`가 false, `contract_ref`가 `CONTRACT_REF`와 같고, 결과의 `integration_commit` 이후 판정에 영향을 주는 파일이 바뀌지 않았는지(`git diff --quiet <integration_commit> HEAD -- src compose.yaml docker Makefile requirements.txt requirements-dev.txt pyproject.toml`과 작업 트리의 같은 경로 변경 없음) 확인한다. 아니면 종료 코드 1로 아무것도 쓰지 않는다.
2. 파일을 `validation/<run_id>.json`으로 복사한다(내용 그대로).
3. `VALIDATION.md`의 `# 검증 기록` 제목 바로 아래(최신이 위)에 아래 절을 넣는다.

```markdown
## <run_id> — pass

- 검증 조합: `COMPOSITION.json`(이 절과 같은 commit). Shared `<contract 7자리>`, factory-simulator `<7자리>`, predictive-maintenance `<7자리>`, vision-inspection `<7자리>`, factory-operations `<7자리>`
- 결과 파일: `validation/<run_id>.json`
- 환경: <host>, Docker <버전> / Compose <버전>, Docker VM <n> CPU·<GiB> GiB. Infra: `eclipse-mosquitto:2.1.2-alpine@<digest>`, `timescale/timescaledb:2.30.1-pg17@<digest>`
- 실행 명령: `make e2e` (<started_at> ~ <finished_at>, 로그 `.work/runs/<run_id>/`는 commit하지 않음)
- 결과: 계약 K <통과>/<전체>, E2E-1·2·3 통과, P-1 최댓값 <ms> ms(<count>개), P-2 F1 <값>, P-3 최댓값 <s>초(r_max <s>초)
- P-4 참고(판정 없음, p50/p95/max ms): PdM 통합 지연 <p50>/<p95>/<max>, Vision 지연 <p50>/<p95>/<max>, Interlock 지연 CRITICAL→STOP <p50>/<p95>/<max>·STOP→STOPPED <p50>/<p95>/<max>(`06-verification.md` 3.4절)
- 제외 범위: Vision FPS·mAP@0.5(Vision 별도 평가, docs/MODEL.md), fake renderer 회색 이미지라 실제 렌더링 품질과 판정 정확도는 검증 대상 아님
- 연관 Shared Issue: <ID 목록 또는 없음>
- 릴리스 판단: 사용 가능. 위 조합에서 Shared 2절 성능 기준(P-1~P-4)과 7절 흐름을 확인했다
- 실패 시 복구: <직전 검증 조합의 integration commit과 run_id, 첫 조합이면 "없음(첫 검증 조합)">
```

- P-4 줄은 `06-verification.md` 3.4절의 세 값 모두를 p50·p95·max로 적는다(`record`가 결과 파일 `metrics.P-4`로 채운다, `DECISIONS.md` D-28).
- "연관 Shared Issue"와 "실패 시 복구"는 `record`가 자리표시(`<…>`)로 남기고 작업자가 채운다. `make static`은 `<`로 시작하는 자리표시가 최신 절에 남아 있으면 실패한다.
- 로그(`.work/runs/`)는 commit하지 않는다(크기, 조율 C-00 toy 범위). 결과 파일에 판정에 쓴 값이 모두 있다.
- `VALIDATION.md`는 첫 기록 때(INT-7) 제목 `# 검증 기록`과 한 줄 설명으로 만든다.

## 6. `contract_ref` 채택

- 현재 기준: Shared `cb6dc3cc6900e9f129b2a06688c5e5e5f75fd0b8`(2026-09-27 main, Shared PR #7 merge. Sensor Vibration, Product Created, PdM Result, PdM Spectrum, Vision Result, Alarm Event, Conveyor Control, Line Status가 모두 확정). INT-1이 `SHARED_CONFIG.json` `contract_ref`를 이 값으로 바꾼다.
- 검사 코드의 기준: `src/sf_integration/contract.py`의 상수 `CONTRACT_REF`가 `contract_ref`와 같다(`make static`이 검사). 계약 검사 기준(`04-contract.md`)은 이 commit의 INTERFACES·CONVENTIONS를 코드로 옮긴 것이다.
- 바꿀 때: 새 Shared commit을 채택하는 task가 (1) `90-shared.md` 1절로 새 commit의 세 문서를 읽고 (2) 이전 기준과의 차이를 `04-contract.md`와 검사 코드에 반영하고 (3) `SHARED_CONFIG.json`, `CONTRACT_REF`, `COMPOSITION.json`의 `shared_contract.revision`을 같은 PR에서 바꾸고 (4) `make e2e`로 다시 검증한다(4절). 계약만 바뀌어도 조합을 다시 검증한다(Shared 19.1 "개별 Issue 처리 여부만으로 전체 호환성을 선언하지 않는다").
- Shared Issue 검토(`SHARED_ISSUE_STATUS.yaml`)는 사용자가 요청할 때만 한다(`AGENTS.md`).

## 7. 정적 검사 (`make static`)

`python -m sf_integration check-static`이 아래를 순서대로 모두 확인하고 실패한 항목을 모두 출력한 뒤 하나라도 실패면 종료 코드 1이다. Docker CLI(Compose v2)만 있으면 되고 다른 저장소·네트워크·Docker 데몬 위의 컨테이너가 필요 없다.

| ID | 검사 |
|---|---|
| S-1 | `SHARED_CONFIG.json` `contract_ref`가 전체 SHA이고 `CONTRACT_REF`와 같다 |
| S-2 | 임시 env 파일(`COMPOSITION.json`이 있으면 그 revision, 없으면 `0`×40 네 개)로 `docker compose -f compose.yaml --env-file <임시> config --format json`이 성공한다 |
| S-3 | S-2의 JSON에서 K-12(`04-contract.md`)의 정적 조건: 서비스별 환경 변수 이름이 정확히 `01-stack.md` 1절 표와 같다(`db`: `POSTGRES_USER`·`POSTGRES_PASSWORD`·`POSTGRES_DB`, `factory-operations`: `MQTT_URL`·`DATABASE_URL`·`IMAGE_ROOT`, `factory-simulator`·`vision-inspection`: `MQTT_URL`·`IMAGE_ROOT`, `predictive-maintenance`: `MQTT_URL`, `mosquitto`: 없음). 그래서 DB 연결 정보는 Operations에만 있다. `image-storage` 볼륨을 쓰기로 마운트하는 서비스는 `factory-simulator`뿐이고 나머지는 `read_only: true`다. `image-storage`는 named volume이고 bind mount가 아니다. 모든 `ports`의 `host_ip`가 `127.0.0.1`이다. 1절 표의 서비스 여섯 개가 있다 |
| S-4 | `COMPOSITION.json`이 있으면: 1절 R-1~R-3 |
| S-5 | `COMPOSITION.json`이 있으면(CI는 `fetch-depth: 0`으로 checkout해 `integration_commit`을 읽을 수 있다): `validation/*.json` 중 `composition`이 `COMPOSITION.json` 내용과 같고 `mode == "full"`, `result == "pass"`, `contract_ref == CONTRACT_REF`이며 그 `integration_commit` 이후 5절 1번의 경로가 바뀌지 않은 파일이 있고, `VALIDATION.md` 첫 `##` 절이 그 `run_id`이며 자리표시(`<`로 시작하는 값)가 없다 |

CI(`.github/workflows/integration-static.yml`, `06-verification.md` 5절)가 모든 PR과 main push에서 `make test`, `make static`을 실행한다. 조합 기동·E2E는 CI에서 하지 않는다(다른 private 저장소를 checkout할 수 없다, `DECISIONS.md` D-19).
