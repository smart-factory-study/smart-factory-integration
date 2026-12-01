import copy
import json
import subprocess

from sf_integration import static
from sf_integration.contract import CONTRACT_REF

SHARED_REPO = "smart-factory-study/smart-factory-shared-repository"
REVS = ["1" * 40, "2" * 40, "3" * 40, "4" * 40]
INTEGRATION_COMMIT = "a" * 40


def image_vol(read_only):
    v = {"type": "volume", "source": "image-storage", "target": "/data", "volume": {}}
    if read_only:
        v["read_only"] = True
    return v


def port(p):
    return {"mode": "ingress", "host_ip": "127.0.0.1", "target": p, "published": str(p), "protocol": "tcp"}


# `docker compose config --format json`의 모양을 본뜬 합성 구성 (compose.yaml과 같은 내용).
CONFIG = {
    "name": "smart-factory",
    "services": {
        "mosquitto": {
            "image": "eclipse-mosquitto:2.1.2-alpine",
            "ports": [port(1883)],
            "volumes": [{"type": "bind", "source": "/r/docker/mosquitto.conf", "target": "/mosquitto/config/mosquitto.conf", "read_only": True}],
        },
        "db": {
            "environment": {"POSTGRES_DB": "factory", "POSTGRES_PASSWORD": "factory", "POSTGRES_USER": "factory"},
            "volumes": [{"type": "bind", "source": "/r/.work/src/factory-operations/db/schema.sql",
                         "target": "/docker-entrypoint-initdb.d/100_factory_operations.sql", "read_only": True}],
        },
        "factory-simulator": {
            "environment": {"IMAGE_ROOT": "/data", "MQTT_URL": "mqtt://mosquitto:1883"},
            "ports": [port(8000)],
            "volumes": [image_vol(False)],
        },
        "predictive-maintenance": {"environment": {"MQTT_URL": "mqtt://mosquitto:1883"}},
        "vision-inspection": {
            "environment": {"IMAGE_ROOT": "/data", "MQTT_URL": "mqtt://mosquitto:1883", "VISION_MODEL_PATH": "/models/best.pt",
                            "VISION_OPENVINO_PATH": "/models/best_int8_openvino_model", "YOLO_CONFIG_DIR": "/tmp/ultralytics"},
            "volumes": [image_vol(False),
                        {"type": "bind", "source": "/r/.work/models/best.pt", "target": "/models/best.pt", "read_only": True}],
        },
        "factory-operations": {
            "environment": {"DATABASE_URL": "postgresql://factory:factory@db:5432/factory", "IMAGE_ROOT": "/data",
                            "MQTT_URL": "mqtt://mosquitto:1883"},
            "ports": [port(8080)],
            "volumes": [image_vol(True)],
        },
    },
    "volumes": {"image-storage": {"name": "smart-factory_image-storage"}},
}


class FakeRun:
    """docker·git 호출을 기록하고 정해진 결과를 돌려준다."""

    def __init__(self, config=CONFIG, diff_rc=0, status_out=""):
        self.config, self.diff_rc, self.status_out, self.calls = config, diff_rc, status_out, []

    def __call__(self, args, cwd=None):
        self.calls.append(list(args))
        if args[:2] == ["docker", "compose"]:
            return subprocess.CompletedProcess(args, 0, json.dumps(self.config), "")
        if args[:3] == ["git", "diff", "--quiet"]:
            return subprocess.CompletedProcess(args, self.diff_rc, "", "")
        if args[:3] == ["git", "status", "--porcelain"]:
            return subprocess.CompletedProcess(args, 0, self.status_out, "")
        raise AssertionError(args)


def make_root(tmp_path, contract_ref=CONTRACT_REF):
    (tmp_path / "SHARED_CONFIG.json").write_text(json.dumps({
        "repository": SHARED_REPO, "component": "integration",
        "contract_ref": contract_ref, "process_ref": "6bcd2aad8e374a7e96f816051585a49cb5e30f86",
    }))
    return tmp_path


def by_id(checks):
    return {c.id: c for c in checks}


def test_clean_repository_passes(tmp_path):
    root = make_root(tmp_path)
    run = FakeRun()
    checks = by_id(static.check_static(root, run))
    assert [c for c in checks.values() if not c.passed] == []
    assert "not applicable" in checks["S-4"].detail and "not applicable" in checks["S-5"].detail
    compose_call = run.calls[0]
    assert compose_call[:4] == ["docker", "compose", "-f", str(root / "compose.yaml")]
    assert compose_call[-3:] == ["config", "--format", "json"]


def test_contract_ref_mismatch_fails(tmp_path):
    root = make_root(tmp_path, contract_ref="d0c997c97129141d9853a42ce6e0d1f8f7309ae9")
    s1 = by_id(static.check_static(root, FakeRun()))["S-1"]
    assert not s1.passed and "differs from contract.CONTRACT_REF" in s1.detail
    root = make_root(tmp_path, contract_ref=None)
    s1 = by_id(static.check_static(root, FakeRun()))["S-1"]
    assert not s1.passed and "not a full commit SHA" in s1.detail


def _violate(fn):
    c = copy.deepcopy(CONFIG)
    fn(c["services"])
    return c


def test_runtime_definition_violations_fail():
    assert static.runtime_definition_reasons(CONFIG) == []
    cases = {
        "operations write mount": (lambda s: s["factory-operations"]["volumes"][0].pop("read_only"),
                                   "only factory-simulator, vision-inspection may write"),
        "vision read only": (lambda s: s["vision-inspection"]["volumes"][0].update(read_only=True), "vision-inspection must mount image-storage writable"),
        "DATABASE_URL elsewhere": (lambda s: s["predictive-maintenance"]["environment"].update(DATABASE_URL="postgresql://x"),
                                   "predictive-maintenance environment variables"),
        "0.0.0.0 port": (lambda s: s["factory-simulator"]["ports"][0].update(host_ip="0.0.0.0"), "host_ip '0.0.0.0'"),
        "missing host_ip": (lambda s: s["mosquitto"]["ports"][0].pop("host_ip"), "host_ip None"),
        "bind mount": (lambda s: s["factory-operations"].update(volumes=[{"type": "bind", "source": "/tmp/images", "target": "/data", "read_only": True}]),
                       "Image Storage must be the named volume"),
        "missing service": (lambda s: s.pop("db"), "services must be exactly"),
        "simulator read only": (lambda s: s["factory-simulator"]["volumes"][0].update(read_only=True), "must mount image-storage writable"),
    }
    for label, (fn, fragment) in cases.items():
        reasons = static.runtime_definition_reasons(_violate(fn))
        assert any(fragment in r for r in reasons), (label, reasons)
    c = copy.deepcopy(CONFIG)
    c["volumes"]["image-storage"]["driver_opts"] = {"type": "none", "o": "bind", "device": "/tmp/x"}
    assert any("plain named volume" in r for r in static.runtime_definition_reasons(c))
    s3 = static.check_runtime_definition(_violate(lambda s: s["factory-operations"]["volumes"][0].pop("read_only")))
    assert s3.id == "S-3" and not s3.passed


def composition_doc():
    names = [("factory-simulator", "smart-factory-simulator"), ("predictive-maintenance", "smart-factory-pdm"),
             ("vision-inspection", "smart-factory-vision-inspection"), ("factory-operations", "smart-factory-operations")]
    return {
        "shared_contract": {"repository": SHARED_REPO, "revision": CONTRACT_REF},
        "components": [{"name": n, "repository": "smart-factory-study/" + r, "revision": rev}
                       for (n, r), rev in zip(names, REVS)],
    }


def write_record(root, run_id="20261001T010203Z", **over):
    result = {"run_id": run_id, "mode": "full", "result": "pass", "contract_ref": CONTRACT_REF,
              "integration_commit": INTEGRATION_COMMIT, "composition": composition_doc()}
    result.update(over)
    (root / "validation").mkdir(exist_ok=True)
    (root / "validation" / (run_id + ".json")).write_text(json.dumps(result))


VALIDATION_OK = "# 검증 기록\n\n설명.\n\n## 20261001T010203Z — pass\n\n- 연관 Shared Issue: 없음\n- 실패 시 복구: 없음(첫 검증 조합)\n"


def test_validation_record_checks(tmp_path):
    root = make_root(tmp_path)
    (root / "COMPOSITION.json").write_text(json.dumps(composition_doc()))
    (root / "VALIDATION.md").write_text(VALIDATION_OK)

    # 결과 파일 없음 → 실패
    checks = by_id(static.check_static(root, FakeRun()))
    assert checks["S-4"].passed
    assert not checks["S-5"].passed and "no validation/*.json" in checks["S-5"].detail

    # 맞는 결과 파일 → 통과, S-2 임시 env는 조합의 revision을 쓴다
    write_record(root)
    run = FakeRun()
    s5 = by_id(static.check_static(root, run))["S-5"]
    assert s5.passed, s5.detail
    assert ["git", "diff", "--quiet", INTEGRATION_COMMIT, "HEAD", "--"] + list(static.JUDGED_PATHS) in run.calls
    assert static.env_revisions(root) == {"FACTORY_SIMULATOR_REV": REVS[0], "PREDICTIVE_MAINTENANCE_REV": REVS[1],
                                          "VISION_INSPECTION_REV": REVS[2], "FACTORY_OPERATIONS_REV": REVS[3]}

    # 자리표시가 남아 있음 → 실패
    (root / "VALIDATION.md").write_text(VALIDATION_OK.replace("없음(첫 검증 조합)", "<직전 검증 조합의 integration commit과 run_id>"))
    s5 = by_id(static.check_static(root, FakeRun()))["S-5"]
    assert not s5.passed and "placeholders" in s5.detail

    # 첫 절이 다른 run_id → 실패
    (root / "VALIDATION.md").write_text(VALIDATION_OK.replace("## 20261001T010203Z", "## 20260930T000000Z"))
    assert not by_id(static.check_static(root, FakeRun()))["S-5"].passed
    (root / "VALIDATION.md").write_text(VALIDATION_OK)

    # integration_commit 이후 판정 파일 변경, 작업 트리 변경 → 실패
    assert not by_id(static.check_static(root, FakeRun(diff_rc=1)))["S-5"].passed
    s5 = by_id(static.check_static(root, FakeRun(status_out=" M src/sf_integration/static.py\n")))["S-5"]
    assert not s5.passed and "uncommitted" in s5.detail

    # functional·fail·다른 계약 결과만 있음 → 실패
    for over in ({"mode": "functional"}, {"result": "fail"}, {"contract_ref": "d0c997c97129141d9853a42ce6e0d1f8f7309ae9"}):
        write_record(root, **over)
        assert not by_id(static.check_static(root, FakeRun()))["S-5"].passed, over
    write_record(root)
    assert by_id(static.check_static(root, FakeRun()))["S-5"].passed

    # 조합 규칙 위반은 S-4
    bad = composition_doc()
    bad["components"][0]["revision"] = "abc1234"
    (root / "COMPOSITION.json").write_text(json.dumps(bad))
    assert not by_id(static.check_static(root, FakeRun()))["S-4"].passed


def test_compose_failure_reported(tmp_path):
    root = make_root(tmp_path)

    def failing(args, cwd=None):
        return subprocess.CompletedProcess(args, 1, "", "required variable missing")

    checks = by_id(static.check_static(root, failing))
    assert not checks["S-2"].passed and "required variable missing" in checks["S-2"].detail
    assert not checks["S-3"].passed


def test_check_static_command_exit_codes(tmp_path, monkeypatch, capsys):
    from sf_integration import __main__ as entry

    root = make_root(tmp_path)
    monkeypatch.chdir(root)
    args = entry.build_parser().parse_args(["check-static"])
    assert entry.cmd_check_static(args, run=FakeRun()) == 0
    bad = copy.deepcopy(CONFIG)
    bad["services"]["db"]["ports"] = [dict(port(5432), host_ip="0.0.0.0")]
    assert entry.cmd_check_static(args, run=FakeRun(config=bad)) == 1
    out = capsys.readouterr().out
    assert "S-3 FAIL" in out and "S-1 pass" in out
