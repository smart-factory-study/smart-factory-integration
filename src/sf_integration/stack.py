"""시스템 스택: compose 명령 구성과 포트 확인(docs/spec/01-stack.md 6절), 소스 fetch(5절), build·up·down,
서비스 로그·컨테이너 이미지·Infra digest·docker stats 조회(03-harness.md 4절 11단계), demo-watch(01 7절).

모든 compose 호출은 compose_command를 쓴다. 외부 명령은 run(args, cwd=None, env=None, capture=True,
timeout=None) -> CompletedProcess(text)로 주입한다. capture=False면 출력을 터미널에 그대로 보낸다(빌드 진행).
"""

import errno
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

from sf_integration import composition

COMPOSE_FILE = "compose.yaml"
COMPOSITION_ENV = Path(".work/composition.env")
DOTENV = ".env"

PORT_VARS = ("MQTT_HOST_PORT", "FSIM_HOST_PORT", "FOPS_HOST_PORT")

# 용도별 프로젝트 이름과 호스트 포트 (01-stack.md 6절 표).
DEMO = {"project": "smart-factory", "ports": {"MQTT_HOST_PORT": 1883, "FSIM_HOST_PORT": 8000, "FOPS_HOST_PORT": 8080}}
E2E = {"project": "sf-e2e", "ports": {"MQTT_HOST_PORT": 21883, "FSIM_HOST_PORT": 28000, "FOPS_HOST_PORT": 28080}}


def compose_command(root, project, args, composition_env=COMPOSITION_ENV):
    """`docker compose --project-directory <root> -f compose.yaml -p <project> [--env-file .env] --env-file <composition.env> <args…>`.

    `.env`는 저장소 루트에 있을 때만 넣는다. composition_env가 상대 경로면 root 기준이다.
    """
    root = Path(root)
    env_path = Path(composition_env)
    if not env_path.is_absolute():
        env_path = root / env_path
    cmd = ["docker", "compose", "--project-directory", str(root), "-f", str(root / COMPOSE_FILE), "-p", project]
    if (root / DOTENV).is_file():
        cmd += ["--env-file", str(root / DOTENV)]
    cmd += ["--env-file", str(env_path)]
    return cmd + list(args)


def compose_env(ports, base=None):
    """포트 변수를 프로세스 환경으로 준다(env 파일보다 우선). base가 없으면 현재 환경을 복사한다."""
    env = dict(os.environ if base is None else base)
    for var in PORT_VARS:
        env[var] = str(ports[var])
    return env


def port_in_use(port, host="127.0.0.1", timeout=3.0):
    """host:port에 TCP 연결이 되면 True(사용 중), 연결이 거부되면 False(비어 있음).

    Windows는 닫힌 포트의 거부를 약 2초 뒤에 돌려주므로(SYN 재시도) timeout은 그보다 길어야 한다.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        code = s.connect_ex((host, int(port)))
    if code == 0:
        return True
    if code == errno.ECONNREFUSED:
        return False
    # 거부가 아닌 오류(시간 초과 등)는 비어 있다고 볼 수 없다.
    return True


def busy_ports(ports, host="127.0.0.1"):
    """사용 중인 포트 목록(입력 순서)."""
    return [p for p in ports if port_in_use(p, host)]


def port_bindable(port, host="127.0.0.1"):
    """SO_REUSEADDR 없이 bind할 수 있으면 True. 닫힌 연결의 TIME_WAIT가 남아 있으면 False(macOS 약 30초)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, int(port)))
        except OSError:
            return False
    return True


def wait_ports_bindable(ports, timeout=60.0, interval=1.0, clock=None, sleep=None, bindable=port_bindable):
    """모든 포트를 bind할 수 있을 때까지 기다린다(D-31). 제한 시간 뒤에도 안 되는 포트 목록을 돌려준다."""
    clock = clock or time.monotonic
    sleep = sleep or time.sleep
    deadline = clock() + timeout
    while True:
        left = [p for p in ports if not bindable(p)]
        if not left or clock() >= deadline:
            return left
        sleep(interval)


# ---------------------------------------------------------------- 외부 명령

class StackError(RuntimeError):
    """fetch·build·기동·조회 실패."""


def run_process(args, cwd=None, env=None, capture=True, timeout=None):
    """인자 목록으로 실행(text). 실행 파일이 없으면 127, 시간 초과는 124."""
    try:
        return subprocess.run(args, cwd=cwd, env=env, capture_output=capture, text=True, timeout=timeout, check=False)
    except OSError as exc:
        return subprocess.CompletedProcess(args, 127, "", str(exc))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", "timeout after %s s" % timeout)


def _fail(what, proc):
    err = (proc.stderr or "").strip() if isinstance(proc.stderr, str) else ""
    return StackError("%s failed (exit %d)%s" % (what, proc.returncode, (": " + err[-500:]) if err else ""))


# ---------------------------------------------------------------- fetch (01-stack.md 5절)

SRC_DIR = Path(".work/src")
# 네트워크를 쓰는 git 명령은 gh 인증만 쓴다(시스템의 다른 credential helper 설정과 무관하게, D-08).
GIT_NET = ["git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]
SCHEMA_FILE = "db/schema.sql"
SCHEMA_COMPONENT = "factory-operations"
GIT_TIMEOUT_S = 900


def src_path(root, name):
    return Path(root) / SRC_DIR / name


def fetch_component(root, name, repository, revision, run=run_process):
    """`.work/src/<name>/`을 revision으로 checkout한다. 실패하면 StackError. 실행한 명령 순서는 5절과 같다."""
    dest = src_path(root, name)
    url = "https://github.com/%s.git" % repository
    if dest.exists():
        # 조합의 repository가 바뀌었을 수 있으므로 origin을 맞춘 뒤 fetch한다
        proc = run(["git", "-C", str(dest), "remote", "set-url", "origin", url])
        if proc.returncode != 0:
            raise _fail("git remote set-url %s" % name, proc)
        args = GIT_NET + ["-C", str(dest), "fetch", "--quiet", "origin"]
        what = "git fetch %s" % name
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        args = GIT_NET + ["clone", "--quiet", url, str(dest)]
        what = "git clone %s" % repository
    proc = run(args, timeout=GIT_TIMEOUT_S)
    if proc.returncode != 0:
        raise _fail(what, proc)
    git = ["git", "-C", str(dest)]
    for step in (["checkout", "--quiet", "--force", "--detach", revision], ["clean", "-ffdxq"]):
        proc = run(git + step)
        if proc.returncode != 0:
            raise _fail("git %s %s" % (step[0], name), proc)
    proc = run(git + ["rev-parse", "HEAD"])
    head = (proc.stdout or "").strip()
    if proc.returncode != 0 or head != revision:
        raise StackError("%s HEAD is %r after checkout, expected %s" % (name, head, revision))
    proc = run(git + ["merge-base", "--is-ancestor", revision, "origin/main"])
    if proc.returncode == 1:
        raise StackError("%s revision %s is not on origin/main (조합에는 main에 merge된 commit만 넣는다)" % (name, revision))
    if proc.returncode != 0:
        raise _fail("git merge-base %s" % name, proc)
    if not (dest / "Dockerfile").is_file():
        raise StackError("%s has no Dockerfile at the repository root (revision %s)" % (name, revision))
    if name == SCHEMA_COMPONENT and not (dest / SCHEMA_FILE).is_file():
        raise StackError("%s has no %s (revision %s)" % (name, SCHEMA_FILE, revision))
    return dest


def fetch(root, comp, run=run_process, log=None):
    """조합의 네 저장소를 checkout하고 `.work/composition.env`를 쓴다. 조합 검증은 호출자가 한다."""
    for c in comp["components"]:
        fetch_component(root, c["name"], c["repository"], c["revision"], run=run)
        if log:
            log("%s %s" % (c["name"], c["revision"]))
    return composition.write_env(comp, Path(root) / COMPOSITION_ENV)


# ---------------------------------------------------------------- compose 실행

WAIT_TIMEOUT_S = 180
INFRA_IMAGES = {"mosquitto": "eclipse-mosquitto:2.1.2-alpine", "db": "timescale/timescaledb:2.30.1-pg17"}
COMPONENT_SERVICES = tuple(name for name, _, _ in composition.COMPONENTS)
# down은 compose 파일 해석에 *_REV가 필요하지만 이미지 이름은 쓰지 않는다. composition.env가 없을 때만 쓴다.
PLACEHOLDER_ENV = Path(".work/composition.placeholder.env")
PLACEHOLDER_REV = "0" * 40


def build_args(root, project):
    return compose_command(root, project, ["build"])


def up_args(root, project, wait_timeout=WAIT_TIMEOUT_S):
    return compose_command(root, project, ["up", "-d", "--wait", "--wait-timeout", str(int(wait_timeout))])


def down_args(root, project, composition_env=COMPOSITION_ENV):
    return compose_command(root, project, ["down", "-v"], composition_env=composition_env)


def demo_watch_args(root):
    return compose_command(root, DEMO["project"], ["exec", "-T", "mosquitto", "mosquitto_sub", "-v",
                                                   "-t", "factory/line/status", "-t", "factory/alarm/event",
                                                   "-t", "factory/control/conveyor"])


def build(root, project, ports, run=run_process, capture=False):
    proc = run(build_args(root, project), env=compose_env(ports), capture=capture)
    if proc.returncode != 0:
        raise _fail("docker compose build", proc)


def up(root, project, ports, run=run_process, wait_timeout=WAIT_TIMEOUT_S, capture=False):
    proc = run(up_args(root, project, wait_timeout), env=compose_env(ports), capture=capture)
    if proc.returncode != 0:
        raise _fail("docker compose up --wait", proc)


def down(root, project, ports, run=run_process):
    """`down -v`(Image Storage·DB 볼륨 함께). composition.env가 없으면 자리표시 revision 파일로 해석한다."""
    env_file = Path(root) / COMPOSITION_ENV
    if not env_file.is_file():
        env_file = Path(root) / PLACEHOLDER_ENV
        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text("".join("%s=%s\n" % (var, PLACEHOLDER_REV) for _, _, var in composition.COMPONENTS),
                            encoding="utf-8")
    proc = run(down_args(root, project, env_file), env=compose_env(ports))
    if proc.returncode != 0:
        raise _fail("docker compose down -v", proc)


def parse_json_lines(text):
    """`--format json` 출력: 한 줄에 객체 하나(Compose v2.21+) 또는 JSON 배열 하나."""
    text = (text or "").strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def ps(root, project, ports, run=run_process, all=False):
    """프로젝트 컨테이너 목록(dict: ID, Name, Image, Service, State, Health, ExitCode …)."""
    proc = run(compose_command(root, project, ["ps"] + (["-a"] if all else []) + ["--format", "json"]),
               env=compose_env(ports))
    if proc.returncode != 0:
        raise _fail("docker compose ps", proc)
    return parse_json_lines(proc.stdout)


def save_logs(root, project, ports, services, out_dir, run=run_process):
    """서비스마다 `logs --no-color --timestamps <service>`를 `<out_dir>/<service>.log`로. 쓴 경로 목록."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for service in services:
        proc = run(compose_command(root, project, ["logs", "--no-color", "--timestamps", service]),
                   env=compose_env(ports), timeout=120)
        path = out_dir / ("%s.log" % service)
        path.write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
        paths.append(path)
    return paths


def container_images(containers, run=run_process):
    """{service: {"image": <컨테이너 이미지 이름>, "id": <이미지 ID sha256:…>}} (결과 파일 `images`)."""
    out = {}
    for c in containers:
        proc = run(["docker", "inspect", "--format", "{{.Image}}", c["ID"]])
        if proc.returncode != 0:
            raise _fail("docker inspect %s" % c.get("Name", c["ID"]), proc)
        out[c["Service"]] = {"image": c["Image"], "id": proc.stdout.strip()}
    return out


def infra_digests(run=run_process):
    """{"mosquitto": "eclipse-mosquitto@sha256:…", "db": "timescale/timescaledb@sha256:…"} (결과 파일 `infra`)."""
    out = {}
    for service, image in INFRA_IMAGES.items():
        proc = run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", image])
        if proc.returncode != 0:
            raise _fail("docker image inspect %s" % image, proc)
        digests = json.loads(proc.stdout.strip() or "[]") or []
        repo = image.rsplit(":", 1)[0]
        match = [d for d in digests if d.split("@", 1)[0] in (repo, "docker.io/" + repo)]
        out[service] = (match or digests or [None])[0]
    return out


_SIZE_RE = re.compile(r"^\s*([0-9.]+)\s*([KMGT]?i?B|[kMGT]B)\s*$")
_UNITS = {"B": 1, "kB": 1000, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4,
          "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3, "TiB": 1024 ** 4}


def parse_size(text):
    """`87.2MiB` → 바이트 정수. 모르는 형식이면 None."""
    m = _SIZE_RE.match(text or "")
    if not m or m.group(2) not in _UNITS:
        return None
    return int(round(float(m.group(1)) * _UNITS[m.group(2)]))


def docker_stats(containers, run=run_process):
    """`docker stats --no-stream` 한 번: {service: {"cpu_percent": float, "mem_bytes": int}}."""
    if not containers:
        return {}
    by_id = {c["ID"][:12]: c["Service"] for c in containers}
    by_name = {c["Name"]: c["Service"] for c in containers}
    proc = run(["docker", "stats", "--no-stream", "--format", "{{json .}}"] + [c["ID"] for c in containers],
               timeout=60)
    if proc.returncode != 0:
        raise _fail("docker stats", proc)
    out = {}
    for row in parse_json_lines(proc.stdout):
        service = by_name.get(row.get("Name")) or by_id.get((row.get("ID") or "")[:12])
        if service is None:
            continue
        try:
            cpu = float((row.get("CPUPerc") or "").rstrip("%"))
        except ValueError:
            cpu = None
        out[service] = {"cpu_percent": cpu, "mem_bytes": parse_size((row.get("MemUsage") or "").split("/")[0])}
    return out
