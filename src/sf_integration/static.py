"""정적 검사 check-static S-1~S-5 (docs/spec/02-composition.md 7절).

Docker CLI(Compose v2)와 git만 쓴다. 컨테이너를 띄우지 않는다. 외부 명령은 run 인자로 주입한다.
"""

import json
import re
import subprocess
import tempfile
from pathlib import Path

from sf_integration import composition
from sf_integration.contract import CONTRACT_REF
from sf_integration.report import Check

# 결과 파일의 integration_commit 이후 바뀌면 그 결과가 무효가 되는 경로 (02-composition.md 5절 1번).
# record(INT-6A)도 이 목록을 쓴다.
JUDGED_PATHS = ("src", "compose.yaml", "docker", "Makefile", "requirements.txt", "requirements-dev.txt", "pyproject.toml")

ZERO_SHA = "0" * 40

# 01-stack.md 1절 표: 서비스별 환경 변수 이름 (K-12 정적 조건).
EXPECTED_ENV = {
    "mosquitto": set(),
    "db": {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"},
    "factory-simulator": {"MQTT_URL", "IMAGE_ROOT"},
    "predictive-maintenance": {"MQTT_URL"},
    "vision-inspection": {"MQTT_URL", "IMAGE_ROOT", "VISION_MODEL_PATH", "VISION_OPENVINO_PATH", "YOLO_CONFIG_DIR"},
    "factory-operations": {"MQTT_URL", "DATABASE_URL", "IMAGE_ROOT"},
}
IMAGE_VOLUME = "image-storage"
IMAGE_TARGET = "/data"
IMAGE_WRITER = "factory-simulator"
# Shared INTERFACES Image Reference: vision-inspection은 gradcam/에만 쓴다(디렉터리 제한은 Component 동작)
IMAGE_WRITERS = (IMAGE_WRITER, "vision-inspection")
HOST_IP = "127.0.0.1"

PLACEHOLDER_RE = re.compile(r"<[^<>\n]+>")


def run_process(args, cwd=None):
    """인자 목록으로 실행하고 CompletedProcess(returncode, stdout, stderr)를 돌려준다."""
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))


def check_contract_ref(root):
    """S-1."""
    try:
        config = composition.load_shared_config(Path(root) / composition.SHARED_CONFIG)
    except composition.CompositionError as exc:
        return Check("S-1", "contract_ref", False, str(exc))
    ref = config.get("contract_ref")
    if not (isinstance(ref, str) and composition.SHA_RE.fullmatch(ref)):
        return Check("S-1", "contract_ref", False, "SHARED_CONFIG.json contract_ref is not a full commit SHA: %r" % (ref,))
    if ref != CONTRACT_REF:
        return Check("S-1", "contract_ref", False,
                     "SHARED_CONFIG.json contract_ref %s differs from contract.CONTRACT_REF %s" % (ref, CONTRACT_REF))
    return Check("S-1", "contract_ref", True, ref)


def env_revisions(root):
    """S-2 임시 env 파일의 네 revision: COMPOSITION.json이 있고 읽히면 그 값, 아니면 0×40."""
    path = Path(root) / "COMPOSITION.json"
    if path.is_file():
        try:
            comp = composition.load(path)
            by_name = {c["name"]: c["revision"] for c in comp["components"]}
            return {var: str(by_name[name]) for name, _, var in composition.COMPONENTS}
        except (composition.CompositionError, KeyError, TypeError):
            pass
    return {var: ZERO_SHA for _, _, var in composition.COMPONENTS}


def compose_config(root, run=run_process):
    """S-2. (Check, config dict 또는 None)."""
    root = Path(root)
    with tempfile.TemporaryDirectory() as tmp:
        env_file = Path(tmp) / "composition.env"
        env_file.write_text("".join("%s=%s\n" % kv for kv in env_revisions(root).items()), encoding="utf-8")
        proc = run(["docker", "compose", "-f", str(root / "compose.yaml"), "--env-file", str(env_file),
                    "config", "--format", "json"], cwd=str(root))
    if proc.returncode != 0:
        return Check("S-2", "compose config", False, "docker compose config failed (exit %d): %s"
                     % (proc.returncode, (proc.stderr or "").strip())), None
    try:
        config = json.loads(proc.stdout)
    except ValueError as exc:
        return Check("S-2", "compose config", False, "compose config output is not JSON: %s" % exc), None
    return Check("S-2", "compose config", True, "project %s, %d services" % (config.get("name"), len(config.get("services", {})))), config


def runtime_definition_reasons(config):
    """S-3 (K-12 정적 조건). 위반 이유 목록."""
    reasons = []
    services = config.get("services") or {}
    if set(services) != set(EXPECTED_ENV):
        reasons.append("services must be exactly %s, got %s" % (sorted(EXPECTED_ENV), sorted(services)))
    for name, svc in sorted(services.items()):
        env = set((svc.get("environment") or {}).keys())
        if name in EXPECTED_ENV and env != EXPECTED_ENV[name]:
            reasons.append("%s environment variables must be %s, got %s" % (name, sorted(EXPECTED_ENV[name]), sorted(env)))
        for vol in svc.get("volumes") or []:
            source, target, kind = vol.get("source"), vol.get("target"), vol.get("type")
            if source == IMAGE_VOLUME or target == IMAGE_TARGET:
                if kind != "volume" or source != IMAGE_VOLUME:
                    reasons.append("%s mounts %s at %s as %s; Image Storage must be the named volume %s"
                                   % (name, source, target, kind, IMAGE_VOLUME))
                    continue
                writable = not vol.get("read_only", False)
                if name in IMAGE_WRITERS and not writable:
                    reasons.append("%s must mount %s writable" % (name, IMAGE_VOLUME))
                if name not in IMAGE_WRITERS and writable:
                    reasons.append("%s mounts %s writable; only %s may write (read_only: true required)"
                                   % (name, IMAGE_VOLUME, ", ".join(IMAGE_WRITERS)))
        for port in svc.get("ports") or []:
            if port.get("host_ip") != HOST_IP:
                reasons.append("%s publishes %s:%s on host_ip %r; only %s is allowed"
                               % (name, port.get("published"), port.get("target"), port.get("host_ip"), HOST_IP))
    writer = services.get(IMAGE_WRITER) or {}
    if not any(v.get("source") == IMAGE_VOLUME and v.get("type") == "volume" for v in writer.get("volumes") or []):
        reasons.append("%s must mount the named volume %s" % (IMAGE_WRITER, IMAGE_VOLUME))
    top = (config.get("volumes") or {}).get(IMAGE_VOLUME)
    if top is None:
        reasons.append("top-level volume %s is missing" % IMAGE_VOLUME)
    elif top.get("external") or top.get("driver_opts"):
        reasons.append("volume %s must be a plain named volume (no external, no driver_opts bind)" % IMAGE_VOLUME)
    return reasons


def check_runtime_definition(config):
    reasons = runtime_definition_reasons(config)
    return Check("S-3", "runtime definition (K-12 static)", not reasons, "; ".join(reasons) or "ok")


def check_composition(root):
    """S-4."""
    path = Path(root) / "COMPOSITION.json"
    if not path.is_file():
        return Check("S-4", "COMPOSITION.json rules", True, "not applicable (no COMPOSITION.json)")
    try:
        comp = composition.load(path)
        config = composition.load_shared_config(Path(root) / composition.SHARED_CONFIG)
    except composition.CompositionError as exc:
        return Check("S-4", "COMPOSITION.json rules", False, str(exc))
    reasons = composition.validate(comp, config)
    return Check("S-4", "COMPOSITION.json rules", not reasons, "; ".join(reasons) or "ok")


def first_section(text):
    """VALIDATION.md의 첫 `## ` 절 (제목 줄 포함). 없으면 None."""
    m = re.search(r"^## .*?(?=^## |\Z)", text, re.M | re.S)
    return m.group(0) if m else None


def judged_paths_unchanged(root, commit, run=run_process):
    """commit 이후 판정 파일이 HEAD와 작업 트리에서 바뀌지 않았으면 (True, ""), 아니면 (False, 이유)."""
    if not (isinstance(commit, str) and composition.SHA_RE.fullmatch(commit)):
        return False, "integration_commit %r is not a full commit SHA" % (commit,)
    diff = run(["git", "diff", "--quiet", commit, "HEAD", "--"] + list(JUDGED_PATHS), cwd=str(root))
    if diff.returncode == 1:
        return False, "judged files changed since integration_commit %s" % commit[:7]
    if diff.returncode != 0:
        return False, "git diff against %s failed: %s" % (commit[:7], (diff.stderr or "").strip())
    status = run(["git", "status", "--porcelain", "--"] + list(JUDGED_PATHS), cwd=str(root))
    if status.returncode != 0:
        return False, "git status failed: %s" % (status.stderr or "").strip()
    if status.stdout.strip():
        return False, "judged files have uncommitted changes: %s" % status.stdout.strip().splitlines()[0]
    return True, ""


def check_validation_record(root, run=run_process):
    """S-5."""
    root = Path(root)
    path = root / "COMPOSITION.json"
    if not path.is_file():
        return Check("S-5", "validation record", True, "not applicable (no COMPOSITION.json)")
    try:
        comp = composition.load(path)
    except composition.CompositionError as exc:
        return Check("S-5", "validation record", False, str(exc))
    problems = []
    matches = []
    for f in sorted((root / "validation").glob("*.json")):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append("%s unreadable: %s" % (f.name, exc))
            continue
        if not isinstance(r, dict) or r.get("composition") != comp:
            continue
        if r.get("mode") != "full" or r.get("result") != "pass" or r.get("contract_ref") != CONTRACT_REF:
            problems.append("%s: mode %r, result %r, contract_ref %r (need full, pass, %s)"
                            % (f.name, r.get("mode"), r.get("result"), r.get("contract_ref"), CONTRACT_REF[:7]))
            continue
        ok, why = judged_paths_unchanged(root, r.get("integration_commit"), run)
        if not ok:
            problems.append("%s: %s" % (f.name, why))
            continue
        matches.append(r)
    if not matches:
        detail = "no validation/*.json with this composition, mode full, result pass, current contract_ref and unchanged judged files"
        return Check("S-5", "validation record", False, "; ".join([detail] + problems))
    vpath = root / "VALIDATION.md"
    if not vpath.is_file():
        return Check("S-5", "validation record", False, "VALIDATION.md is missing")
    section = first_section(vpath.read_text(encoding="utf-8"))
    if section is None:
        return Check("S-5", "validation record", False, "VALIDATION.md has no '## ' section")
    heading = section.splitlines()[0][3:].strip()
    run_ids = [str(r.get("run_id")) for r in matches]
    hit = next((rid for rid in run_ids if heading.startswith(rid)), None)
    if hit is None:
        return Check("S-5", "validation record", False,
                     "VALIDATION.md first section %r is not the run_id of a matching result (%s)" % (heading, ", ".join(run_ids)))
    left = PLACEHOLDER_RE.findall(section)
    if left:
        return Check("S-5", "validation record", False, "VALIDATION.md first section still has placeholders: %s" % ", ".join(left))
    return Check("S-5", "validation record", True, "run_id %s" % hit)


def check_static(root=".", run=run_process):
    """S-1~S-5를 모두 실행한 Check 목록."""
    checks = [check_contract_ref(root)]
    s2, config = compose_config(root, run)
    checks.append(s2)
    if config is None:
        checks.append(Check("S-3", "runtime definition (K-12 static)", False, "not checked: S-2 failed"))
    else:
        checks.append(check_runtime_definition(config))
    checks.append(check_composition(root))
    checks.append(check_validation_record(root, run))
    return checks
