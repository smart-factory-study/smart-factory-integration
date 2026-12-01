"""Shared 계약 준수 검사 K-01~K-13 (docs/spec/04-contract.md).

기준: Shared `f33817571b377dfeeb843d5d5dc49f5f4a55b3ea` docs/INTERFACES.md, docs/CONVENTIONS.md.
CONTRACT_REF는 SHARED_CONFIG.json의 contract_ref와 같아야 한다(make static S-1).

판정 함수는 관찰기 기록(observer.Msg 목록)과 조회 결과만 받는 순수 함수다. 각 검사의 결과는
report.Check이고, 실패 detail에는 처음 5건(Topic, 수신 순번, 이유)과 총 건수를 적는다.
관찰 공백·QoS 1 중복처럼 실패가 아닌 사실은 호출자가 준 warnings 목록에 문자열로 더한다.
"""

import json
import math
import re

from sf_integration import jpeg, timefmt
from sf_integration.report import Check

CONTRACT_REF = "f33817571b377dfeeb843d5d5dc49f5f4a55b3ea"
JUDGEMENT_SOURCE = "YOLOV8"  # Shared INTERFACES Vision Result. 통합 구성은 모델 판정만 쓴다

SENSOR_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
PRODUCT_ID_RE = re.compile(r"P-[0-9]{8}")
ALARM_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")

SENSOR = "Sensor Vibration"
PRODUCT = "Product Created"
PDM_RESULT = "PdM Result"
SPECTRUM = "PdM Spectrum"
VISION = "Vision Result"
ALARM = "Alarm Event"
CONVEYOR = "Conveyor Control"
LINE = "Line Status"

# 1절 표: (Interface, Topic 정규식, QoS, retain)
TOPICS = (
    (SENSOR, re.compile(r"factory/sensor/([^/]+)/vibration"), 0, False),
    (PRODUCT, re.compile(r"factory/product/created"), 1, False),
    (PDM_RESULT, re.compile(r"factory/pdm/result"), 1, False),
    (SPECTRUM, re.compile(r"factory/pdm/spectrum"), 0, False),
    (VISION, re.compile(r"factory/vision/result"), 1, False),
    (ALARM, re.compile(r"factory/alarm/event"), 1, False),
    (CONVEYOR, re.compile(r"factory/control/conveyor"), 1, False),
    (LINE, re.compile(r"factory/line/status"), 1, True),
)
LINE_STATUS_TOPIC = "factory/line/status"

CHECK_NAMES = {
    "K-01": "topic names",
    "K-02": "encoding and schema_version",
    "K-03": "fields, types and enums",
    "K-04": "timestamp format",
    "K-05": "identifiers",
    "K-06": "value relations within an interface",
    "K-07": "preservation and correspondence across interfaces",
    "K-08": "no ground truth fields",
    "K-09": "image reference paths",
    "K-10": "image and ground truth records",
    "K-11": "conveyor control result",
    "K-12": "runtime definition",
    "K-13": "QoS and retain",
}
MESSAGE_CHECKS = ("K-01", "K-02", "K-03", "K-04", "K-05", "K-06", "K-07", "K-08", "K-09", "K-11")

STATES = ("NORMAL", "CAUTION", "WARNING", "CRITICAL")
DEFECT_TYPES = ("scratch", "dent", "contamination")

# 6절: Shared INTERFACES Ground Truth 표의 필드와 Interface별 허용
GROUND_TRUTH_FIELDS = ("image_size", "spawned_at", "fault_level", "severity", "defect_probability",
                       "defect", "defect_type", "bbox", "defect_params", "render_seed")
GROUND_TRUTH_ALLOWED = {
    VISION: {"defect", "defect_type", "bbox"},
    LINE: {"fault_level"},
}

SENSOR_ARRAYS = ("vibration_x", "vibration_y", "vibration_z")
SPECTRUM_ARRAYS = ("spectrum_x", "spectrum_y", "spectrum_z", "envelope_x", "envelope_y", "envelope_z")
SENSOR_ARRAY_LEN = 1000
CHUNK_MS = 100
CONVEYOR_RESULT_DEADLINE_S = 2.0
DETAIL_LIMIT = 5


# ---------------------------------------------------------------- 공통

def interface_of(topic):
    """Topic이 1절 표의 어느 Interface인지. 없으면 None. Sensor는 경로의 sensor_id가 K-05 형식이어야 한다."""
    for name, pattern, _, _ in TOPICS:
        m = pattern.fullmatch(topic)
        if m and (name != SENSOR or SENSOR_ID_RE.fullmatch(m.group(1))):
            return name
    return None


def expected_qos(topic):
    name = interface_of(topic)
    for iface, _, qos, _ in TOPICS:
        if iface == name:
            return qos
    return None


def _reject_constant(name):
    raise ValueError("non-JSON constant %s" % name)


def parse_payload(raw):
    """(dict, None) 또는 (None, 이유). UTF-8 JSON 객체 하나만 받는다(NaN·Infinity 거부)."""
    try:
        text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw
        obj = json.loads(text, parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as exc:
        return None, "not UTF-8 JSON: %s" % exc
    if not isinstance(obj, dict):
        return None, "payload is %s, not a JSON object" % type(obj).__name__
    return obj, None


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def four_decimals(v):
    return abs(v * 1e4 - round(v * 1e4)) < 1e-6


def summarize_array(values):
    """배열 하나를 관찰기 저장용 요약으로 바꾼다. 원소 검사는 여기서 끝낸다(수신 콜백, 1 ms 이하)."""
    finite = decimals_ok = nonneg = True
    for v in values:
        if not (type(v) is float or type(v) is int) or not math.isfinite(v):
            finite = decimals_ok = nonneg = False
            break
        if decimals_ok and abs(v * 1e4 - round(v * 1e4)) >= 1e-6:
            decimals_ok = False
        if v < 0:
            nonneg = False
    return {"_summary": True, "len": len(values), "finite": finite, "decimals_ok": decimals_ok, "nonneg": nonneg}


def _summarize(parsed, keys):
    out = dict(parsed)
    for k in keys:
        if isinstance(out.get(k), list):
            out[k] = summarize_array(out[k])
    return out


def check_sensor(parsed):
    """Sensor Vibration Payload의 배열 세 개를 요약으로 바꾼 사본 (관찰기 콜백에서 쓰는 메시지 단위 부분)."""
    return _summarize(parsed, SENSOR_ARRAYS)


def summarize_spectrum(parsed):
    """PdM Spectrum Payload의 배열 여섯 개를 요약으로 바꾼 사본."""
    return _summarize(parsed, SPECTRUM_ARRAYS)


def _array_info(v):
    """배열 또는 요약 → 요약. 배열이 아니면 None."""
    if isinstance(v, list):
        return summarize_array(v)
    if isinstance(v, dict) and v.get("_summary") is True:
        return v
    return None


# ---------------------------------------------------------------- 메시지 단위 (K-02~K-06, K-08, K-09)

class _Problems:
    def __init__(self):
        self.items = []

    def add(self, kid, reason):
        self.items.append((kid, reason))


def _require(p, d, key, pred, what, kid="K-03"):
    """필수 필드가 있고 pred를 만족하는지. 있으면 True."""
    if key not in d:
        p.add("K-03", "missing field %s" % key)
        return False
    if not pred(d[key]):
        p.add(kid, "%s must be %s, got %r" % (key, what, _short(d[key])))
        return False
    return True


def _short(v):
    s = repr(v)
    return s if len(s) <= 60 else s[:57] + "..."


def _ts(p, d, key, nullable=False):
    """ts 필드: 없으면 K-03, 형식·날짜가 틀리면 K-04."""
    if key not in d:
        p.add("K-03", "missing field %s" % key)
        return None
    v = d[key]
    if v is None and nullable:
        return None
    try:
        return timefmt.parse_ms(v)
    except (ValueError, TypeError):
        p.add("K-04", "%s is not a CONVENTIONS timestamp: %r" % (key, _short(v)))
        return None


def _optional_str(p, d, key, max_len=None):
    if key in d and not (isinstance(d[key], str) and (max_len is None or len(d[key]) <= max_len)):
        p.add("K-03", "%s must be a string%s, got %r" % (key, "" if max_len is None else " of at most %d chars" % max_len,
                                                          _short(d[key])))


def _enum(values):
    return lambda v: v in values and isinstance(v, str)


def _num_range(lo, hi):
    return lambda v: is_num(v) and lo <= v <= hi


def _int_range(lo, hi):
    return lambda v: is_int(v) and lo <= v <= hi


def _sensor_id(p, d, key="sensor_id"):
    if _require(p, d, key, lambda v: isinstance(v, str), "a string") and not SENSOR_ID_RE.fullmatch(d[key]):
        p.add("K-05", "%s %r does not match ^[a-z][a-z0-9_]{0,31}$" % (key, d[key]))


def _product_id(p, d, key="product_id"):
    if _require(p, d, key, lambda v: isinstance(v, str), "a string") and not PRODUCT_ID_RE.fullmatch(d[key]):
        p.add("K-05", "%s %r does not match ^P-[0-9]{8}$" % (key, d[key]))


def _arrays(p, d, keys, length=None, decimals=False, nonneg=False):
    infos = {}
    for k in keys:
        if k not in d:
            p.add("K-03", "missing field %s" % k)
            continue
        info = _array_info(d[k])
        if info is None:
            p.add("K-03", "%s must be an array, got %r" % (k, _short(d[k])))
            continue
        infos[k] = info
        if length is not None and info["len"] != length:
            p.add("K-03", "%s length must be %d, got %d" % (k, length, info["len"]))
        if not info["finite"]:
            p.add("K-03", "%s has an element that is not a finite number" % k)
        elif decimals and not info["decimals_ok"]:
            p.add("K-03", "%s has an element with more than 4 decimals" % k)
        elif nonneg and not info["nonneg"]:
            p.add("K-03", "%s has a negative element" % k)
    return infos


def _image_path(p, d, key="image_path"):
    """K-09: products/<product_id>.jpg, 상대 경로."""
    v = d.get(key)
    if not isinstance(v, str):
        return
    if v.startswith("/") or ".." in v.split("/") or v.rsplit("/", 1)[-1].startswith("."):
        p.add("K-09", "%s %r is not a plain relative path" % (key, v))
        return
    pid = d.get("product_id")
    if isinstance(pid, str) and v != "products/%s.jpg" % pid:
        p.add("K-09", "%s %r is not products/%s.jpg" % (key, v, pid))


def _hi_state(hi):
    if hi >= 80:
        return "NORMAL"
    if hi >= 60:
        return "CAUTION"
    if hi >= 40:
        return "WARNING"
    return "CRITICAL"


def _four(p, d, key):
    if is_num(d.get(key)) and not four_decimals(d[key]):
        p.add("K-03", "%s must have at most 4 decimals, got %r" % (key, d[key]))


def _sensor_vibration(p, d, topic):
    _sensor_id(p, d)
    m = TOPICS[0][1].fullmatch(topic)
    if m and isinstance(d.get("sensor_id"), str) and m.group(1) != d["sensor_id"]:
        p.add("K-05", "sensor_id %r differs from topic path %r" % (d["sensor_id"], m.group(1)))
    _ts(p, d, "timestamp")
    _require(p, d, "seq", lambda v: is_int(v) and v >= 0, "an integer >= 0")
    _require(p, d, "sample_rate_hz", lambda v: is_int(v) and v == 10000, "the integer 10000")
    _require(p, d, "rpm", lambda v: is_num(v) and v >= 0, "a number >= 0")
    _require(p, d, "temperature", is_num, "a number")
    _arrays(p, d, SENSOR_ARRAYS, length=SENSOR_ARRAY_LEN, decimals=True)


def _product_created(p, d, topic):
    _product_id(p, d)
    _ts(p, d, "timestamp")
    _require(p, d, "image_path", lambda v: isinstance(v, str), "a string")
    _image_path(p, d)


def _pdm_result(p, d, topic):
    _sensor_id(p, d)
    ts = _ts(p, d, "timestamp")
    ws = _ts(p, d, "window_start")
    score_ok = _require(p, d, "anomaly_score", _num_range(0, 1), "a number in 0..1")
    _four(p, d, "anomaly_score")
    hi_ok = _require(p, d, "health_index", _int_range(0, 100), "an integer in 0..100")
    state_ok = _require(p, d, "state", _enum(STATES), "one of %s" % "/".join(STATES))
    _optional_str(p, d, "model_version")
    if hi_ok and state_ok and d["state"] != _hi_state(d["health_index"]):
        p.add("K-06", "state %s does not match health_index %d (%s)" % (d["state"], d["health_index"],
                                                                       _hi_state(d["health_index"])))
    if ts is not None and ws is not None and not ws < ts:
        p.add("K-06", "window_start %s is not before timestamp %s" % (d["window_start"], d["timestamp"]))
    if hi_ok and score_ok:
        base = math.floor(100 * (1 - d["anomaly_score"]))
        if not base - 1 <= d["health_index"] <= base + 1:
            p.add("K-06", "health_index %d is not within 1 of floor(100*(1-%r)) = %d"
                  % (d["health_index"], d["anomaly_score"], base))


def _pdm_spectrum(p, d, topic):
    _sensor_id(p, d)
    ts = _ts(p, d, "timestamp")
    ws = _ts(p, d, "window_start")
    _require(p, d, "rpm", lambda v: is_num(v) and v > 0, "a number > 0")
    step_ok = _require(p, d, "freq_step_hz", lambda v: is_num(v) and v > 0, "a number > 0")
    for k in ("rot_hz", "bpfo_hz", "bpfi_hz"):
        _require(p, d, k, is_num, "a number")
    infos = _arrays(p, d, SPECTRUM_ARRAYS, nonneg=True)
    if step_ok:
        want = math.floor(500 / d["freq_step_hz"]) + 1
        for k, info in infos.items():
            if info["len"] != want:
                p.add("K-06", "%s length %d is not floor(500 / %r) + 1 = %d" % (k, info["len"], d["freq_step_hz"], want))
    if ts is not None and ws is not None and not ws < ts:
        p.add("K-06", "window_start %s is not before timestamp %s" % (d["window_start"], d["timestamp"]))


VISION_KEYS = ("schema_version", "product_id", "timestamp", "defect", "defect_type", "confidence", "bbox",
               "image_path", "gradcam_path")


def _vision_result(p, d, topic):
    for k in VISION_KEYS:
        if k not in d:
            p.add("K-03", "missing field %s (keys stay even when null)" % k)
    if "product_id" in d:
        _product_id(p, d)
    if "timestamp" in d:
        _ts(p, d, "timestamp")
    if "defect" in d and not isinstance(d["defect"], bool):
        p.add("K-03", "defect must be a bool, got %r" % _short(d["defect"]))
    if "defect_type" in d and not (d["defect_type"] is None or _enum(DEFECT_TYPES)(d["defect_type"])):
        p.add("K-03", "defect_type must be null or one of %s, got %r" % ("/".join(DEFECT_TYPES), _short(d["defect_type"])))
    if "confidence" in d and not (d["confidence"] is None or _num_range(0, 1)(d["confidence"])):
        p.add("K-03", "confidence must be null or a number in 0..1, got %r" % _short(d["confidence"]))
    if "bbox" in d and not (d["bbox"] is None or (isinstance(d["bbox"], list) and len(d["bbox"]) == 4
                                                 and all(is_int(v) for v in d["bbox"]))):
        p.add("K-03", "bbox must be null or 4 integers, got %r" % _short(d["bbox"]))
    if "image_path" in d and not isinstance(d["image_path"], str):
        p.add("K-03", "image_path must be a string, got %r" % _short(d["image_path"]))
    if "gradcam_path" in d and not (d["gradcam_path"] is None or isinstance(d["gradcam_path"], str)):
        p.add("K-03", "gradcam_path must be null or a string, got %r" % _short(d["gradcam_path"]))
    _optional_str(p, d, "judgement_source")
    # K-06 (모델 판정, Shared ARCHITECTURE 4.3. 통합 구성은 하위 호환 pass-through를 쓰지 않는다)
    if d.get("defect") is False and d.get("defect_type") is not None:
        p.add("K-06", "defect is false but defect_type is %r" % d["defect_type"])
    if d.get("defect") is True and "defect_type" in d and d["defect_type"] is None:
        p.add("K-06", "defect is true but defect_type is null")
    for k in ("confidence", "bbox"):
        if d.get("defect") is True and k in d and d[k] is None:
            p.add("K-06", "defect is true but %s is null" % k)
        if d.get("defect") is False and d.get(k) is not None:
            p.add("K-06", "defect is false but %s is %r" % (k, _short(d[k])))
    if "judgement_source" in d and d["judgement_source"] != JUDGEMENT_SOURCE:
        p.add("K-06", "judgement_source must be %s, got %r" % (JUDGEMENT_SOURCE, _short(d["judgement_source"])))
    # K-09
    _image_path(p, d)
    g, pid = d.get("gradcam_path"), d.get("product_id")
    if isinstance(g, str) and isinstance(pid, str) and g != "gradcam/%s.jpg" % pid:
        p.add("K-09", "gradcam_path %r is not gradcam/%s.jpg" % (g, pid))


def _alarm_event(p, d, topic):
    if _require(p, d, "alarm_id", lambda v: isinstance(v, str), "a string") and not ALARM_ID_RE.fullmatch(d["alarm_id"]):
        p.add("K-05", "alarm_id %r is not a lowercase UUID4" % d["alarm_id"])
    _ts(p, d, "timestamp")
    _ts(p, d, "raised_at")
    _sensor_id(p, d)
    sev_ok = _require(p, d, "severity", _enum(("WARNING", "CRITICAL")), "WARNING or CRITICAL")
    prev_ok = _require(p, d, "previous_state", lambda v: v is None or _enum(STATES)(v), "null or one of %s" % "/".join(STATES))
    _require(p, d, "health_index", _int_range(0, 100), "an integer in 0..100")
    _require(p, d, "anomaly_score", is_num, "a number")
    if sev_ok and prev_ok and d["previous_state"] is not None \
            and not STATES.index(d["previous_state"]) < STATES.index(d["severity"]):
        p.add("K-06", "previous_state %s is not lower than severity %s" % (d["previous_state"], d["severity"]))


def _conveyor_control(p, d, topic):
    _require(p, d, "command", _enum(("START", "STOP")), "START or STOP")
    if _require(p, d, "command_id", lambda v: isinstance(v, str), "a string") and not 1 <= len(d["command_id"]) <= 64:
        p.add("K-05", "command_id length %d is not 1..64" % len(d["command_id"]))
    _ts(p, d, "timestamp")
    _optional_str(p, d, "reason", max_len=200)


LAST_COMMAND_KEYS = ("command", "command_id", "source", "received_at", "result", "reason", "error")


def _line_status(p, d, topic):
    if not _require(p, d, "online", lambda v: isinstance(v, bool), "a bool"):
        return
    if d["online"] is False:
        extra = sorted(set(d) - {"schema_version", "online"})
        if extra:
            p.add("K-03", "online false must have only schema_version and online, got also %s" % ", ".join(extra))
        return
    _ts(p, d, "timestamp")
    conv_ok = _require(p, d, "conveyor", _enum(("RUNNING", "STOPPED")), "RUNNING or STOPPED")
    _require(p, d, "fault_level", _int_range(0, 10), "an integer in 0..10")
    rpm_ok = _require(p, d, "motor_rpm", lambda v: is_num(v) and v >= 0, "a number >= 0")
    _sensor_id(p, d)
    _require(p, d, "production_active", lambda v: isinstance(v, bool), "a bool")
    if _require(p, d, "products", lambda v: isinstance(v, dict), "an object"):
        prod = d["products"]
        for k in ("spawned", "created", "expired", "in_flight"):
            if k not in prod or not (is_int(prod[k]) and prod[k] >= 0):
                p.add("K-03", "products.%s must be an integer >= 0, got %r" % (k, _short(prod.get(k))))
        if "last_product_id" not in prod or not (prod["last_product_id"] is None or isinstance(prod["last_product_id"], str)):
            p.add("K-03", "products.last_product_id must be null or a string")
        elif prod["last_product_id"] is not None and not PRODUCT_ID_RE.fullmatch(prod["last_product_id"]):
            p.add("K-05", "products.last_product_id %r does not match ^P-[0-9]{8}$" % prod["last_product_id"])
    if "last_command" not in d:
        p.add("K-03", "missing field last_command")
    elif d["last_command"] is not None:
        lc = d["last_command"]
        if not isinstance(lc, dict):
            p.add("K-03", "last_command must be null or an object, got %r" % _short(lc))
        else:
            for k in LAST_COMMAND_KEYS:
                if k not in lc:
                    p.add("K-03", "missing field last_command.%s" % k)
            checks = (
                ("command", lambda v: v is None or v in ("START", "STOP"), "null, START or STOP"),
                ("command_id", lambda v: v is None or isinstance(v, str), "null or a string"),
                ("source", _enum(("mqtt", "local")), "mqtt or local"),
                ("result", _enum(("APPLIED", "NO_CHANGE", "REJECTED")), "APPLIED, NO_CHANGE or REJECTED"),
            )
            for k, pred, what in checks:
                if k in lc and not pred(lc[k]):
                    p.add("K-03", "last_command.%s must be %s, got %r" % (k, what, _short(lc[k])))
            if lc.get("received_at") is not None and _ts_or_none(lc["received_at"]) is None:
                p.add("K-04", "last_command.received_at is not a CONVENTIONS timestamp: %r" % _short(lc["received_at"]))
    if conv_ok and rpm_ok and d["conveyor"] == "STOPPED" and d["motor_rpm"] != 0:
        p.add("K-06", "conveyor STOPPED but motor_rpm is %r" % d["motor_rpm"])


FIELD_CHECKS = {
    SENSOR: _sensor_vibration,
    PRODUCT: _product_created,
    PDM_RESULT: _pdm_result,
    SPECTRUM: _pdm_spectrum,
    VISION: _vision_result,
    ALARM: _alarm_event,
    CONVEYOR: _conveyor_control,
    LINE: _line_status,
}


def _ground_truth(p, iface, d):
    allowed = GROUND_TRUTH_ALLOWED.get(iface, set())
    for k in GROUND_TRUTH_FIELDS:
        if k not in d or k in allowed:
            continue
        if iface == ALARM and k == "severity" and isinstance(d[k], str):
            continue  # Equipment State 문자열. 숫자면 Ground Truth severity
        p.add("K-08", "ground truth field %s present" % k)


def message_problems(topic, parsed):
    """메시지 하나의 위반 [(K-ID, 이유)]. K-01(Topic), K-02~K-06, K-08, K-09. parsed는 dict 또는 None."""
    p = _Problems()
    iface = interface_of(topic)
    if iface is None:
        p.add("K-01", "topic %r is not one of the eight Shared topics" % topic)
        return p.items
    if not isinstance(parsed, dict):
        p.add("K-02", "payload is not a JSON object")
        return p.items
    sv = parsed.get("schema_version")
    if not (is_int(sv) and sv == 1):
        p.add("K-02", "schema_version must be the integer 1, got %r" % _short(sv))
    FIELD_CHECKS[iface](p, parsed, topic)
    _ground_truth(p, iface, parsed)
    return p.items


# ---------------------------------------------------------------- 결과 조립

class _Collector:
    """K-ID별 위반 (topic, seq, reason)."""

    def __init__(self, ids):
        self.by_id = {kid: [] for kid in ids}

    def add(self, kid, msg, reason):
        self.by_id[kid].append((msg.topic if msg is not None else "-", msg.seq if msg is not None else "-", reason))

    def check(self, kid, measured=None, ok_detail=""):
        items = self.by_id[kid]
        measured = dict(measured or {})
        measured["violations"] = len(items)
        if not items:
            return Check(kid, CHECK_NAMES[kid], True, ok_detail or "ok", measured)
        return Check(kid, CHECK_NAMES[kid], False, format_violations(items), measured)


def format_violations(items):
    shown = "; ".join("%s #%s: %s" % it for it in items[:DETAIL_LIMIT])
    return "%d violation(s): %s%s" % (len(items), shown, "; ..." if len(items) > DETAIL_LIMIT else "")


def _warn(warnings, kid, what, examples):
    if not examples:
        return
    shown = "; ".join(examples[:DETAIL_LIMIT])
    warnings.append("%s: %d %s: %s%s" % (kid, len(examples), what, shown, "; ..." if len(examples) > DETAIL_LIMIT else ""))


# ---------------------------------------------------------------- 메시지 사이 (K-05, K-07, K-11)

def dedupe(msgs, warnings=None):
    """같은 Topic·같은 Payload 바이트의 반복 수신(QoS 1 중복)을 첫 수신 하나로 합친다(K-05)."""
    seen = {}
    out = []
    dups = []
    for m in msgs:
        if m.qos == 1 and m.payload is not None:
            key = (m.topic, bytes(m.payload))
            if key in seen:
                dups.append("%s #%s duplicates #%s" % (m.topic, m.seq, seen[key]))
                continue
            seen[key] = m.seq
        out.append(m)
    if warnings is not None:
        _warn(warnings, "K-05", "duplicate QoS 1 receptions merged", dups)
    return out


def _valid(msgs, iface):
    """Topic이 iface이고 parsed가 dict인 메시지."""
    return [m for m in msgs if isinstance(m.parsed, dict) and interface_of(m.topic) == iface]


def _cross_ids(col, msgs):
    # product_id: 내용이 다른 Product Created 사이에 같은 번호 없음, 첫 수신 순서대로 증가
    first_seen = {}
    last_num = None
    for m in _valid(msgs, PRODUCT):
        pid = m.parsed.get("product_id")
        if not (isinstance(pid, str) and PRODUCT_ID_RE.fullmatch(pid)):
            continue
        if pid in first_seen:
            col.add("K-05", m, "product_id %s repeated with different content (first #%s)" % (pid, first_seen[pid]))
            continue
        first_seen[pid] = m.seq
        num = int(pid[2:])
        if last_num is not None and num <= last_num:
            col.add("K-05", m, "product_id %s is not greater than the previous P-%08d" % (pid, last_num))
        last_num = num if last_num is None else max(last_num, num)
    # alarm_id 서로 다름
    alarms = {}
    for m in _valid(msgs, ALARM):
        aid = m.parsed.get("alarm_id")
        if isinstance(aid, str):
            if aid in alarms:
                col.add("K-05", m, "alarm_id %s repeated (first #%s)" % (aid, alarms[aid]))
            else:
                alarms[aid] = m.seq
    # Sensor seq: 같은 sensor_id에서 수신 순서대로 커진다
    last_seq = {}
    for m in _valid(msgs, SENSOR):
        sid, seq = m.parsed.get("sensor_id"), m.parsed.get("seq")
        if not (isinstance(sid, str) and is_int(seq)):
            continue
        if sid in last_seq and seq <= last_seq[sid]:
            col.add("K-05", m, "seq %d of %s is not greater than the previous %d (restart?)" % (seq, sid, last_seq[sid]))
        last_seq[sid] = seq


def _ts_or_none(v):
    try:
        return timefmt.parse_ms(v)
    except (ValueError, TypeError):
        return None


class _SensorIndex:
    """관찰기가 받은 Sensor Vibration chunk: sensor_id별 timestamp(ms) → seq, seq 순 목록."""

    def __init__(self, msgs):
        self.by_ts = {}
        self.ordered = {}
        for m in _valid(msgs, SENSOR):
            sid, seq, ts = m.parsed.get("sensor_id"), m.parsed.get("seq"), _ts_or_none(m.parsed.get("timestamp"))
            if isinstance(sid, str) and is_int(seq) and ts is not None:
                self.by_ts.setdefault(sid, {})[ts] = seq
                self.ordered.setdefault(sid, []).append((ts, seq))
        for rows in self.ordered.values():
            rows.sort()

    def lookup(self, sid, ts):
        return self.by_ts.get(sid, {}).get(ts)

    def observation_gap(self, sid, ts):
        """ts의 chunk를 관찰기가 받지 못한 것이 관찰 공백인지: 받은 범위 밖이거나 앞뒤 chunk의 seq가 1보다 더 벌어졌다."""
        rows = self.ordered.get(sid) or []
        before = [r for r in rows if r[0] < ts]
        after = [r for r in rows if r[0] > ts]
        if not before or not after:
            return True
        return after[0][1] - before[-1][1] > 1


def _cross_correspondence(col, msgs, warnings):
    pcs = {}
    for m in _valid(msgs, PRODUCT):
        pcs.setdefault(m.parsed.get("product_id"), m)
    for m in _valid(msgs, VISION):
        d = m.parsed
        pc = pcs.get(d.get("product_id"))
        if pc is None:
            col.add("K-07", m, "no Product Created received for %s" % d.get("product_id"))
            continue
        for k in ("timestamp", "image_path"):
            if d.get(k) != pc.parsed.get(k):
                col.add("K-07", m, "%s %r differs from Product Created #%s %r" % (k, d.get(k), pc.seq, pc.parsed.get(k)))

    results = {}
    for m in _valid(msgs, PDM_RESULT):
        results.setdefault((m.parsed.get("sensor_id"), m.parsed.get("timestamp")), m)

    # PdM Result ↔ Sensor Vibration chunk
    index = _SensorIndex(msgs)
    gaps = []
    for m in _valid(msgs, PDM_RESULT):
        sid = m.parsed.get("sensor_id")
        ts, ws = _ts_or_none(m.parsed.get("timestamp")), _ts_or_none(m.parsed.get("window_start"))
        if not isinstance(sid, str) or ts is None or ws is None or ws >= ts:
            continue  # K-03·K-04·K-06이 판정한다
        span = ts - ws
        if span % CHUNK_MS:
            col.add("K-07", m, "window [%s, %s) is not a whole number of 100 ms chunks"
                    % (m.parsed["window_start"], m.parsed["timestamp"]))
            continue
        first_seq, last_seq = index.lookup(sid, ws), index.lookup(sid, ts - CHUNK_MS)
        missing = [t for t, s in ((ws, first_seq), (ts - CHUNK_MS, last_seq)) if s is None]
        if missing:
            if all(index.observation_gap(sid, t) for t in missing):
                gaps.append("%s %s (observer did not receive chunk %s)" % (sid, m.parsed["timestamp"],
                                                                         ", ".join(timefmt.iso_ms(t) for t in missing)))
            else:
                col.add("K-07", m, "no Sensor Vibration chunk at %s although neighbouring chunks are contiguous"
                        % ", ".join(timefmt.iso_ms(t) for t in missing))
            continue
        want = span // CHUNK_MS - 1
        if last_seq - first_seq != want:
            col.add("K-07", m, "chunk seq %d..%d differ by %d, window of %d chunks needs %d"
                    % (first_seq, last_seq, last_seq - first_seq, want + 1, want))
    _warn(warnings, "K-07", "PdM Result(s) not judged against Sensor Vibration because of observer gaps", gaps)

    for m in _valid(msgs, SPECTRUM):
        pr = results.get((m.parsed.get("sensor_id"), m.parsed.get("timestamp")))
        if pr is None:
            col.add("K-07", m, "no PdM Result received for (%s, %s)" % (m.parsed.get("sensor_id"), m.parsed.get("timestamp")))
        elif pr.parsed.get("window_start") != m.parsed.get("window_start"):
            col.add("K-07", m, "window_start %r differs from PdM Result #%s %r"
                    % (m.parsed.get("window_start"), pr.seq, pr.parsed.get("window_start")))

    for m in _valid(msgs, ALARM):
        d = m.parsed
        pr = results.get((d.get("sensor_id"), d.get("timestamp")))
        if pr is None:
            col.add("K-07", m, "no PdM Result received for (%s, %s)" % (d.get("sensor_id"), d.get("timestamp")))
            continue
        if pr.parsed.get("state") != d.get("severity"):
            col.add("K-07", m, "severity %r differs from PdM Result #%s state %r" % (d.get("severity"), pr.seq, pr.parsed.get("state")))
        for k in ("health_index", "anomaly_score"):
            if pr.parsed.get(k) != d.get(k):
                col.add("K-07", m, "%s %r differs from PdM Result #%s %r" % (k, d.get(k), pr.seq, pr.parsed.get(k)))


def _conveyor_results(col, msgs):
    """K-11. 측정값: 명령 수, 가장 늦은 반영(초)."""
    statuses = [m for m in _valid(msgs, LINE) if isinstance(m.parsed.get("last_command"), dict)]
    delays = []
    for m in _valid(msgs, CONVEYOR):
        cid = m.parsed.get("command_id")
        if not isinstance(cid, str):
            continue
        deadline = m.rx_mono + CONVEYOR_RESULT_DEADLINE_S
        matched = [s for s in statuses if s.parsed["last_command"].get("command_id") == cid
                   and s.parsed["last_command"].get("source") == "mqtt" and s.rx_mono <= deadline]
        rejected = [s for s in matched if s.parsed["last_command"].get("result") == "REJECTED"]
        applied = [s for s in matched if s.parsed["last_command"].get("result") in ("APPLIED", "NO_CHANGE")]
        if rejected:
            lc = rejected[0].parsed["last_command"]
            col.add("K-11", m, "command %s REJECTED (Line Status #%s, error %r)" % (cid, rejected[0].seq, lc.get("error")))
        elif not applied:
            col.add("K-11", m, "no Line Status with last_command %s (mqtt, APPLIED/NO_CHANGE) within %.1f s"
                    % (cid, CONVEYOR_RESULT_DEADLINE_S))
        else:
            delays.append(max(0.0, applied[0].rx_mono - m.rx_mono))
    return {"commands": len(_valid(msgs, CONVEYOR)), "max_delay_s": round(max(delays), 3) if delays else None}


def check_messages(msgs, warnings):
    """관찰기 기록 전체로 K-01~K-09, K-11 Check 목록을 만든다. 실패 아닌 사실은 warnings에 더한다."""
    msgs = sorted(msgs, key=lambda m: m.seq)
    col = _Collector(MESSAGE_CHECKS)
    for m in msgs:
        if m.parsed is None and interface_of(m.topic) is not None:
            col.add("K-02", m, m.error or "payload is not a JSON object")
            continue
        for kid, reason in message_problems(m.topic, m.parsed):
            col.add(kid, m, reason)
    unique = dedupe(msgs, warnings)
    _cross_ids(col, unique)
    _cross_correspondence(col, unique, warnings)
    k11 = _conveyor_results(col, unique)
    total = {"messages": len(msgs)}
    return [col.check(kid, dict(total, **(k11 if kid == "K-11" else {}))) for kid in MESSAGE_CHECKS]


# ---------------------------------------------------------------- K-10, K-12, K-13

def check_storage(msgs, images, ground_truth):
    """K-10. images: {image_path: bytes 또는 None(없음)}, ground_truth: products.jsonl 내용(str/bytes) 또는 None.

    받은 모든 Product Created(중복 합친 뒤)의 이미지가 JPEG 640 × 640이고 Ground Truth에 같은 product_id의
    완성된 줄이 정확히 하나 있으며 timestamp·image_path가 같다.
    """
    col = _Collector(("K-10",))
    lines = {}
    if ground_truth is not None:
        text = ground_truth.decode("utf-8", "replace") if isinstance(ground_truth, (bytes, bytearray)) else ground_truth
        for line in text.split("\n")[:-1]:  # \n으로 끝나지 않은 마지막 줄은 무시
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                lines.setdefault(row.get("product_id"), []).append(row)
    products = [m for m in dedupe(_valid(msgs, PRODUCT)) if isinstance(m.parsed.get("product_id"), str)]
    seen = set()
    for m in products:
        pid, path = m.parsed["product_id"], m.parsed.get("image_path")
        if pid in seen:
            continue
        seen.add(pid)
        data = images.get(path) if isinstance(path, str) else None
        if data is None:
            col.add("K-10", m, "image /data/%s missing" % path)
        else:
            try:
                size = jpeg.jpeg_size(data)
            except jpeg.JpegError as exc:
                col.add("K-10", m, "image /data/%s is not a valid JPEG: %s" % (path, exc))
            else:
                if size != (640, 640):
                    col.add("K-10", m, "image /data/%s is %dx%d, not 640x640" % ((path,) + size))
        if ground_truth is None:
            col.add("K-10", m, "ground_truth/products.jsonl missing")
            continue
        rows = lines.get(pid, [])
        if len(rows) != 1:
            col.add("K-10", m, "ground truth has %d complete lines for %s (need exactly 1)" % (len(rows), pid))
            continue
        for k in ("timestamp", "image_path"):
            if rows[0].get(k) != m.parsed.get(k):
                col.add("K-10", m, "ground truth %s %r differs from Product Created %r" % (k, rows[0].get(k), m.parsed.get(k)))
    return col.check("K-10", {"products": len(seen)})


def check_runtime_definition(config):
    """K-12. 검증 실행에 쓴 조합의 `docker compose config --format json` 결과로 S-3 조건을 다시 확인한다."""
    from sf_integration import static  # static이 이 모듈의 CONTRACT_REF를 쓰므로 순환을 피한다

    if config is None:
        return Check("K-12", CHECK_NAMES["K-12"], False, "compose config not available")
    reasons = static.runtime_definition_reasons(config)
    return Check("K-12", CHECK_NAMES["K-12"], not reasons, "; ".join(reasons) or "ok", {"violations": len(reasons)})


def check_qos_retained(msgs, retained):
    """K-13. msgs: 관찰기 기록, retained: 실행 끝에 새 client가 3초 동안 받은 메시지(retain 플래그로 거른다)."""
    col = _Collector(("K-13",))
    for m in msgs:
        want = expected_qos(m.topic)
        if want is not None and m.qos != want:
            col.add("K-13", m, "received QoS %d, contract QoS %d" % (m.qos, want))
    kept = [m for m in retained if m.retain]
    if len(kept) != 1 or kept[0].topic != LINE_STATUS_TOPIC:
        col.add("K-13", None, "retained messages must be exactly one on %s, got %s"
                % (LINE_STATUS_TOPIC, sorted(m.topic for m in kept) or "none"))
    elif not (isinstance(kept[0].parsed, dict) and kept[0].parsed.get("online") is True):
        col.add("K-13", kept[0], "retained Line Status is not online: true")
    return col.check("K-13", {"messages": len(msgs), "retained": len(kept)})


def check_all(msgs, retained, images, ground_truth, config, warnings):
    """K-01~K-13 전체를 ID 순으로."""
    checks = check_messages(msgs, warnings)
    checks += [check_storage(msgs, images, ground_truth), check_runtime_definition(config),
               check_qos_retained(msgs, retained)]
    return sorted(checks, key=lambda c: c.id)
