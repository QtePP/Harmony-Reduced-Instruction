"""Independent UI observations and minimized, tag-scoped HiLog evidence."""

import hashlib
import hmac
import json
import re

from . import DeviceError


def rect(value):
    if isinstance(value, list) and len(value) == 4 and all(type(i) is int for i in value):
        return value
    if not isinstance(value, str):
        return None
    m = re.fullmatch(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", value.replace(" ", ""))
    return list(map(int, m.groups())) if m else None


def intersect(a, b):
    l, t = max(a[0], b[0]), max(a[1], b[1])
    return [l, t, max(l, min(a[2], b[2])), max(t, min(a[3], b[3]))]


def area(bounds):
    return 0 if not bounds else max(0, bounds[2] - bounds[0]) * max(0, bounds[3] - bounds[1])


def layout(tree, sample, query):
    if not isinstance(tree, dict) or not isinstance(tree.get("attributes"), dict):
        raise DeviceError("BAD_TREE", "无法识别的控件树格式。")
    screen = rect(tree["attributes"].get("bounds"))
    if not area(screen):
        raise DeviceError("NO_SCREEN", "当前页面没有有效的屏幕坐标。")
    stack = [(tree, "", True)]
    rows, count, total = [], 0, 0
    while stack:
        node, parent_bundle, parent_visible = stack.pop()
        if not isinstance(node, dict) or not isinstance(node.get("attributes"), dict):
            raise DeviceError("BAD_TREE", "控件节点缺少属性。")
        a = node["attributes"]
        bundle = a.get("bundleName") or parent_bundle
        opaque = not re.fullmatch(r"0(?:\.0+)?", str(a.get("opacity", "")))
        visible = parent_visible and str(a.get("visible")).lower() != "false" and opaque
        children = node.get("children")
        if children is not None and not isinstance(children, list):
            raise DeviceError("BAD_TREE", "控件子节点列表格式错误。")
        stack.extend((child, bundle, visible) for child in reversed(children or []))
        if node is tree and not a.get("type"):
            continue
        total += 1
        identity = {
            "id": a.get("id") or a.get("key") or "",
            "type": a.get("type", ""),
            "bundle": bundle,
            "text": a.get("text", ""),
        }
        if any(k in query and query[k] != v for k, v in identity.items()):
            continue
        bounds, orig = rect(a.get("bounds")), rect(a.get("origBounds"))
        if not bounds or not visible:
            continue
        clipped = intersect(bounds, screen)
        if area(orig):
            clipped = intersect(clipped, orig)
        if not area(clipped):
            continue
        count += 1
        if len(rows) >= query.get("limit", 25):
            continue
        ratio = round(area(clipped) / area(orig), 6) if area(orig) else None
        if not query.get("include_text"):
            identity.pop("text")
        else:
            identity["text"] = str(identity["text"])[:160]
        rows.append(
            {
                **identity,
                "bounds": clipped,
                "original_bounds": orig,
                "geometry_ratio": ratio,
                "window": a.get("hostWindowId"),
                "clickable": str(a.get("clickable")).lower() == "true",
                "enabled": {"true": True, "false": False}.get(str(a.get("enabled")).lower()),
            }
        )
    return {
        "screen": screen,
        "sample_host_ms": sample,
        "node_count": total,
        "matched": count,
        "truncated": count > len(rows),
        "nodes": rows,
    }


# Retain field candidates, never whole messages. No inference of channel or business rules.
_FIELDS = {
    "eventId",
    "eventID",
    "event_id",
    "event",
    "channel",
    "module",
    "slot",
    "level",
    "component",
    "eventType",
    "stage",
    "result",
    "status",
    "code",
    "errorCode",
    "duration_ms",
    "costtime",
}
_CORRELATION = {
    "requestId",
    "requestID",
    "request_id",
    "transId",
    "trans_id",
    "traceId",
    "trace_id",
    "sessionId",
    "contentId",
    "itemId",
}
_VALUE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_PAIR = re.compile(
    r"""(?<!\w)["']?([a-zA-Z_]\w{0,31})["']?\s*[:=]\s*["']?([\w.:-]{1,128})(?=["'\s,;}&\]]|$)"""
)
_TIME = re.compile(r"^(\d{10})\.(\d{3})\d*\s+")


def pseudonym(value, salt):
    return "h:" + hmac.new(salt, str(value).encode(), hashlib.sha256).hexdigest()[:16]


def candidates(message, salt):
    def keep(key, val):
        value = str(val)
        if key in _CORRELATION:
            return pseudonym(value, salt)
        if key in _FIELDS and _VALUE.fullmatch(value):
            return value
        return None

    def select(obj):
        if isinstance(obj, list):
            return [item for o in obj if (item := select(o))]
        if not isinstance(obj, dict):
            return {}
        result = {}
        for key, val in obj.items():
            if isinstance(val, (dict, list)):
                nested = select(val)
                if nested and key in ("items", "services", "events", "params", "data", "payload", "list"):
                    result[key] = nested
            elif val is not None and (value := keep(key, val)) is not None:
                result[key] = value
        return result

    start = message.find("{")
    if start >= 0:
        try:
            body, end = json.JSONDecoder().raw_decode(message[start:])
            selected = select(body)
            message = message[:start] + " " + message[start + end :]
        except (ValueError, RecursionError):
            selected = {}
    else:
        selected = {}
    for k, value in _PAIR.findall(message):
        v = keep(k, value)
        if v is not None:
            selected.setdefault(k, v)
    return selected


def parse_logs(raw, *, tag, salt, limit=100, keyword="", since_ms=None, until_ms=None):
    lines = raw.splitlines()
    truncated = len(lines) > limit
    entries, unparsed = [], 0
    for index, line in enumerate(lines[-limit:]):
        match = _TIME.match(line.strip())
        if not match:
            if line.strip():
                unparsed += 1
            continue
        ts = int(match[1]) * 1000 + int(match[2])
        if (since_ms is not None and ts < since_ms) or (until_ms is not None and ts > until_ms):
            continue
        if keyword and keyword not in line:
            continue
        entries.append(
            {
                "device_ms": ts,
                "tail_index": index,
                "private": "<private>" in line,
                "fields": candidates(line, salt),
            }
        )
    if lines and unparsed == len(lines[-limit:]):
        raise DeviceError("LOG_FORMAT", "不能解析 HiLog 时间戳，请检查设备是否支持 -v epoch。")
    return {
        "tag": tag,
        "device_ms_window": [since_ms, until_ms],
        "matched_lines": len(entries),
        "tail_truncated": truncated,
        "unparsed_lines": unparsed,
        "completeness": "unknown",
        "entries": entries,
    }
