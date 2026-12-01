"""결과 파일, VALIDATION 절, record (docs/spec/03-harness.md 7절, 02-composition.md 5절, 06-verification.md 2절)."""

import json
import subprocess
from dataclasses import asdict

import pytest

from sf_integration import __main__ as cli
from sf_integration import composition, report, static
from sf_integration.contract import CONTRACT_REF
from sf_integration.report import Check

COMP = {
    "shared_contract": {"repository": "smart-factory-study/smart-factory-shared-repository", "revision": CONTRACT_REF},
    "components": [
        {"name": name, "repository": repo, "revision": ch * 40}
        for (name, repo, _), ch in zip(composition.COMPONENTS, "abcd")
    ],
}


def test_check_fields():
    c = Check("R-1", "fetch and build", True)
    assert asdict(c) == {"id": "R-1", "name": "fetch and build", "passed": True, "detail": "", "measured": {}}
    a, b = Check("K-01", "topic", False, "x"), Check("K-02", "json", False, "y")
    a.measured["n"] = 1
    assert b.measured == {}


def result(**over):
    checks = [Check("R-1", "fetch and build", True), Check("K-01", "topic names", True), Check("K-02", "json", True),
              Check("E1.1", "sensor", True), Check("P-1", "pdm", True)]
    args = dict(
        run_id="20261001T120000Z", mode="full", started_at="2026-10-01T12:00:00.000Z", finished_at="2026-10-01T12:09:30.000Z",
        integration_commit="0" * 40, integration_dirty=False, contract_ref=CONTRACT_REF, composition=COMP,
        environment={"host": "Apple M1, 8589934592 bytes", "os": "Darwin 25.5.0", "python": "3.12.13", "docker": "28.3.0",
                     "compose": "v2.38.1-desktop.1", "docker_ncpu": 8, "docker_mem_bytes": 4109803520, "stats": {}},
        images={}, infra={"mosquitto": "eclipse-mosquitto@sha256:" + "1" * 64, "db": "timescale/timescaledb@sha256:" + "2" * 64},
        build_seconds=12.5, phases=[{"name": "A", "start_wall": "x", "end_wall": "y", "fault_levels": [0]}], checks=checks,
        metrics={"P-1": {"report": {"count": 640, "max_ms": 41.2}}, "P-2": {"binary": {"f1": 1.0}},
                 "P-3": {"max_d_s": 3.712, "r_max_s": 0.041},
                 "P-4": {"pdm_integration": {"count": 599, "p50_ms": 12.1, "p95_ms": 20.4, "max_ms": 33.0},
                         "vision": {"count": 170, "p50_ms": 30.0, "p95_ms": 55.5, "max_ms": 80.1},
                         "interlock_critical_to_stop": {"count": 1, "p50_ms": 15.0, "p95_ms": 15.0, "max_ms": 15.0},
                         "interlock_stop_to_stopped": {"count": 1, "p50_ms": 9.0, "p95_ms": 9.0, "max_ms": 9.0}}},
        warnings=[], aborted=None)
    args.update(over)
    return report.build_result(**args)


def test_result_pass_rule(tmp_path):
    r = result()
    assert r["result"] == "pass"
    assert list(r)[:3] == ["schema_version", "run_id", "mode"] and list(r)[-1] == "result"
    assert r["checks"][0] == {"id": "R-1", "name": "fetch and build", "passed": True, "detail": "", "measured": {}}
    failed = [Check("K-01", "topic names", True), Check("K-02", "json", False, "bad")]
    assert result(checks=failed)["result"] == "fail"
    assert result(aborted="KeyboardInterrupt")["result"] == "fail"
    assert result(checks=[])["result"] == "fail"
    assert report.result_of([{"passed": True}], None) == "pass"
    # 파일: 2칸 들여쓰기, inf는 문자열(JSON에 없는 값), 다시 읽힌다
    r = result(metrics={"P-3": {"max_d_s": float("inf")}})
    path = report.write_result(tmp_path / "runs" / "x" / "result.json", r)
    text = path.read_text(encoding="utf-8")
    assert text.startswith('{\n  "schema_version": 1,') and text.endswith("}\n")
    assert json.loads(text)["metrics"]["P-3"]["max_d_s"] == "inf"
    lines = report.summary_lines(result(checks=failed))
    assert lines[0] == "run 20261001T120000Z (full): fail" and "FAIL K-02 json: bad" in lines[2]


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                           "-c", "commit.gpgsign=false"] + list(args), check=True, capture_output=True, text=True).stdout.strip()


def test_integration_state(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "Makefile").write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    head, dirty = report.integration_state(tmp_path)
    assert len(head) == 40 and dirty is False
    (tmp_path / "COMPOSITION.json").write_text("{}\n")
    (tmp_path / "VALIDATION.md").write_text("# x\n")
    (tmp_path / "validation").mkdir()
    (tmp_path / "validation" / "a.json").write_text("{}\n")
    assert report.integration_state(tmp_path)[1] is False
    (tmp_path / "notes.txt").write_text("untracked\n")
    assert report.integration_state(tmp_path)[1] is True
    (tmp_path / "notes.txt").unlink()
    (tmp_path / "Makefile").write_text("changed\n")
    assert report.integration_state(tmp_path)[1] is True


def test_validation_section():
    section = report.render_section(result())
    lines = section.splitlines()
    assert lines[0] == "## 20261001T120000Z — pass"
    assert ("- 검증 조합: `COMPOSITION.json`(이 절과 같은 commit). Shared `%s`, factory-simulator `aaaaaaa`, "
            "predictive-maintenance `bbbbbbb`, vision-inspection `ccccccc`, factory-operations `ddddddd`" % CONTRACT_REF[:7]) in lines
    assert "- 결과 파일: `validation/20261001T120000Z.json`" in lines
    assert ("- 환경: Apple M1, 8589934592 bytes, Docker 28.3.0 / Compose v2.38.1-desktop.1, Docker VM 8 CPU·3.8 GiB. "
            "Infra: `eclipse-mosquitto:2.1.2-alpine@sha256:%s`, `timescale/timescaledb:2.30.1-pg17@sha256:%s`"
            % ("1" * 64, "2" * 64)) in lines
    assert ("- 실행 명령: `make e2e` (2026-10-01T12:00:00.000Z ~ 2026-10-01T12:09:30.000Z, 로그 "
            "`.work/runs/20261001T120000Z/`는 commit하지 않음)") in lines
    assert ("- 결과: 계약 K 2/2, E2E-1·2·3 통과, P-1 최댓값 41.2 ms(640개), P-2 F1 1.0, P-3 최댓값 3.712초(r_max 0.041초)") in lines
    assert ("- P-4 참고(판정 없음, p50/p95/max ms): PdM 통합 지연 12.1/20.4/33.0, Vision 지연 30.0/55.5/80.1, "
            "Interlock 지연 CRITICAL→STOP 15.0/15.0/15.0·STOP→STOPPED 9.0/9.0/9.0(`06-verification.md` 3.4절)") in lines
    # 자리표시는 연관 Shared Issue, 실패 시 복구 두 개만 → make static S-5가 채울 때까지 실패시킨다
    assert static.PLACEHOLDER_RE.findall(section) == [report.PLACEHOLDER_ISSUES, report.PLACEHOLDER_RECOVERY]
    assert static.first_section(report.insert_section(None, section)) == section
    # 삽입: 제목·설명 아래, 기존 절보다 위
    new = report.insert_section(None, section)
    assert new.startswith("# 검증 기록\n\n") and static.PLACEHOLDER_RE.findall(new.split("## ")[0]) == []
    older = report.render_section(result(run_id="20260930T100000Z"))
    both = report.insert_section(report.insert_section(None, older), section)
    assert both.index("## 20261001T120000Z") < both.index("## 20260930T100000Z")
    assert report.insert_section("# 검증 기록\n\n설명\n", section) == "# 검증 기록\n\n설명\n\n" + section


def repo(tmp_path):
    """임시 git 저장소: 판정 파일과 COMPOSITION.json을 commit하고 (root, commit)."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src" / "tool.py").write_text("x = 1\n")
    (root / "Makefile").write_text("test:\n")
    composition.write(COMP, root / "COMPOSITION.json")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root, git(root, "rev-parse", "HEAD")


def write(tmp_path, r):
    path = tmp_path / "result.json"
    report.write_result(path, r)
    return path


def test_record_rejects(tmp_path):
    root, head = repo(tmp_path)
    cases = {
        "mode": result(integration_commit=head, mode="functional"),
        "integration_dirty": result(integration_commit=head, integration_dirty=True),
        "composition": result(integration_commit=head, composition=dict(COMP, components=COMP["components"][::-1])),
        "result": result(integration_commit=head, checks=[Check("K-01", "topic", False)]),
        "contract_ref": result(integration_commit=head, contract_ref="f" * 40),
        "run_id": result(integration_commit=head, run_id="../evil"),
    }
    for word, r in cases.items():
        ok, reasons = report.record(root, write(tmp_path, r))
        assert not ok and any(word in x for x in reasons), (word, reasons)
    # integration_commit 이후 판정 파일이 바뀜(commit, 작업 트리)
    (root / "src" / "tool.py").write_text("x = 2\n")
    ok, reasons = report.record(root, write(tmp_path, result(integration_commit=head)))
    assert not ok and any("uncommitted" in x for x in reasons)
    git(root, "commit", "-q", "-am", "change tool")
    ok, reasons = report.record(root, write(tmp_path, result(integration_commit=head)))
    assert not ok and any("changed since" in x for x in reasons)
    # COMPOSITION.json 없음, 읽을 수 없는 입력
    (root / "COMPOSITION.json").unlink()
    assert not report.record(root, write(tmp_path, result(integration_commit=git(root, "rev-parse", "HEAD"))))[0]
    assert not report.record(root, tmp_path / "missing.json")[0]
    # 거부하면 아무것도 쓰지 않는다
    assert not (root / "validation").exists() and not (root / "VALIDATION.md").exists()


def test_record_writes_files(tmp_path, monkeypatch, capsys):
    root, head = repo(tmp_path)
    path = write(tmp_path, result(integration_commit=head))
    ok, written = report.record(root, path)
    assert ok, written
    out = root / "validation" / "20261001T120000Z.json"
    assert out.read_bytes() == path.read_bytes()
    text = (root / "VALIDATION.md").read_text(encoding="utf-8")
    assert text.startswith("# 검증 기록\n\n") and "## 20261001T120000Z — pass" in text
    # 기록 파일만 바뀐 작업 트리는 판정 파일 변경이 아니다. 같은 run_id는 다시 쓰지 않는다
    ok, reasons = report.record(root, path)
    assert not ok and any("already exists" in x for x in reasons)
    # 두 번째 결과는 위에 들어간다, CLI 종료 코드
    path2 = tmp_path / "second.json"
    report.write_result(path2, result(integration_commit=head, run_id="20261002T080000Z"))
    monkeypatch.chdir(root)
    assert cli.main(["record", str(path2)]) == cli.EXIT_OK
    assert "wrote" in capsys.readouterr().out
    text = (root / "VALIDATION.md").read_text(encoding="utf-8")
    assert text.index("## 20261002T080000Z") < text.index("## 20261001T120000Z")
    assert cli.main(["record", str(path2)]) == cli.EXIT_FAIL
    assert "already exists" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["functional"])
def test_record_cli_rejects_functional(tmp_path, monkeypatch, capsys, mode):
    root, head = repo(tmp_path)
    path = write(tmp_path, result(integration_commit=head, mode=mode))
    monkeypatch.chdir(root)
    assert cli.main(["record", str(path)]) == cli.EXIT_FAIL
    assert "mode" in capsys.readouterr().err
