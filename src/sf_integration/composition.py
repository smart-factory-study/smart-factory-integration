"""COMPOSITION.json 읽기·검증, 후보 조합, composition.env (docs/spec/02-composition.md 1~3절).

형식 규칙은 agent/core/tools/validate.py의 validate_composition과 같고, 그 위에 이 저장소의 R-1~R-4를 더한다.
"""

import json
import re
import subprocess
from pathlib import Path

DEFAULT_CANDIDATE = Path(".work/composition.candidate.json")
DEFAULT_ENV = Path(".work/composition.env")
SHARED_CONFIG = Path("SHARED_CONFIG.json")

# (name, repository, compose 변수) — Shared 19절 이름, 순서가 R-1의 순서다.
COMPONENTS = (
    ("factory-simulator", "smart-factory-study/smart-factory-simulator", "FACTORY_SIMULATOR_REV"),
    ("predictive-maintenance", "smart-factory-study/smart-factory-pdm", "PREDICTIVE_MAINTENANCE_REV"),
    ("vision-inspection", "smart-factory-study/smart-factory-vision-inspection", "VISION_INSPECTION_REV"),
    ("factory-operations", "smart-factory-study/smart-factory-operations", "FACTORY_OPERATIONS_REV"),
)

# R-4: 조합에 넣지 않는 Infra 이미지 (compose.yaml의 고정 태그가 기준).
INFRA_NAMES = ("mosquitto", "eclipse-mosquitto", "db", "timescaledb", "timescale/timescaledb", "postgres")

SHA_RE = re.compile(r"[0-9a-f]{40}")
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
REPOSITORY_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class CompositionError(Exception):
    """조합을 읽거나 만들 수 없다 (준비 오류, 종료 코드 2)."""


def load_shared_config(path=SHARED_CONFIG):
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CompositionError("cannot read %s: %s" % (path, exc)) from None
    if not isinstance(config, dict):
        raise CompositionError("%s: expected an object" % path)
    return config


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CompositionError("cannot read %s: %s" % (path, exc)) from None


def validate(composition, shared_config):
    """위반 이유 목록을 돌려준다. 빈 목록이면 통과. 각 이유는 규칙 ID(FORMAT, R-1~R-4)로 시작한다."""
    reasons = []
    if not isinstance(composition, dict) or list(composition) != ["shared_contract", "components"]:
        return ["FORMAT: top-level keys must be exactly shared_contract, components (in this order)"]

    contract = composition["shared_contract"]
    if not isinstance(contract, dict) or list(contract) != ["repository", "revision"]:
        reasons.append("FORMAT: shared_contract keys must be exactly repository, revision")
    else:
        if contract["repository"] != shared_config.get("repository"):
            reasons.append("R-3: shared_contract.repository %r differs from SHARED_CONFIG.json repository %r"
                           % (contract["repository"], shared_config.get("repository")))
        if contract["revision"] != shared_config.get("contract_ref"):
            reasons.append("R-3: shared_contract.revision %r differs from SHARED_CONFIG.json contract_ref %r"
                           % (contract["revision"], shared_config.get("contract_ref")))

    components = composition["components"]
    if not isinstance(components, list):
        reasons.append("FORMAT: components must be an array")
        return reasons
    for i, comp in enumerate(components):
        if not isinstance(comp, dict) or list(comp) != ["name", "repository", "revision"]:
            reasons.append("FORMAT: components[%d] keys must be exactly name, repository, revision" % i)
    if any("FORMAT: components[" in r for r in reasons):
        return reasons

    names = [c["name"] for c in components]
    for i, comp in enumerate(components):
        if comp["name"] in INFRA_NAMES or comp["repository"] in INFRA_NAMES:
            reasons.append("R-4: components[%d] %r is an Infra image; Infra images are not part of the composition"
                           % (i, comp["name"]))
    expected_names = [n for n, _, _ in COMPONENTS]
    if names != expected_names:
        reasons.append("R-1: component names must be %s in this order, got %s" % (expected_names, names))
    for i, comp in enumerate(components):
        if i < len(COMPONENTS) and comp["name"] == COMPONENTS[i][0] and comp["repository"] != COMPONENTS[i][1]:
            reasons.append("R-1: components[%d] %s repository must be %s, got %r"
                           % (i, comp["name"], COMPONENTS[i][1], comp["repository"]))
        rev = comp["revision"]
        if isinstance(rev, str) and DIGEST_RE.fullmatch(rev):
            reasons.append("R-2: components[%d] %s revision is an image digest; use a full 40-hex commit SHA"
                           % (i, comp["name"]))
        elif not (isinstance(rev, str) and SHA_RE.fullmatch(rev)):
            reasons.append("R-2: components[%d] %s revision %r is not a full 40-hex commit SHA"
                           % (i, comp["name"], rev))
    return reasons


def env_lines(composition):
    """compose 변수 파일의 네 줄 `<NAME>_REV=<40자리>` (docs/spec/01-stack.md 5절)."""
    by_name = {c["name"]: c["revision"] for c in composition["components"]}
    return ["%s=%s" % (var, by_name[name]) for name, _, var in COMPONENTS]


def write_env(composition, path=DEFAULT_ENV):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(env_lines(composition)) + "\n", encoding="utf-8")
    return path


def dumps(composition):
    """도구가 쓰는 형식: 2칸 들여쓰기, 1절의 키 순서, 끝 줄바꿈 하나."""
    ordered = {
        "shared_contract": {
            "repository": composition["shared_contract"]["repository"],
            "revision": composition["shared_contract"]["revision"],
        },
        "components": [
            {"name": c["name"], "repository": c["repository"], "revision": c["revision"]}
            for c in composition["components"]
        ],
    }
    return json.dumps(ordered, indent=2, ensure_ascii=False) + "\n"


def write(composition, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(composition), encoding="utf-8")
    return path


def run_command(args):
    """인자 목록으로 명령을 실행하고 stdout을 돌려준다. 실패하면 CompositionError."""
    try:
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise CompositionError("cannot run %s: %s" % (args[0], exc)) from None
    if proc.returncode != 0:
        raise CompositionError("%s failed (exit %d): %s" % (" ".join(args), proc.returncode, proc.stderr.strip()))
    return proc.stdout


def main_commit(repository, run=run_command):
    sha = run(["gh", "api", "repos/%s/commits/main" % repository, "--jq", ".sha"]).strip()
    if not SHA_RE.fullmatch(sha):
        raise CompositionError("gh returned %r for %s main, not a full commit SHA" % (sha, repository))
    return sha


def candidate(shared_config, run=run_command):
    """네 Component main의 현재 commit과 SHARED_CONFIG.json의 계약으로 후보 조합을 만든다 (2절)."""
    repository = shared_config.get("repository")
    revision = shared_config.get("contract_ref")
    if not (isinstance(repository, str) and REPOSITORY_RE.fullmatch(repository)):
        raise CompositionError("SHARED_CONFIG.json repository is invalid: %r" % (repository,))
    if not (isinstance(revision, str) and SHA_RE.fullmatch(revision)):
        raise CompositionError("SHARED_CONFIG.json contract_ref is not adopted (need a full commit SHA): %r" % (revision,))
    composition = {
        "shared_contract": {"repository": repository, "revision": revision},
        "components": [
            {"name": name, "repository": repo, "revision": main_commit(repo, run)}
            for name, repo, _ in COMPONENTS
        ],
    }
    reasons = validate(composition, shared_config)
    if reasons:
        raise CompositionError("candidate composition is invalid: " + "; ".join(reasons))
    return composition
