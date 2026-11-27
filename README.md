# LuaWAG-Sunder

LuaWAG-Sunder 是 [LingChingicecraft/LuaWAG](https://github.com/LingChingicecraft/LuaWAG) 的独立衍生项目。本源码树对齐上游正式版 [v0.2.0](https://github.com/LingChingicecraft/LuaWAG/releases/tag/v0.2.0)（`84893b6`），包含 Sunder 的地基修正、契约与回归测试，不是上游的二进制发行包。

## 设计边界与当前阶段

- 保留 C++ 固定容器与帧管线；使用者自行定义领域和项目数据，不预设游戏、对象属性或应用模型。
- 图形路径保持原生 OpenGL，不建立其他图形 API 的翻译层，不引入 HRI。帧线与表现层的分工见上游 [WARNING.md](WARNING.md)。在 Sunder 中，暂停周期仍执行 Ext，主逻辑由 Main 切换到 Pause。
- 阶段 1 的公开保证只有一份：[行为契约终稿](doc/20-架构与路线图/契约审查与答辩台账.md#stage1-final)。Sunder 的技术调整不得改约；只有明确采纳上游正式版本的语义变化才能调整相应条款。各阶段交付与当前入口见[地基设计主线](doc/20-架构与路线图/地基设计主线.md#七后续工作顺序)。

## 构建并复现契约

Windows、PowerShell 7、CMake ≥ 3.28、Ninja、MSYS2 UCRT64 的 C++ 编译器、SDL3 和 LuaJIT；需要可用的 OpenGL 3.3 桌面。将 UCRT64 的 `bin` 加入 PATH 后，在仓库根目录运行（标准 MSYS2 安装路径）：

```powershell
cmake --preset release -DWAG_NO_EXTERNAL_DEPS=OFF -DWAG_DEVTOOLS_PROBE=ON -DCMAKE_PREFIX_PATH=C:/msys64/ucrt64
.\tools\run-stage1-contracts.ps1 -BuildDir .\build\release -Rounds 3
```

统一回归使用 UCRT64 的 `luajit.exe` 运行回放格式和可选模块验例。若只检查独立 C++ 核心，可在默认的 `WAG_NO_EXTERNAL_DEPS=ON` 构建中显式选择 `check_pool`、`hit_check`、`collide_check` 或 `rng_contract`。

统一入口构建并串行运行原生与 Lua 验例，会打开测试窗口并短暂切换无边框模式；证据范围见终稿。示例 Lua、GLSL 与各自 NOTICE 在 [Projects](Projects/README.md)。本源码发行不附带两张卡带的第三方字体/音频；完整演示请从上游同一标签取得相应素材，并遵守卡带 NOTICE。自动回归使用隔离目录中的测试素材，不需要上游媒体。

### Linux x86-64 包外验证

在 Ubuntu 26.04 的 Linux 文件系统内构建。完整包使用系统的 SDL 3.4、LuaJIT 2.1 和桌面 OpenGL 共享库。下面的命令从包外启动引擎，核对安装根、X11 后端、GL core profile 和像素。每次运行指定一个新的输出目录。

```sh
cmake -S . -B build/linux-release -G Ninja -DCMAKE_BUILD_TYPE=Release -DWAG_NO_EXTERNAL_DEPS=OFF
cmake --build build/linux-release --target LuaWAG wag_deploy_runtime package_root_probe
python3 tests/run_package_root.py --package build/linux-release/bin/LuaWAG-Luminosa-ver0.2.0 --expect-driver x11 --out build/root-x11
```

WSL2 的设备和驱动以验例输出的 `renderer` 为准。本机通过 `GALLIUM_DRIVER=d3d12` 为测试进程选择 WSLg 的 GPU 驱动。另建 `-DWAG_DEVTOOLS_TRACE=ON` 的 Release 包并给验例加 `--trace`，可检查 30 帧的 SDL 交换返回值。SeedGame 的长回放使用 Fontconfig 和单字体文件，在 Ubuntu 实测使用 `fonts-droid-fallback`。

## 许可和署名

引擎上游归属、第三方组件及许可见 [LICENSE](LICENSE) 和 [NOTICE.md](NOTICE.md)。示例媒体不因引擎许可证取得授权：[Begin](Projects/Begin/NOTICE.md) · [SeedGame](Projects/SeedGame/NOTICE.md)。
