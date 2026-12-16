# Harmony Reduced Instruction

鸿蒙端侧指令集。DSH 用一个原生工具 `harmony_ri`，Codex 用 `hri` 命令行，两者执行同一套 Python 指令和校验规则。支持已通过 HDC 授权的 HarmonyOS 手机和平板。

**[DSH 插件索引](https://raw.githubusercontent.com/QtePP/Harmony_-Reduced_Instruction/main/dsh-market.json) · [安装包](https://github.com/QtePP/Harmony_-Reduced_Instruction/releases/latest) · [指令和协议](docs/DETAIL.md) · [双向通信](docs/bridge.md) · [验证范围](docs/validation.md)**

## 如何控制设备

1. 电脑通过 HDC 查询在线设备。插件用设备代号选择目标，读取 UiTest 控件树，按控件 ID、文本或像素位置定位。
2. 写操作先在电脑上预演。预演编号绑定操作、设备、参数和版本。实际执行还需显式授权。DSH 调用写操作时再由当前会话完成一次性审批。
3. 插件用系统 UiTest 下发手势。用 `wait_for` 和 `expect` 验证落地页。操作回执与页面检查分别保留。
4. 设备通过 HDC 回传结构化结果。可检查时钟、文件传输或自有 Debug 应用回执。无需常驻 MCP 服务，无需开放电脑网络监听端口。

## 安装到 DSH

在 DSH 的「插件」中添加[自定义索引源](docs/market.md)，搜索 **鸿蒙精简指令集**，选中 `dsh-harmony-ri` 并启用。支持本地目录安装的客户端也可以直接选择本仓库根目录。

```text
https://raw.githubusercontent.com/QtePP/Harmony_-Reduced_Instruction/main/dsh-market.json
```

使用有独立 CLI 的 DSH 时，可以指定一个测试 profile，从已下载的本地目录安装。桌面版请使用应用内插件管理，不要把普通 CLI 的测试 profile 当作桌面配置。

```bash
git clone https://github.com/QtePP/Harmony_-Reduced_Instruction.git
dsh plugin --profile harmony-test add ./Harmony_-Reduced_Instruction
dsh --profile harmony-test --dump-config
```

在 DSH 对话里可以直接说“用 harmony_ri 检查已连接设备，先查 swipe 的参数，再预演一次向右滑动，暂不触屏”。模型只需要一个工具入口。以下是三个互相独立的工具请求。

```json
{"op":"catalog","params":{"name":"swipe"}}
```

```json
{"op":"doctor"}
```

```json
{"op":"swipe","device":"dev-000000000000","params":{"direction":"right","speed":1200}}
```

将示例设备代号替换为本机 `doctor` 或 `devices` 返回的值。先核对预演结果，再用相同请求附加顶层 `"execute":true` 和 `"plan_id":"本次预演返回的 64 位摘要"`。审批服务缺失、用户拒绝或计划变化都不会发出该指令。预演编号只保证输入一致，不能替代授权。

## Windows Git Bash、macOS 与 Codex

电脑需有原生 Python 3.9 或更高版本，真机操作另需已授权的 HDC。安装 DSH 组合包时由宿主提供 Node，单独执行 Bash 命令不需要 Node。Python 核心只用标准库。环境中找不到解释器或 HDC 时，设置 `HRI_PYTHON` 与 `HARMONY_HDC` 为受信任的绝对路径。桌面版须能读到这些环境变量。

```bash
cd Harmony_-Reduced_Instruction
bash hri --version
bash hri --json catalog
bash hri --json catalog --name tap
bash hri --json doctor
bash hri --json devices
```

在仓库目录执行以下命令可为 Codex 安装独立技能。若命令名为 `python3`，将下文的 `python` 换成 `python3`。安装器检查冲突，只维护它自己创建的 `harmony-ri` 目录。

```bash
python -B scripts/install-codex.py --dry-run
python -B scripts/install-codex.py
```

新会话使用 `$harmony-ri`，例如“用 $harmony-ri 检查设备并预演向左滑动”。卸载用 `python -B scripts/install-codex.py --remove`。无需配置 MCP。CMD 使用 `hri.cmd`，Node 可直接运行 `node bin/hri.mjs`。

## 第一次双向验证

在 Git Bash 设置已确认的设备代号。以下预演不会接触设备。输出中的 `ready` 代表已绑定设备，在线状态需单独检查。

```bash
device=dev-000000000000
bash hri --json --device "$device" roundtrip --file examples/echo.json
```

确认设备和测试内容后，用刚才返回的完整预演编号执行。插件会创建短时测试文件并清理。

```bash
plan_id=替换为预演输出的完整摘要
bash hri --json --device "$device" roundtrip --file examples/echo.json \
  --execute --plan-id "$plan_id" --stream
```

收到 `sent → device_verified → received` 后检查最终结果的 `device_digest_verified` 和 `bytes_verified`。普通文件回传的 `app_ack` 为 false。要验证应用是否实际处理请求，请使用[调试应用接口](docs/bridge.md)。

## 动作与场景

```bash
bash hri --json --device "$device" find --id test_list
bash hri --json --device "$device" tap --id test_item_3
bash hri --json --device "$device" swipe --direction up --container-id test_list
bash hri --json --device "$device" run --file examples/scenario.json
printf '%s\n' '{"op":"swipe","params":{"direction":"left"}}' | bash hri --json call --file -
```

`examples/scenario.json` 使用虚构的测试控件。根据实际应用替换后预演，再确认本次执行。只有指定了 `--execute` 与匹配的 `--plan-id` 才会下发写操作。执行超时后先查询当前状态，避免重复操作。测试输入不要含账号口令、真实支付信息或生产用户数据。

## 验证与范围

```bash
node scripts/health.mjs
node scripts/smoke.mjs
node --test tests/*.test.mjs
python -B -m unittest discover -s tests -q
```

运行时提供 22 条设备指令和 3 种场景步骤。单次手势成功不能证明页面已经到达，离散采样不能证明连续曝光。录屏逐帧分析、计费核验与企业数据适配属于上层应用。本仓库独立发布控制与通信能力，不包含任何真实录像或后台数据。
