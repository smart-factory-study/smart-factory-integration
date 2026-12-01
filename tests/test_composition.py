import copy
import json

import pytest

from sf_integration import composition as cm

CONTRACT = "cb6dc3cc6900e9f129b2a06688c5e5e5f75fd0b8"
SHARED_REPO = "smart-factory-study/smart-factory-shared-repository"
SHARED_CONFIG = {
    "repository": SHARED_REPO,
    "component": "integration",
    "contract_ref": CONTRACT,
    "process_ref": "6bcd2aad8e374a7e96f816051585a49cb5e30f86",
}
REVS = ["1" * 40, "2" * 40, "3" * 40, "4" * 40]


def valid():
    return {
        "shared_contract": {"repository": SHARED_REPO, "revision": CONTRACT},
        "components": [
            {"name": "factory-simulator", "repository": "smart-factory-study/smart-factory-simulator", "revision": REVS[0]},
            {"name": "predictive-maintenance", "repository": "smart-factory-study/smart-factory-pdm", "revision": REVS[1]},
            {"name": "vision-inspection", "repository": "smart-factory-study/smart-factory-vision-inspection", "revision": REVS[2]},
            {"name": "factory-operations", "repository": "smart-factory-study/smart-factory-operations", "revision": REVS[3]},
        ],
    }


def test_valid_composition_passes(tmp_path):
    assert cm.validate(valid(), SHARED_CONFIG) == []
    # 도구가 쓴 파일을 다시 읽어도 같고 형식(2칸, 키 순서, 끝 줄바꿈 하나)을 지킨다
    path = cm.write(valid(), tmp_path / "c.json")
    text = path.read_text(encoding="utf-8")
    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert text.startswith('{\n  "shared_contract": {\n    "repository": ')
    assert list(json.loads(text)) == ["shared_contract", "components"]
    assert cm.load(path) == valid()
    assert cm.validate(cm.load(path), SHARED_CONFIG) == []


def _mutate(fn):
    c = copy.deepcopy(valid())
    fn(c)
    return c


def _swap_order(c):
    c["components"][0], c["components"][1] = c["components"][1], c["components"][0]


def _drop_one(c):
    del c["components"][3]


def _wrong_repo(c):
    c["components"][1]["repository"] = "smart-factory-study/smart-factory-predictive-maintenance"


def _short_sha(c):
    c["components"][2]["revision"] = "3333333"


def _upper_sha(c):
    c["components"][2]["revision"] = "A" * 40


def _digest(c):
    c["components"][0]["revision"] = "sha256:" + "a" * 64


def _contract_mismatch(c):
    c["shared_contract"]["revision"] = "d0c997c97129141d9853a42ce6e0d1f8f7309ae9"


def _contract_repo_mismatch(c):
    c["shared_contract"]["repository"] = "someone/else"


def _infra(c):
    c["components"].append({"name": "mosquitto", "repository": "eclipse-mosquitto", "revision": "5" * 40})


def _extra_key(c):
    c["components"][0]["image"] = "factory-simulator:latest"


@pytest.mark.parametrize(
    "mutate, rule, fragment",
    [
        (_swap_order, "R-1", "in this order"),
        (_drop_one, "R-1", "in this order"),
        (_wrong_repo, "R-1", "repository must be smart-factory-study/smart-factory-pdm"),
        (_short_sha, "R-2", "not a full 40-hex commit SHA"),
        (_upper_sha, "R-2", "not a full 40-hex commit SHA"),
        (_digest, "R-2", "image digest"),
        (_contract_mismatch, "R-3", "contract_ref"),
        (_contract_repo_mismatch, "R-3", "repository"),
        (_infra, "R-4", "Infra image"),
        (_extra_key, "FORMAT", "name, repository, revision"),
    ],
)
def test_rule_violations_fail(mutate, rule, fragment):
    reasons = cm.validate(_mutate(mutate), SHARED_CONFIG)
    assert reasons, "violation was accepted"
    hits = [r for r in reasons if r.startswith(rule + ":") and fragment in r]
    assert hits, reasons


def test_top_level_format_fails():
    assert cm.validate({"components": [], "shared_contract": {}}, SHARED_CONFIG)[0].startswith("FORMAT:")
    assert cm.validate([], SHARED_CONFIG)[0].startswith("FORMAT:")
    c = valid()
    c["extra"] = 1
    assert cm.validate(c, SHARED_CONFIG)[0].startswith("FORMAT:")


def test_composition_env_lines(tmp_path):
    assert cm.env_lines(valid()) == [
        "FACTORY_SIMULATOR_REV=" + REVS[0],
        "PREDICTIVE_MAINTENANCE_REV=" + REVS[1],
        "VISION_INSPECTION_REV=" + REVS[2],
        "FACTORY_OPERATIONS_REV=" + REVS[3],
    ]
    path = cm.write_env(valid(), tmp_path / "sub" / "composition.env")
    assert path.read_text(encoding="utf-8").splitlines() == cm.env_lines(valid())
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_candidate_from_injected_gh(tmp_path, monkeypatch):
    calls = []
    answers = {
        "repos/smart-factory-study/smart-factory-simulator/commits/main": REVS[0],
        "repos/smart-factory-study/smart-factory-pdm/commits/main": REVS[1],
        "repos/smart-factory-study/smart-factory-vision-inspection/commits/main": REVS[2],
        "repos/smart-factory-study/smart-factory-operations/commits/main": REVS[3],
    }

    def fake_run(args):
        assert isinstance(args, list) and all(isinstance(a, str) for a in args)
        calls.append(args)
        return answers[args[2]] + "\n"

    comp = cm.candidate(SHARED_CONFIG, run=fake_run)
    assert calls == [["gh", "api", k, "--jq", ".sha"] for k in answers]
    assert comp == valid()
    assert cm.validate(comp, SHARED_CONFIG) == []

    # 명령 진입점도 같은 형식의 파일을 쓴다
    from sf_integration import __main__ as entry

    (tmp_path / "SHARED_CONFIG.json").write_text(json.dumps(SHARED_CONFIG), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    out = tmp_path / ".work" / "composition.candidate.json"
    args = entry.build_parser().parse_args(["candidate"])
    assert entry.cmd_candidate(args, run=fake_run) == 0
    assert out.read_text(encoding="utf-8") == cm.dumps(valid())


def test_candidate_errors_are_prep_errors(tmp_path, monkeypatch):
    with pytest.raises(cm.CompositionError):
        cm.candidate(SHARED_CONFIG, run=lambda args: "abc1234\n")
    with pytest.raises(cm.CompositionError):
        cm.candidate(dict(SHARED_CONFIG, contract_ref=None), run=lambda args: REVS[0])

    def failing(args):
        raise cm.CompositionError("gh failed")

    from sf_integration import __main__ as entry

    (tmp_path / "SHARED_CONFIG.json").write_text(json.dumps(SHARED_CONFIG), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    args = entry.build_parser().parse_args(["candidate", "--out", "x.json"])
    assert entry.cmd_candidate(args, run=failing) == 2
    assert not (tmp_path / "x.json").exists()
    assert entry.main(["no-such-command"]) == 2
