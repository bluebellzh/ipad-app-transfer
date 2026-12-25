# ipad-app-transfer

[English](README.md)

在 Mac 上，把**单个 App 的数据**（存档、设置、文档）从一台 iPad 或 iPhone 搬到另一台，不必像普通备份恢复那样覆盖整台设备。

数据可以来自连接的设备，也可以来自 `.imazingapp` 文件。工具通过苹果的备份恢复服务写入目标设备，再读回来逐个文件比对。

> **这不是苹果官方支持的用法**，系统更新后可能失效。使用前请先备份目标设备。

## 能做什么，不能做什么

- 不会拷贝 App 本体，请先在目标设备上从 App Store 安装。
- 不会拷贝钥匙串里的密码，很多 App 需要重新登录。
- App 设为不备份的文件（例如缓存）拿不到。
- 不会拷贝 App 扩展的数据。
- 不支持开启了「加密本地备份」的设备，请先在访达里关闭。
- 每次写入都会重启设备，并可能出现设置向导。

## 安装

需要一台 Mac、[uv](https://docs.astral.sh/uv/) 和 USB 数据线。

```sh
uv tool install git+https://github.com/bluebellzh/ipad-app-transfer
```

## 使用

用数据线连接设备，解锁，点「信任」。

### 两台设备直接传

```sh
ipad-app-transfer list
ipad-app-transfer transfer --app "App 名称" --from 旧设备UDID --to 新设备UDID
```

多个 App 就重复写 `--app`。它们会合并成一次写入，只重启一次。

### 分步操作

```sh
ipad-app-transfer export --app com.example.game -o game-export   # 旧设备
ipad-app-transfer check game-export                              # 新设备
ipad-app-transfer restore game-export
ipad-app-transfer verify game-export
```

`inspect`、`check`、`restore` 和 `verify` 也支持 `.imazingapp` 文件，可以一次给多个。`restore --dry-run` 会走完准备流程，但不写入设备。

### 写入前后要做的事

1. 在目标设备上装好 App，先不要打开。
2. 关闭「设置 → 姓名 → 查找」，开着时系统会拒绝写入。
3. 运行 `restore`，设备要求输入密码时请输入。
4. 重启后走完设置向导。不要选「从 iCloud 恢复」或「抹掉」。
5. 先运行 `verify`，再打开 App。
6. **重新打开「查找」**，否则设备没有激活锁保护。

设置向导可能会自动打开「查找」，再次写入前请重新检查。

## 恢复原状

每次写入前，工具都会把目标设备上这些 App 的现有数据存到 `~/Library/Application Support/ipad-app-transfer/safety`。对其中的文件夹运行 `restore` 就能写回去。它会恢复旧文件，但不会删除上次写入时新增的文件。

## 隐私

所有数据只留在你的 Mac 上。导出的数据**没有加密**，可能包含登录信息和设备编号，请不要分享，不需要时请删除。

## 测试情况

| | 状态 |
|---|---|
| 用本工具的前身脚本，把 4 个 App 的 `.imazingapp` 写入 iPad mini（iPadOS 27.3.1） | 成功，文件全部核对 |
| 用那次的真实数据做转换和比对 | 生成的索引与前身脚本相同，比对结果一致 |
| 全部步骤（使用模拟备份） | 有自动测试 |
| 在真机上运行 `list` 和 `check` | 正常 |
| 整理成工具后的 `export`、`restore`、`verify`、`transfer` | **还没在真机上运行过** |
| 两台设备直传、写入 iPhone、其他系统版本 | **还没试过** |

建议先用一个不重要的 App 试一下。

## 错误代码

| 代码 | 含义 |
|---|---|
| 208 | 设备已锁定。请解锁，或加上 `--wait 120` |
| 211 | 「查找」没有关闭 |
| 212 | 设置向导没有走完 |

## 许可证

GPL-3.0-or-later。基于 [pymobiledevice3](https://github.com/doronz88/pymobiledevice3)。与 Apple 和 iMazing 无关。
