# LuaWAG-Sunder

LuaWAG-Sunder 是 [LingChingicecraft/LuaWAG](https://github.com/LingChingicecraft/LuaWAG) 的独立衍生项目。本源码树对齐上游正式版 [v0.2.0](https://github.com/LingChingicecraft/LuaWAG/releases/tag/v0.2.0)（`84893b6`），包含 Sunder 的地基修正、契约与回归测试，不是上游的二进制发行包。

## 设计边界与当前阶段

- 保留 C++ 固定容器与帧管线；使用者自行定义领域和项目数据，不预设游戏、对象属性或应用模型。
- 图形路径保持原生 OpenGL，不建立其他图形 API 的翻译层，不引入 HRI。帧线、暂停和表现层的分工见上游 [WARNING.md](WARNING.md)。
- 阶段 1 的公开保证只有一份：[行为契约终稿](doc/20-架构与路线图/契约审查与答辩台账.md#stage1-final)。Sunder 的技术调整不得改约；只有明确采纳上游正式版本的语义变化才能调整相应条款。阶段 1 的[性能观测](doc/20-架构与路线图/地基设计主线.md)单独推进。

## 构建并复现契约

Windows、PowerShell 7、CMake ≥ 3.28、Ninja、MSYS2 UCRT64 的 C++ 编译器、SDL3 和 LuaJIT；需要可用的 OpenGL 3.3 桌面。将 UCRT64 的 `bin` 加入 PATH 后，在仓库根目录运行（标准 MSYS2 安装路径）：

```powershell
cmake --preset release -DWAG_NO_EXTERNAL_DEPS=OFF -DWAG_DEVTOOLS_PROBE=ON -DCMAKE_PREFIX_PATH=C:/msys64/ucrt64
.\tools\run-stage1-contracts.ps1 -BuildDir .\build\release -Rounds 3
```

统一入口构建并串行运行原生与 Lua 验例，会打开测试窗口并短暂切换无边框模式；证据范围见终稿。示例 Lua、GLSL 与各自 NOTICE 在 [Projects](Projects/README.md)。本源码发行不附带两张卡带的第三方字体/音频；完整演示请从上游同一标签取得相应素材，并遵守卡带 NOTICE。自动回归使用隔离目录中的测试素材，不需要上游媒体。

## 许可和署名

引擎上游归属、第三方组件及许可见 [LICENSE](LICENSE) 和 [NOTICE.md](NOTICE.md)。示例媒体不因引擎许可证取得授权：[Begin](Projects/Begin/NOTICE.md) · [SeedGame](Projects/SeedGame/NOTICE.md)。
