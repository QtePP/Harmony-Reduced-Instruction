# 通过 DSH 自定义插件索引安装

在 DSH 当前使用的配置中，打开「插件 → 实验性插件 → 自定义插件索引」，再到「发现 → 添加索引源」填入下面的地址。

```text
https://raw.githubusercontent.com/QtePP/Harmony-Reduced-Instruction/main/dsh-market.json
```

如果已经添加过更名前的地址，请在 DSH 中把索引源更新为上面的地址并刷新。包名和工具名保持不变。

选择 `dsh-harmony-ri`，确认版本、仓库和完整提交号后安装并启用。首次使用时检查工具列表中的 `harmony_ri`。索引页面只展示可安装的版本，设备连接和动作结果需要单独验证。索引只对添加它的 DSH 配置生效。

## 发布流程

仓库根目录按 DSH 组合包协议提供 `package.json`、`dsh.bundle.patch` 指向的补丁和可直接加载的插件入口。补丁中注册的包名应与 `dsh-harmony-ri` 一致。市场索引使用格式 1，安装源固定到包含完整插件的 Git 提交。索引可以随 `main` 更新，安装时 DSH 会将所选版本转换为 `git+https://github.com/QtePP/Harmony-Reduced-Instruction.git#<完整提交号>`。

在 **Git Bash** 中进入仓库根目录，先提交并测试插件本身。下面的命令以这个提交的时间作为该版本的发布时间。需要指定正式发布时间时，可将 `seconds` 换为相应的 Unix 秒数。

```bash
read -r sha seconds <<< "$(git show -s --format='%H %ct' HEAD)"
node scripts/market.mjs "$sha" "$seconds" > dsh-market.json.tmp &&
  node scripts/market.mjs --check dsh-market.json.tmp &&
  mv dsh-market.json.tmp dsh-market.json
node --test tests/market.test.mjs
```

核对根目录的 `dsh-market.json` 后，把这个文件单独提交到 `main`。确认插件提交已经推送，索引 URL 可直接返回 UTF-8 JSON 和 2xx 状态码，无需重定向。用户在「发现」中添加该地址后才能看到条目。更新插件时先递增 `package.json` 版本，再生成新索引。脚本只列出当前一个版本。

## 离线验证

生成命令只读本地包清单，向标准输出写 JSON。第一个参数必须是 40 位小写十六进制提交号，第二个参数是非负整数秒。脚本不访问 Git、网络或设备。

```bash
node scripts/market.mjs --check dsh-market.json
```

检查通过时退出码为 0。该检查验证本仓索引结构、来源地址、版本和 `engines.dsh` 等字段。它无法确认远端提交存在，也无法确认提交内容与当前工作目录相同。发布者应在对应的插件提交上生成文件并核对提交号。

如已有构建完成的 DSH 源码，令 `DSH_ROOT` 指向该源码根目录，可额外用官方 `parseMarketIndex` 和 `marketInstallTarget` 校验生成结果与安装目标。请只加载可信的本地校验器。

```bash
DSH_MARKET_VALIDATOR="$DSH_ROOT/packages/util/plugin-market-index/lib/index.js" \
  node --test tests/market.test.mjs
```
