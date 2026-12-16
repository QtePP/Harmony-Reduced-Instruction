"""One validation contract for the CLI, Python API and scene steps."""

import re
from copy import deepcopy

from . import DeviceError


def string(doc, length=128, pattern=None):
    field = dict(type="string", description=doc, minLength=1, maxLength=length)
    if pattern:
        field["pattern"] = "^" + pattern + "$"
    return field


def integer(doc, low=0, high=65535):
    return dict(type="integer", description=doc, minimum=low, maximum=high)


def flag(doc):
    return dict(type="boolean", description=doc, default=False)


def schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


DEVICE = string("devices 返回的设备代号，写操作必须显式指定", 16, r"dev-[0-9a-f]{12}")
TAG = string("精确的业务 HiLog 标签", 63, r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*")
BUNDLE = string("应用包名", 128, r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+)+")
LABEL = string("非敏感场景或步骤标记", 72, r"[\u4e00-\u9fffA-Za-z0-9_. -]+")
EXECUTE = flag("明确为 true 才执行，默认仅离线检查参数")
MATCH = {
    "id": string("控件 id 精确匹配", 256),
    "text": string("可见文字精确匹配", 256),
    "type": string("控件类型"),
    "bundle": BUNDLE,
}
READ = {
    **MATCH,
    "limit": integer("最多返回的控件数，默认 25", 1, 300),
    "include_text": flag("返回可见文字，可能包含隐私"),
}
POINT = {"x": integer("水平像素坐标"), "y": integer("垂直像素坐标")}
PATH = {
    key: integer(doc)
    for key, doc in (("x1", "起点横坐标"), ("y1", "起点纵坐标"), ("x2", "终点横坐标"), ("y2", "终点纵坐标"))
}
SPEED = integer("速度，单位 px/s，默认 1000", 200, 40000)
KEYWORD = string("本地筛选的字面量", 80)
LIMIT = integer("末尾日志行数上限，默认 100", 1, 2000)
INTERVAL = integer("两次抓取之间的暂停毫秒数，默认 200", 50, 5000)
STAMP = integer("设备 Unix 毫秒时间戳", 0, 9999999999999)
WRITES = {"tap", "swipe", "swipe_until", "drag", "back", "home", "launch", "input"}
MUTATING = WRITES | {"roundtrip", "app_message", "run"}
SCENE_ONLY = {"wait", "mark", "expect"}
STEPS = (
    {"layout", "find", "wait_for", "observe", "screenshot", "link", "roundtrip", "watch"}
    | WRITES
    | SCENE_ONLY
)
SPECS = {}


def op(name, desc, props=None, required=()):
    SPECS[name] = (desc, schema(props or {}, required))


op("doctor", "检查 HDC、设备授权和 UiTest 版本")
op("devices", "列出可用设备代号，隐藏序列号")
op("link", "测量 PC 和设备的往返耗时及估计时差，不修改时钟", {"samples": integer("采样次数，默认 3", 1, 10)})
op(
    "roundtrip",
    "测试 JSON 传输、设备端 SHA-256 及逐字节回读。临时文件用完清理",
    {"payload": {"type": "object", "description": "最多 64 KiB 的非敏感测试对象，省略使用内置探针"}},
)
op(
    "watch",
    "采样设备心跳、控件状态或指定标签日志，按采样批次反馈",
    {
        **MATCH,
        "tag": TAG,
        "keyword": KEYWORD,
        "interval_ms": INTERVAL,
        "samples": integer("采样次数，默认 3", 1, 20),
    },
)
op(
    "app_message",
    "仅用于已接入本插件的 Debug 应用，发送测试指令并检查关联回执",
    {
        "bundle": BUNDLE,
        "action": {
            "type": "string",
            "enum": ["ping", "begin", "poll", "end"],
            "description": "连通、开始、读取、结束",
        },
        "session": string("测试运行编号，除 ping 外必填", 64, r"[A-Za-z0-9_.-]+"),
        "timeout_ms": integer("回执等待毫秒数，默认 6000", 500, 30000),
    },
    ["bundle", "action"],
)
op("info", "读取设备型号、系统 API 和端侧时钟")
op("layout", "读取可见控件及几何露出比例，默认隐藏文字", READ)
op("find", "按 id、text 或 type 精确查找可见控件", READ)
op(
    "wait_for",
    "等待目标控件可见，超时报错",
    {**READ, "timeout_ms": integer("默认 8000 毫秒", 1, 60000), "interval_ms": INTERVAL},
)
op(
    "observe",
    "多次采样目标控件，记录采样起止时间",
    {**READ, "samples": integer("采样次数，默认 3", 1, 20), "interval_ms": INTERVAL},
)
op("screenshot", "保存当前屏幕 PNG 到本机，仅返回路径")
op(
    "logs",
    "按指定标签读取 HiLog，返回白名单字段和匿名关联值",
    {"tag": TAG, "keyword": KEYWORD, "limit": LIMIT, "since_ms": STAMP, "until_ms": STAMP},
    ["tag"],
)
op(
    "tap",
    "点击唯一控件或一对像素坐标，可双击、长按",
    {
        **MATCH,
        **POINT,
        "mode": {"type": "string", "enum": ["single", "double", "long"], "description": "默认 single"},
    },
)
DIRECTION = {
    "type": "string",
    "description": "手指滑动方向，取范围内 20% 到 80% 的区域",
    "enum": ["left", "right", "up", "down"],
}
CONTAINER = string("限定滑动区域的唯一可见控件 ID", 256)
op(
    "swipe_until",
    "每次重新读取控件树，目标唯一可见后停止，不点击",
    {
        **MATCH,
        "direction": DIRECTION,
        "container_id": CONTAINER,
        "speed": SPEED,
        "max_swipes": integer("最大滑动次数，默认 3", 1, 10),
        "interval_ms": INTERVAL,
    },
    ["direction"],
)
op(
    "swipe",
    "指定像素起止点，或按当前屏幕比例朝指定方向滑动",
    {
        **PATH,
        "speed": SPEED,
        "direction": DIRECTION,
        "container_id": CONTAINER,
    },
)
op("drag", "按屏幕像素拖动", {**PATH, "speed": SPEED}, PATH)
op("back", "系统返回")
op("home", "返回主屏幕")
op(
    "launch",
    "启动指定应用的 Ability",
    {"bundle": BUNDLE, "ability": string("Ability 名称", 128, r"[a-zA-Z_][a-zA-Z0-9_.]*")},
    ["bundle", "ability"],
)
op(
    "input",
    "向已聚焦的测试控件输入非敏感测试文本",
    {"value": string("仅限非敏感中文、字母、数字和下划线", 100, r"[a-zA-Z0-9_\u4e00-\u9fff]+")},
    ["value"],
)
op(
    "expect",
    "检查可见控件数量和可选属性，不符则停止",
    {
        **MATCH,
        "count": integer("精确数量，默认 1", 0, 300),
        "enabled": {"type": "boolean", "description": "全部匹配控件的启用状态"},
        "bounds": {
            "type": "array",
            "items": integer("像素"),
            "minItems": 4,
            "maxItems": 4,
            "description": "单个目标的可见边界 [left,top,right,bottom]",
        },
    },
)
op("wait", "等待毫秒数", {"ms": integer("等待毫秒数", 1, 60000)}, ["ms"])
op("mark", "在独立操作轨迹里标记业务动作", {"label": LABEL}, ["label"])
op(
    "run",
    "分步执行场景，保留轨迹并可选采集同一时间窗的日志。默认只预演",
    {
        "name": LABEL,
        "steps": {
            "type": "array",
            "description": "按顺序执行，每步含 op 及对应工具参数，不含 device 或 execute",
            "items": {
                "type": "object",
                "properties": {"op": {"type": "string", "enum": sorted(STEPS)}},
                "required": ["op"],
            },
            "minItems": 1,
            "maxItems": 100,
        },
        "log_tag": TAG,
        "log_limit": LIMIT,
        "log_keyword": KEYWORD,
        "app_bundle": BUNDLE,
    },
    ["name", "steps"],
)


def public_spec(name):
    desc, spec = SPECS[name]
    props = dict(spec["properties"])
    if name != "devices":
        props["device"] = DEVICE
    if name in MUTATING:
        props["execute"] = EXECUTE
        props["plan_id"] = string("显式执行时必须提供同一设备与参数的预演编号", 64, r"[a-f0-9]{64}")
    return desc, schema(deepcopy(props), spec["required"])


def catalog(only=None):
    tools = []
    for name in SPECS:
        if name in SCENE_ONLY or (only is not None and name != only):
            continue
        desc, schema = public_spec(name)
        tools.append({"name": name, "description": desc, "inputSchema": schema, "mutating": name in MUTATING})
    return tools


def invalid(message):
    raise DeviceError("INVALID_ARGUMENT", message)


def validate(name, params, step=False):
    if not isinstance(name, str) or (name not in STEPS if step else name not in SPECS or name in SCENE_ONLY):
        invalid("未知指令。使用 --help 查看支持的操作。")
    if not isinstance(params, dict):
        invalid("指令参数必须是 JSON 对象。")
    spec = SPECS[name][1] if step else public_spec(name)[1]
    if set(params) - set(spec["properties"]):
        invalid(name + " 包含未定义参数。")
    for key in spec["required"]:
        if key not in params:
            invalid(name + " 缺少 " + key)
    for key, value in params.items():
        rule = spec["properties"][key]
        kind = rule["type"]
        if kind == "boolean":
            valid = type(value) is bool
        elif kind == "object":
            valid = isinstance(value, dict)
        elif kind == "integer":
            valid = type(value) is int and rule["minimum"] <= value <= rule["maximum"]
        elif kind == "string":
            valid = (
                type(value) is str
                and 0 < len(value) <= rule.get("maxLength", 256)
                and bool(value.strip())
                and "\0" not in value
                and (not rule.get("enum") or value in rule["enum"])
                and (not rule.get("pattern") or re.fullmatch(rule["pattern"], value))
            )
        else:
            valid = isinstance(value, list) and rule["minItems"] <= len(value) <= rule["maxItems"]
        if not valid:
            invalid(name + " 参数不符合约束 " + key)
    if name == "roundtrip" and "payload" in params:
        from .communication import encode_payload

        encode_payload(params["payload"])
    if name == "app_message" and (("session" in params) != (params["action"] != "ping")):
        invalid("ping 无需 session，其他应用指令必须提供 session。")
    if name == "watch" and "keyword" in params and "tag" not in params:
        invalid("按关键词监听时必须指定 tag。")
    if name == "watch" and "bundle" in params and not ({"id", "text", "type"} & params.keys()):
        invalid("控件监听按包名筛选时还需提供 id、text 或 type。")
    if name == "expect":
        n = params.get("count", 1)
        if n == 0 and ("bounds" in params or "enabled" in params):
            invalid("count=0 时不能同时断言启用状态或位置。")
        if "bounds" in params:
            b = params["bounds"]
            if (
                n != 1
                or not all(type(v) is int and 0 <= v <= 65535 for v in b)
                or b[2] <= b[0]
                or b[3] <= b[1]
            ):
                invalid("bounds 必须是单个矩形的四个整数坐标。")
    if name in ("find", "observe", "wait_for", "expect") and not ({"id", "text", "type"} & params.keys()):
        invalid("请提供 id、text 或 type。")
    if name == "tap":
        coords = params.keys() & POINT.keys()
        if coords:
            if len(coords) != 2 or params.keys() & MATCH.keys():
                invalid("坐标必须成对，且不能与控件选择器混用。")
        elif not ({"id", "text"} & params.keys()):
            invalid("点击需要 id、text 或 x 和 y。")
    if name == "swipe_until" and not (params.keys() & {"id", "text"}):
        invalid("滑动寻找目标需要 id 或 text。")
    if name == "swipe":
        if "container_id" in params and "direction" not in params:
            invalid("区域滑动必须提供 direction。")
        supplied = params.keys() & PATH.keys()
        if "direction" in params:
            if supplied:
                invalid("方向和像素坐标不能混用。")
            return
        if len(supplied) != 4:
            invalid("请提供 direction 或完整滑动坐标。")
    if name in ("swipe", "drag") and (params["x1"], params["y1"]) == (params["x2"], params["y2"]):
        invalid("手势起点和终点不能相同。")
    if name == "logs" and params.get("since_ms", 0) > params.get("until_ms", 9999999999999):
        invalid("日志窗口起点晚于终点。")
    if name == "run":
        if not params.get("log_tag") and ("log_keyword" in params or "log_limit" in params):
            invalid("需要指定 log_tag。")
        for i, action in enumerate(params["steps"], 1):
            if not isinstance(action, dict):
                raise DeviceError("INVALID_ARGUMENT", "场景中的每一步必须是对象。", step=i)
            try:
                validate(action.get("op"), {k: v for k, v in action.items() if k != "op"}, step=True)
            except DeviceError as e:
                e.error["step"] = i
                raise
