"""E2E 판정 함수 (docs/spec/05-scenarios.md, 06-verification.md 2절 test_scenarios.py 행).

합성 메시지 타임라인으로 개수 경계, 제한 시간 경계, previous_state 계산, 재가동 윈도우 경계를 확인한다.
rx_mono(관찰기 수신 시각)와 Payload timestamp를 따로 정해 두 시계를 섞지 않는다.
"""

import copy
import json

from conftest import make_msg, shared_examples
from sf_integration import probes, scenarios, timefmt
from sf_integration.probes import FakeRendererResult, HttpResult

T0 = timefmt.parse_ms("2026-09-25T05:20:00.000Z")


def iso(ms):
    return timefmt.iso_ms(T0 + ms)


class Timeline:
    def __init__(self):
        self.msgs = []

    def add(self, t, topic, payload):
        m = make_msg(len(self.msgs) + 1, topic, payload, rx_mono=t)
        self.msgs.append(m)
        return m

    def sensor(self, t, ts_ms, seq):
        return self.add(t, "factory/sensor/motor01/vibration", {
            "schema_version": 1, "sensor_id": "motor01", "timestamp": iso(ts_ms), "seq": seq, "sample_rate_hz": 10000,
            "rpm": 1800.0, "temperature": 37.0, "vibration_x": [0.0], "vibration_y": [0.0], "vibration_z": [0.0]})

    def pr(self, t, ts_ms, state="NORMAL", hi=95, score=0.05, window_ms=1000):
        return self.add(t, "factory/pdm/result", {
            "schema_version": 1, "sensor_id": "motor01", "timestamp": iso(ts_ms), "window_start": iso(ts_ms - window_ms),
            "anomaly_score": score, "health_index": hi, "state": state, "model_version": "v1"})

    def spectrum(self, t, ts_ms, window_ms=1000):
        return self.add(t, "factory/pdm/spectrum", {
            "schema_version": 1, "sensor_id": "motor01", "timestamp": iso(ts_ms), "window_start": iso(ts_ms - window_ms)})

    def ls(self, t, ts_ms, fault_level=0, conveyor="RUNNING", motor_rpm=1800.0, last_command=None):
        payload = copy.deepcopy(shared_examples()["line_status"])
        payload.update(timestamp=iso(ts_ms), fault_level=fault_level, conveyor=conveyor, motor_rpm=motor_rpm,
                       last_command=last_command)
        return self.add(t, "factory/line/status", payload)

    def alarm(self, t, ts_ms, severity, previous_state, alarm_id="3b0f6a52-8f0e-4c55-9d7e-2f1c9a4b7e10"):
        return self.add(t, "factory/alarm/event", {
            "schema_version": 1, "alarm_id": alarm_id, "timestamp": iso(ts_ms), "raised_at": iso(ts_ms + 12),
            "sensor_id": "motor01", "severity": severity, "previous_state": previous_state, "health_index": 50,
            "anomaly_score": 0.5})

    def cc(self, t, command, command_id, reason):
        return self.add(t, "factory/control/conveyor", {
            "schema_version": 1, "command": command, "command_id": command_id, "timestamp": iso(0), "reason": reason})

    def pc(self, t, pid, ts_ms=0):
        return self.add(t, "factory/product/created", {
            "schema_version": 1, "product_id": pid, "timestamp": iso(ts_ms), "image_path": "products/%s.jpg" % pid})

    def vr(self, t, pid, ts_ms=0, defect=False, defect_type=None, source="YOLOV8"):
        return self.add(t, "factory/vision/result", {
            "schema_version": 1, "product_id": pid, "timestamp": iso(ts_ms), "defect": defect, "defect_type": defect_type,
            "confidence": 0.75 if defect else None, "bbox": [10, 20, 30, 40] if defect else None,
            "image_path": "products/%s.jpg" % pid, "gradcam_path": "gradcam/%s.jpg" % pid,
            "judgement_source": source})


def http(status, t_sent, t_mono, body=None):
    return HttpResult("PUT", "http://x", status, json.dumps(body) if body else "", body, t_sent, t_mono)


def cmd(command, command_id, result="APPLIED", source="mqtt", reason=None):
    return {"command": command, "command_id": command_id, "source": source, "received_at": iso(0), "result": result,
            "reason": reason, "error": None}


# ---------------------------------------------------------------- 구간 A

def phase_a(n_sensor=200, n_pr=40, n_spec=20, skip_seqs=0, hop=500, window=1000, state="NORMAL"):
    tl = Timeline()
    seq = 1000
    for i in range(n_sensor):
        tl.sensor(100 + (i + 0.5) * 20 / n_sensor, 100 * i, seq)
        seq += 1 + (1 if i < skip_seqs else 0)
    for i in range(n_pr):
        tl.pr(100 + (i + 0.5) * 20 / n_pr, 1000 + hop * i, state=state, window_ms=window)
    for i in range(n_spec):
        tl.spectrum(100 + (i + 0.5) * 20 / n_spec, 1000 + 1000 * i)
    return tl.msgs


def test_e1_counts():
    for n, ok in ((190, True), (189, False), (210, True), (211, False)):
        assert scenarios.e1_1(phase_a(n_sensor=n), 100, 120).passed is ok, n
    assert scenarios.e1_1(phase_a(skip_seqs=2), 100, 120).passed
    c = scenarios.e1_1(phase_a(skip_seqs=3), 100, 120)
    assert not c.passed and c.measured["seq_gaps"] == 3
    # 구간 밖 수신은 세지 않는다
    assert scenarios.e1_1(phase_a(), 100, 110).measured["count"] == 100
    for n, ok in ((38, True), (37, False), (42, True), (43, False)):
        assert scenarios.e1_2(phase_a(n_pr=n), 100, 120).passed is ok, n
    assert scenarios.e1_2(phase_a(hop=502), 100, 120).passed
    assert not scenarios.e1_2(phase_a(hop=503), 100, 120).passed
    assert scenarios.e1_2(phase_a(window=998), 100, 120).passed
    assert not scenarios.e1_2(phase_a(window=1003), 100, 120).passed
    assert not scenarios.e1_2(phase_a(state="CAUTION"), 100, 120).passed
    # QoS 1 중복 PR은 한 번만 센다
    msgs = phase_a(n_pr=42)
    msgs.append(make_msg(999, msgs[-1].topic, None, raw=msgs[250].payload, rx_mono=119.9))
    assert scenarios.e1_2(msgs, 100, 120).passed
    for n, ok in ((18, True), (17, False), (22, True), (23, False)):
        assert scenarios.e1_3(phase_a(n_spec=n), 100, 120).passed is ok, n


def test_e1_db_rows():
    msgs = phase_a()
    first, last = scenarios.e1_chunk_range(msgs, 100, 120)
    assert (first, last) == (iso(0), iso(19900))
    rows = [{"ts": iso(100 * i), "seq": 1000 + i, "fault_level": 0} for i in range(200)]
    c = scenarios.e1_4(msgs, 100, 120, rows)
    assert c.passed and c.measured == {"rows": 200, "observer_only": 0, "db_only": 0}
    # 관찰기와 DB의 수신 집합 차이는 measured에만
    c = scenarios.e1_4(msgs, 100, 120, rows[5:] + [{"ts": iso(-100), "seq": 999, "fault_level": 0}])
    assert c.passed and c.measured["observer_only"] == 5 and c.measured["db_only"] == 1
    assert not scenarios.e1_4(msgs, 100, 120, rows[:189]).passed
    assert scenarios.e1_4(msgs, 100, 120, rows[:190]).passed
    bad = copy.deepcopy(rows)
    bad[3]["seq"] = 7
    assert not scenarios.e1_4(msgs, 100, 120, bad).passed
    for level in (None, 1):
        bad = copy.deepcopy(rows)
        bad[3]["fault_level"] = level
        assert not scenarios.e1_4(msgs, 100, 120, bad).passed
    # E1.5
    assert scenarios.e1_result_range(msgs, 100, 120) == (iso(1000), iso(1000 + 500 * 39))
    states = [{"ts": iso(1000 + 500 * i), "state": "NORMAL", "health_index": 95, "anomaly_score": 0.05} for i in range(40)]
    assert scenarios.e1_5(msgs, 100, 120, states).passed
    assert not scenarios.e1_5(msgs, 100, 120, states[1:]).passed
    near = copy.deepcopy(states)
    near[0]["anomaly_score"] = 0.05 + 1e-9 * 0.9
    assert scenarios.e1_5(msgs, 100, 120, near).passed
    near[0]["anomaly_score"] = 0.05 + 2e-9
    assert not scenarios.e1_5(msgs, 100, 120, near).passed
    wrong = copy.deepcopy(states)
    wrong[2]["state"] = "CAUTION"
    assert not scenarios.e1_5(msgs, 100, 120, wrong).passed
    wrong = copy.deepcopy(states)
    wrong[2]["health_index"] = 94
    assert not scenarios.e1_5(msgs, 100, 120, wrong).passed


# ---------------------------------------------------------------- Fault Level 반영 (E2.1, E3.1, E3.8, EE.1·2)

def test_fault_level_deadline():
    tl = Timeline()
    tl.ls(199.0, 0, fault_level=0)
    ls6 = tl.ls(202.0, 1000, fault_level=6)
    c, got = scenarios.e2_1(http(200, 199.9, 200.0), tl.msgs)
    assert c.passed and got is ls6 and c.measured["delay_s"] == 2.0
    c, got = scenarios.e2_1(http(200, 199.9, 199.9), tl.msgs)
    assert not c.passed and got is None
    c, _ = scenarios.e2_1(http(422, 199.9, 200.0), tl.msgs)
    assert not c.passed and "422" in c.detail
    # PUT 응답 전에 온 LS도 요청 뒤라면 인정(지연 0)
    tl2 = Timeline()
    tl2.ls(200.05, 0, fault_level=10)
    c, _ = scenarios.e3_1(http(200, 200.0, 200.1), tl2.msgs)
    assert c.passed and c.measured["delay_s"] == 0.0
    c, _ = scenarios.e3_1(http(200, 200.06, 200.1), tl2.msgs)
    assert not c.passed


# ---------------------------------------------------------------- 구간 B

def ids(n):
    return ["P-%08d" % (i + 1) for i in range(n)]


def test_e2_vision_deadline():
    # E2.2 fake renderer
    ok = FakeRendererResult(0, ids(20), "", 200.0, 240.0)
    assert scenarios.e2_2(ok).passed
    assert not scenarios.e2_2(FakeRendererResult(0, ids(19), "", 200.0, 240.0)).passed
    assert not scenarios.e2_2(FakeRendererResult(1, ids(20), "boom", 200.0, 240.0, "exit 1")).passed
    assert not scenarios.e2_2(FakeRendererResult(0, ids(20), "", 200.0, 290.1)).passed
    # E2.3
    tl = Timeline()
    for i, pid in enumerate(ids(3)):
        tl.pc(210 + i, pid)
    assert scenarios.e2_3(tl.msgs, ids(3), 205, 211).passed
    assert not scenarios.e2_3(tl.msgs, ids(3), 205, 209.9).passed  # 마지막 PC가 종료 + 2초 뒤
    tl.pc(212.5, "P-00000009")
    c = scenarios.e2_3(tl.msgs, ids(3), 205, 212)
    assert not c.passed and "P-00000009" in c.detail
    # E2.4: 2.0초 통과, 2.1초 실패, 먼저 온 VR은 지연 0, 없음 실패
    tl = Timeline()
    tl.pc(300.0, "P-00000001")
    tl.vr(302.0, "P-00000001")
    tl.vr(309.5, "P-00000002")
    tl.pc(310.0, "P-00000002")
    c = scenarios.e2_4(tl.msgs, phase=(299, 320))
    assert c.passed and c.measured["max_s"] == 2.0 and c.measured["p50_s"] == 0.0
    tl = Timeline()
    tl.pc(300.0, "P-00000001")
    tl.vr(302.1, "P-00000001")
    assert not scenarios.e2_4(tl.msgs).passed
    tl = Timeline()
    tl.pc(300.0, "P-00000001")
    c = scenarios.e2_4(tl.msgs)
    assert not c.passed and "no Vision Result" in c.detail
    # 구간 밖 PC도 판정한다(실행 전체), 지연 통계는 구간 안만
    tl = Timeline()
    tl.pc(100.0, "P-00000001")
    tl.vr(101.5, "P-00000001")
    tl.pc(300.0, "P-00000002")
    tl.vr(300.5, "P-00000002")
    c = scenarios.e2_4(tl.msgs, phase=(299, 320))
    assert c.passed and c.measured["products"] == 2 and c.measured["max_s"] == 0.5
    # E2.5 모델 판정: 정답과 다른 값은 실패가 아니라 measured에만 남는다
    tl = Timeline()
    tl.vr(300, "P-00000001", defect=True, defect_type="scratch")
    tl.vr(301, "P-00000002")
    gt = "".join(json.dumps({"product_id": p, "defect": d, "defect_type": t}) + "\n"
                 for p, d, t in (("P-00000001", True, "scratch"), ("P-00000002", False, None)))
    c = scenarios.e2_5(tl.msgs, ids(2), gt)
    assert c.passed and c.measured == {"defects": 1, "ground_truth_agree": 2}
    c = scenarios.e2_5(tl.msgs, ids(2), gt.replace('"scratch"', '"dent"'))
    assert c.passed and c.measured["ground_truth_agree"] == 1
    assert not scenarios.e2_5(tl.msgs, ids(2), gt.split("\n")[0] + "\n").passed
    tl_pt = Timeline()
    tl_pt.vr(300, "P-00000001", defect=True, defect_type="scratch", source="PASS_THROUGH")
    tl_pt.vr(301, "P-00000002")
    assert not scenarios.e2_5(tl_pt.msgs, ids(2), gt).passed  # 통합 구성은 pass-through를 쓰지 않는다
    assert not scenarios.e2_5(tl.msgs, ids(3), gt + json.dumps({"product_id": "P-00000003", "defect": False,
                                                                "defect_type": None}) + "\n").passed


def warning_timeline(prev_states=("NORMAL", "CAUTION"), w_state="WARNING", w_t=203.0, alarm_dt=2.0,
                     alarm_prev="CAUTION", swap=False):
    tl = Timeline()
    ls6 = tl.ls(200.0, 10000, fault_level=6)
    prs = []
    for i, st in enumerate(prev_states):
        prs.append((200.5 + i * 0.5, 10500 + 500 * i, st))
    if swap and len(prs) == 2:
        prs = [(prs[1][0], prs[0][1], prs[0][2]), (prs[0][0], prs[1][1], prs[1][2])]
    for t, ts, st in prs:
        tl.pr(t, ts, state=st, hi={"NORMAL": 90, "CAUTION": 70, "WARNING": 50, "CRITICAL": 10}[st])
    w = tl.pr(w_t, 10500 + 500 * len(prev_states), state=w_state, hi=50)
    tl.alarm(w_t + alarm_dt, 10500 + 500 * len(prev_states), "WARNING", alarm_prev)
    return tl, ls6, w


def test_e2_warning_alarm_previous_state():
    tl, ls6, _ = warning_timeline()
    c, alarm = scenarios.e2_7(tl.msgs, ls6, 250)
    assert c.passed and alarm is not None and c.measured["previous_state"] == "CAUTION"
    # previous_state는 직전 PR(timestamp 순)의 state: 수신 순서가 바뀌어도 CAUTION
    tl, ls6, _ = warning_timeline(swap=True)
    assert scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    tl, ls6, _ = warning_timeline(alarm_prev="NORMAL")
    c, _ = scenarios.e2_7(tl.msgs, ls6, 250)
    assert not c.passed and "previous_state" in c.detail
    tl, ls6, _ = warning_timeline(prev_states=("NORMAL",), alarm_prev="NORMAL")
    assert scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    # 직전 PR이 없으면 null
    tl, ls6, _ = warning_timeline(prev_states=(), alarm_prev=None)
    assert scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    # Alarm 2.0초 통과, 2.1초 실패
    tl, ls6, _ = warning_timeline(alarm_dt=2.1)
    assert not scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    # W가 LS6 + 5초 밖, W가 CRITICAL
    tl, ls6, _ = warning_timeline(w_t=205.1)
    assert not scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    tl, ls6, _ = warning_timeline(w_state="CRITICAL")
    assert not scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    # 구간 B의 다른 Alarm, CRITICAL PR
    tl, ls6, _ = warning_timeline()
    tl.alarm(220, 30000, "CRITICAL", "WARNING", alarm_id="11111111-2222-4333-8444-555555555555")
    assert not scenarios.e2_7(tl.msgs, ls6, 250)[0].passed
    assert scenarios.e2_7(tl.msgs, ls6, 219)[0].passed
    tl, ls6, _ = warning_timeline()
    tl.pr(230, 40000, state="CRITICAL", hi=10)
    assert not scenarios.e2_7(tl.msgs, ls6, 250)[0].passed


def test_e2_db_rows():
    tl = Timeline()
    tl.pr(299.0, 5000, state="WARNING", hi=48, score=0.52)
    tl.vr(300.0, "P-00000001", ts_ms=8000, defect=True, defect_type="dent")
    tl.vr(300.5, "P-00000002", ts_ms=9000)
    product_rows = [{"product_id": "P-00000001"}, {"product_id": "P-00000002"}]
    insp = [{"product_id": "P-00000001", "ts": iso(8000), "image_path": "products/P-00000001.jpg", "defect": True,
             "defect_type": "dent", "confidence": 0.75 + 3e-8, "bbox": [10, 20, 30, 40], "judgement_source": "YOLOV8",
             "health_index_at_time": 48, "pdm_ts": iso(5000)},  # confidence: DB real 반올림은 허용
            {"product_id": "P-00000002", "ts": iso(9000), "image_path": "products/P-00000002.jpg", "defect": False,
             "defect_type": None, "confidence": None, "bbox": None, "judgement_source": "YOLOV8",
             "health_index_at_time": 48, "pdm_ts": iso(5000)}]
    assert scenarios.e2_6(tl.msgs, ids(2), product_rows, insp).passed
    assert not scenarios.e2_6(tl.msgs, ids(2), product_rows[:1], insp).passed
    assert not scenarios.e2_6(tl.msgs, ids(2), product_rows + product_rows[:1], insp).passed
    for key, value in (("defect_type", "scratch"), ("ts", iso(8001)), ("confidence", 0.5), ("bbox", [1, 2, 3, 4]),
                       ("judgement_source", None), ("health_index_at_time", None), ("health_index_at_time", 47)):
        bad = copy.deepcopy(insp)
        bad[0][key] = value
        assert not scenarios.e2_6(tl.msgs, ids(2), product_rows, bad).passed, key
    # pdm_timestamp_at_time 범위 [timestamp − 5초, timestamp]
    bad = copy.deepcopy(insp)
    bad[1]["pdm_ts"] = iso(9001)
    assert not scenarios.e2_6(tl.msgs, ids(2), product_rows, bad).passed
    tl.pr(299.5, 3000, state="WARNING", hi=48, score=0.52)
    edge = copy.deepcopy(insp)
    edge[0]["pdm_ts"] = iso(3000)          # 8000 − 5000
    assert scenarios.e2_6(tl.msgs, ids(2), product_rows, edge).passed
    tl.pr(299.6, 2999, state="WARNING", hi=48, score=0.52)
    edge[0]["pdm_ts"] = iso(2999)
    assert not scenarios.e2_6(tl.msgs, ids(2), product_rows, edge).passed
    # 관찰기가 받지 않은 PR 시각
    bad = copy.deepcopy(insp)
    bad[0]["pdm_ts"] = iso(4000)
    assert not scenarios.e2_6(tl.msgs, ids(2), product_rows, bad).passed
    # E2.8
    tl2, ls6, _ = warning_timeline()
    _, alarm = scenarios.e2_7(tl2.msgs, ls6, 250)
    aid = alarm.parsed["alarm_id"]
    assert scenarios.e2_8(alarm, [{"alarm_id": aid, "severity": "WARNING"}]).passed
    assert not scenarios.e2_8(alarm, [{"alarm_id": aid, "severity": "CRITICAL"}]).passed
    assert not scenarios.e2_8(alarm, []).passed


# ---------------------------------------------------------------- 구간 C

STOP_ID = "9f1c2e7a-4b1d-4e0a-9a51-0f3b2c7d8e11"


def interlock(r_dt=5.0, stop_dt=2.0, ls_dt=2.0, reason="INTERLOCK_CRITICAL", motor_rpm=0.0, alarm_dt=1.0):
    tl = Timeline()
    tl.pr(400.0, 20000, state="WARNING", hi=48, score=0.52)
    ls10 = tl.ls(401.0, 20400, fault_level=10)
    tl.pr(401.0 + r_dt - 0.5, 20500, state="WARNING", hi=45, score=0.55)
    r = tl.pr(401.0 + r_dt, 21000, state="CRITICAL", hi=5, score=0.95)
    tl.alarm(r.rx_mono + alarm_dt, 21000, "CRITICAL", "WARNING")
    s = tl.cc(r.rx_mono + stop_dt, "STOP", STOP_ID, reason)
    lss = tl.ls(s.rx_mono + ls_dt, 21200, fault_level=10, conveyor="STOPPED", motor_rpm=motor_rpm,
                last_command=cmd("STOP", STOP_ID, reason=reason))
    return tl, ls10, r, s, lss


def test_e3_interlock_deadlines():
    tl, ls10, r, s, lss = interlock()
    c, got_r = scenarios.e3_2(tl.msgs, ls10)
    assert c.passed and got_r is r and c.measured["delay_s"] == 5.0
    c, alarm = scenarios.e3_3(tl.msgs, r, 400, 420)
    assert c.passed and alarm.parsed["severity"] == "CRITICAL"
    c, got_s = scenarios.e3_4(tl.msgs, r, ls10.rx_mono)
    assert c.passed and got_s is s and c.measured["delay_s"] == 2.0
    c, got_ls = scenarios.e3_5(tl.msgs, s)
    assert c.passed and got_ls is lss
    # 경계 밖
    tl, ls10, *_ = interlock(r_dt=5.1)
    assert not scenarios.e3_2(tl.msgs, ls10)[0].passed
    tl, ls10, r, *_ = interlock(stop_dt=2.1)
    assert not scenarios.e3_4(tl.msgs, r, ls10.rx_mono)[0].passed
    tl, ls10, r, *_ = interlock(alarm_dt=2.1)
    assert not scenarios.e3_3(tl.msgs, r, 400, 420)[0].passed
    tl, ls10, r, s, _ = interlock(ls_dt=2.1)
    assert not scenarios.e3_5(tl.msgs, s)[0].passed
    tl, ls10, r, s, _ = interlock(motor_rpm=12.0)
    assert not scenarios.e3_5(tl.msgs, s)[0].passed
    tl, ls10, r, *_ = interlock(reason="OPERATOR_STOP")
    assert not scenarios.e3_4(tl.msgs, r, ls10.rx_mono)[0].passed
    # 구간 C의 CRITICAL Alarm은 하나
    tl, ls10, r, *_ = interlock()
    tl.alarm(415, 25000, "CRITICAL", "NORMAL", alarm_id="11111111-2222-4333-8444-555555555555")
    assert not scenarios.e3_3(tl.msgs, r, 400, 420)[0].passed
    # E3.7 DB
    tl, ls10, r, s, _ = interlock()
    _, alarm = scenarios.e3_3(tl.msgs, r, 400, 420)
    ctl = [{"command_id": STOP_ID, "command": "STOP", "reason": "INTERLOCK_CRITICAL", "origin": "operations",
            "result": "APPLIED", "trigger_ts": iso(21000)}]
    arow = [{"alarm_id": alarm.parsed["alarm_id"], "severity": "CRITICAL"}]
    assert scenarios.e3_7(s, r, ctl, alarm, arow).passed
    for key, value in (("origin", "observed"), ("trigger_ts", iso(20500)), ("result", "NO_CHANGE")):
        bad = copy.deepcopy(ctl)
        bad[0][key] = value
        assert not scenarios.e3_7(s, r, bad, alarm, arow).passed, key
    assert not scenarios.e3_7(s, r, ctl, alarm, []).passed


def test_e3_no_publish_while_stopped():
    tl, ls10, r, s, lss = interlock()  # LSs.ts = 21200
    assert scenarios.e3_6(tl.msgs, lss).passed
    base = lss.rx_mono
    tl.pr(base + 1.0, 21300, window_ms=101)       # window_start 21199 < LSs.ts: 정지 전 윈도우
    assert scenarios.e3_6(tl.msgs, lss).passed
    tl.pr(base + 3.5, 22300, window_ms=1000)      # 3초 관찰 뒤
    assert scenarios.e3_6(tl.msgs, lss).passed
    tl.spectrum(base + 2.9, 22200, window_ms=1000)  # window_start 21200 == LSs.ts
    c = scenarios.e3_6(tl.msgs, lss)
    assert not c.passed and "spectrum" in c.detail
    tl, ls10, r, s, lss = interlock()
    tl.pr(lss.rx_mono + 0.5, 22200, window_ms=1000)
    assert not scenarios.e3_6(tl.msgs, lss).passed


# ---------------------------------------------------------------- 구간 D

START_ID = "c0ffee00-4b1d-4e0a-9a51-0f3b2c7d8e11"


def restart(first_ws_offset=-5, first_ts_offset=995, first_state="NORMAL", first_dt=3.0):
    tl, ls10, r, s, lss = interlock()      # LSs.ts 21200, rx ≈ 405
    ls0 = tl.ls(500.5, 30000, fault_level=0, conveyor="STOPPED", motor_rpm=0.0, last_command=cmd("STOP", STOP_ID))
    put = http(200, 500.0, 500.1)
    post = HttpResult("POST", "http://x/api/conveyor", 202, "", {"command_id": START_ID, "command": "START"}, 501.0, 501.2)
    cc = tl.cc(502.0, "START", START_ID, "OPERATOR_START")
    lsr = tl.ls(503.0, 32000, fault_level=0, conveyor="RUNNING", last_command=cmd("START", START_ID, reason="OPERATOR_START"))
    lsr_ts = 32000
    first_ts = lsr_ts + first_ts_offset
    tl.pr(lsr.rx_mono + first_dt, first_ts, state=first_state, window_ms=first_ts - (lsr_ts + first_ws_offset))
    return tl, lss, ls0, put, post, cc, lsr


def test_e3_restart_window():
    tl, lss, ls0, put, post, cc, lsr = restart()
    c, (got_ls0, cid) = scenarios.e3_8(put, tl.msgs, post)
    assert c.passed and got_ls0 is ls0 and cid == START_ID
    c, got_cc = scenarios.e3_9(tl.msgs, post, START_ID)
    assert c.passed and got_cc is cc
    c, got_lsr = scenarios.e3_10(tl.msgs, cc)
    assert c.passed and got_lsr is lsr
    warnings = []
    c, first = scenarios.e3_11(tl.msgs, lsr, warnings)
    assert c.passed and warnings == [] and first.parsed["timestamp"] == iso(32995)
    # −100 ms·900 ms 경계: window_start = LSr.ts − 100, timestamp = LSr.ts + 900은 통과
    tl, *_, lsr = restart(first_ws_offset=-100, first_ts_offset=900)
    assert scenarios.e3_11(tl.msgs, lsr, [])[0].passed
    tl, *_, lsr = restart(first_ws_offset=-100, first_ts_offset=899)
    assert not scenarios.e3_11(tl.msgs, lsr, [])[0].passed
    # −100 ms 경계: window_start가 LSr.ts − 101이면 재가동 윈도우가 아니다(warning, 다음 PR을 본다)
    tl, *_, lsr = restart(first_ws_offset=-101)
    warnings = []
    c, _ = scenarios.e3_11(tl.msgs, lsr, warnings)
    assert not c.passed and len(warnings) == 1 and warnings[0].startswith("E3.11")
    tl.pr(lsr.rx_mono + 3.5, 33000, window_ms=1000)
    warnings = []
    c, first = scenarios.e3_11(tl.msgs, lsr, warnings)
    assert c.passed and first.parsed["timestamp"] == iso(33000) and len(warnings) == 1
    tl, *_, lsr = restart(first_state="CAUTION")
    assert not scenarios.e3_11(tl.msgs, lsr, [])[0].passed
    tl, *_, lsr = restart(first_dt=5.1)
    assert not scenarios.e3_11(tl.msgs, lsr, [])[0].passed
    # E3.8 실패: POST 202 아님, 느림, LS 없음
    tl, lss, ls0, put, post, cc, lsr = restart()
    assert not scenarios.e3_8(put, tl.msgs, HttpResult("POST", "u", 504, "", {"error": "timeout"}, 501.0, 503.0))[0].passed
    slow = HttpResult("POST", "u", 202, "", {"command_id": START_ID}, 501.0, 503.1)
    assert not scenarios.e3_8(put, tl.msgs, slow)[0].passed
    assert not scenarios.e3_8(http(200, 500.0, 498.0), tl.msgs, post)[0].passed
    # E3.9·E3.10 제한
    late = HttpResult("POST", "u", 202, "", {"command_id": START_ID}, 499.0, 499.9)
    assert not scenarios.e3_9(tl.msgs, late, START_ID)[0].passed
    assert not scenarios.e3_10(tl.msgs, make_msg(1, cc.topic, cc.parsed, rx_mono=500.9))[0].passed
    # E3.12: 정지 구간 윈도우 PR 없음, 구간 D Alarm 없음
    assert scenarios.e3_12(tl.msgs, lss, lsr, 499, 510).passed
    tl.pr(504.5, 32000 - 99 + 1000, window_ms=1000)        # window_start = LSr.ts − 99: 경계 밖
    assert scenarios.e3_12(tl.msgs, lss, lsr, 499, 510).passed
    tl.pr(504.6, 32000 - 100 + 1000, window_ms=1000)       # window_start = LSr.ts − 100: 경계 안
    assert not scenarios.e3_12(tl.msgs, lss, lsr, 499, 510).passed
    tl, lss, ls0, put, post, cc, lsr = restart()
    tl.pr(600, 21200 + 1000, window_ms=1000)               # window_start = LSs.ts, 늦게 도착해도 실행 전체에서 본다
    assert not scenarios.e3_12(tl.msgs, lss, lsr, 499, 510).passed
    tl, lss, ls0, put, post, cc, lsr = restart()
    tl.alarm(505, 33000, "WARNING", None, alarm_id="11111111-2222-4333-8444-555555555555")
    assert not scenarios.e3_12(tl.msgs, lss, lsr, 499, 510).passed
    # E3.13
    row = {"command_id": START_ID, "command": "START", "reason": "OPERATOR_START", "origin": "operations",
           "result": "APPLIED", "trigger_ts": None}
    assert scenarios.e3_13(START_ID, [row]).passed
    assert not scenarios.e3_13(START_ID, [dict(row, reason="INTERLOCK_CRITICAL")]).passed
    assert not scenarios.e3_13(START_ID, []).passed


# ---------------------------------------------------------------- 구간 E, 단계 연쇄

def test_ee4_no_critical():
    tl = Timeline()
    tl.pr(700, 60000, state="WARNING", hi=48, score=0.52)
    tl.pr(1100, 70000, state="CRITICAL", hi=5, score=0.95)      # 구간 밖
    assert scenarios.ee_4(tl.msgs, 690, 1000).passed
    tl.pr(800, 65000, state="CRITICAL", hi=5, score=0.95)
    c = scenarios.ee_4(tl.msgs, 690, 1000)
    assert not c.passed and "CRITICAL" in c.detail
    tl = Timeline()
    tl.cc(900, "STOP", STOP_ID, "INTERLOCK_CRITICAL")
    assert not scenarios.ee_4(tl.msgs, 690, 1000).passed


def test_chain_marks_later_steps_not_run():
    chain = scenarios.Chain()
    assert chain.step("E2.1", lambda: (scenarios.check("E2.1", True, "ok"), "ls6")) == "ls6"
    assert chain.step("E2.2", lambda: scenarios.check("E2.2", False, "exit 1")) is None
    called = []
    assert chain.step("E2.3", lambda: called.append(1)) is None
    assert called == [] and not chain.ok and chain.failed == "E2.2"
    chain.skip_phases("C", "D")
    ids_ = [c.id for c in chain.checks]
    assert ids_[:3] == ["E2.1", "E2.2", "E2.3"] and ids_[3:] == [s for p in "CD" for s, _ in scenarios.STEPS[p]]
    assert chain.checks[2].detail == "not run (earlier step failed: E2.2)" and chain.checks[2].measured["not_run"]
    assert all(not c.passed for c in chain.checks[1:])


def test_limits_match_spec():
    assert (scenarios.VISION_S, scenarios.STOP_S, scenarios.ALARM_S, scenarios.CRITICAL_PR_S, scenarios.STOPPED_LS_S,
            scenarios.STOPPED_QUIET_S, scenarios.RESTART_PR_S, scenarios.FAULT_LS_S) == (2.0, 2.0, 2.0, 5.0, 2.0, 3.0, 5.0, 2.0)
    assert probes.DB_TIMEOUT_S == 5.0 and probes.FILE_TIMEOUT_S == 2.0 and probes.POLL_INTERVAL_S == 0.5
