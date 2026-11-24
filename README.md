# LuaWAG-Sunder

LuaWAG-Sunder 是 [LingChingicecraft/LuaWAG](https://github.com/LingChingicecraft/LuaWAG) 的独立衍生项目。

本项目聚焦 C++ 容器、时序与资源生命周期等底层能力。使用者自行定义应用的领域与结构。当前仓库处于初始化阶段，LuaWAG 源码和示例可从上游仓库获取。

## 设计边界与当前阶段

- 不预设使用者在制作游戏或其他特定类型的应用；项目目的和语义由使用者决定。
- 以 C++ `container` 为核心，不向固定容器添加预设属性；项目专属数据由使用者自行管理。
- 图形路径保持原生 OpenGL，不架设图形 API 翻译层，不引入 HRI。

**阶段 1：契约与观测。** 以上设计边界已经确认；帧内执行顺序、句柄失效与槽位复用、资源生命周期等行为仍在逐项验证，尚未定为稳定契约。

## 许可和署名

上游 LuaWAG 采用 Apache License 2.0。原许可证见 [LICENSE](LICENSE)，上游的归属与第三方组件声明见 [NOTICE.md](NOTICE.md)。
