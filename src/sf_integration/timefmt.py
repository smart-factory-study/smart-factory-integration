"""Shared CONVENTIONS의 timestamp 형식 (UTC, ISO 8601, `Z`, 밀리초 3자리 고정).

기준: Shared `f33817571b377dfeeb843d5d5dc49f5f4a55b3ea` docs/CONVENTIONS.md Timestamp 절.
timestamp끼리의 비교는 문자열이 아니라 parse_ms 값으로 한다 (docs/spec/06-verification.md).
"""

import calendar
import math
import re
import time

TIMESTAMP_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$")


def is_timestamp(value):
    """CONVENTIONS 정규식에 맞는 문자열이면 True. Python의 `$`는 끝 줄바꿈을 허용하므로 fullmatch를 쓴다."""
    return isinstance(value, str) and TIMESTAMP_RE.fullmatch(value) is not None


def parse_ms(value):
    """CONVENTIONS 형식 문자열을 epoch 밀리초(int)로 바꾼다. 형식이 다르면 ValueError."""
    if not is_timestamp(value):
        raise ValueError("timestamp does not match CONVENTIONS format: %r" % (value,))
    try:
        st = time.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError as exc:
        raise ValueError("invalid timestamp %r: %s" % (value, exc)) from None
    return calendar.timegm(st) * 1000 + int(value[20:23])


def iso_ms(epoch_ms):
    """epoch 밀리초를 CONVENTIONS 형식 문자열로 바꾼다. 밀리초 미만은 버린다(내림)."""
    ms = math.floor(epoch_ms)
    sec, frac = divmod(ms, 1000)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(sec)) + ".%03dZ" % frac
