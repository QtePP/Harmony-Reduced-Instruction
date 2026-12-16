"""The HDC boundary. All remote arguments are constants, generated names or validated values."""

import hashlib
import json
import os
import re
import struct
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from . import DeviceError


def now():
    return time.time_ns() // 1_000_000


def locate():
    binary = "hdc.exe" if os.name == "nt" else "hdc"
    configured = os.environ.get("HARMONY_HDC")
    installed = Path.home() / ".local" / "share" / "harmony-ri"
    pinned = installed / ".hdc-path"
    if not configured and Path(__file__).resolve().parents[1] == installed.resolve() and pinned.is_file():
        candidate = Path(pinned.read_text(encoding="utf-8").strip())
        if candidate.is_absolute() and candidate.is_file():
            configured = str(candidate)
    if configured:
        explicit = Path(configured).expanduser()
        if not explicit.is_absolute():
            raise DeviceError("NO_HDC", "HARMONY_HDC 必须是本机 HDC 可执行文件的绝对路径。")
        options = [explicit]
    else:
        options = []
        for key in ("DEVECO_SDK_HOME", "OHOS_SDK_HOME", "DEVECO_CLI_CLT_PATH"):
            if os.environ.get(key):
                root = Path(os.environ[key])
                for sub in (
                    "",
                    "toolchains",
                    "openharmony/toolchains",
                    "default/openharmony/toolchains",
                    "sdk/default/openharmony/toolchains",
                    "sdk/openharmony/toolchains",
                ):
                    options.append(root / sub / binary)
        # Do not search the working directory implicitly on Windows.
        for entry in os.get_exec_path():
            root = Path(entry.strip('"'))
            if root.is_absolute() and root.resolve() != Path.cwd().resolve():
                options.append(root / binary)
        options.append(
            Path("/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc")
        )
        for key in ("ProgramFiles", "LOCALAPPDATA", "ProgramFiles(x86)"):
            if os.environ.get(key):
                for folder in ("Huawei/DevEco Studio", "Huawei/DevEco-Studio", "DevEco Studio"):
                    options.append(
                        Path(os.environ[key]) / folder / "sdk/default/openharmony/toolchains" / binary
                    )
    for p in options:
        if not p.is_absolute() or p.name.lower() != binary:
            continue
        if p.is_file() and os.access(p, os.X_OK):
            resolved = p.resolve()
            if resolved.name.lower() == binary:
                return str(resolved)
    raise DeviceError("NO_HDC", "未找到 HDC。请设置 HARMONY_HDC 为 hdc 或 hdc.exe 的绝对路径。")


# Some hdc versions forward the device error to stdout but still return 0.
_FAILURE = re.compile(
    r"(?im)^\s*(?:\[fail\]|\[error\]|error\b|fail(?:ed|ure)?\b|permission denied|"
    r"unauthorized|unauthori[sz]ed device|device not found|no target|target .*not found|"
    r"illegal argument|invalid (?:argument|parameter)|missing parameter|usage\s*:|"
    r"(?:/system/bin/)?(?:ba)?sh:|get parameter .*fail!|.*\[CODE:\s*-\d+\])"
)


def invoke(binary, *args, cwd=None, timeout=15):
    try:
        result = subprocess.run(
            [binary, *map(str, args)],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            shell=False,
        )
    except subprocess.TimeoutExpired as e:
        raise DeviceError("TIMEOUT", "HDC 执行超时。检查平板连接状态，操作可能已发生，请先检查页面。") from e
    except OSError as e:
        raise DeviceError("HDC_START", "无法启动 HDC，请检查文件和执行权限。") from e
    if len(result.stdout) > 16 * 1024 * 1024 or len(result.stderr) > 1024 * 1024:
        raise DeviceError("HDC_OUTPUT_LIMIT", "HDC 输出过大，请缩小查询范围。")
    out = result.stdout.decode("utf-8", "replace").strip()
    err = result.stderr.decode("utf-8", "replace")
    if result.returncode or _FAILURE.search(out) or _FAILURE.search(err):
        raise DeviceError(
            "HDC_FAILED", "HDC 命令失败，请检查设备授权、系统工具和参数。", exit_code=result.returncode
        )
    return out


def ref(serial):
    return "dev-" + hashlib.sha256(serial.encode()).hexdigest()[:12]


def targets(binary):
    rows = {}
    for line in invoke(binary, "list", "targets", "-v").splitlines():
        parts = line.strip().split()
        if len(parts) < 3 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,126}", parts[0]):
            continue
        if parts[2].lower() != "connected":
            continue
        serial = parts[0]
        alias = ref(serial)
        if alias in rows and rows[alias] != serial:
            raise DeviceError("AMBIGUOUS_DEVICE", "发现重复设备代号，无法安全选择目标。")
        rows[alias] = serial
    return rows


class Device:
    def __init__(self, device=None):
        self.binary = locate()
        devices = targets(self.binary)
        if not devices:
            raise DeviceError("NO_DEVICE", "未发现已授权设备，请检查 USB 连接和调试授权。")
        if not device:
            if len(devices) > 1:
                raise DeviceError("MULTIPLE_DEVICES", "请用 --device 选择一台设备。", devices=list(devices))
            device = next(iter(devices))
        if device not in devices:
            raise DeviceError("UNKNOWN_DEVICE", "设备不在线，请重新执行 devices。", devices=list(devices))
        self.id = device
        self.serial = devices[device]
        self.warnings = []

    def _hdc(self, *args, **kwargs):
        return invoke(self.binary, "-t", self.serial, *args, **kwargs)

    def _shell(self, *args, **kwargs):
        return self._hdc("shell", *args, **kwargs)

    def info(self):
        def get(key):
            return self._shell("param", "get", "const." + key)

        return {
            "name": get("product.name"),
            "model": get("product.model"),
            "type": get("product.devicetype"),
            "api": get("ohos.apiversion"),
            "uitest": self._shell("uitest", "--version"),
        }

    def clock(self):
        value = self._shell("date", "+%s%3N")
        if not re.fullmatch(r"\d{13}", value):
            raise DeviceError("CLOCK", "设备未提供毫秒时间戳，无法界定日志窗口。")
        return int(value)

    def _capture(self, image):
        ext = "png" if image else "json"
        remote = "/data/local/tmp/harmony_ri_" + uuid.uuid4().hex + "." + ext
        args = ("uitest", "screenCap", "-p") if image else ("uitest", "dumpLayout", "-p")
        with tempfile.TemporaryDirectory(prefix="harmony-") as temp:
            try:
                self._shell(*args, remote)
                filename = "capture." + ext
                ack = self._hdc("file", "recv", remote, filename, cwd=temp, timeout=25)
                path = Path(temp) / filename
                if "FileTransfer finish" not in ack or not path.is_file() or not path.stat().st_size:
                    raise DeviceError("TRANSFER", "设备采集文件未完整传回。")
                if path.is_symlink() or path.stat().st_size > (64 if image else 16) * 1024 * 1024:
                    raise DeviceError("CAPTURE_SIZE", "采集文件超过上限或路径异常。")
                return path.read_bytes()
            finally:
                # Only ever remove the unique temporary path allocated by this invocation.
                try:
                    cleanup = self._shell("rm", "-f", remote)
                    if cleanup:
                        self.warnings.append("请检查临时文件是否已清理 " + remote)
                except DeviceError:
                    self.warnings.append("设备临时文件清理失败 " + remote)

    def tree(self):
        start = now()
        try:
            tree = json.loads(self._capture(False))
        except (ValueError, RecursionError) as e:
            raise DeviceError("BAD_TREE", "设备未返回可解析的 UI 树。") from e
        return tree, [start, now()]

    def screenshot(self, directory):
        data = self._capture(True)
        if len(data) < 45 or not (
            data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and data[-8:-4] == b"IEND"
        ):
            raise DeviceError("BAD_IMAGE", "截图不是完整的 PNG 文件。")
        w, h = struct.unpack(">II", data[16:24])
        if not w or not h:
            raise DeviceError("BAD_IMAGE", "截图尺寸无效。")
        path = directory / ("screen-" + uuid.uuid4().hex[:12] + ".png")
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            out.write(data)
        return {"path": str(path), "width": w, "height": h, "bytes": len(data)}

    def input(self, *args):
        # HDC serializes shell arguments on the remote side. Validate against
        # the same narrow command vocabulary even for low-level callers.
        if not args:
            raise DeviceError("INVALID_ARGUMENT", "缺少输入指令。")
        op, *values = args
        numeric = all(type(v) is int and 0 <= v <= 65535 for v in values)
        if not (
            (op in ("click", "doubleClick", "longClick") and len(values) == 2 and numeric)
            or (op in ("swipe", "drag") and len(values) == 5 and numeric and 200 <= values[-1] <= 40000)
            or (op == "keyEvent" and values in (["Back"], ["Home"]))
            or (
                op == "text"
                and len(values) == 1
                and isinstance(values[0], str)
                and re.fullmatch(r"[a-zA-Z0-9_\u4e00-\u9fff]{1,100}", values[0])
            )
        ):
            raise DeviceError("INVALID_ARGUMENT", "不支持的 UiTest 输入。")
        reply = self._shell("uitest", "uiInput", *args)
        # Some UiTest versions acknowledge dispatch with exactly "No Error".
        if reply != "No Error" and not re.fullmatch(r"(?i)(?:success(?:ful(?:ly)?)?|done)[.!]?", reply):
            raise DeviceError("INPUT_UNCONFIRMED", "设备未确认操作。请检查当前页面再决定是否重试。")

    def launch(self, bundle, ability):
        from .commands import validate

        validate("launch", {"bundle": bundle, "ability": ability})
        reply = self._shell("aa", "start", "-b", bundle, "-a", ability)
        if not re.fullmatch(r"(?i)(?:start ability )?success(?:ful(?:ly)?)?[.!]?", reply):
            raise DeviceError("LAUNCH_UNCONFIRMED", "设备未确认启动。请检查包名和 Ability。")

    def logs(self, tag, count):
        from .commands import validate

        validate("logs", {"tag": tag})
        if type(count) is not int or not 1 <= count <= 2001:
            raise DeviceError("INVALID_ARGUMENT", "查询行数超出上限。")
        return self._shell("hilog", "-T", tag, "-v", "epoch", "-v", "msec", "-z", count)
