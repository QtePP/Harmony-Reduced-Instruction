"""Bounded exchanges over an already authorized HDC connection. No listener or forwarding."""

import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from . import DeviceError
from .bridge import now
from .commands import validate
from .evidence import layout, parse_logs

MAX_BYTES = 65536
APP_DIR = "./data/storage/el2/base/files/harmony_device"
PROTOCOL = "harmony-device/1"


def encode_payload(value):
    try:
        data = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    except (ValueError, TypeError, RecursionError) as exc:
        raise DeviceError("INVALID_ARGUMENT", "测试数据须为有限 JSON 对象。") from exc
    if len(data) > MAX_BYTES:
        raise DeviceError("PAYLOAD_SIZE", "测试数据上限为 64 KiB。")
    return data


def clock_sample(device):
    before = now()
    tick = time.monotonic_ns()
    remote = device.clock()
    elapsed = (time.monotonic_ns() - tick) / 1_000_000
    return {
        "device_ms": remote,
        "host_ms": before,
        "rtt_ms": round(elapsed, 2),
        "offset_ms": round(remote - before - elapsed / 2, 2),
    }


def link(device, params, pause, emit):
    points = []
    for _ in range(params.get("samples", 3)):
        pause()
        point = clock_sample(device)
        emit("heartbeat", **point)
        points.append(point)
    best = min(points, key=lambda r: r["rtt_ms"])
    return {
        "samples": points,
        "min_rtt_ms": best["rtt_ms"],
        "estimated_device_minus_host_ms": best["offset_ms"],
        "max_rtt_ms": max(p["rtt_ms"] for p in points),
    }


@contextmanager
def exchange_files(device, bundle=None):
    """Only internally generated leaf names. Never interpolate content into a device shell."""
    if bundle is not None:
        validate("app_message", {"bundle": bundle, "action": "ping"})
    rid = uuid.uuid4().hex
    folder = APP_DIR if bundle else "/data/local/tmp"
    tx = f"hdev_req_{rid}.json"
    rx = f"hdev_ack_{rid}.json" if bundle else tx
    tx_path, rx_path = f"{folder}/{tx}", f"{folder}/{rx}"
    opt = ("-b", bundle) if bundle else ()
    with tempfile.TemporaryDirectory(prefix="hdev-") as tmp:
        try:
            yield rid, Path(tmp), tx, tx_path, rx_path, opt
        finally:
            for own_path in dict.fromkeys((tx_path, rx_path)):
                try:
                    reply = device._hdc("shell", *opt, "rm", "-f", own_path)
                    if reply:
                        device.warnings.append("临时文件清理未确认 " + own_path)
                except DeviceError:
                    device.warnings.append("临时文件未清理 " + own_path)


def send(device, tmp, filename, remote, opt, data):
    (tmp / filename).write_bytes(data)
    ack = device._hdc("file", "send", *opt, filename, remote, cwd=tmp, timeout=15)
    if "FileTransfer finish" not in ack:
        raise DeviceError("SEND_FAILED", "未收到 HDC 传输完成回执。")


def receive(device, tmp, remote, opt, timeout=15):
    path = tmp / "reply.json"
    path.unlink(missing_ok=True)
    ack = device._hdc("file", "recv", *opt, remote, path.name, cwd=tmp, timeout=timeout)
    if "FileTransfer finish" not in ack or not path.is_file():
        raise DeviceError("NO_REPLY", "未读取到本次请求的回执。")
    if path.is_symlink() or path.stat().st_size > MAX_BYTES:
        raise DeviceError("REPLY_SIZE", "端侧回执超过大小上限。")
    return path.read_bytes()


def roundtrip(device, params, pause, emit):
    data = encode_payload(params.get("payload", {"probe": "本机双向测试"}))
    checksum = hashlib.sha256(data).hexdigest()
    started = time.monotonic_ns()
    with exchange_files(device) as (rid, tmp, name, remote, _, opt):
        pause()
        send(device, tmp, name, remote, opt, data)
        emit("sent", request_id=rid, bytes=len(data))
        pause()
        digest = device._hdc("shell", "sha256sum", remote).split()
        if not digest or not re.fullmatch(r"[0-9a-fA-F]{64}", digest[0]):
            raise DeviceError("NO_DIGEST", "设备未返回有效 SHA-256。")
        if digest[0].lower() != checksum:
            raise DeviceError("DEVICE_MISMATCH", "端侧 SHA-256 与发送内容不同。")
        stamp = device.clock()
        emit("device_verified", request_id=rid, device_ms=stamp)
        pause()
        restored = receive(device, tmp, remote, opt)
        if restored != data:
            raise DeviceError("RETURN_MISMATCH", "回读字节与原始数据不一致。")
        elapsed = round((time.monotonic_ns() - started) / 1_000_000, 2)
        emit("received", request_id=rid, bytes=len(restored))
        return {
            "request_id": rid,
            "sent_bytes": len(data),
            "received_bytes": len(restored),
            "sha256": checksum,
            "device_ms": stamp,
            "roundtrip_ms": elapsed,
            "device_digest_verified": True,
            "bytes_verified": True,
            "app_ack": False,
        }


def decode_ack(raw, request):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("ambiguous response")
        return value

    try:
        ack = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise DeviceError("BAD_ACK", "调试应用回执不是有效 JSON。") from exc
    if not isinstance(ack, dict) or any(
        ack.get(k) != request[k] for k in ("protocol", "request_id", "session", "action")
    ):
        raise DeviceError("ACK_MISMATCH", "回执与本次请求标识、会话或动作不匹配。")
    if ack.get("status") != "ok":
        status = ack.get("status")
        raise DeviceError(
            "APP_REJECTED",
            "调试应用未接受请求。",
            reason=status if status in ("busy", "expired", "no_session", "invalid") else "unknown",
        )
    rows = ack.get("events")
    dropped = ack.get("dropped")
    if (
        type(ack.get("device_ms")) is not int
        or ack["device_ms"] <= 0
        or type(dropped) is not int
        or dropped < 0
        or not isinstance(rows, list)
        or len(rows) > 128
        or (request["action"] in ("ping", "begin") and (rows or dropped))
    ):
        raise DeviceError("BAD_ACK", "调试应用回执格式无效。")
    if "expires_ms" in request and ack["device_ms"] >= request["expires_ms"]:
        raise DeviceError("APP_TIMEOUT", "调试应用回执已超过请求时限。")
    events = []
    for index, row in enumerate(rows, dropped + 1):
        if (
            not isinstance(row, dict)
            or type(row.get("seq")) is not int
            or row["seq"] != index
            or type(row.get("device_ms")) is not int
            or not 0 < row["device_ms"] <= ack["device_ms"]
            or row.get("channel") not in ("OPERATION", "MAINTENANCE", "H5")
            or any(
                not isinstance(row.get(k), str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", row[k])
                for k in ("event", "module", "slot")
            )
        ):
            raise DeviceError("BAD_EVENT", "端侧事件格式无效或序号不连续。")
        events.append({k: row[k] for k in ("seq", "device_ms", "channel", "event", "module", "slot")})
    return {
        **{k: ack[k] for k in ("protocol", "request_id", "session", "action", "device_ms", "dropped")},
        "source": "debug_hook",
        "app_ack": True,
        "delivery": "unknown",
        "events": events,
    }


def app_message(device, params, pause, emit):
    """One request, one correlated response. Poll the response only, never replay a command."""
    validate("app_message", params)
    with exchange_files(device, params["bundle"]) as (rid, tmp, name, remote, reply, opt):
        timeout = params.get("timeout_ms", 6000)
        sent_ms = device.clock()
        msg = dict(
            protocol=PROTOCOL,
            request_id=rid,
            action=params["action"],
            session=params.get("session", ""),
            expires_ms=sent_ms + timeout,
        )
        pause()
        start = time.monotonic()
        send(device, tmp, name, remote, opt, encode_payload(msg))
        emit("app_sent", request_id=rid, action=msg["action"])
        deadline = start + timeout / 1000
        while time.monotonic() < deadline:
            pause()
            try:
                raw = receive(device, tmp, reply, opt, timeout=max(0.1, deadline - time.monotonic()))
            except DeviceError as exc:
                if exc.error["code"] not in ("NO_REPLY", "HDC_FAILED"):
                    raise
                pause(min(0.25, max(0, deadline - time.monotonic())))
                continue
            result = decode_ack(raw, msg)
            if result["device_ms"] < sent_ms:
                raise DeviceError("CLOCK", "调试应用回执时间早于请求。")
            if time.monotonic() >= deadline:
                break
            emit(
                "app_ack",
                request_id=rid,
                action=msg["action"],
                device_ms=result["device_ms"],
                events=len(result["events"]),
                dropped=result["dropped"],
            )
            return result
        raise DeviceError(
            "APP_TIMEOUT",
            "未收到匹配回执，请检查 Debug 包、文件目录和监听器。操作可能已发生，未重发。",
            request_id=rid,
        )


def watch(device, params, pause, emit, salt=None):
    """Poll only the selected UI or a tag-limited tail. Count same-ms duplicates within a sample."""
    salt = salt or os.urandom(32)
    start = device.clock()
    seen = Counter()
    frames = []
    previous = None
    total = 0
    for number in range(params.get("samples", 3)):
        pause(params.get("interval_ms", 500) / 1000 if number else 0)
        frame = {"sample": number + 1}
        if any(k in params for k in ("id", "type", "text")):
            view = layout(*device.tree(), {**params, "limit": 3})
            positions = [row["bounds"] for row in view["nodes"]]
            signature = (view["matched"], positions)
            frame.update(
                matched=view["matched"],
                bounds=positions,
                sample_host_ms=view["sample_host_ms"],
                changed=None if previous is None else signature != previous,
            )
            previous = signature
        frame.update(clock_sample(device))
        if "tag" in params:
            tag = params["tag"]
            raw = device.logs(tag, 101)
            evidence = parse_logs(
                raw,
                tag=tag,
                salt=salt,
                since_ms=start,
                until_ms=frame["device_ms"],
                keyword=params.get("keyword", ""),
                limit=100,
            )
            entries = []
            counts = Counter()
            tail = raw.splitlines()[-100:]
            for entry in evidence["entries"]:
                line = tail[entry["tail_index"]]
                key = hashlib.sha256(line.encode()).digest()
                counts[key] += 1
                if counts[key] > seen[key]:
                    entries.append(entry)
            seen |= counts
            frame.update(
                events=entries,
                tail_truncated=evidence["tail_truncated"],
                unparsed_lines=evidence["unparsed_lines"],
            )
            total += len(entries)
        emit("sample", **frame)
        frames.append(frame)
    return {"device_start_ms": start, "samples": frames, "new_log_entries": total, "completeness": "unknown"}
