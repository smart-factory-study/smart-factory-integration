"""공용 fixture 로더와 Shared 예시 fixture 생성 함수 (docs/spec/04-contract.md 8절).

tests/fixtures/shared/*.json은 Shared f33817571b377dfeeb843d5d5dc49f5f4a55b3ea docs/INTERFACES.md의
예시 Payload다. 여섯 개는 원문 그대로이고, Sensor Vibration과 PdM Spectrum은 원문 배열에 설명 문자열
("… 1000개", "… 501개")이 있어 그대로 쓸 수 없으므로 원문의 스칼라 필드와 원문의 첫 두 원소 뒤에
seed 고정 난수(random.Random, 소수 4자리, Spectrum은 0 이상)를 이어 붙인 배열로 만든다.
길이는 Sensor 1000, Spectrum `floor(500 / freq_step_hz) + 1` = 501.

tests/fixtures/shared/reject/*.json은 Shared가 "거부해야 할 예"로 적은 Payload다. PdM Result는 원문
그대로, PdM Spectrum·Alarm Event는 문장으로 적힌 예를 위 정상 예시에 적용해 만든다.

파일은 write_shared_fixtures(dir)로 다시 만들 수 있고, test_contract.py::test_fixtures_match_generator가
저장된 파일과 생성 결과가 같은지 확인한다. 다시 만들 때:
    PYTHONPATH=src .venv/bin/python -c 'import sys; sys.path.insert(0, "tests"); import conftest; conftest.write_shared_fixtures()'
"""

import json
import random
from pathlib import Path

import pytest

from sf_integration.observer import Msg

FIXTURES = Path(__file__).parent / "fixtures"
SHARED_DIR = FIXTURES / "shared"

SHARED_NAMES = (
    "sensor_vibration", "product_created", "pdm_result", "pdm_spectrum",
    "vision_result", "alarm_event", "conveyor_control", "line_status",
)

TOPIC_OF = {
    "sensor_vibration": "factory/sensor/motor01/vibration",
    "product_created": "factory/product/created",
    "pdm_result": "factory/pdm/result",
    "pdm_spectrum": "factory/pdm/spectrum",
    "vision_result": "factory/vision/result",
    "alarm_event": "factory/alarm/event",
    "conveyor_control": "factory/control/conveyor",
    "line_status": "factory/line/status",
}

QOS_OF = {name: (0 if name in ("sensor_vibration", "pdm_spectrum") else 1) for name in SHARED_NAMES}


def seeded_array(seed, n, head, low, high):
    """원문의 첫 원소(head) 뒤에 seed 고정 난수를 소수 4자리로 이어 n개를 만든다."""
    rng = random.Random(seed)
    values = list(head)
    while len(values) < n:
        values.append(round(rng.uniform(low, high), 4))
    return values


def _sensor_vibration():
    return {
        "schema_version": 1,
        "sensor_id": "motor01",
        "timestamp": "2026-09-25T05:20:13.400Z",
        "seq": 1234,
        "sample_rate_hz": 10000,
        "rpm": 1800.0,
        "temperature": 37.42,
        "vibration_x": seeded_array(101, 1000, [0.0123, -0.0456], -0.5, 0.5),
        "vibration_y": seeded_array(102, 1000, [0.0101, 0.0022], -0.5, 0.5),
        "vibration_z": seeded_array(103, 1000, [-0.0031, 0.0007], -0.5, 0.5),
    }


def _pdm_spectrum():
    n = 501  # floor(500 / 1.0) + 1
    return {
        "schema_version": 1,
        "sensor_id": "motor01",
        "timestamp": "2026-09-25T05:20:14.400Z",
        "window_start": "2026-09-25T05:20:13.400Z",
        "rpm": 1800.0,
        "freq_step_hz": 1.0,
        "rot_hz": 30.0,
        "bpfo_hz": 107.54,
        "bpfi_hz": 162.46,
        "spectrum_x": seeded_array(201, n, [0.0, 0.0002], 0.0, 0.3),
        "spectrum_y": seeded_array(202, n, [0.0, 0.0001], 0.0, 0.3),
        "spectrum_z": seeded_array(203, n, [0.0, 0.0001], 0.0, 0.3),
        "envelope_x": seeded_array(204, n, [0.0, 0.0003], 0.0, 0.2),
        "envelope_y": seeded_array(205, n, [0.0, 0.0004], 0.0, 0.2),
        "envelope_z": seeded_array(206, n, [0.0, 0.0002], 0.0, 0.2),
    }


def shared_examples():
    """Shared f338175 INTERFACES의 예시 여덟 개 (이름 → Payload dict)."""
    return {
        "sensor_vibration": _sensor_vibration(),
        "product_created": {
            "schema_version": 1,
            "product_id": "P-00000113",
            "timestamp": "2026-09-25T05:20:13.425Z",
            "image_path": "products/P-00000113.jpg",
        },
        "pdm_result": {
            "schema_version": 1,
            "sensor_id": "motor01",
            "timestamp": "2026-09-25T05:20:14.400Z",
            "window_start": "2026-09-25T05:20:13.400Z",
            "anomaly_score": 0.7518,
            "health_index": 24,
            "state": "CRITICAL",
            "model_version": "v1",
        },
        "pdm_spectrum": _pdm_spectrum(),
        "vision_result": {
            "schema_version": 1,
            "product_id": "P-00000113",
            "timestamp": "2026-09-25T05:20:13.425Z",
            "defect": True,
            "defect_type": "scratch",
            "confidence": 0.8796,
            "bbox": [312, 228, 372, 363],
            "image_path": "products/P-00000113.jpg",
            "gradcam_path": "gradcam/P-00000113.jpg",
            "judgement_source": "YOLOV8",
        },
        "alarm_event": {
            "schema_version": 1,
            "alarm_id": "3b0f6a52-8f0e-4c55-9d7e-2f1c9a4b7e10",
            "timestamp": "2026-09-25T05:20:14.400Z",
            "raised_at": "2026-09-25T05:20:14.412Z",
            "sensor_id": "motor01",
            "severity": "CRITICAL",
            "previous_state": "WARNING",
            "health_index": 18,
            "anomaly_score": 0.82,
        },
        "conveyor_control": {
            "schema_version": 1,
            "command": "STOP",
            "command_id": "9f1c2e7a-4b1d-4e0a-9a51-0f3b2c7d8e11",
            "timestamp": "2026-09-25T05:21:00.012Z",
            "reason": "INTERLOCK_CRITICAL",
        },
        "line_status": {
            "schema_version": 1,
            "online": True,
            "timestamp": "2026-09-25T05:21:00.020Z",
            "conveyor": "STOPPED",
            "fault_level": 8,
            "motor_rpm": 0.0,
            "sensor_id": "motor01",
            "production_active": False,
            "products": {"spawned": 120, "created": 113, "expired": 0, "in_flight": 7,
                         "last_product_id": "P-00000113"},
            "last_command": {
                "command": "STOP",
                "command_id": "9f1c2e7a-4b1d-4e0a-9a51-0f3b2c7d8e11",
                "source": "mqtt",
                "received_at": "2026-09-25T05:21:00.015Z",
                "result": "APPLIED",
                "reason": "INTERLOCK_CRITICAL",
                "error": None,
            },
        },
    }


def shared_rejects():
    """Shared f338175 INTERFACES의 거부 예시 (파일 이름 → (Interface 이름, Payload, 걸려야 할 K))."""
    ex = shared_examples()
    spec_no_env_z = dict(ex["pdm_spectrum"])
    del spec_no_env_z["envelope_z"]
    spec_len500 = dict(ex["pdm_spectrum"], spectrum_x=ex["pdm_spectrum"]["spectrum_x"][:500])
    spec_step0 = dict(ex["pdm_spectrum"], freq_step_hz=0)
    alarm_caution = dict(ex["alarm_event"], severity="CAUTION")
    alarm_no_id = dict(ex["alarm_event"])
    del alarm_no_id["alarm_id"]
    return {
        # 원문: timestamp 밀리초 없음, window_start 없음, 소문자 state
        "pdm_result": ("pdm_result", {"schema_version": 1, "sensor_id": "motor01", "timestamp": "2026-09-25T05:20:14Z",
                                      "anomaly_score": 0.1, "health_index": 85, "state": "normal"}, ("K-03", "K-04")),
        "pdm_spectrum_no_envelope_z": ("pdm_spectrum", spec_no_env_z, ("K-03",)),
        "pdm_spectrum_len500": ("pdm_spectrum", spec_len500, ("K-06",)),
        "pdm_spectrum_freq_step_zero": ("pdm_spectrum", spec_step0, ("K-03",)),
        "alarm_event_caution": ("alarm_event", alarm_caution, ("K-03",)),
        "alarm_event_no_alarm_id": ("alarm_event", alarm_no_id, ("K-03",)),
    }


def _dump(obj):
    """긴 배열이 있는 Payload(Sensor·Spectrum)는 한 줄, 나머지는 2칸 들여쓰기."""
    if any(isinstance(v, list) and len(v) > 10 for v in obj.values()):
        return json.dumps(obj, ensure_ascii=False) + "\n"
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def write_shared_fixtures(root=SHARED_DIR):
    """예시·거부 예시 파일을 root 아래에 쓴다. 거부 예시 파일에는 Payload만 쓴다."""
    root = Path(root)
    (root / "reject").mkdir(parents=True, exist_ok=True)
    for name, payload in shared_examples().items():
        (root / ("%s.json" % name)).write_text(_dump(payload), encoding="utf-8")
    for name, (_, payload, _) in shared_rejects().items():
        (root / "reject" / ("%s.json" % name)).write_text(_dump(payload), encoding="utf-8")


def load_shared(name):
    return json.loads((SHARED_DIR / ("%s.json" % name)).read_text(encoding="utf-8"))


def load_reject(name):
    return json.loads((SHARED_DIR / "reject" / ("%s.json" % name)).read_text(encoding="utf-8"))


def make_msg(seq, topic, payload, qos=None, retain=False, rx_mono=None, raw=None):
    """관찰기 기록과 같은 모양의 Msg. payload는 dict(JSON으로 인코딩) 또는 raw bytes."""
    if raw is None:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    from sf_integration import contract

    parsed, error = contract.parse_payload(raw)
    if qos is None:
        qos = contract.expected_qos(topic)
        qos = 1 if qos is None else qos
    return Msg(seq=seq, rx_mono=float(seq) if rx_mono is None else rx_mono, rx_wall=1_790_000_000.0 + seq,
               topic=topic, qos=qos, retain=retain, payload=raw, parsed=parsed, error=error)


@pytest.fixture
def examples():
    return {name: load_shared(name) for name in SHARED_NAMES}
