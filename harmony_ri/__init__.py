"""Host-side API for authorized HarmonyOS automation."""

VERSION = "1.0.0"
__all__ = ["call", "DeviceError", "Recording", "VERSION"]


class DeviceError(Exception):
    def __init__(self, code, message, **context):
        super().__init__(message)
        self.error = {"code": code, "message": message, **context}


def __getattr__(name):
    # Schema discovery and --help don't need the device driver.
    if name in ("call", "Recording"):
        from . import runtime

        return getattr(runtime, name)
    raise AttributeError(name)
