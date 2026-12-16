# 电脑与设备的三层交互

| 层次 | 请求 | 可核验的回执 |
|---|---|---|
| HDC 与 UiTest | `doctor`、`link`、`layout`、`watch` | 在线状态、往返时间、控件位置和指定标签的日志采样 |
| 临时文件交换 | `roundtrip` | 设备端 SHA-256、回读字节和清理告警 |
| Debug 应用 | `app_message` | 应用产生的请求关联、会话、顺序、设备时间及丢弃计数 |

## 直接使用

```bash
bash hri --json --device "$device" link --samples 3 --stream
bash hri --json --device "$device" watch --id test_list --samples 3 --interval-ms 300 --stream
bash hri --json --device "$device" roundtrip --file examples/echo.json
```

`link` 通过设备时间与主机往返采样估计时差，不修改时钟。最后一条仅预演。查看计划后按 README 的步骤执行。往返数据是规范化后的 UTF-8 JSON 对象，最多 64 KiB。插件生成唯一临时路径，将内容送入设备临时目录，核对摘要和回传字节，再清理本次文件。查看 `warnings` 判断清理是否得到确认。设备收到测试文件并不表示任何应用处理了消息。

## 可选的应用接入

[HarmonyTestBridge.ets](../device/HarmonyTestBridge.ets) 是自有 Debug 应用的适配样例。请只在测试构建中引入，由单个进程在测试期间管理生命周期。应用需具备 HDC 调试沙箱文件交换能力。不同版本的系统、ArkTS API 与沙箱策略需在目标工程确认。

```ts
import { harmonyTestBridge } from './HarmonyTestBridge'

// 在本地测试入口启用，传入实际 ApplicationContext。
await harmonyTestBridge.start(context.getApplicationContext())
// 在已确认的测试事件边界调用，不传个人信息或业务原文。
harmonyTestBridge.record('OPERATION', 'demo_event', 'demo_module', 'demo_slot')
// 用例结束并收到 end 回执后停止。
harmonyTestBridge.stop()
```

1. 先用 `app_message --bundle com.example.demo --action ping` 检查连通性。每个发信命令均需走设备绑定、预演和确认。
2. 用 `--action begin --session test-01` 打开会话。进程只维护一个活跃会话，最长 10 分钟。
3. 用相同会话号轮询 `--action poll`。返回当前缓冲区的快照，不能把多个快照直接相加。按会话及 `seq` 去重。
4. 用 `--action end` 和同一会话号取最后一批事件并结束。也可以给 run 文件增加 `app_bundle`，由已授权的场景统一管理会话。

## 字段与边界

应用与 PC 沿用 `harmony-device/1` 线协议。请求含 `protocol`、`request_id`、`session`、`action` 和 `expires_ms`。插件只接受这四种动作，应用仅在自己的文件目录下处理受限文件名，并先写临时回执再改名。回执必须匹配请求标识、协议、会话和动作。事件字段为 `seq`、`device_ms`、`channel`、`event`、`module`、`slot`，通道限 OPERATION、MAINTENANCE、H5。缓冲区最多 128 条，`dropped` 非零代表数据不完整。

应用回执只能说明调试代码实际看到了相应事件。后台入库、计费和业务结果均需其它独立证据。未装配调试组件时不应调用该通道。超时只说明没有得到可确认的结果，不自动重发。
