"""E2E 판정 함수: 구간 A~D(E1.x, E2.x, E3.x)와 EE.4 (docs/spec/05-scenarios.md).

모두 관찰기 기록(observer.Msg 목록), 조회 결과(DB 행, fake renderer 결과, HTTP 응답), 자극 시각을 받는
순수 함수다. `t(X)`는 Msg.rx_mono, `X.ts`는 Payload timestamp(timefmt.parse_ms로 비교)다.
단계 판정은 (Check, 찾은 메시지) 또는 Check를 돌려준다. 실행 코드(INT-5B)는 같은 함수를
observer.wait_for·probes.poll_until의 조건으로 쓰고, 제한 시간이 지난 뒤의 기록으로 판정한다.

단계가 실패하면 뒤 단계와 뒤 구간은 "실행 안 됨(앞 단계 실패)"이다(D-26). Chain이 이를 표현한다.
"""

import json
import math

from sf_integration import contract, timefmt
from sf_integration.report import Check

SENSOR_ID = "motor01"

# 제한 시간·허용 범위 (spec 05 그대로, 바꾸려면 spec 변경)
PHASE_A_S = 20.0
E1_SENSOR_RANGE = (190, 210)
E1_SEQ_GAP_MAX = 2
E1_PR_RANGE = (38, 42)
E1_WINDOW_MS = 1000
E1_HOP_MS = 500
E1_TOL_MS = 2
E1_SPECTRUM_RANGE = (18, 22)
E1_DB_MIN_ROWS = 190
SCORE_TOL = 1e-9
FAULT_LS_S = 2.0            # E2.1, E3.1, E3.8, EE.1, EE.2
E2_COUNT = 20
E2_RENDER_TIMEOUT_S = 90.0
E2_PC_AFTER_RENDER_S = 2.0
VISION_S = 2.0              # E2.4
PDM_AT_TIME_S = 5.0         # E2.6 pdm_timestamp_at_time 범위
CONFIDENCE_TOL = 1e-6       # E2.6 DB confidence(real, 단정밀도)와 Vision Result 값의 차이
WARNING_PR_S = 5.0          # E2.7 LS6 뒤 W
ALARM_S = 2.0               # E2.7, E3.3
CRITICAL_PR_S = 5.0         # E3.2
STOP_S = 2.0                # E3.4 (D-13)
STOPPED_LS_S = 2.0          # E3.5
STOPPED_QUIET_S = 3.0       # E3.6
POST_S = 2.0                # E3.8 POST 응답, E3.9
START_LS_S = 2.0            # E3.10
RESTART_PR_S = 5.0          # E3.11
RESTART_EARLY_MS = 100
RESTART_FIRST_MS = 900

STEPS = {
    "A": (("E1.1", "sensor vibration count"), ("E1.2", "PdM Result count and timing"),
          ("E1.3", "PdM Spectrum count"), ("E1.4", "DB sensor_chunk"), ("E1.5", "DB equipment_state")),
    "B": (("E2.1", "fault level 6 applied"), ("E2.2", "fake renderer 20 products"),
          ("E2.3", "Product Created for each product"), ("E2.4", "Vision Result within 2 s"),
          ("E2.5", "Vision Result model judgement"), ("E2.6", "DB product and inspection"),
          ("E2.7", "WARNING alarm"), ("E2.8", "DB alarm WARNING")),
    "C": (("E3.1", "fault level 10 applied"), ("E3.2", "CRITICAL PdM Result"), ("E3.3", "CRITICAL alarm"),
          ("E3.4", "interlock STOP"), ("E3.5", "line stopped by the STOP"), ("E3.6", "no PdM output while stopped"),
          ("E3.7", "DB control STOP and alarm CRITICAL")),
    "D": (("E3.8", "fault level 0 and operator START"), ("E3.9", "Conveyor Control START"),
          ("E3.10", "line running by the START"), ("E3.11", "first PdM Result after restart"),
          ("E3.12", "no alarm and no stopped-window PdM Result"), ("E3.13", "DB control START")),
    "E": (("EE.1", "fault level 3 applied"), ("EE.2", "fault level 6 applied"), ("EE.3", "fake renderer 150 products"),
          ("EE.4", "no CRITICAL in phase E")),
}
STEP_NAMES = {sid: name for steps in STEPS.values() for sid, name in steps}
NOT_RUN = "not run (earlier step failed: %s)"


def check(sid, passed, detail, measured=None):
    return Check(sid, STEP_NAMES[sid], bool(passed), detail, dict(measured or {}))


def not_run(sid, cause):
    return Check(sid, STEP_NAMES[sid], False, NOT_RUN % cause, {"not_run": True})


class Chain:
    """단계 연쇄. 한 단계가 실패하면 뒤 단계는 실행하지 않고 "실행 안 됨"으로 기록한다(D-26)."""

    def __init__(self):
        self.checks = []
        self.failed = None

    @property
    def ok(self):
        return self.failed is None

    def step(self, sid, fn):
        """fn() -> Check 또는 (Check, 값). 앞 단계가 실패했으면 fn을 부르지 않고 None."""
        if self.failed is not None:
            self.checks.append(not_run(sid, self.failed))
            return None
        out = fn()
        c, value = out if isinstance(out, tuple) else (out, None)
        self.checks.append(c)
        if not c.passed:
            self.failed = sid
        return value

    def skip_phases(self, *phases):
        """뒤 구간의 모든 단계를 실행 안 됨으로 둔다(앞 단계가 실패했을 때)."""
        cause = self.failed or "-"
        for ph in phases:
            for sid, _ in STEPS[ph]:
                self.checks.append(not_run(sid, cause))


# ---------------------------------------------------------------- 공통

def _of(msgs, iface):
    return [m for m in msgs if isinstance(m.parsed, dict) and contract.interface_of(m.topic) == iface]


def _ts(m, key="timestamp"):
    try:
        return timefmt.parse_ms(m.parsed.get(key))
    except (ValueError, TypeError):
        return None


def sensors(msgs, sensor_id=SENSOR_ID):
    return [m for m in _of(msgs, contract.SENSOR) if m.parsed.get("sensor_id") == sensor_id]


def results(msgs, sensor_id=SENSOR_ID):
    """PdM Result. QoS 1 중복은 같은 (sensor_id, timestamp)의 첫 수신만."""
    seen, out = set(), []
    for m in _of(msgs, contract.PDM_RESULT):
        key = m.parsed.get("timestamp")
        if m.parsed.get("sensor_id") == sensor_id and key not in seen:
            seen.add(key)
            out.append(m)
    return out


def spectra(msgs, sensor_id=SENSOR_ID):
    return [m for m in _of(msgs, contract.SPECTRUM) if m.parsed.get("sensor_id") == sensor_id]


def line_statuses(msgs):
    return [m for m in _of(msgs, contract.LINE) if m.parsed.get("online") is True]


def alarms(msgs, sensor_id=SENSOR_ID):
    seen, out = set(), []
    for m in _of(msgs, contract.ALARM):
        aid = m.parsed.get("alarm_id")
        if m.parsed.get("sensor_id") == sensor_id and aid not in seen:
            seen.add(aid)
            out.append(m)
    return out


def controls(msgs):
    seen, out = set(), []
    for m in _of(msgs, contract.CONVEYOR):
        cid = m.parsed.get("command_id")
        if cid not in seen:
            seen.add(cid)
            out.append(m)
    return out


def products(msgs):
    seen, out = set(), []
    for m in _of(msgs, contract.PRODUCT):
        pid = m.parsed.get("product_id")
        if pid not in seen:
            seen.add(pid)
            out.append(m)
    return out


def visions(msgs):
    seen, out = set(), []
    for m in _of(msgs, contract.VISION):
        pid = m.parsed.get("product_id")
        if pid not in seen:
            seen.add(pid)
            out.append(m)
    return out


def within(msgs, start, end):
    """수신 단조 시각이 [start, end]인 메시지."""
    return [m for m in msgs if start <= m.rx_mono <= end]


def _first(msgs, pred):
    for m in sorted(msgs, key=lambda x: x.rx_mono):
        if pred(m):
            return m
    return None


def previous_result(msgs, ts_ms, sensor_id=SENSOR_ID):
    """같은 센서에서 timestamp가 ts_ms보다 작은 PR 중 가장 늦은 것(timestamp 순). 없으면 None."""
    best = None
    for m in results(msgs, sensor_id):
        t = _ts(m)
        if t is not None and t < ts_ms and (best is None or t > _ts(best)):
            best = m
    return best


def nearest_rank(values, p):
    s = sorted(values)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)] if s else None


def _limit(items, n=contract.DETAIL_LIMIT):
    return "; ".join(items[:n]) + ("; ..." if len(items) > n else "")


# ---------------------------------------------------------------- 구간 A (E1.x)

def e1_1(msgs, start, end, sensor_id=SENSOR_ID):
    got = sensors(within(msgs, start, end), sensor_id)
    seqs = [m.parsed.get("seq") for m in got if contract.is_int(m.parsed.get("seq"))]
    gaps = sum(max(0, b - a - 1) for a, b in zip(seqs, seqs[1:]))
    lo, hi = E1_SENSOR_RANGE
    ok = lo <= len(got) <= hi and gaps <= E1_SEQ_GAP_MAX
    return check("E1.1", ok, "%d chunks (need %d..%d), seq gaps %d (max %d)" % (len(got), lo, hi, gaps, E1_SEQ_GAP_MAX),
                 {"count": len(got), "seq_gaps": gaps})


def e1_2(msgs, start, end, sensor_id=SENSOR_ID):
    got = results(within(msgs, start, end), sensor_id)
    lo, hi = E1_PR_RANGE
    problems = []
    if not lo <= len(got) <= hi:
        problems.append("%d PdM Results (need %d..%d)" % (len(got), lo, hi))
    for m in got:
        if m.parsed.get("state") != "NORMAL":
            problems.append("#%s state %s" % (m.seq, m.parsed.get("state")))
        ts, ws = _ts(m), _ts(m, "window_start")
        if ts is None or ws is None or abs(ts - ws - E1_WINDOW_MS) > E1_TOL_MS:
            problems.append("#%s timestamp - window_start is not %d ± %d ms" % (m.seq, E1_WINDOW_MS, E1_TOL_MS))
    stamps = sorted(t for t in (_ts(m) for m in got) if t is not None)
    for a, b in zip(stamps, stamps[1:]):
        if abs(b - a - E1_HOP_MS) > E1_TOL_MS:
            problems.append("hop %s -> %s is %d ms (need %d ± %d)" % (timefmt.iso_ms(a), timefmt.iso_ms(b), b - a,
                                                                      E1_HOP_MS, E1_TOL_MS))
    return check("E1.2", not problems, _limit(problems) or "%d PdM Results, all NORMAL" % len(got), {"count": len(got)})


def e1_3(msgs, start, end, sensor_id=SENSOR_ID):
    n = len(spectra(within(msgs, start, end), sensor_id))
    lo, hi = E1_SPECTRUM_RANGE
    return check("E1.3", lo <= n <= hi, "%d PdM Spectrum (need %d..%d)" % (n, lo, hi), {"count": n})


def e1_chunk_range(msgs, start, end, sensor_id=SENSOR_ID):
    """E1.4 조회 범위: 구간의 첫·마지막 chunk timestamp 문자열. 없으면 None."""
    stamps = sorted((_ts(m), m.parsed["timestamp"]) for m in sensors(within(msgs, start, end), sensor_id) if _ts(m) is not None)
    return (stamps[0][1], stamps[-1][1]) if stamps else None


def e1_4(msgs, start, end, rows, sensor_id=SENSOR_ID):
    """rows: `select_sensor_chunks` 결과 [{ts, seq, fault_level}]."""
    observed = {m.parsed["timestamp"]: m.parsed.get("seq") for m in sensors(within(msgs, start, end), sensor_id)}
    db = {r.get("ts"): r for r in rows}
    problems = []
    if len(rows) < E1_DB_MIN_ROWS:
        problems.append("%d sensor_chunk rows (need >= %d)" % (len(rows), E1_DB_MIN_ROWS))
    for ts, r in sorted(db.items()):
        if ts in observed and r.get("seq") != observed[ts]:
            problems.append("%s seq %r in DB, %r observed" % (ts, r.get("seq"), observed[ts]))
        if r.get("fault_level") != 0:
            problems.append("%s fault_level %r (need 0)" % (ts, r.get("fault_level")))
    measured = {"rows": len(rows), "observer_only": len(set(observed) - set(db)), "db_only": len(set(db) - set(observed))}
    return check("E1.4", not problems, _limit(problems) or "%d rows" % len(rows), measured)


def e1_result_range(msgs, start, end, sensor_id=SENSOR_ID):
    stamps = sorted((_ts(m), m.parsed["timestamp"]) for m in results(within(msgs, start, end), sensor_id) if _ts(m) is not None)
    return (stamps[0][1], stamps[-1][1]) if stamps else None


def e1_5(msgs, start, end, rows, sensor_id=SENSOR_ID):
    """rows: `select_equipment_states` 결과 [{ts, state, health_index, anomaly_score}]."""
    db = {r.get("ts"): r for r in rows}
    got = results(within(msgs, start, end), sensor_id)
    problems = []
    for m in got:
        r = db.get(m.parsed.get("timestamp"))
        if r is None:
            problems.append("no equipment_state row for %s" % m.parsed.get("timestamp"))
            continue
        if r.get("state") != m.parsed.get("state") or r.get("health_index") != m.parsed.get("health_index"):
            problems.append("%s DB %s/%r, PdM Result %s/%r" % (m.parsed["timestamp"], r.get("state"), r.get("health_index"),
                                                              m.parsed.get("state"), m.parsed.get("health_index")))
        score = r.get("anomaly_score")
        if not (contract.is_num(score) and abs(score - m.parsed.get("anomaly_score", math.inf)) <= SCORE_TOL):
            problems.append("%s anomaly_score DB %r, PdM Result %r" % (m.parsed["timestamp"], score, m.parsed.get("anomaly_score")))
    if not got:
        problems.append("no PdM Result in phase A")
    return check("E1.5", not problems, _limit(problems) or "%d rows match" % len(got), {"results": len(got)})


# ---------------------------------------------------------------- Fault Level, fake renderer (B, C, D, E 공통)

def find_fault_ls(msgs, after, level):
    """after 이후 받은 `fault_level == level` LS."""
    return _first(line_statuses(msgs), lambda m: m.rx_mono >= after and m.parsed.get("fault_level") == level)


def judge_fault_level(sid, http, msgs, level, limit=FAULT_LS_S):
    """PUT이 200이고, 요청을 보낸 뒤 받은 `fault_level == level` LS가 응답 + limit초 안에 있다. (Check, LS)."""
    if http is None or http.status != 200:
        return check(sid, False, "PUT fault-level %d returned %s %s" % (level, getattr(http, "status", None),
                                                                        getattr(http, "error", None) or "")), None
    ls = find_fault_ls(msgs, http.t_sent, level)
    if ls is None or ls.rx_mono > http.t_mono + limit:
        delay = None if ls is None else ls.rx_mono - http.t_mono
        return check(sid, False, "no Line Status with fault_level %d within %.1f s of the PUT response%s"
                     % (level, limit, "" if delay is None else " (came after %.3f s)" % delay)), None
    delay = max(0.0, ls.rx_mono - http.t_mono)
    return check(sid, True, "Line Status #%s fault_level %d after %.3f s" % (ls.seq, level, delay),
                 {"delay_s": round(delay, 3)}), ls


def judge_fake_renderer(sid, result, count, limit):
    if result is None:
        return check(sid, False, "fake renderer did not run")
    elapsed = result.t_end - result.t_start
    ok = result.returncode == 0 and result.error is None and len(result.product_ids) == count and elapsed <= limit
    detail = "exit %d, %d product_ids (need %d), %.1f s (limit %.0f s)%s" % (
        result.returncode, len(result.product_ids), count, elapsed, limit, "; " + result.error if result.error else "")
    return check(sid, ok, detail, {"products": len(result.product_ids), "elapsed_s": round(elapsed, 3)})


# ---------------------------------------------------------------- 구간 B (E2.x)

def e2_1(http, msgs):
    return judge_fault_level("E2.1", http, msgs, 6)


def e2_2(result):
    return judge_fake_renderer("E2.2", result, E2_COUNT, E2_RENDER_TIMEOUT_S)


def e2_3(msgs, product_ids, phase_start, render_end):
    """product_ids 각각의 Product Created를 fake renderer 종료 + 2초 안에 받았고, 구간 동안 그 밖의 것은 없다."""
    limit = render_end + E2_PC_AFTER_RENDER_S
    got = {m.parsed.get("product_id"): m for m in products(within(msgs, phase_start, limit))}
    missing = [p for p in product_ids if p not in got]
    extra = sorted(set(got) - set(product_ids))
    problems = ["no Product Created for %s" % p for p in missing] + ["unexpected Product Created %s" % p for p in extra]
    return check("E2.3", not problems, _limit(problems) or "%d Product Created" % len(product_ids),
                 {"received": len(got), "missing": len(missing), "extra": len(extra)})


def e2_4(msgs, phase=None):
    """실행 전체의 모든 Product Created에 같은 product_id의 Vision Result가 t(PC) + 2초 안에 온다.

    Vision Result가 먼저 와도 통과(지연 0). phase=(start, end)가 있으면 그 구간 PC의 지연 p50·max를 measured에.
    """
    vr = {m.parsed.get("product_id"): m for m in visions(msgs)}
    problems, delays = [], []
    for pc in products(msgs):
        pid = pc.parsed.get("product_id")
        v = vr.get(pid)
        if v is None or v.rx_mono > pc.rx_mono + VISION_S:
            problems.append("%s: %s" % (pid, "no Vision Result" if v is None else
                                        "Vision Result after %.3f s" % (v.rx_mono - pc.rx_mono)))
            continue
        if phase is None or phase[0] <= pc.rx_mono <= phase[1]:
            delays.append(max(0.0, v.rx_mono - pc.rx_mono))
    measured = {"products": len(products(msgs)), "p50_s": None, "max_s": None}
    if delays:
        measured.update(p50_s=round(nearest_rank(delays, 50), 3), max_s=round(max(delays), 3))
    return check("E2.4", not problems, _limit(problems) or "%d products, all within %.1f s" % (measured["products"], VISION_S),
                 measured)


def ground_truth_rows(text):
    """products.jsonl의 `\\n`으로 끝난 줄 → {product_id: 행} (같은 번호가 여럿이면 목록의 첫 행)."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", "replace")
    rows = {}
    for line in (text or "").split("\n")[:-1]:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.setdefault(row.get("product_id"), row)
    return rows


def e2_5(msgs, product_ids, ground_truth):
    """모델 판정이므로 값을 비교하지 않는다(Shared ISSUE-41b0b91f). fake renderer 이미지는 회색 단색이라
    정답과의 일치는 판정 기준이 아니고 `measured`에만 둔다. 정확도는 Vision의 별도 평가(mAP@0.5)가 맡는다."""
    gt = ground_truth_rows(ground_truth)
    vr = {m.parsed.get("product_id"): m for m in visions(msgs)}
    problems, defects, agree = [], 0, 0
    for pid in product_ids:
        v, row = vr.get(pid), gt.get(pid)
        if v is None or row is None:
            problems.append("%s: %s" % (pid, "no Vision Result" if v is None else "no ground truth line"))
            continue
        if v.parsed.get("judgement_source") != contract.JUDGEMENT_SOURCE:
            problems.append("%s: judgement_source %r" % (pid, v.parsed.get("judgement_source")))
        if v.parsed.get("defect") is True:
            defects += 1
        if v.parsed.get("defect") == row.get("defect") and v.parsed.get("defect_type") == row.get("defect_type"):
            agree += 1
    return check("E2.5", not problems, _limit(problems) or "%d judged by %s" % (len(product_ids), contract.JUDGEMENT_SOURCE),
                 {"defects": defects, "ground_truth_agree": agree})


def e2_6(msgs, product_ids, product_rows, inspection_rows):
    """product_rows: `select_products`, inspection_rows: `select_inspections` 결과."""
    problems = []
    prod_count = {}
    for r in product_rows:
        prod_count[r.get("product_id")] = prod_count.get(r.get("product_id"), 0) + 1
    insp = {}
    for r in inspection_rows:
        insp.setdefault(r.get("product_id"), []).append(r)
    vr = {m.parsed.get("product_id"): m for m in visions(msgs)}
    prs = {m.parsed.get("timestamp"): m for m in results(msgs)}
    for pid in product_ids:
        if prod_count.get(pid, 0) != 1:
            problems.append("%s: %d product rows" % (pid, prod_count.get(pid, 0)))
        rows = insp.get(pid, [])
        if len(rows) != 1:
            problems.append("%s: %d inspection rows" % (pid, len(rows)))
            continue
        r, v = rows[0], vr.get(pid)
        if v is None:
            problems.append("%s: no Vision Result to compare" % pid)
            continue
        for col, key in (("ts", "timestamp"), ("image_path", "image_path"), ("defect", "defect"), ("defect_type", "defect_type"),
                         ("bbox", "bbox"), ("judgement_source", "judgement_source")):
            if r.get(col) != v.parsed.get(key):
                problems.append("%s %s: DB %r, Vision %r" % (pid, key, r.get(col), v.parsed.get(key)))
        dc, vc = r.get("confidence"), v.parsed.get("confidence")
        if (dc is None) != (vc is None) or (dc is not None and abs(dc - vc) > CONFIDENCE_TOL):
            problems.append("%s confidence: DB %r, Vision %r" % (pid, dc, vc))
        hi = r.get("health_index_at_time")
        if hi is None:
            problems.append("%s: health_index_at_time is null" % pid)
            continue
        try:
            pdm_ts, ts = timefmt.parse_ms(r.get("pdm_ts")), timefmt.parse_ms(r.get("ts"))
        except (ValueError, TypeError):
            problems.append("%s: pdm_timestamp_at_time %r" % (pid, r.get("pdm_ts")))
            continue
        if not ts - PDM_AT_TIME_S * 1000 <= pdm_ts <= ts:
            problems.append("%s: pdm_timestamp_at_time %s not in [timestamp - 5 s, timestamp]" % (pid, r.get("pdm_ts")))
        pr = prs.get(r.get("pdm_ts"))
        if pr is None:
            problems.append("%s: no observed PdM Result at %s" % (pid, r.get("pdm_ts")))
        elif pr.parsed.get("health_index") != hi:
            problems.append("%s: health_index_at_time %r, PdM Result %r" % (pid, hi, pr.parsed.get("health_index")))
    return check("E2.6", not problems, _limit(problems) or "%d products recorded" % len(product_ids),
                 {"product_rows": len(product_rows), "inspection_rows": len(inspection_rows)})


def find_first_state(msgs, after, states, sensor_id=SENSOR_ID):
    return _first(results(msgs, sensor_id), lambda m: m.rx_mono >= after and m.parsed.get("state") in states)


def judge_alarm(sid, msgs, trigger, severity, sensor_id=SENSOR_ID):
    """trigger PR과 같은 timestamp, severity, previous_state = 직전 PR state인 Alarm Event가 t(trigger) + 2초 안. (Check, Alarm)."""
    prev = previous_result(msgs, _ts(trigger), sensor_id)
    want_prev = prev.parsed.get("state") if prev is not None else None
    cands = [a for a in alarms(msgs, sensor_id) if a.parsed.get("timestamp") == trigger.parsed.get("timestamp")]
    if not cands:
        return check(sid, False, "no Alarm Event for PdM Result %s" % trigger.parsed.get("timestamp")), None
    a = cands[0]
    problems = []
    if a.rx_mono > trigger.rx_mono + ALARM_S:
        problems.append("Alarm Event after %.3f s (limit %.1f s)" % (a.rx_mono - trigger.rx_mono, ALARM_S))
    if a.parsed.get("severity") != severity:
        problems.append("severity %r (need %s)" % (a.parsed.get("severity"), severity))
    if a.parsed.get("previous_state") != want_prev:
        problems.append("previous_state %r, previous PdM Result state %r" % (a.parsed.get("previous_state"), want_prev))
    delay = max(0.0, a.rx_mono - trigger.rx_mono)
    return check(sid, not problems, _limit(problems) or "Alarm %s %s after %.3f s" % (a.parsed.get("alarm_id"), severity, delay),
                 {"delay_s": round(delay, 3), "previous_state": want_prev}), (a if not problems else None)


def e2_7(msgs, ls6, phase_end, sensor_id=SENSOR_ID):
    """(Check, Alarm Event). phase_end: 구간 B 끝(단조 시각)."""
    w = find_first_state(msgs, ls6.rx_mono, ("WARNING", "CRITICAL"), sensor_id)
    if w is None or w.rx_mono > ls6.rx_mono + WARNING_PR_S:
        return check("E2.7", False, "no WARNING/CRITICAL PdM Result within %.0f s of LS6" % WARNING_PR_S), None
    if w.parsed.get("state") != "WARNING":
        return check("E2.7", False, "first non-normal PdM Result %s is %s, not WARNING"
                     % (w.parsed.get("timestamp"), w.parsed.get("state"))), None
    c, alarm = judge_alarm("E2.7", msgs, w, "WARNING", sensor_id)
    if not c.passed:
        return c, None
    in_phase = within(msgs, ls6.rx_mono, phase_end)
    others = [a for a in alarms(in_phase, sensor_id) if a.parsed.get("alarm_id") != alarm.parsed.get("alarm_id")]
    critical = [m for m in results(in_phase, sensor_id) if m.parsed.get("state") == "CRITICAL"]
    problems = ["other Alarm Event %s" % a.parsed.get("alarm_id") for a in others] + \
               ["CRITICAL PdM Result %s" % m.parsed.get("timestamp") for m in critical]
    if problems:
        return check("E2.7", False, _limit(problems), c.measured), None
    return c, alarm


def judge_alarm_row(sid, alarm, rows, severity):
    aid = alarm.parsed.get("alarm_id")
    match = [r for r in rows if r.get("alarm_id") == aid]
    ok = len(match) == 1 and match[0].get("severity") == severity
    return check(sid, ok, "alarm row %s: %s" % (aid, match[0].get("severity") if match else "missing"))


def e2_8(alarm, rows):
    return judge_alarm_row("E2.8", alarm, rows, "WARNING")


# ---------------------------------------------------------------- 구간 C (E3.1~E3.7)

def e3_1(http, msgs):
    return judge_fault_level("E3.1", http, msgs, 10)


def e3_2(msgs, ls10, sensor_id=SENSOR_ID):
    r = find_first_state(msgs, ls10.rx_mono, ("CRITICAL",), sensor_id)
    if r is None or r.rx_mono > ls10.rx_mono + CRITICAL_PR_S:
        return check("E3.2", False, "no CRITICAL PdM Result within %.0f s of LS10" % CRITICAL_PR_S), None
    delay = r.rx_mono - ls10.rx_mono
    return check("E3.2", True, "CRITICAL PdM Result %s after %.3f s" % (r.parsed.get("timestamp"), delay),
                 {"delay_s": round(delay, 3)}), r


def e3_3(msgs, r, phase_start, phase_end, sensor_id=SENSOR_ID):
    c, alarm = judge_alarm("E3.3", msgs, r, "CRITICAL", sensor_id)
    if not c.passed:
        return c, None
    crit = [a for a in alarms(within(msgs, phase_start, phase_end), sensor_id) if a.parsed.get("severity") == "CRITICAL"]
    if len(crit) != 1:
        return check("E3.3", False, "%d CRITICAL Alarm Events in phase C (need 1)" % len(crit), c.measured), None
    return c, alarm


def e3_4(msgs, r, after):
    """after(보통 t(LS10)) 이후 받은 STOP·INTERLOCK_CRITICAL Conveyor Control이 t(R) + 2초 안. (Check, S)."""
    s = _first(controls(msgs), lambda m: m.rx_mono >= after and m.parsed.get("command") == "STOP"
               and m.parsed.get("reason") == "INTERLOCK_CRITICAL")
    if s is None or s.rx_mono > r.rx_mono + STOP_S:
        return check("E3.4", False, "no interlock STOP within %.1f s of the CRITICAL PdM Result%s"
                     % (STOP_S, "" if s is None else " (came after %.3f s)" % (s.rx_mono - r.rx_mono))), None
    delay = max(0.0, s.rx_mono - r.rx_mono)
    return check("E3.4", True, "STOP %s after %.3f s" % (s.parsed.get("command_id"), delay),
                 {"delay_s": round(delay, 3)}), s


def find_command_ls(msgs, command_id, **want):
    def ok(m):
        lc = m.parsed.get("last_command")
        if not isinstance(lc, dict) or lc.get("command_id") != command_id:
            return False
        for k, v in want.items():
            if k in ("conveyor", "motor_rpm"):
                if m.parsed.get(k) != v:
                    return False
            elif lc.get(k) != v:
                return False
        return True
    return _first(line_statuses(msgs), ok)


def e3_5(msgs, s):
    ls = find_command_ls(msgs, s.parsed.get("command_id"), source="mqtt", result="APPLIED", reason="INTERLOCK_CRITICAL",
                         conveyor="STOPPED", motor_rpm=0)
    if ls is None or ls.rx_mono > s.rx_mono + STOPPED_LS_S:
        return check("E3.5", False, "no STOPPED Line Status for command %s within %.1f s"
                     % (s.parsed.get("command_id"), STOPPED_LS_S)), None
    delay = max(0.0, ls.rx_mono - s.rx_mono)
    return check("E3.5", True, "Line Status #%s STOPPED after %.3f s" % (ls.seq, delay), {"delay_s": round(delay, 3)}), ls


def e3_6(msgs, lss, sensor_id=SENSOR_ID):
    """t(LSs) 뒤 3초 동안 window_start ≥ LSs.ts인 PR과 PdM Spectrum을 받지 않는다."""
    stop_ts = _ts(lss)
    quiet = within(msgs, lss.rx_mono, lss.rx_mono + STOPPED_QUIET_S)
    bad = [m for m in results(quiet, sensor_id) + spectra(quiet, sensor_id)
           if _ts(m, "window_start") is not None and _ts(m, "window_start") >= stop_ts]
    return check("E3.6", not bad, _limit(["%s window_start %s" % (m.topic, m.parsed.get("window_start")) for m in bad])
                 or "no PdM output with window_start >= %s" % lss.parsed.get("timestamp"), {"published": len(bad)})


def e3_7(s, r, control_rows, alarm, alarm_rows):
    problems = []
    rows = [x for x in control_rows if x.get("command_id") == s.parsed.get("command_id")]
    want = {"origin": "operations", "command": "STOP", "reason": "INTERLOCK_CRITICAL", "result": "APPLIED",
            "trigger_ts": r.parsed.get("timestamp")}
    if len(rows) != 1:
        problems.append("%d control rows for %s" % (len(rows), s.parsed.get("command_id")))
    else:
        problems += ["control %s %r (need %r)" % (k, rows[0].get(k), v) for k, v in want.items() if rows[0].get(k) != v]
    a = judge_alarm_row("E3.7", alarm, alarm_rows, "CRITICAL")
    if not a.passed:
        problems.append(a.detail)
    return check("E3.7", not problems, _limit(problems) or "control STOP and alarm CRITICAL recorded")


# ---------------------------------------------------------------- 구간 D (E3.8~E3.13)

def e3_8(put, msgs, post):
    """PUT 0 → LS fault_level 0 (2초), POST START 202와 command_id (응답 2초 안). (Check, (LS0, command_id))."""
    c, ls0 = judge_fault_level("E3.8", put, msgs, 0)
    if not c.passed:
        return c, None
    if post is None or post.status != 202 or not isinstance(post.body, dict) \
            or not isinstance(post.body.get("command_id"), str) or not post.body.get("command_id"):
        return check("E3.8", False, "POST /api/conveyor START returned %s %s" % (getattr(post, "status", None),
                                                                                (getattr(post, "text", "") or "")[:200])), None
    if post.elapsed_s > POST_S:
        return check("E3.8", False, "POST /api/conveyor took %.3f s (limit %.1f s)" % (post.elapsed_s, POST_S)), None
    cid = post.body["command_id"]
    return check("E3.8", True, "fault level 0 applied; START accepted as %s" % cid,
                 {"ls_delay_s": c.measured.get("delay_s"), "post_s": round(post.elapsed_s, 3)}), (ls0, cid)


def e3_9(msgs, post, command_id):
    cc = _first(controls(msgs), lambda m: m.parsed.get("command_id") == command_id)
    if cc is None or cc.rx_mono > post.t_mono + POST_S:
        return check("E3.9", False, "no Conveyor Control %s within %.1f s of the POST response" % (command_id, POST_S)), None
    problems = ["%s %r (need %s)" % (k, cc.parsed.get(k), v) for k, v in (("command", "START"), ("reason", "OPERATOR_START"))
                if cc.parsed.get(k) != v]
    if problems:
        return check("E3.9", False, _limit(problems)), None
    delay = max(0.0, cc.rx_mono - post.t_mono)
    return check("E3.9", True, "START %s after %.3f s" % (command_id, delay), {"delay_s": round(delay, 3)}), cc


def e3_10(msgs, cc):
    cid = cc.parsed.get("command_id")
    ls = find_command_ls(msgs, cid, result="APPLIED", conveyor="RUNNING")
    if ls is None or ls.rx_mono > cc.rx_mono + START_LS_S:
        return check("E3.10", False, "no RUNNING Line Status for command %s within %.1f s" % (cid, START_LS_S)), None
    delay = max(0.0, ls.rx_mono - cc.rx_mono)
    return check("E3.10", True, "Line Status #%s RUNNING after %.3f s" % (ls.seq, delay), {"delay_s": round(delay, 3)}), ls


def e3_11(msgs, lsr, warnings, sensor_id=SENSOR_ID):
    """t(LSr) 뒤 받은 PR 중 window_start ≥ LSr.ts − 100 ms인 첫 PR: timestamp ≥ LSr.ts + 900 ms, NORMAL, t(LSr) + 5초 안.

    그보다 이른 window_start의 PR이 t(LSr) 뒤 늦게 오면 warnings에 적는다. (Check, PR)."""
    lsr_ts = _ts(lsr)
    late = []
    first = None
    for m in sorted(results(msgs, sensor_id), key=lambda x: x.rx_mono):
        if m.rx_mono < lsr.rx_mono:
            continue
        ws = _ts(m, "window_start")
        if ws is None:
            continue
        if ws >= lsr_ts - RESTART_EARLY_MS:
            first = m
            break
        late.append("%s (window_start %s)" % (m.parsed.get("timestamp"), m.parsed.get("window_start")))
    if late:
        warnings.append("E3.11: %d PdM Result(s) with pre-restart windows arrived after LSr: %s" % (len(late), _limit(late)))
    if first is None or first.rx_mono > lsr.rx_mono + RESTART_PR_S:
        return check("E3.11", False, "no restart-window PdM Result within %.0f s of LSr" % RESTART_PR_S), None
    problems = []
    if _ts(first) < lsr_ts + RESTART_FIRST_MS:
        problems.append("timestamp %s is earlier than LSr.ts + %d ms" % (first.parsed.get("timestamp"), RESTART_FIRST_MS))
    if first.parsed.get("state") != "NORMAL":
        problems.append("state %s (need NORMAL)" % first.parsed.get("state"))
    return check("E3.11", not problems, _limit(problems) or "first restart result %s NORMAL" % first.parsed.get("timestamp"),
                 {"delay_s": round(first.rx_mono - lsr.rx_mono, 3), "late_results": len(late)}), first


def e3_12(msgs, lss, lsr, phase_start, phase_end, sensor_id=SENSOR_ID):
    """구간 D에 Alarm Event가 없고, window_start가 [LSs.ts, LSr.ts − 100 ms]인 PR이 실행 전체에 없다."""
    lo, hi = _ts(lss), _ts(lsr) - RESTART_EARLY_MS
    problems = ["Alarm Event %s in phase D" % a.parsed.get("alarm_id") for a in alarms(within(msgs, phase_start, phase_end), sensor_id)]
    for m in results(msgs, sensor_id):
        ws = _ts(m, "window_start")
        if ws is not None and lo <= ws <= hi:
            problems.append("PdM Result %s has a stopped window (window_start %s)" % (m.parsed.get("timestamp"),
                                                                                    m.parsed.get("window_start")))
    return check("E3.12", not problems, _limit(problems) or "no alarm, no stopped-window result")


def e3_13(command_id, control_rows):
    rows = [x for x in control_rows if x.get("command_id") == command_id]
    want = {"origin": "operations", "command": "START", "reason": "OPERATOR_START", "result": "APPLIED"}
    if len(rows) != 1:
        return check("E3.13", False, "%d control rows for %s" % (len(rows), command_id))
    problems = ["control %s %r (need %r)" % (k, rows[0].get(k), v) for k, v in want.items() if rows[0].get(k) != v]
    return check("E3.13", not problems, _limit(problems) or "control START recorded")


# ---------------------------------------------------------------- 구간 E

def ee_4(msgs, start, end, sensor_id=SENSOR_ID):
    """구간 E에 CRITICAL PR과 Conveyor Control이 없다."""
    span = within(msgs, start, end)
    bad = ["CRITICAL PdM Result %s" % m.parsed.get("timestamp") for m in results(span, sensor_id)
           if m.parsed.get("state") == "CRITICAL"]
    bad += ["Conveyor Control %s %s" % (m.parsed.get("command"), m.parsed.get("command_id")) for m in controls(span)]
    return check("EE.4", not bad, _limit(bad) or "no CRITICAL result and no conveyor command", {"violations": len(bad)})
