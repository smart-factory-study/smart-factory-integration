import json
import socket
import subprocess
from pathlib import Path

import pytest

from sf_integration import composition, stack


def test_compose_argument_order(tmp_path):
    root = tmp_path
    cmd = stack.compose_command(root, "sf-e2e", ["config", "-q"])
    assert cmd == [
        "docker", "compose",
        "--project-directory", str(root),
        "-f", str(root / "compose.yaml"),
        "-p", "sf-e2e",
        "--env-file", str(root / ".work" / "composition.env"),
        "config", "-q",
    ]
    (root / ".env").write_text("DB_USER=x\n")
    cmd = stack.compose_command(root, "smart-factory", ["up", "-d"])
    i = cmd.index("-p")
    assert cmd[i + 1] == "smart-factory"
    assert cmd[i + 2:] == [
        "--env-file", str(root / ".env"),
        "--env-file", str(root / ".work" / "composition.env"),
        "up", "-d",
    ]
    # 모든 요소가 문자열(shell 문자열을 만들지 않는다)
    assert all(isinstance(a, str) for a in cmd)


def test_compose_env_ports():
    env = stack.compose_env(stack.E2E["ports"], base={"PATH": "/bin", "MQTT_HOST_PORT": "1"})
    assert env == {"PATH": "/bin", "MQTT_HOST_PORT": "21883", "FSIM_HOST_PORT": "28000", "FOPS_HOST_PORT": "28080"}
    env = stack.compose_env(stack.DEMO["ports"], base={})
    assert env == {"MQTT_HOST_PORT": "1883", "FSIM_HOST_PORT": "8000", "FOPS_HOST_PORT": "8080"}
    assert stack.DEMO["project"] == "smart-factory" and stack.E2E["project"] == "sf-e2e"


def test_port_in_use_detected():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    try:
        assert stack.port_in_use(port)
        assert stack.busy_ports([port]) == [port]
    finally:
        s.close()
    # 닫은 뒤에는 연결이 거부된다
    assert not stack.port_in_use(port)
    assert stack.busy_ports([port]) == []


# ---------------------------------------------------------------- fetch·build·demo (INT-3B)

REV = "a" * 40
HELPER = ["git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential"]


class FakeGit:
    """git 명령을 기록하고, clone이면 대상 폴더에 files를 만든다. merge_base는 --is-ancestor의 종료 코드."""

    def __init__(self, files=("Dockerfile",), head=REV, merge_base=0):
        self.calls = []
        self.files = files
        self.head = head
        self.merge_base = merge_base

    def __call__(self, args, cwd=None, env=None, capture=True, timeout=None):
        self.calls.append(list(args))
        rc, out = 0, ""
        if "clone" in args:
            dest = Path(args[-1])
            dest.mkdir(parents=True)
            for f in self.files:
                (dest / f).parent.mkdir(parents=True, exist_ok=True)
                (dest / f).write_text("x")
        elif "rev-parse" in args:
            out = self.head + "\n"
        elif "merge-base" in args:
            rc = self.merge_base
        return subprocess.CompletedProcess(args, rc, out, "")


def test_fetch_commands(tmp_path):
    run = FakeGit()
    dest = stack.fetch_component(tmp_path, "factory-simulator", "o/sim", REV, run=run)
    assert dest == tmp_path / ".work" / "src" / "factory-simulator"
    d = str(dest)
    assert run.calls == [
        HELPER + ["clone", "--quiet", "https://github.com/o/sim.git", d],
        ["git", "-C", d, "checkout", "--quiet", "--force", "--detach", REV],
        ["git", "-C", d, "clean", "-ffdxq"],
        ["git", "-C", d, "rev-parse", "HEAD"],
        ["git", "-C", d, "merge-base", "--is-ancestor", REV, "origin/main"],
    ]
    # 두 번째는 clone 대신 origin을 조합의 repository로 맞추고 fetch(같은 credential helper 인자)
    run.calls.clear()
    stack.fetch_component(tmp_path, "factory-simulator", "o/sim2", REV, run=run)
    assert run.calls[0] == ["git", "-C", d, "remote", "set-url", "origin", "https://github.com/o/sim2.git"]
    assert run.calls[1] == HELPER + ["-C", d, "fetch", "--quiet", "origin"]
    assert run.calls[2:] == [
        ["git", "-C", d, "checkout", "--quiet", "--force", "--detach", REV],
        ["git", "-C", d, "clean", "-ffdxq"],
        ["git", "-C", d, "rev-parse", "HEAD"],
        ["git", "-C", d, "merge-base", "--is-ancestor", REV, "origin/main"],
    ]
    # 네트워크를 쓰는 명령만 credential helper를 붙인다
    assert all(c[:5] == HELPER for c in run.calls if "clone" in c or "fetch" in c)
    assert not any(c[:5] == HELPER for c in run.calls if "clone" not in c and "fetch" not in c)
    # 조합 전체 fetch는 composition.env 네 줄을 쓴다
    comp = {"shared_contract": {"repository": "o/shared", "revision": "b" * 40},
            "components": [{"name": n, "repository": r, "revision": REV} for n, r, _ in composition.COMPONENTS]}
    env = stack.fetch(tmp_path, comp, run=FakeGit(files=("Dockerfile", "db/schema.sql")))
    assert env == tmp_path / ".work" / "composition.env"
    assert env.read_text().splitlines() == ["%s=%s" % (v, REV) for _, _, v in composition.COMPONENTS]


def test_fetch_rejects_revision_not_on_main(tmp_path):
    with pytest.raises(stack.StackError, match="not on origin/main"):
        stack.fetch_component(tmp_path, "factory-simulator", "o/sim", REV, run=FakeGit(merge_base=1))
    # merge-base 오류(예: 알 수 없는 commit)도 실패
    with pytest.raises(stack.StackError, match="merge-base"):
        stack.fetch_component(tmp_path, "vision-inspection", "o/vis", REV, run=FakeGit(merge_base=128))
    # checkout 뒤 HEAD가 다르면 실패
    with pytest.raises(stack.StackError, match="HEAD"):
        stack.fetch_component(tmp_path, "predictive-maintenance", "o/pdm", REV, run=FakeGit(head="c" * 40))


def test_fetch_requires_dockerfile_and_schema(tmp_path):
    with pytest.raises(stack.StackError, match="Dockerfile"):
        stack.fetch_component(tmp_path, "factory-simulator", "o/sim", REV, run=FakeGit(files=()))
    with pytest.raises(stack.StackError, match="db/schema.sql"):
        stack.fetch_component(tmp_path, "factory-operations", "o/ops", REV, run=FakeGit(files=("Dockerfile",)))
    dest = stack.fetch_component(tmp_path / "ok", "factory-operations", "o/ops", REV,
                                 run=FakeGit(files=("Dockerfile", "db/schema.sql")))
    assert (dest / "db" / "schema.sql").is_file()
    # clone 실패는 StackError(명령 오류 메시지 포함)
    def failing(args, **kw):
        return subprocess.CompletedProcess(args, 128, "", "fatal: repository not found")
    with pytest.raises(stack.StackError, match="repository not found"):
        stack.fetch_component(tmp_path / "x", "factory-simulator", "o/sim", REV, run=failing)


class FakeRun:
    def __init__(self, out=""):
        self.calls = []
        self.out = out

    def __call__(self, args, cwd=None, env=None, capture=True, timeout=None):
        self.calls.append({"args": list(args), "env": env, "capture": capture})
        return subprocess.CompletedProcess(args, 0, self.out, "")


def test_build_command(tmp_path):
    base = ["docker", "compose", "--project-directory", str(tmp_path), "-f", str(tmp_path / "compose.yaml"),
            "-p", "smart-factory", "--env-file", str(tmp_path / ".work" / "composition.env")]
    run = FakeRun()
    stack.build(tmp_path, "smart-factory", stack.DEMO["ports"], run=run)
    assert run.calls[0]["args"] == base + ["build"]
    assert run.calls[0]["env"]["FOPS_HOST_PORT"] == "8080"
    assert run.calls[0]["capture"] is False  # 빌드 진행을 그대로 보여 준다
    stack.up(tmp_path, "smart-factory", stack.DEMO["ports"], run=run)
    assert run.calls[1]["args"] == base + ["up", "-d", "--wait", "--wait-timeout", "180"]
    # composition.env가 없으면 down은 자리표시 파일로 해석한다(볼륨까지 지운다)
    stack.down(tmp_path, "smart-factory", stack.DEMO["ports"], run=run)
    placeholder = tmp_path / ".work" / "composition.placeholder.env"
    assert run.calls[2]["args"] == base[:-1] + [str(placeholder), "down", "-v"]
    assert placeholder.read_text().splitlines() == ["%s=%s" % (v, "0" * 40) for _, _, v in composition.COMPONENTS]
    (tmp_path / ".work" / "composition.env").write_text("x\n")
    stack.down(tmp_path, "sf-e2e", stack.E2E["ports"], run=run)
    assert run.calls[3]["args"][-3:] == [str(tmp_path / ".work" / "composition.env"), "down", "-v"]
    assert run.calls[3]["env"]["MQTT_HOST_PORT"] == "21883"
    # 실패하면 StackError
    def failing(args, **kw):
        return subprocess.CompletedProcess(args, 1, "", "no space left on device")
    with pytest.raises(stack.StackError, match="build"):
        stack.build(tmp_path, "sf-e2e", stack.E2E["ports"], run=failing)


def test_demo_watch_command(tmp_path):
    assert stack.demo_watch_args(tmp_path) == [
        "docker", "compose", "--project-directory", str(tmp_path), "-f", str(tmp_path / "compose.yaml"),
        "-p", "smart-factory", "--env-file", str(tmp_path / ".work" / "composition.env"),
        "exec", "-T", "mosquitto", "mosquitto_sub", "-v",
        "-t", "factory/line/status", "-t", "factory/alarm/event", "-t", "factory/control/conveyor",
    ]


def test_ps_images_stats_parsing(tmp_path):
    lines = "\n".join(json.dumps(c) for c in [
        {"ID": "0123456789abcdef", "Name": "sf-e2e-db-1", "Image": "timescale/timescaledb:2.30.1-pg17", "Service": "db"},
        {"ID": "fedcba9876543210", "Name": "sf-e2e-factory-simulator-1", "Image": "factory-simulator:" + REV,
         "Service": "factory-simulator"},
    ])
    run = FakeRun(lines)
    containers = stack.ps(tmp_path, "sf-e2e", stack.E2E["ports"], run=run)
    assert [c["Service"] for c in containers] == ["db", "factory-simulator"]
    assert run.calls[0]["args"][-3:] == ["ps", "--format", "json"]
    assert stack.parse_json_lines('[{"a": 1}]') == [{"a": 1}] and stack.parse_json_lines("") == []

    images = stack.container_images(containers[1:], run=FakeRun("sha256:" + "d" * 64 + "\n"))
    assert images == {"factory-simulator": {"image": "factory-simulator:" + REV, "id": "sha256:" + "d" * 64}}

    stats_out = "\n".join(json.dumps(r) for r in [
        {"ID": "0123456789ab", "Name": "sf-e2e-db-1", "CPUPerc": "1.50%", "MemUsage": "87.2MiB / 3.828GiB"},
        {"ID": "fedcba987654", "Name": "sf-e2e-factory-simulator-1", "CPUPerc": "12.00%", "MemUsage": "1.5GiB / 3.828GiB"},
    ])
    stats = stack.docker_stats(containers, run=FakeRun(stats_out))
    assert stats == {"db": {"cpu_percent": 1.5, "mem_bytes": round(87.2 * 1024 ** 2)},
                     "factory-simulator": {"cpu_percent": 12.0, "mem_bytes": round(1.5 * 1024 ** 3)}}
    assert stack.parse_size("10kB") == 10000 and stack.parse_size("??") is None

    digests = FakeRun('["eclipse-mosquitto@sha256:' + "e" * 64 + '"]')
    infra = stack.infra_digests(run=digests)
    assert infra["mosquitto"] == "eclipse-mosquitto@sha256:" + "e" * 64
    assert digests.calls[0]["args"] == ["docker", "image", "inspect", "--format", "{{json .RepoDigests}}",
                                        "eclipse-mosquitto:2.1.2-alpine"]


def test_save_logs(tmp_path):
    run = FakeRun("line1\n")
    paths = stack.save_logs(tmp_path, "sf-e2e", stack.E2E["ports"], ["db", "mosquitto"], tmp_path / "runs", run=run)
    assert [p.name for p in paths] == ["db.log", "mosquitto.log"]
    assert (tmp_path / "runs" / "db.log").read_text() == "line1\n"
    assert run.calls[0]["args"][-4:] == ["logs", "--no-color", "--timestamps", "db"]


def test_wait_readyz_polls_until_200():
    from sf_integration import probes
    t = [0.0]
    statuses = iter([503, 503, 200])
    seen = []

    def fake_get(base, clock=None, **kw):
        seen.append(base)
        return probes.HttpResult("GET", base + "/readyz", next(statuses), "", None, t[0], t[0])

    def sleep(s):
        t[0] += s

    orig = probes.get_readyz
    probes.get_readyz = fake_get
    try:
        res = probes.wait_readyz("http://x", clock=lambda: t[0], sleep=sleep)
        assert res.status == 200 and len(seen) == 3 and t[0] == 1.0
        statuses = iter([503] * 1000)
        t[0] = 0.0
        res = probes.wait_readyz("http://x", timeout=2.0, clock=lambda: t[0], sleep=sleep)
        assert res.status == 503 and t[0] == 2.0
    finally:
        probes.get_readyz = orig


def test_demo_up_sequence(tmp_path, monkeypatch, capsys):
    from sf_integration import __main__ as cli, probes
    monkeypatch.chdir(tmp_path)
    shared = {"repository": "o/shared", "contract_ref": "b" * 40}
    (tmp_path / "SHARED_CONFIG.json").write_text(json.dumps(shared))
    comp = {"shared_contract": {"repository": "o/shared", "revision": "b" * 40},
            "components": [{"name": n, "repository": r, "revision": REV} for n, r, _ in composition.COMPONENTS]}
    (tmp_path / "c.json").write_text(json.dumps(comp))
    git = FakeGit(files=("Dockerfile", "db/schema.sql"))

    def run(args, **kw):
        if args[0] == "git":
            return git(args, **kw)
        git.calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, "", "")

    ready = probes.HttpResult("GET", "u", 200, "{}", {}, 0, 0)
    urls = []
    rc = cli.cmd_demo_up(cli.build_parser().parse_args(["demo-up", "--composition", "c.json"]), run=run,
                         wait_readyz=lambda base: urls.append(base) or ready)
    assert rc == 0
    compose = [c for c in git.calls if c[:2] == ["docker", "compose"]]
    assert [c[c.index("-p") + 1] for c in compose] == ["smart-factory", "smart-factory"]
    assert compose[0][-1] == "build" and compose[1][-5:] == ["up", "-d", "--wait", "--wait-timeout", "180"]
    assert urls == ["http://127.0.0.1:8080"]
    out = capsys.readouterr().out
    assert "http://localhost:8000" in out and "http://localhost:8080" in out
    # /readyz가 200이 아니면 실패(1), 잘못된 조합은 준비 오류(2)
    bad = probes.HttpResult("GET", "u", 503, "not ready", None, 0, 0)
    assert cli.cmd_demo_up(cli.build_parser().parse_args(["demo-up", "--composition", "c.json"]), run=run,
                           wait_readyz=lambda base: bad) == 1
    comp["components"][0]["revision"] = "abc"
    (tmp_path / "c.json").write_text(json.dumps(comp))
    assert cli.cmd_demo_up(cli.build_parser().parse_args(["demo-up", "--composition", "c.json"]), run=run) == 2


def test_wait_ports_bindable():
    t = [0.0]
    free_after = {1: 0.0, 2: 3.0}
    left = stack.wait_ports_bindable([1, 2], timeout=10, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s),
                                     bindable=lambda p: t[0] >= free_after[p])
    assert left == [] and t[0] == 3.0
    t[0] = 0.0
    left = stack.wait_ports_bindable([1, 2], timeout=2, clock=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s),
                                     bindable=lambda p: p == 1)
    assert left == [2] and t[0] == 2.0
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    try:
        assert not stack.port_bindable(port)
    finally:
        s.close()
    assert stack.port_bindable(port)
