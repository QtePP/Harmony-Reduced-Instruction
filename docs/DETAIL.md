# 设备指令与插件协议

## 运行结构

DSH 从 `package.json` 的 `dsh.bundle.patch` 加载 `cordis.patch.yml` 中的 `harmony-ri`，通过 Cordis 的 tools 服务注册 `harmony_ri`。插件入口使用原生 ToolDefinition。安装过程不执行下载、编译或设备操作。需要执行指令时才启动本包的 Python CLI，命令结束后该进程退出。插件不改变 HDC 自身的服务生命周期。

Codex 技能、Git Bash、CMD 与 DSH 共用同一份校验规则。CLI 支持 `--json` 紧凑输出，`call --file -` 接受 UTF-8 JSON。DSH 工具参数形如 `{op, params, device?, execute?, plan_id?}`。终端 JSON 文件不允许自带调用授权，执行选项从命令行传入。公共 `params` 使用 snake_case，独立命令行参数使用短横线。所有返回以 `ok` 判定，CLI 成功返回 0，失败返回 2。长调用可从 CLI 查看 JSONL 进度，末行 `type=result`。

## 指令表

| 功能 | 指令 | 用途 |
|---|---|---|
| 设备 | `devices` `doctor` `info` | 在线目标代号、HDC 授权、设备版本和时间 |
| 控件 | `layout` `find` `wait_for` `observe` | 几何可见区、精确查找、等待和多次采样 |
| 手势 | `tap` `swipe` `swipe_until` `drag` | 单击、双击、长按、四向或坐标滑动、区域查找、拖动 |
| 导航与输入 | `home` `back` `launch` `input` | 主屏、返回、启动 Ability、向已聚焦控件写入测试文字 |
| 证据 | `screenshot` `logs` | 本地 PNG、按标签筛选 HiLog 白名单 |
| 双向交互 | `link` `watch` `roundtrip` `app_message` | 时钟测量、状态采样、JSON 双向回传、Debug 应用回执 |
| 流程 | `run` | 按给定顺序运行 1～100 步，保留轨迹和可选日志 |

离线查询 `catalog` 不计入 22 条设备指令。用 `bash hri --json catalog --name swipe` 查看某一条的完整输入约束。场景专用步骤为 `wait`、`mark` 与 `expect`。每步一个扁平对象，例如 `{"op":"expect","id":"test_list","count":1,"enabled":true}`。可指定单个目标的 `bounds`，顺序为左上角 x、y 和右下角 x、y。断言不通过立即终止后续操作。等待匹配允许轮询，严格路径优先选择固定次数的 `swipe`，探索路径可选有上限的 `swipe_until`。

手势按手指移动方向描述。方向滑动默认在全屏或指定容器的 20% 到 80% 之间完成，坐标为当前屏幕的物理像素。点击默认要求唯一目标，也允许只给 x 和 y。若页面有遮挡或动态内容，应增加前后断言。按坐标点击前应另行核对布局。

## 进程与数据

- 修改设备、发送消息和运行场景必须先校验参数，绑定设备、版本和请求的 SHA-256。改变其中任何一项都要再次预演。摘要可能随同一输入重复出现，不是身份令牌。
- 原生插件只维护一个执行入口，不接受任意脚本、命令行、主机文件路径或远端 shell。DSH 写操作与读取截图、日志或明文页面需要宿主一次性同意。若没有审批通道，停止调用。命令超时或撤销不等于已回滚，确认状态后再继续。
- DSH 子进程默认上限 120 秒，输入不超过 256 KiB，输出不超过 2 MiB。长场景可用 CLI。不要在请求参数、步骤标记或工具回执里放秘密信息。
- 默认本地输出目录为 `~/.harmony-ri`，可用 `HARMONY_RI_HOME` 调整。设备锁默认使用 `~/.harmony-device/locks`，由 `HARMONY_DEVICE_HOME` 控制，便于同机多个调用端互斥。
- 截图、控件 ID、界面文本与本地文件路径可能包含个人信息。只在需要时开启 `include_text`。运行目录中的精简轨迹、截图与调试回执由使用者管理。卸载插件不会删除这些内容。
- HDC 由用户在本机配置并完成授权，插件不请求打开远程调试端口。日志截断、时序不完整或未获取目标记录时，不能据此断言应用漏报。

## Python 调用

```python
from harmony_ri import call

args = {"device": "dev-000000000000", "direction": "right", "speed": 1200}
preview = call("swipe", args)
assert preview["ok"] and not preview["data"]["device_contacted"]
print(preview["data"]["plan_id"])
```

经用户明确授权，调用方才可向同一参数副本加入 `execute=True` 和 `plan_id`。采集场景使用 `call("run", ...)`。在已有自动化框架中可以用 `Recording` 包装只读采集。执行有副作用的动作应通过已校验的 run 计划。
