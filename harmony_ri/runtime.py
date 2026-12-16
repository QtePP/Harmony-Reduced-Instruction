"""Single-device command execution, ordered scenes and local evidence."""

import hashlib
import json
import os
import platform
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import VERSION, DeviceError
from .bridge import Device, invoke, locate, now, targets
from .commands import MATCH, MUTATING, SPECS, WRITES, invalid, validate
from .evidence import layout, parse_logs, pseudonym

cancel_event = ContextVar("cancel_event", default=None)
progress = ContextVar("progress", default=None)


def emit(event, **data):
    handler = progress.get()
    if handler:
        handler(event, data)


def pause(seconds=0):
    event = cancel_event.get()
    if event is None:
        if seconds:
            time.sleep(seconds)
    elif event.wait(seconds):
        raise DeviceError("CANCELLED", "任务已取消，停止后续操作。")


def home():
    return Path(os.environ.get("HARMONY_RI_HOME") or Path.home() / ".harmony-ri").expanduser().resolve()


def lock_root():
    # The older device runner uses the same serial aliases and file locks.
    return (
        Path(os.environ.get("HARMONY_DEVICE_HOME") or Path.home() / ".harmony-device").expanduser().resolve()
        / "locks"
    )


def directory(path):
    path = Path(path).expanduser().resolve()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def append(path, data):
    flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "a", encoding="utf-8") as stream:
        stream.write(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n")


@contextmanager
def exclusive(device):
    path = directory(lock_root()) / (device.id + ".lock")
    flags = os.O_APPEND | os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags, 0o600), "a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise DeviceError("DEVICE_BUSY", "该设备正在被另一个插件任务占用。") from e
        # On either OS, closing the file handle releases the lock, even on process exit.
        yield


def audit(device, name, state, run_id=None):
    append(
        directory(home()) / "audit.jsonl",
        dict(host_ms=now(), version=VERSION, device=device.id, op=name, status=state, run_id=run_id),
    )


def read_screen(device, p):
    tree, sample = device.tree()
    return layout(tree, sample, p)


def check_point(screen, x, y):
    if not (screen[0] <= x < screen[2] and screen[1] <= y < screen[3]):
        raise DeviceError("OUT_OF_BOUNDS", "坐标不在当前屏幕内。", screen=screen)


def center(bounds):
    left, top, right, bottom = bounds
    return (left + right) // 2, (top + bottom) // 2


def gesture(device, name, p):
    result = {"dispatched": True}
    if name in ("home", "back"):
        device.input("keyEvent", name.title())
    elif name == "launch":
        device.launch(p["bundle"], p["ability"])
    elif name == "input":
        device.input("text", p["value"])
    elif name == "tap":
        view = read_screen(device, {**p, "limit": 1})
        if "x" in p:
            x, y = p["x"], p["y"]
        else:
            if view["matched"] != 1:
                raise DeviceError("TARGET_COUNT", "点击要求唯一可见目标。", matched=view["matched"])
            target = view["nodes"][0]
            if target["enabled"] is False:
                raise DeviceError("DISABLED", "目标控件处于禁用状态。")
            x, y = center(target["bounds"])
            result["target"] = target
        check_point(view["screen"], x, y)
        mode = {"single": "click", "double": "doubleClick", "long": "longClick"}
        pause()
        device.input(mode[p.get("mode", "single")], x, y)
        result.update(x=x, y=y)
    else:
        tree, sample = device.tree()
        return move(device, name, p, swipe_bounds(tree, sample, p))
    return result


def swipe_bounds(tree, sample, p):
    if "container_id" not in p:
        return layout(tree, sample, {"limit": 1})["screen"]
    selector = {"id": p["container_id"], "limit": 1}
    if "bundle" in p:
        selector["bundle"] = p["bundle"]
    container = layout(tree, sample, selector)
    if container["matched"] != 1 or container["nodes"][0]["enabled"] is False:
        raise DeviceError("CONTAINER_COUNT", "滑动区域必须唯一可见且可用。", matched=container["matched"])
    return container["nodes"][0]["bounds"]


def motion_args(name, p, screen):
    if "direction" in p:
        left, top, right, bottom = screen
        w, h = right - left, bottom - top
        x, y = left + w // 2, top + h // 2
        x1, x2, y1, y2 = left + w // 5, left + 4 * w // 5, top + h // 5, top + 4 * h // 5
        start_x, start_y, end_x, end_y = {
            "left": (x2, y, x1, y),
            "right": (x1, y, x2, y),
            "up": (x, y2, x, y1),
            "down": (x, y1, x, y2),
        }[p["direction"]]
        p = dict(p, x1=start_x, x2=end_x, y1=start_y, y2=end_y)
    if (p["x1"], p["y1"]) == (p["x2"], p["y2"]):
        raise DeviceError("EMPTY_GESTURE", "当前区域太小，无法滑动。")
    check_point(screen, p["x1"], p["y1"])
    check_point(screen, p["x2"], p["y2"])
    return name, p["x1"], p["y1"], p["x2"], p["y2"], p.get("speed", 1000)


def move(device, name, p, screen):
    args = motion_args(name, p, screen)
    pause()
    device.input(*args)
    return {
        "dispatched": True,
        "path_px": list(args[1:5]),
        "delta_px": [args[3] - args[1], args[4] - args[2]],
    }


def swipe_until(device, p):
    paths = []
    for attempt in range(p.get("max_swipes", 3) + 1):
        pause(p.get("interval_ms", 350) / 1000 if attempt else 0)
        tree, sample = device.tree()
        target = layout(tree, sample, {**p, "limit": 1})
        emit("target_checked", swipes=attempt, matched=target["matched"], sample_host_ms=sample)
        if target["matched"] > 1:
            raise DeviceError(
                "TARGET_COUNT", "目标不唯一，已停止。", matched=target["matched"], swipes=attempt
            )
        if target["matched"] == 1:
            return {"matched": 1, "swipes": attempt, "paths_px": paths, "target": target["nodes"][0]}
        if attempt == p.get("max_swipes", 3):
            break
        bounds = swipe_bounds(tree, sample, p)
        result = move(device, "swipe", p, bounds)
        paths.append(result["path_px"])
        emit("swipe_sent", swipes=attempt + 1, path_px=result["path_px"])
    raise DeviceError(
        "TARGET_NOT_FOUND", "达到滑动次数上限，目标仍不可见。", swipes=len(paths), paths_px=paths
    )


def perform(device, name, p, out=None, salt=None):
    pause()
    if name in ("link", "roundtrip", "app_message", "watch"):
        from .communication import app_message, link, roundtrip, watch

        if name == "watch":
            return watch(device, p, pause, emit, salt)
        return {"link": link, "roundtrip": roundtrip, "app_message": app_message}[name](
            device, p, pause, emit
        )
    if name == "swipe_until":
        return swipe_until(device, p)
    if name in WRITES:
        return gesture(device, name, p)
    if name == "info":
        return {**device.info(), "device_ms": device.clock()}
    if name in ("layout", "find"):
        return read_screen(device, p)
    if name == "expect":
        count = p.get("count", 1)
        selected = {k: v for k, v in p.items() if k in MATCH}
        view = read_screen(device, {**selected, "limit": max(count, 1)})
        mismatches = []
        if view["matched"] != count:
            mismatches.append("count")
        else:
            for field in ("enabled", "bounds"):
                if field in p and any(row[field] != p[field] for row in view["nodes"]):
                    mismatches.append(field)
        if mismatches:
            raise DeviceError(
                "EXPECT_FAILED",
                "页面断言失败，停止后续步骤。",
                fields=mismatches,
                expected=count,
                matched=view["matched"],
            )
        return {"matched": view["matched"], "passed": True, "sample_host_ms": view["sample_host_ms"]}
    if name == "wait_for":
        deadline = time.monotonic() + p.get("timeout_ms", 8000) / 1000
        while True:
            result = read_screen(device, p)
            if result["matched"]:
                return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DeviceError("WAIT_TIMEOUT", "等待可见控件超时。")
            pause(min(remaining, p.get("interval_ms", 200) / 1000))
    if name == "observe":
        samples = []
        for index in range(p.get("samples", 3)):
            if index:
                pause(p.get("interval_ms", 200) / 1000)
            samples.append(read_screen(device, p))
        return {"samples": samples, "continuous_exposure_verified": False}
    if name == "screenshot":
        return device.screenshot(directory(out or home() / "screens"))
    if name == "logs":
        return parse_logs(device.logs(p["tag"], p.get("limit", 100) + 1), salt=salt or os.urandom(32), **p)
    if name == "wait":
        pause(p["ms"] / 1000)
        return {"waited_ms": p["ms"]}
    if name == "mark":
        return {"label": p["label"]}
    invalid("未知操作。")


_PRIVATE = {"value", "text", "keyword", "payload", "log_keyword", "session"}


def safe_args(p):
    return {k: ("[hidden]" if k in _PRIVATE else v) for k, v in p.items()}


def trace_value(value):
    # A request may intentionally return visible text to the caller. Never persist it.
    if isinstance(value, dict):
        return {k: trace_value(v) for k, v in value.items() if k not in _PRIVATE}
    if isinstance(value, list):
        return [trace_value(v) for v in value]
    return value


def error_for(exc):
    if isinstance(exc, DeviceError):
        return exc.error
    if isinstance(exc, OSError):
        return {"code": "LOCAL_IO", "message": "本机文件读写失败，请检查目录和权限。"}
    return {"code": "EXECUTION_ERROR", "message": "执行异常。", "type": type(exc).__name__}


_APPROVED_RUN = object()


class Recording:
    """Read-only recording hook. Submit all UI actions through call("run", ...) with a matching plan."""

    def __init__(
        self,
        name,
        *,
        device=None,
        log_tag=None,
        log_limit=100,
        log_keyword=None,
        app_bundle=None,
        output=None,
        _approval=None,
    ):
        self._approved = _approval is _APPROVED_RUN
        if app_bundle is not None and not self._approved:
            raise DeviceError("PREVIEW_ONLY", "调试应用通信需要先预演并确认整个 run。")
        self.query = {}
        if log_tag is not None:
            self.query = dict(tag=log_tag, limit=log_limit)
            if log_keyword is not None:
                self.query["keyword"] = log_keyword
            validate("logs", self.query)
        validate("run", {"name": name, "steps": [{"op": "mark", "label": "start"}]})
        if app_bundle is not None:
            validate("app_message", {"bundle": app_bundle, "action": "ping"})
        self.app_bundle = app_bundle
        if device is not None:
            validate("info", {"device": device})
        self.device = Device(device)
        self.run_id = str(now()) + "-" + uuid.uuid4().hex[:10]
        self.path = Path(output or home() / "runs").resolve() / self.run_id
        self.salt = os.urandom(32)
        self.summary = {
            "version": VERSION,
            "run_id": self.run_id,
            "name": name,
            "device": self.device.id,
            "directory": str(self.path),
            "steps": 0,
            "log_status": "not_requested",
            "app_status": "not_requested",
        }
        self.active = False

    def __enter__(self):
        self.lock = exclusive(self.device)
        self.lock.__enter__()
        try:
            self.path.mkdir(mode=0o700, parents=True, exist_ok=False)
            audit(self.device, "run", "started", self.run_id)
            self.summary["host_start_ms"] = now()
            self.summary["device_start_ms"] = self.device.clock()
            emit(
                "run_started",
                run_id=self.run_id,
                device=self.device.id,
                device_ms=self.summary["device_start_ms"],
            )
            if self.app_bundle:
                self.summary["app_status"] = "starting"
                self._message("begin")
                self.summary["app_status"] = "recording"
            self.active = True
            return self
        except BaseException as exc:
            self.lock.__exit__(None, None, None)
            if self.path.is_dir() and isinstance(exc, DeviceError):
                audit(self.device, "run", "failed", self.run_id)
                if self.summary["app_status"] == "starting":
                    self.summary["app_status"] = "failed"
                self.summary.update(execution="failed", error=error_for(exc), warnings=self.device.warnings)
                (self.path / "summary.json").write_text(
                    json.dumps(self.summary, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                exc.error.update(directory=str(self.path))
            raise

    def _message(self, action):
        if not self._approved:
            raise DeviceError("PREVIEW_ONLY", "需要已确认的场景。")
        return perform(
            self.device, "app_message", {"action": action, "bundle": self.app_bundle, "session": self.run_id}
        )

    def step(self, op, **args):
        if not self.active:
            invalid("请在 with Recording(...) 内记录步骤。")
        validate(op, args, step=True)
        if op in MUTATING and not self._approved:
            raise DeviceError("PREVIEW_ONLY", "该记录器只允许采集。")
        self.summary["steps"] += 1
        row = dict(index=self.summary["steps"], op=op, args=safe_args(args), host_start_ms=now())
        start = time.monotonic_ns()
        emit("step_started", run_id=self.run_id, step=row["index"], op=op)
        try:
            row["result"] = perform(self.device, op, args, self.path, self.salt)
            return row["result"]
        except BaseException as exc:
            row["error"] = error_for(exc)
            self.summary["failed_step"] = row["index"]
            raise
        finally:
            row.update(host_end_ms=now(), elapsed_ms=(time.monotonic_ns() - start) // 1000000)
            append(self.path / "trace.jsonl", trace_value(row))
            detail = {
                k: v
                for k, v in row.get("result", {}).items()
                if k
                in (
                    "matched",
                    "screen",
                    "path_px",
                    "dispatched",
                    "device_ms",
                    "bytes_verified",
                    "new_log_entries",
                )
            }
            emit(
                "step_failed" if "error" in row else "step_finished",
                run_id=self.run_id,
                step=row["index"],
                op=op,
                elapsed_ms=row["elapsed_ms"],
                **detail,
            )

    def mark(self, label):
        return self.step("mark", label=label)

    def alias(self, value):
        """Consistent pseudonyms for this recording and its filtered HiLog fields."""
        return pseudonym(value, self.salt)

    def _finish_app(self):
        s = self.summary
        if self.app_bundle:
            s["app_status"] = "failed"
            reply = self._message("end")
            (self.path / "app-events.json").write_text(
                json.dumps(reply, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            s["app_events"] = len(reply["events"])
            s["app_dropped"] = reply["dropped"]
            s["app_status"] = "partial" if reply["dropped"] else ("observed" if reply["events"] else "empty")

    def _finish(self):
        s = self.summary
        s["device_end_ms"] = self.device.clock()
        s["host_end_ms"] = now()
        if s["device_end_ms"] < s["device_start_ms"]:
            raise DeviceError("CLOCK", "设备时钟回退，无法确定日志窗口。")
        if self.query:
            s["log_status"] = "failed"
            query = dict(self.query, since_ms=s["device_start_ms"], until_ms=s["device_end_ms"])
            evidence = perform(self.device, "logs", query, salt=self.salt)
            (self.path / "hilog.json").write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            s["matched_lines"] = evidence["matched_lines"]
            s["log_status"] = (
                "partial" if evidence["tail_truncated"] or evidence["unparsed_lines"] else "unverified"
            )
            if not evidence["entries"]:
                s["log_status"] = "empty"
                raise DeviceError("NO_LOG_EVIDENCE", "指定窗口未采到目标日志，请检查标签和采集窗口。")
        if not s["steps"] or "failed_step" in s:
            raise DeviceError("INCOMPLETE_RUN", "场景未执行或有步骤失败。")

    def __exit__(self, kind, exc, tb):
        self.active = False
        failure = None
        try:
            try:
                self._finish_app()
            except Exception as e:
                failure = e
                self.summary["app_error"] = error_for(e)
            try:
                self._finish()
            except Exception as e:
                failure = failure or e
                self.summary["capture_error"] = error_for(e)
            if exc:
                self.summary["error"] = error_for(exc)
            self.summary.update(
                execution="failed" if exc or failure else "completed", warnings=self.device.warnings
            )
            (self.path / "summary.json").write_text(
                json.dumps(self.summary, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            audit(self.device, "run", self.summary["execution"], self.run_id)
            emit(
                "run_finished",
                run_id=self.run_id,
                execution=self.summary["execution"],
                app_status=self.summary["app_status"],
                log_status=self.summary["log_status"],
            )
            error = exc or failure
            if isinstance(error, DeviceError):
                error.error.update(directory=str(self.path), step=self.summary.get("failed_step"))
            if failure and exc is None:
                raise failure
        finally:
            self.lock.__exit__(kind, exc, tb)
        return False


def _plan(name, params):
    # The digest binds all validated input, including values hidden from the preview.
    canonical = json.dumps(
        [VERSION, name, params], ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def execute(name, p, output):
    if not isinstance(p, dict):
        invalid("指令参数必须是 JSON 对象。")
    # Freeze the whole plan before any progress callbacks or device discovery.
    try:
        serialized = json.dumps(p, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(serialized) > 1024 * 1024:
            invalid("请求大小不能超过 1 MiB。")
        p = json.loads(serialized)
    except (TypeError, ValueError, RecursionError) as exc:
        raise DeviceError("INVALID_ARGUMENT", "参数必须是有限的 JSON 对象。") from exc
    validate(name, p)
    pause()
    plan_id = None
    if name in MUTATING:
        authorized = p.pop("execute", False)
        supplied = p.pop("plan_id", None)
        plan_id = _plan(name, p)
        if supplied is not None and supplied != plan_id:
            raise DeviceError("PLAN_CHANGED", "参数、版本或绑定设备变化，请重新预演。")
        if not authorized:
            actions = (
                p["steps"]
                if name == "run"
                else [{"op": name, **{k: v for k, v in p.items() if k != "device"}}]
            )
            return {
                "preview": True,
                "device_contacted": False,
                "device": p.get("device"),
                "ready": "device" in p,
                "plan_id": plan_id,
                "operations": [step["op"] for step in actions],
                "steps": [safe_args(a) for a in actions],
                "ui_actions": sum(a["op"] in WRITES for a in actions),
                "name": p.get("name"),
                "log_tag": p.get("log_tag"),
                "app_bundle": p.get("app_bundle"),
            }
        if not p.get("device") or not supplied:
            raise DeviceError("PREVIEW_REQUIRED", "请指定设备，先预演并核对，再显式确认相同计划编号。")
    if name == "devices":
        return {"devices": list(targets(locate()))}
    if name == "run":
        options = {k: v for k, v in p.items() if k != "steps"}
        with Recording(**options, output=output, _approval=_APPROVED_RUN) as session:
            session.summary.update(plan_id=plan_id, device_contacted=True, preview=False)
            for action in p["steps"]:
                session.step(**action)
        return session.summary
    device = Device(p.get("device"))
    if name == "doctor":
        return {
            "device": device.id,
            "hdc": invoke(device.binary, "-v"),
            "python": platform.python_version(),
            "authorization": "HDC connected",
            "network_required": False,
            "device_ms": device.clock(),
            **device.info(),
        }
    with exclusive(device):
        audit(device, name, "started")
        try:
            data = perform(
                device, name, {k: v for k, v in p.items() if k not in ("device", "execute")}, output
            )
            audit(device, name, "completed")
        except Exception:
            audit(device, name, "failed")
            raise
    if plan_id is not None:
        data.update(plan_id=plan_id, device_contacted=True, preview=False)
    return {"device": device.id, **data, "warnings": device.warnings}


def call(name, params=None, *, output=None, on_event=None):
    envelope = {"version": VERSION, "op": name if isinstance(name, str) and name in SPECS else None}
    seq = 0

    def dispatch(event, data):
        nonlocal seq
        seq += 1
        on_event({"type": "progress", "seq": seq, "event": event, "at_ms": now(), **data})

    token = progress.set(dispatch if on_event else None)
    try:
        return {**envelope, "ok": True, "data": execute(name, {} if params is None else params, output)}
    except Exception as e:
        return {**envelope, "ok": False, "error": error_for(e)}
    finally:
        progress.reset(token)
