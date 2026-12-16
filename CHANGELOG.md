# Changelog

## 1.0.1 · 2026-12-16

- 仓库更名为 [Harmony-Reduced-Instruction](https://github.com/QtePP/Harmony-Reduced-Instruction)，同步更新插件安装源、包元数据与文档。
- 索引生成器从包清单读取仓库地址，检查主页与安装源一致。
- 指令和设备通信协议保持不变。升级后请刷新 DSH 的自定义索引，在执行写操作前重新预演以取得新版本的计划编号。

## 1.0.0 · 2026-12-16

- 提供独立 DSH 组合包、Codex 技能、Git Bash 命令行和 Python API。
- 统一 22 条设备指令、3 种场景步骤，支持场景预演、目标设备绑定、计划摘要和执行回执。
- 支持设备时钟采样、JSON 回传核对、指定标签的 HiLog 采样和自有 Debug 应用回执。
- 增加 DSH 同意一次、取消、卸载、设备锁和安装冲突检查。
