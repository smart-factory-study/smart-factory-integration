"""계약 준수 검사 K-01~K-13 (docs/spec/04-contract.md, 06-verification.md 2절 test_contract.py 행)."""

import copy
import json

import pytest

from conftest import (QOS_OF, SHARED_DIR, SHARED_NAMES, TOPIC_OF, load_reject, make_msg, shared_examples, shared_rejects,
                      write_shared_fixtures)
from sf_integration import contract, static, timefmt
from sf_integration.report import Check

MESSAGE_LEVEL = ("K-02", "K-03", "K-04", "K-05", "K-06", "K-08", "K-09")


def kids(topic, payload):
    return {kid for kid, _ in contract.message_problems(topic, payload)}


def by_id(checks):
    return {c.id: c for c in checks}


def run(msgs):
    warnings = []
    return by_id(contract.check_messages(msgs, warnings)), warnings


# ---------------------------------------------------------------- fixture

def test_fixtures_match_generator(tmp_path):
    write_shared_fixtures(tmp_path)
    for f in sorted(SHARED_DIR.rglob("*.json")):
        rel = f.relative_to(SHARED_DIR)
        assert (tmp_path / rel).read_text(encoding="utf-8") == f.read_text(encoding="utf-8"), rel
    assert len(list(SHARED_DIR.rglob("*.json"))) == len(SHARED_NAMES) + len(shared_rejects())


def test_shared_examples_pass(examples):
    """Shared f338175 예시 여덟 개가 메시지 단위 K-02~K-06, K-08, K-09를 통과하고, 한 스트림으로 받으면 K-01~K-09가 통과한다."""
    for name in SHARED_NAMES:
        problems = contract.message_problems(TOPIC_OF[name], examples[name])
        assert problems == [], (name, problems)
    # K-07: 예시끼리의 대응. Alarm Event 예시(HI 18, 0.82)는 PdM Result 예시(24, 0.7518)와 다른 결과의 예라
    # 같은 PdM Result 값으로 맞춘 Alarm을 쓴다. PdM Result는 윈도우 chunk 10개를 합성한다.
    pr = examples["pdm_result"]
    alarm = dict(examples["alarm_event"], health_index=pr["health_index"], anomaly_score=pr["anomaly_score"])
    msgs = [make_msg(i + 1, TOPIC_OF["sensor_vibration"], chunk) for i, chunk in enumerate(chunks(examples, 10))]
    for name, payload in (("product_created", examples["product_created"]), ("vision_result", examples["vision_result"]),
                          ("pdm_result", pr), ("pdm_spectrum", examples["pdm_spectrum"]), ("alarm_event", alarm),
                          ("line_status", examples["line_status"])):
        msgs.append(make_msg(len(msgs) + 1, TOPIC_OF[name], payload))
    checks, warnings = run(msgs)
    for kid in ("K-01",) + MESSAGE_LEVEL + ("K-07",):
        assert checks[kid].passed, checks[kid]
    assert warnings == []


def chunks(examples, n, start_seq=1234, start_ts="2026-09-25T05:20:13.400Z", sensor_id="motor01"):
    base = examples["sensor_vibration"]
    t0 = timefmt.parse_ms(start_ts)
    return [dict(base, seq=start_seq + i, timestamp=timefmt.iso_ms(t0 + 100 * i), sensor_id=sensor_id)
            for i in range(n)]


def test_shared_reject_examples_fail():
    for fname, (name, payload, expected) in shared_rejects().items():
        assert load_reject(fname) == payload
        found = kids(TOPIC_OF[name], payload)
        for kid in expected:
            assert kid in found, (fname, found)
    # 원문 PdM Result 거부 예의 세 이유가 모두 걸린다
    reasons = [r for _, r in contract.message_problems(TOPIC_OF["pdm_result"], load_reject("pdm_result"))]
    assert any("window_start" in r for r in reasons)
    assert any("state" in r for r in reasons)
    assert any("timestamp" in r for r in reasons)


# ---------------------------------------------------------------- K-02, K-03, K-04

OPTIONAL = {"pdm_result": {"model_version"}, "vision_result": {"judgement_source"}, "conveyor_control": {"reason"}}


def wrong_type(value):
    if isinstance(value, bool):
        return "true"
    if isinstance(value, str):
        return 7
    if isinstance(value, (int, float)):
        return "7"
    if value is None:
        return {"x": 1}
    return "x"


def test_missing_field_and_wrong_type_fail(examples):
    for name in SHARED_NAMES:
        topic = TOPIC_OF[name]
        for key in examples[name]:
            if key == "schema_version" or key in OPTIONAL.get(name, ()):
                continue
            payload = copy.deepcopy(examples[name])
            del payload[key]
            assert "K-03" in kids(topic, payload), (name, "missing", key)
            payload = copy.deepcopy(examples[name])
            payload[key] = wrong_type(payload[key])
            found = kids(topic, payload)
            assert found & {"K-03", "K-04"}, (name, "type", key, found)
    # 선택 필드: 없어도 되고, 타입이 틀리면 실패
    for name, keys in OPTIONAL.items():
        for key in keys:
            payload = copy.deepcopy(examples[name])
            del payload[key]
            assert "K-03" not in kids(TOPIC_OF[name], payload)
            payload[key] = 5
            assert "K-03" in kids(TOPIC_OF[name], payload)
    # K-02: schema_version 정수 1(bool·실수·2 거부), UTF-8 JSON 객체
    pc = examples["product_created"]
    for bad in (True, 1.0, 2, "1"):
        assert "K-02" in kids(TOPIC_OF["product_created"], dict(pc, schema_version=bad))
    for raw in (b"\xff\xfe", b"[1, 2]", b"not json", b'{"a": NaN}'):
        checks, _ = run([make_msg(1, TOPIC_OF["product_created"], None, raw=raw)])
        assert not checks["K-02"].passed, raw
    # 모르는 필드 허용
    assert kids(TOPIC_OF["product_created"], dict(pc, extra_field=1)) == set()
    # K-04: 밀리초 3자리 고정, Z, 실제 날짜
    for bad in ("2026-09-25T05:20:13Z", "2026-09-25T05:20:13.4Z", "2026-09-25T05:20:13.425+00:00",
                "2026-02-30T05:20:13.425Z", "2026-09-25T05:20:13.4251Z"):
        assert "K-04" in kids(TOPIC_OF["product_created"], dict(pc, timestamp=bad)), bad
    # Sensor 배열: 길이, 유한성, 4자리
    sv = examples["sensor_vibration"]
    assert "K-03" in kids(TOPIC_OF["sensor_vibration"], dict(sv, vibration_x=sv["vibration_x"][:999]))
    assert "K-03" in kids(TOPIC_OF["sensor_vibration"], dict(sv, vibration_y=sv["vibration_y"][:-1] + [0.12345]))
    assert "K-03" in kids(TOPIC_OF["sensor_vibration"], dict(sv, vibration_z=sv["vibration_z"][:-1] + [True]))
    assert "K-03" in kids(TOPIC_OF["sensor_vibration"], dict(sv, sample_rate_hz=5000))
    # Line Status online false는 두 키만
    assert kids(TOPIC_OF["line_status"], {"schema_version": 1, "online": False}) == set()
    assert "K-03" in kids(TOPIC_OF["line_status"], {"schema_version": 1, "online": False, "conveyor": "RUNNING"})
    # Conveyor Control reason 200자
    cc = examples["conveyor_control"]
    assert kids(TOPIC_OF["conveyor_control"], dict(cc, reason="r" * 200)) == set()
    assert "K-03" in kids(TOPIC_OF["conveyor_control"], dict(cc, reason="r" * 201))


def test_ground_truth_fields(examples):
    assert "K-08" in kids(TOPIC_OF["product_created"], dict(examples["product_created"], fault_level=3))
    assert "K-08" in kids(TOPIC_OF["pdm_result"], dict(examples["pdm_result"], severity=0.7))
    assert "K-08" in kids(TOPIC_OF["alarm_event"], dict(examples["alarm_event"], severity=0.7))
    assert "K-08" not in kids(TOPIC_OF["alarm_event"], dict(examples["alarm_event"], severity="CRITICAL"))
    assert "K-08" not in kids(TOPIC_OF["line_status"], examples["line_status"])
    assert "K-08" not in kids(TOPIC_OF["vision_result"], examples["vision_result"])
    for field in ("fault_level", "severity", "defect_probability", "defect_params", "render_seed", "image_size",
                  "spawned_at"):
        assert "K-08" in kids(TOPIC_OF["vision_result"], dict(examples["vision_result"], **{field: 1})), field
    assert "K-08" in kids(TOPIC_OF["sensor_vibration"], dict(examples["sensor_vibration"], fault_level=0))
    assert "K-08" in kids(TOPIC_OF["line_status"], dict(examples["line_status"], defect=True))


def test_unregistered_topic_fails(examples):
    pc = examples["product_created"]
    for topic in ("factory/simulator/status", "factory/product/created/x", "factory/sensor/Motor01/vibration",
                  "factory/sensor/motor01/temperature", "other/product/created"):
        checks, _ = run([make_msg(1, topic, pc, qos=1)])
        assert not checks["K-01"].passed, topic
        assert topic in checks["K-01"].detail
    checks, _ = run([make_msg(1, "factory/sensor/pump_2/vibration",
                              dict(examples["sensor_vibration"], sensor_id="pump_2"))])
    assert checks["K-01"].passed and checks["K-05"].passed
    # Topic 경로와 Payload sensor_id가 다르면 K-05
    checks, _ = run([make_msg(1, "factory/sensor/pump_2/vibration", examples["sensor_vibration"])])
    assert not checks["K-05"].passed


def test_detail_lists_first_five_and_total(examples):
    msgs = [make_msg(i + 1, "factory/unknown/%d" % i, examples["product_created"], qos=1) for i in range(7)]
    checks, _ = run(msgs)
    detail = checks["K-01"].detail
    assert detail.startswith("7 violation(s): ")
    assert "#5:" in detail and "#6:" not in detail and detail.endswith("; ...")
    assert checks["K-01"].measured["violations"] == 7


# ---------------------------------------------------------------- K-05

def pc(pid, ts="2026-09-25T05:20:13.425Z"):
    return {"schema_version": 1, "product_id": pid, "timestamp": ts, "image_path": "products/%s.jpg" % pid}


def test_product_id_order_and_duplicates(examples):
    topic = TOPIC_OF["product_created"]
    # 빈 번호 허용, QoS 1 중복(같은 Payload)은 합치고 warnings
    msgs = [make_msg(1, topic, pc("P-00000001")), make_msg(2, topic, pc("P-00000001")), make_msg(3, topic, pc("P-00000005"))]
    checks, warnings = run(msgs)
    assert checks["K-05"].passed
    assert len(warnings) == 1 and warnings[0].startswith("K-05: 1 duplicate")
    # 내용이 다른 같은 product_id
    checks, _ = run([make_msg(1, topic, pc("P-00000001")), make_msg(2, topic, pc("P-00000001", "2026-09-25T05:20:14.000Z"))])
    assert not checks["K-05"].passed and "repeated" in checks["K-05"].detail
    # 번호 감소
    checks, _ = run([make_msg(1, topic, pc("P-00000003")), make_msg(2, topic, pc("P-00000002"))])
    assert not checks["K-05"].passed and "not greater" in checks["K-05"].detail
    # 형식
    for bad in ("P-0000001", "p-00000001", "P-000000001", "P-0000000a"):
        assert "K-05" in kids(topic, pc(bad)), bad
    # alarm_id: 소문자 UUID4, 서로 다름
    alarm = examples["alarm_event"]
    for bad in ("3B0F6A52-8F0E-4C55-9D7E-2F1C9A4B7E10", "3b0f6a52-8f0e-1c55-9d7e-2f1c9a4b7e10",
                "3b0f6a52-8f0e-4c55-7d7e-2f1c9a4b7e10", "3b0f6a528f0e4c559d7e2f1c9a4b7e10"):
        assert "K-05" in kids(TOPIC_OF["alarm_event"], dict(alarm, alarm_id=bad)), bad
    checks, _ = run([make_msg(1, TOPIC_OF["alarm_event"], alarm),
                     make_msg(2, TOPIC_OF["alarm_event"], dict(alarm, raised_at="2026-09-25T05:20:15.000Z"))])
    assert not checks["K-05"].passed and "alarm_id" in checks["K-05"].detail
    # command_id 1~64자
    cc = examples["conveyor_control"]
    assert "K-05" not in kids(TOPIC_OF["conveyor_control"], dict(cc, command_id="c" * 64))
    assert "K-05" in kids(TOPIC_OF["conveyor_control"], dict(cc, command_id="c" * 65))
    assert "K-05" in kids(TOPIC_OF["conveyor_control"], dict(cc, command_id=""))
    # sensor seq 감소
    stream = chunks(examples, 3)
    stream[2]["seq"] = 1
    checks, _ = run([make_msg(i + 1, TOPIC_OF["sensor_vibration"], c) for i, c in enumerate(stream)])
    assert not checks["K-05"].passed and "restart" in checks["K-05"].detail
    # sensor_id 형식
    assert "K-05" in kids(TOPIC_OF["pdm_result"], dict(examples["pdm_result"], sensor_id="Motor01"))


# ---------------------------------------------------------------- K-06

def pr(hi, score, state, ts="2026-09-25T05:20:14.400Z", ws="2026-09-25T05:20:13.400Z", sensor_id="motor01"):
    return {"schema_version": 1, "sensor_id": sensor_id, "timestamp": ts, "window_start": ws,
            "anomaly_score": score, "health_index": hi, "state": state, "model_version": "v1"}


def test_pdm_state_boundaries():
    topic = TOPIC_OF["pdm_result"]
    cases = [(100, 0.0, "NORMAL"), (80, 0.2, "NORMAL"), (79, 0.21, "CAUTION"), (60, 0.4, "CAUTION"),
             (59, 0.41, "WARNING"), (40, 0.6, "WARNING"), (39, 0.61, "CRITICAL"), (0, 1.0, "CRITICAL")]
    for hi, score, state in cases:
        assert kids(topic, pr(hi, score, state)) == set(), (hi, state)
    for hi, score, wrong in ((80, 0.2, "CAUTION"), (79, 0.21, "NORMAL"), (60, 0.4, "WARNING"), (59, 0.41, "CAUTION"),
                             (40, 0.6, "CRITICAL"), (39, 0.61, "WARNING")):
        assert "K-06" in kids(topic, pr(hi, score, wrong)), (hi, wrong)
    # anomaly_score 관계: floor(100(1-a)) ± 1
    assert kids(topic, pr(24, 0.7518, "CRITICAL")) == set()
    assert kids(topic, pr(25, 0.7518, "CRITICAL")) == set()
    assert kids(topic, pr(23, 0.7518, "CRITICAL")) == set()
    assert "K-06" in kids(topic, pr(26, 0.7518, "CRITICAL"))
    assert "K-06" in kids(topic, pr(22, 0.7518, "CRITICAL"))
    # 범위·4자리는 K-03
    assert "K-03" in kids(topic, pr(24, 1.2, "CRITICAL"))
    assert "K-03" in kids(topic, pr(24, 0.75181, "CRITICAL"))
    assert "K-03" in kids(topic, pr(101, 0.0, "NORMAL"))
    # window_start < timestamp
    assert "K-06" in kids(topic, pr(24, 0.7518, "CRITICAL", ws="2026-09-25T05:20:14.400Z"))
    # 다른 Interface의 관계
    assert "K-06" in kids(TOPIC_OF["alarm_event"], dict(shared_examples()["alarm_event"], previous_state="CRITICAL"))
    assert "K-06" in kids(TOPIC_OF["line_status"], dict(shared_examples()["line_status"], motor_rpm=1800.0))
    vr = shared_examples()["vision_result"]
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(vr, defect=False))
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(vr, defect_type=None))
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(vr, confidence=None))
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(vr, bbox=None))
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(vr, judgement_source="MODEL"))
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(vr, judgement_source="PASS_THROUGH"))  # 통합 구성은 모델 판정
    normal = dict(vr, defect=False, defect_type=None, confidence=None, bbox=None)
    assert kids(TOPIC_OF["vision_result"], normal) == set()
    assert "K-06" in kids(TOPIC_OF["vision_result"], dict(normal, confidence=0.3))
    assert kids(TOPIC_OF["vision_result"], dict(normal, gradcam_path=None)) == set()  # Grad-CAM 실패
    assert "K-09" in kids(TOPIC_OF["vision_result"], dict(vr, gradcam_path="gradcam/P-00000999.jpg"))


# ---------------------------------------------------------------- K-07

def test_pdm_result_chunk_correspondence(examples):
    sensor = TOPIC_OF["sensor_vibration"]
    stream = chunks(examples, 15)  # 13.400 .. 14.800, seq 1234 .. 1248
    msgs = [make_msg(i + 1, sensor, c) for i, c in enumerate(stream)]
    good = pr(24, 0.7518, "CRITICAL")  # [13.400, 14.400)
    checks, warnings = run(msgs + [make_msg(100, TOPIC_OF["pdm_result"], good)])
    assert checks["K-07"].passed and warnings == []
    # 윈도우 안의 chunk가 생산자에서 연속이 아니다(seq가 1 더 벌어짐, 관찰기는 그 사이를 모두 받음)
    jumped = [dict(c, seq=c["seq"] + (1 if i >= 5 else 0)) for i, c in enumerate(stream)]
    checks, _ = run([make_msg(i + 1, sensor, c) for i, c in enumerate(jumped)] + [make_msg(100, TOPIC_OF["pdm_result"], good)])
    assert not checks["K-07"].passed and "seq" in checks["K-07"].detail
    # 윈도우 마지막 chunk가 없는데 앞뒤 chunk seq가 연속(관찰기는 빠짐없이 받음) → 생산자 위반
    fake = [c for c in stream if c["timestamp"] != "2026-09-25T05:20:14.300Z"]
    for i, c in enumerate(fake):
        if c["timestamp"] > "2026-09-25T05:20:14.300Z":
            fake[i] = dict(c, seq=c["seq"] - 1)
    checks, _ = run([make_msg(i + 1, sensor, c) for i, c in enumerate(fake)] + [make_msg(100, TOPIC_OF["pdm_result"], good)])
    assert not checks["K-07"].passed and "contiguous" in checks["K-07"].detail
    # 관찰기가 그 chunk를 놓침(seq 공백) → 판정에서 빼고 warning
    missed = [c for c in stream if c["timestamp"] != "2026-09-25T05:20:14.300Z"]
    checks, warnings = run([make_msg(i + 1, sensor, c) for i, c in enumerate(missed)]
                           + [make_msg(100, TOPIC_OF["pdm_result"], good)])
    assert checks["K-07"].passed
    assert len(warnings) == 1 and warnings[0].startswith("K-07: 1 PdM Result")
    # 관찰 시작 전 윈도우 → warning
    late = stream[3:]
    checks, warnings = run([make_msg(i + 1, sensor, c) for i, c in enumerate(late)] + [make_msg(100, TOPIC_OF["pdm_result"], good)])
    assert checks["K-07"].passed and warnings and warnings[0].startswith("K-07")
    # Spectrum ↔ PdM Result, Alarm ↔ PdM Result
    base = [make_msg(i + 1, sensor, c) for i, c in enumerate(stream)] + [make_msg(100, TOPIC_OF["pdm_result"], good)]
    spec = examples["pdm_spectrum"]
    checks, _ = run(base + [make_msg(101, TOPIC_OF["pdm_spectrum"], spec)])
    assert checks["K-07"].passed
    checks, _ = run(base + [make_msg(101, TOPIC_OF["pdm_spectrum"], dict(spec, timestamp="2026-09-25T05:20:14.900Z",
                                                                          window_start="2026-09-25T05:20:13.900Z"))])
    assert not checks["K-07"].passed and "no PdM Result" in checks["K-07"].detail
    alarm = dict(examples["alarm_event"], health_index=24, anomaly_score=0.7518)
    checks, _ = run(base + [make_msg(101, TOPIC_OF["alarm_event"], alarm)])
    assert checks["K-07"].passed
    checks, _ = run(base + [make_msg(101, TOPIC_OF["alarm_event"], examples["alarm_event"])])
    assert not checks["K-07"].passed and "health_index" in checks["K-07"].detail
    checks, _ = run(base + [make_msg(101, TOPIC_OF["alarm_event"], dict(alarm, severity="WARNING", previous_state="NORMAL"))])
    assert not checks["K-07"].passed and "severity" in checks["K-07"].detail


def test_vision_timestamp_mismatch_fails(examples):
    pcm = make_msg(1, TOPIC_OF["product_created"], examples["product_created"])
    checks, _ = run([pcm, make_msg(2, TOPIC_OF["vision_result"], examples["vision_result"])])
    assert checks["K-07"].passed
    vr = dict(examples["vision_result"], timestamp="2026-09-25T05:20:13.426Z")
    checks, _ = run([pcm, make_msg(2, TOPIC_OF["vision_result"], vr)])
    assert not checks["K-07"].passed and "timestamp" in checks["K-07"].detail
    checks, _ = run([make_msg(2, TOPIC_OF["vision_result"], examples["vision_result"])])
    assert not checks["K-07"].passed and "no Product Created" in checks["K-07"].detail
    # K-09: image_path 형식, gradcam_path null
    for bad in ("/data/products/P-00000113.jpg", "products/../P-00000113.jpg", "products/.P-00000113.jpg.tmp",
                "products/P-00000114.jpg"):
        assert "K-09" in kids(TOPIC_OF["vision_result"], dict(examples["vision_result"], image_path=bad)), bad
        assert "K-09" in kids(TOPIC_OF["product_created"], dict(examples["product_created"], image_path=bad)), bad
    assert "K-09" in kids(TOPIC_OF["vision_result"], dict(examples["vision_result"], gradcam_path="gradcam/x.png"))


# ---------------------------------------------------------------- K-10

def jpeg_bytes(width=640, height=640):
    sof = b"\xff\xc0\x00\x11\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big") + b"\x03" + b"\x01\x22\x00" * 3
    return b"\xff\xd8" + b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof \
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" + b"\xff\xd9"


def gt_line(pid, ts="2026-09-25T05:20:13.425Z"):
    row = {"schema_version": 1, "product_id": pid, "timestamp": ts, "image_path": "products/%s.jpg" % pid,
           "image_size": [640, 640], "fault_level": 0, "defect": False, "defect_type": None}
    return json.dumps(row) + "\n"


def test_image_and_ground_truth_records():
    topic = TOPIC_OF["product_created"]
    msgs = [make_msg(1, topic, pc("P-00000001")), make_msg(2, topic, pc("P-00000001")), make_msg(3, topic, pc("P-00000002"))]
    images = {"products/P-00000001.jpg": jpeg_bytes(), "products/P-00000002.jpg": jpeg_bytes()}
    gt = gt_line("P-00000001") + gt_line("P-00000002") + '{"product_id": "P-00000003"'  # 마지막 줄 미완성
    c = contract.check_storage(msgs, images, gt)
    assert c.passed and c.id == "K-10" and c.measured["products"] == 2, c
    # 이미지 없음, 크기 다름, JPEG 아님
    assert not contract.check_storage(msgs, dict(images, **{"products/P-00000002.jpg": None}), gt).passed
    c = contract.check_storage(msgs, dict(images, **{"products/P-00000002.jpg": jpeg_bytes(320, 240)}), gt)
    assert not c.passed and "320x240" in c.detail
    assert not contract.check_storage(msgs, dict(images, **{"products/P-00000002.jpg": b"GIF89a"}), gt).passed
    # Ground Truth 줄: 없음, 두 줄, 미완성 줄만, 값 불일치, 파일 없음
    assert not contract.check_storage(msgs, images, gt_line("P-00000001")).passed
    assert not contract.check_storage(msgs, images, gt_line("P-00000001") + gt_line("P-00000002") * 2).passed
    assert not contract.check_storage(msgs, images, gt_line("P-00000001") + gt_line("P-00000002").rstrip("\n")).passed
    c = contract.check_storage(msgs, images, gt_line("P-00000001") + gt_line("P-00000002", "2026-09-25T05:20:14.000Z"))
    assert not c.passed and "timestamp" in c.detail
    assert not contract.check_storage(msgs, images, None).passed
    assert contract.check_storage(msgs, images, gt.encode("utf-8")).passed


# ---------------------------------------------------------------- K-11

def ls(command_id, result="APPLIED", source="mqtt"):
    lsd = copy.deepcopy(shared_examples()["line_status"])
    lsd["last_command"].update(command_id=command_id, result=result, source=source)
    return lsd


def test_conveyor_control_result_deadline(examples):
    cc = examples["conveyor_control"]
    cid = cc["command_id"]
    ctopic, ltopic = TOPIC_OF["conveyor_control"], TOPIC_OF["line_status"]
    checks, _ = run([make_msg(1, ctopic, cc, rx_mono=10.0), make_msg(2, ltopic, ls(cid), rx_mono=12.0)])
    assert checks["K-11"].passed and checks["K-11"].measured["max_delay_s"] == 2.0
    checks, _ = run([make_msg(1, ctopic, cc, rx_mono=10.0), make_msg(2, ltopic, ls(cid), rx_mono=12.1)])
    assert not checks["K-11"].passed
    checks, _ = run([make_msg(1, ctopic, cc, rx_mono=10.0), make_msg(2, ltopic, ls(cid, "NO_CHANGE"), rx_mono=10.5)])
    assert checks["K-11"].passed
    checks, _ = run([make_msg(1, ctopic, cc, rx_mono=10.0), make_msg(2, ltopic, ls(cid, "REJECTED"), rx_mono=10.5)])
    assert not checks["K-11"].passed and "REJECTED" in checks["K-11"].detail
    checks, _ = run([make_msg(1, ctopic, cc, rx_mono=10.0), make_msg(2, ltopic, ls(cid, source="local"), rx_mono=10.5)])
    assert not checks["K-11"].passed
    checks, _ = run([make_msg(1, ctopic, cc, rx_mono=10.0), make_msg(2, ltopic, ls("other"), rx_mono=10.5)])
    assert not checks["K-11"].passed
    checks, _ = run([make_msg(1, ltopic, ls(None), rx_mono=1.0)])
    assert checks["K-11"].passed and checks["K-11"].measured["commands"] == 0


# ---------------------------------------------------------------- K-12, K-13

def test_runtime_definition_reuses_static():
    ok_config = {
        "services": {name: {"environment": {k: "x" for k in env}} for name, env in static.EXPECTED_ENV.items()},
        "volumes": {"image-storage": {}},
    }
    ok_config["services"]["factory-simulator"]["volumes"] = [{"type": "volume", "source": "image-storage", "target": "/data"}]
    c = contract.check_runtime_definition(ok_config)
    assert c.id == "K-12" and c.passed, c
    bad = copy.deepcopy(ok_config)
    bad["services"]["factory-operations"]["volumes"] = [{"type": "volume", "source": "image-storage", "target": "/data"}]
    assert not contract.check_runtime_definition(bad).passed
    assert not contract.check_runtime_definition(None).passed


def test_qos_and_retained(examples):
    msgs = [make_msg(i + 1, TOPIC_OF[name], examples[name], qos=QOS_OF[name]) for i, name in enumerate(SHARED_NAMES)]
    retained = [make_msg(1, TOPIC_OF["line_status"], examples["line_status"], retain=True)]
    c = contract.check_qos_retained(msgs, retained)
    assert c.passed and c.id == "K-13", c
    # QoS 불일치
    wrong = msgs + [make_msg(20, TOPIC_OF["product_created"], examples["product_created"], qos=0)]
    c = contract.check_qos_retained(wrong, retained)
    assert not c.passed and "QoS 0" in c.detail
    wrong = msgs + [make_msg(20, TOPIC_OF["sensor_vibration"], examples["sensor_vibration"], qos=1)]
    assert not contract.check_qos_retained(wrong, retained).passed
    # 여분 retained, 없음, offline
    extra = retained + [make_msg(2, TOPIC_OF["pdm_result"], examples["pdm_result"], retain=True)]
    c = contract.check_qos_retained(msgs, extra)
    assert not c.passed and "factory/pdm/result" in c.detail
    assert not contract.check_qos_retained(msgs, []).passed
    offline = [make_msg(1, TOPIC_OF["line_status"], {"schema_version": 1, "online": False}, retain=True)]
    assert not contract.check_qos_retained(msgs, offline).passed
    # retain 플래그가 없는 메시지(retained client가 구독 뒤 받은 실시간 메시지)는 세지 않는다
    live = retained + [make_msg(2, TOPIC_OF["pdm_result"], examples["pdm_result"], retain=False)]
    assert contract.check_qos_retained(msgs, live).passed


def test_check_all_order(examples):
    msgs = [make_msg(1, TOPIC_OF["line_status"], examples["line_status"])]
    checks = contract.check_all(msgs, msgs[:0], {}, "", None, [])
    assert [c.id for c in checks] == ["K-%02d" % i for i in range(1, 14)]
    assert all(isinstance(c, Check) for c in checks)


@pytest.mark.parametrize("name", ["sensor_vibration", "pdm_spectrum"])
def test_summarized_arrays_judged_like_raw(examples, name):
    summarize = contract.check_sensor if name == "sensor_vibration" else contract.summarize_spectrum
    payload = examples[name]
    assert contract.message_problems(TOPIC_OF[name], summarize(payload)) == []
    key = "vibration_x" if name == "sensor_vibration" else "spectrum_x"
    bad = dict(payload, **{key: payload[key][:-1] + [-0.12345]})
    assert kids(TOPIC_OF[name], summarize(bad)) == kids(TOPIC_OF[name], bad) != set()
