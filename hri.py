#!/usr/bin/env python3
"""CLI for the same validated operation table used by the DSH adapter."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harmony_ri import VERSION, DeviceError
from harmony_ri.commands import SCENE_ONLY, SPECS, catalog, invalid, public_spec

MAX_REQUEST = 256 * 1024


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)

    def error(self, message):
        invalid("参数错误，请查看子命令 --help。")


def common(parser):
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="紧凑 JSON")
    parser.add_argument("--device", default=argparse.SUPPRESS, help="devices 返回的代号")


def parser():
    root = Parser(prog="hri", description="HarmonyOS 端侧指令集 · 设备写操作默认离线预演")
    root.add_argument("--version", action="version", version=VERSION)
    common(root)
    subs = root.add_subparsers(dest="command", required=True)
    for name in SPECS:
        if name in SCENE_ONLY:
            continue
        desc, spec = public_spec(name)
        sub = subs.add_parser(name, description=desc, help=desc)
        common(sub)
        if name in ("watch", "link", "roundtrip", "app_message", "swipe_until", "run"):
            sub.add_argument("--stream", action="store_true", help="输出 JSONL 进度与最终结果")
        if name in ("run", "screenshot"):
            sub.add_argument("--out", help="本地输出目录")
        if name in ("run", "roundtrip"):
            sub.add_argument("--file", required=name == "run", help="UTF-8 JSON 文件，- 从标准输入读取")
        for key, rule in spec["properties"].items():
            if key in ("device", "payload") or (name == "run" and key not in ("execute", "plan_id")):
                continue
            opt = dict(help=rule["description"].replace("%", "%%"), required=key in spec["required"], default=argparse.SUPPRESS)
            if rule["type"] == "boolean":
                opt["action"] = "store_true"
            if rule["type"] == "integer":
                opt["type"] = int
            if "enum" in rule:
                opt["choices"] = rule["enum"]
            sub.add_argument("--" + key.replace("_", "-"), **opt)
    listing = subs.add_parser("catalog", help="离线列出指令或按名称查看参数")
    listing.add_argument("--name", choices=sorted(SPECS), default=argparse.SUPPRESS)
    listing.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    sub = subs.add_parser("call", help="从受限 JSON 输入调用一条指令")
    common(sub)
    sub.add_argument("--file", default="-", help="JSON 文件，默认从标准输入读取")
    sub.add_argument("--plan-id", default=argparse.SUPPRESS)
    sub.add_argument("--execute", action="store_true", default=argparse.SUPPRESS)
    sub.add_argument("--out")
    sub.add_argument("--stream", action="store_true")
    return root


def unique(pairs):
    obj = {}
    for k, value in pairs:
        if k in obj:
            invalid("JSON 键重复。")
        obj[k] = value
    return obj


def read_object(path):
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        else:
            if not Path(path).is_file():
                invalid("需要本地普通 JSON 文件。")
            with Path(path).open("rb") as stream:
                raw = stream.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            invalid("JSON 请求超过 256 KiB。")
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique,
                          parse_constant=lambda _: invalid("请提供有限 JSON 数值。"))
    except (ValueError, OSError, RecursionError, UnicodeError):
        invalid("读取输入失败，需要有效的 UTF-8 JSON。")
    if not isinstance(data, dict):
        invalid("JSON 输入必须是一个对象。")
    if data.keys() & {"execute", "plan_id"}:
        invalid("输入文件不能授权执行，请使用命令行选项。")
    return data


def invoke(op, args, output, progress):
    if op == "catalog":
        if args.keys() - {"name"} or ("name" in args and
                (not isinstance(args["name"], str) or args["name"] not in SPECS)):
            invalid("catalog 仅接受已知指令名称。")
        key = args.get("name")
        if key in SCENE_ONLY:
            desc, spec = SPECS[key]
            data = [dict(name=key, description=desc, inputSchema=spec, scene_only=True)]
        else:
            data = catalog(key)
        return dict(ok=True, op=op, version=VERSION, data=data, scene_steps=sorted(SCENE_ONLY))
    from harmony_ri import call
    return call(op, args, output=output, on_event=progress)


def main():
    op, stream, compact = None, False, True

    def event(item):
        print(json.dumps(item, ensure_ascii=True, allow_nan=False), flush=True)

    try:
        args = vars(parser().parse_args())
        op = args.pop("command")
        compact = args.pop("json", False)
        stream = args.pop("stream", False)
        output = args.pop("out", None)
        path = args.pop("file", None)
        if op == "roundtrip" and path is not None:
            args["payload"] = read_object(path)
        elif op in ("call", "run"):
            data = read_object(path)
            if op == "call":
                op = data.pop("op", None)
                if not isinstance(op, str) or op not in set(SPECS) | {"catalog"}:
                    op = None
                    invalid("未知的指令。")
                if "params" in data:
                    params = data.pop("params")
                    if (data.keys() - {"device"} or not isinstance(params, dict)
                            or params.keys() & {"device", "op", "plan_id", "execute"}):
                        invalid("嵌套参数中不允许覆写指令、设备或执行授权。")
                    data.update(params)
            if data.keys() & args.keys():
                invalid("文件和命令行不能重复指定参数。")
            args.update(data)
        result = invoke(op, args, output, event if stream else None)
    except DeviceError as e:
        result = dict(ok=False, op=op, version=VERSION, error=e.error)
    if stream:
        event({"type": "result", **result})
    else:
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=None if compact else 2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
