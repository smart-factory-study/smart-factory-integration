"""검사 결과 타입, 결과 파일, 요약, VALIDATION 절, record (docs/spec/03-harness.md 7절, 02-composition.md 5절).

외부 명령(git)은 run 인자로 주입한다.
"""

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path


@dataclass
class Check:
    """검사 하나의 결과. id는 K-xx, E1.x, E2.x, E3.x, EE.x, P-x, R-x."""

    id: str
    name: str
    passed: bool
    detail: str = ""
    measured: dict = field(default_factory=dict)


RESULT_SCHEMA_VERSION = 1
RUN_ID_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")
VALIDATION_TITLE = "# 검증 기록"
VALIDATION_INTRO = ("`make e2e`를 통과해 `COMPOSITION.json`에 기록한 검증 조합의 요약이다. 최신이 위에 있고, "
                    "판정 값 전체는 `validation/` 폴더의 결과 파일에 있다.")
# integration_dirty 판단에서 빼는 경로 (조합 갱신 PR이 바꾸는 세 경로)
RECORD_PATHS = ("COMPOSITION.json", "VALIDATION.md", "validation/")
MOSQUITTO_IMAGE = "eclipse-mosquitto:2.1.2-alpine"
DB_IMAGE = "timescale/timescaledb:2.30.1-pg17"
PLACEHOLDER_ISSUES = "<ID 목록 또는 없음>"
PLACEHOLDER_RECOVERY = "<직전 검증 조합의 integration commit과 run_id, 첫 조합이면 \"없음(첫 검증 조합)\">"


def run_process(args, cwd=None):
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


# ---------------------------------------------------------------- 결과 파일

def result_of(checks, aborted):
    """`checks`가 비어 있지 않고 모두 passed이며 aborted가 null일 때만 "pass"."""
    ok = aborted is None and bool(checks) and all(_passed(c) for c in checks)
    return "pass" if ok else "fail"


def _passed(c):
    return c.passed if isinstance(c, Check) else bool(c.get("passed"))


def _plain(c):
    return asdict(c) if is_dataclass(c) else dict(c)


def integration_state(root, run=run_process):
    """(HEAD 40자리, dirty). dirty = COMPOSITION.json·VALIDATION.md·validation/ 밖의 변경(추적 안 된 파일 포함)."""
    head = run(["git", "rev-parse", "HEAD"], cwd=str(root))
    status = run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=str(root))
    if head.returncode != 0 or status.returncode != 0:
        raise RuntimeError("git failed: %s" % ((head.stderr or "") + (status.stderr or "")).strip())
    dirty = False
    for line in status.stdout.splitlines():
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        if not any(path == p or (p.endswith("/") and path.startswith(p)) for p in RECORD_PATHS):
            dirty = True
    return head.stdout.strip(), dirty


def build_result(*, run_id, mode, started_at, finished_at, integration_commit, integration_dirty, contract_ref,
                 composition, environment, images, infra, build_seconds, phases, checks, metrics, warnings, aborted):
    """03 7절 형식의 결과 dict. result는 result_of 규칙."""
    return {
        "schema_version": RESULT_SCHEMA_VERSION,
        "run_id": run_id,
        "mode": mode,
        "started_at": started_at,
        "finished_at": finished_at,
        "integration_commit": integration_commit,
        "integration_dirty": bool(integration_dirty),
        "contract_ref": contract_ref,
        "composition": composition,
        "environment": environment,
        "images": images,
        "infra": infra,
        "build_seconds": build_seconds,
        "phases": phases,
        "checks": [_plain(c) for c in checks],
        "metrics": metrics,
        "warnings": list(warnings),
        "aborted": aborted,
        "result": result_of(checks, aborted),
    }


def dumps(result):
    return json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False, default=_json_default) + "\n"


def _json_default(v):
    raise TypeError("not JSON serializable: %r" % (v,))


def _finite(obj):
    """JSON에 쓸 수 없는 inf·nan을 문자열로 (P-3 미반영 D = ∞)."""
    if isinstance(obj, float) and (obj != obj or obj in (float("inf"), float("-inf"))):
        return "inf" if obj > 0 else ("-inf" if obj < 0 else "nan")
    if isinstance(obj, dict):
        return {k: _finite(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_finite(v) for v in obj]
    return obj


def write_result(path, result):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(_finite(result)), encoding="utf-8")
    return path


def summary_lines(result):
    """실행 끝 요약 출력."""
    checks = result.get("checks") or []
    failed = [c for c in checks if not c.get("passed")]
    lines = ["run %s (%s): %s" % (result.get("run_id"), result.get("mode"), result.get("result"))]
    lines.append("checks: %d passed, %d failed" % (len(checks) - len(failed), len(failed)))
    for c in failed:
        lines.append("  FAIL %s %s: %s" % (c.get("id"), c.get("name"), c.get("detail")))
    if result.get("aborted"):
        lines.append("aborted: %s" % result["aborted"])
    for w in result.get("warnings") or []:
        lines.append("  warning: %s" % w)
    return lines


# ---------------------------------------------------------------- VALIDATION 절

def _short(sha):
    return str(sha or "")[:7]


def _digest(value):
    value = str(value or "")
    return value.split("@", 1)[1] if "@" in value else value


def _gib(n):
    return "%.1f" % (n / 2 ** 30) if isinstance(n, (int, float)) else "?"


def _triple(dist):
    if not isinstance(dist, dict) or not dist.get("count"):
        return "-/-/-"
    return "%s/%s/%s" % (dist.get("p50_ms"), dist.get("p95_ms"), dist.get("max_ms"))


def render_section(result):
    """VALIDATION.md에 넣을 절(02 5절 서식). 자리표시는 연관 Shared Issue, 실패 시 복구 두 개만 남는다."""
    comp = result["composition"]
    by_name = {c["name"]: c["revision"] for c in comp["components"]}
    env = result.get("environment") or {}
    infra = result.get("infra") or {}
    checks = result.get("checks") or []
    k = [c for c in checks if str(c.get("id", "")).startswith("K-")]
    k_pass = sum(1 for c in k if c.get("passed"))
    metrics = result.get("metrics") or {}
    p1 = (metrics.get("P-1") or {}).get("report") or {}
    p2 = ((metrics.get("P-2") or {}).get("binary") or {}).get("f1")
    p3 = metrics.get("P-3") or {}
    p4 = metrics.get("P-4") or {}
    run_id = result["run_id"]
    lines = [
        "## %s — %s" % (run_id, result["result"]),
        "",
        "- 검증 조합: `COMPOSITION.json`(이 절과 같은 commit). Shared `%s`, factory-simulator `%s`, predictive-maintenance `%s`, "
        "vision-inspection `%s`, factory-operations `%s`" % (
            _short(comp["shared_contract"]["revision"]), _short(by_name.get("factory-simulator")),
            _short(by_name.get("predictive-maintenance")), _short(by_name.get("vision-inspection")),
            _short(by_name.get("factory-operations"))),
        "- 결과 파일: `validation/%s.json`" % run_id,
        "- 환경: %s, Docker %s / Compose %s, Docker VM %s CPU·%s GiB. Infra: `%s@%s`, `%s@%s`" % (
            env.get("host"), env.get("docker"), env.get("compose"), env.get("docker_ncpu"), _gib(env.get("docker_mem_bytes")),
            MOSQUITTO_IMAGE, _digest(infra.get("mosquitto")), DB_IMAGE, _digest(infra.get("db"))),
        "- 실행 명령: `make e2e` (%s ~ %s, 로그 `.work/runs/%s/`는 commit하지 않음)" % (
            result.get("started_at"), result.get("finished_at"), run_id),
        "- 결과: 계약 K %d/%d, E2E-1·2·3 통과, P-1 최댓값 %s ms(%s개), P-2 F1 %s, P-3 최댓값 %s초(r_max %s초)" % (
            k_pass, len(k), p1.get("max_ms"), p1.get("count"), p2, p3.get("max_d_s"), p3.get("r_max_s")),
        "- P-4 참고(판정 없음, p50/p95/max ms): PdM 통합 지연 %s, Vision 지연 %s, Interlock 지연 CRITICAL→STOP %s·STOP→STOPPED %s"
        "(`06-verification.md` 3.4절)" % (
            _triple(p4.get("pdm_integration")), _triple(p4.get("vision")), _triple(p4.get("interlock_critical_to_stop")),
            _triple(p4.get("interlock_stop_to_stopped"))),
        "- 제외 범위: Vision FPS·mAP@0.5(Vision 별도 평가, docs/MODEL.md), fake renderer 회색 이미지라 실제 렌더링 품질과 판정 정확도는 검증 대상 아님",
        "- 연관 Shared Issue: %s" % PLACEHOLDER_ISSUES,
        "- 릴리스 판단: 사용 가능. 위 조합에서 Shared 2절 성능 기준(P-1~P-4)과 7절 흐름을 확인했다",
        "- 실패 시 복구: %s" % PLACEHOLDER_RECOVERY,
        "",
    ]
    return "\n".join(lines)


def insert_section(text, section):
    """VALIDATION.md 내용에 절을 넣는다: 첫 `## ` 절 앞(최신이 위), 절이 없으면 끝. 파일이 없으면(None) 제목·설명과 함께."""
    if text is None or not text.strip():
        return "%s\n\n%s\n\n%s" % (VALIDATION_TITLE, VALIDATION_INTRO, section)
    m = re.search(r"^## ", text, re.M)
    if m:
        return text[:m.start()] + section + "\n" + text[m.start():]
    return text.rstrip("\n") + "\n\n" + section


# ---------------------------------------------------------------- record

def record_reasons(root, result, run=run_process):
    """record 거부 이유 목록(02 5절 1번). 빈 목록이면 기록한다."""
    from sf_integration import composition, static  # static이 이 모듈의 Check를 쓰므로 순환을 피한다
    from sf_integration.contract import CONTRACT_REF

    root = Path(root)
    reasons = []
    if not isinstance(result, dict):
        return ["result file is not a JSON object"]
    if not (isinstance(result.get("run_id"), str) and RUN_ID_RE.fullmatch(result["run_id"])):
        reasons.append("run_id %r is not YYYYMMDDTHHMMSSZ" % (result.get("run_id"),))
    comp_path = root / "COMPOSITION.json"
    try:
        current = composition.load(comp_path)
    except composition.CompositionError as exc:
        current = None
        reasons.append(str(exc))
    if current is not None and result.get("composition") != current:
        reasons.append("composition differs from COMPOSITION.json")
    if result.get("mode") != "full":
        reasons.append("mode %r (need full)" % (result.get("mode"),))
    if result.get("result") != "pass":
        reasons.append("result %r (need pass)" % (result.get("result"),))
    if result.get("integration_dirty") is not False:
        reasons.append("integration_dirty %r (need false)" % (result.get("integration_dirty"),))
    if result.get("contract_ref") != CONTRACT_REF:
        reasons.append("contract_ref %r differs from %s" % (result.get("contract_ref"), CONTRACT_REF))
    ok, why = static.judged_paths_unchanged(root, result.get("integration_commit"), run)
    if not ok:
        reasons.append(why)
    if not reasons and (root / "validation" / ("%s.json" % result["run_id"])).exists():
        reasons.append("validation/%s.json already exists" % result["run_id"])
    return reasons


def record(root, result_path, run=run_process):
    """(True, 쓴 파일 목록) 또는 (False, 거부 이유 목록). 거부하면 아무것도 쓰지 않는다."""
    root = Path(root)
    try:
        raw = Path(result_path).read_bytes()
        result = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as exc:
        return False, ["cannot read %s: %s" % (result_path, exc)]
    reasons = record_reasons(root, result, run)
    if reasons:
        return False, reasons
    out = root / "validation" / ("%s.json" % result["run_id"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)
    vpath = root / "VALIDATION.md"
    text = vpath.read_text(encoding="utf-8") if vpath.is_file() else None
    vpath.write_text(insert_section(text, render_section(result)), encoding="utf-8")
    return True, [str(out), str(vpath)]
