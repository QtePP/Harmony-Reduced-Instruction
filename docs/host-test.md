# 离线验证 DSH 原生工具接入

在插件源码目录中运行。准备好受信任的本地 DSH 源码副本，使用该版本要求的 Node.js，并提前完成 DSH 依赖安装和构建。脚本需要 Python 3.9 以上版本。可用 HRI_PYTHON 指定解释器绝对路径。验证过程不会下载依赖。

macOS、Linux 或 Windows Git Bash 示例

~~~bash
node scripts/host-check.mjs --dsh-root "../dsh-source"
~~~

PowerShell 示例

~~~powershell
node .\scripts\host-check.mjs --dsh-root 'D:\dev\dsh-source'
~~~

将示例目录替换为本机已构建的源码根目录。根目录下应包含 packages/core/tools 和 packages/boot/app-boot，以及源码工作区安装生成的包链接。该命令直接运行源码树中的脚本，无需向用户的 DSH 配置安装插件，也不依赖正在运行的桌面应用。

## 检查步骤

1. 将插件运行所需文件复制到临时目录。以隔离的用户目录和 DSH_HOME 启动子进程，HDC 路径指向不存在的文件。
2. 通过宿主的 dsh-app-boot 校验版本要求，解析并合并组合包补丁。由临时目录按补丁声明的包名加载插件入口。
3. 使用真实 Cordis 服务、系统提示词服务、工具注册表和原生执行器。核对注册工具数量、输入参数和输出渲染。
4. 调用 catalog 查询 swipe，连续两次预演相同右滑计划。校验计划编号一致、未指定设备且未接触设备。
5. 验证非法参数被拒绝。对无副作用的 catalog 施加一次需审批策略，确认缺少审批通道时宿主会拒绝请求。
6. 卸载插件，再次调用应被拒绝。退出时清理临时目录。

成功时退出码为 0，输出 JSON 中 ok、preview、invalidRejected、missingApprovalDenied、unloaded 和 afterDisposeRejected 均为 true，device_contacted 为 false。host 与 version 分别是宿主与插件版本。失败时返回非零退出码。依赖缺失或宿主内部布局变化时，先核对本机源码构建与包链接。

## 验证范围

本脚本使用本地源码中已构建的原生组件，已在 DSH 0.2.2-alpha.2 上验证。没有启动完整应用、打开用户会话、调用模型或执行设备动作。审批检查覆盖宿主拒绝路径，不能代替桌面确认交互、真实设备授权及真机回归。脚本会在本机执行所指定源码副本的代码，只使用可信任的副本。
