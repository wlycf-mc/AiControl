# AiControl

> 让外部大模型像真人一样连贯游玩《我的世界》Java 版的 Fabric 客户端模组 + 自主智能体控制台。
>
> 版本号仅体现在 Git 标签与对应 Release 资产：上传与标签一致的产物即可。

## ✨ 核心能力

- **纯客户端 Fabric 模组**：单人世界与多人服务器通用，不需要给服务器装任何东西
- **连贯真人式操控**：原版输入注入、`macro walk_to` 本地小脑持续行走（平滑转向、自动跨台阶）、按住左键持续挖掘、GUI 合成与物品栏操作
- **反投机取巧**：代码层禁用 `/tp`、`/gamemode`、`/give`、`/setblock`、`/time`、`/locate` 等捷径指令，靠走动、挖掘与合成发育
- **读报错与自愈**：识别游戏内中英文指令报错，关联上一条指令定位 `←[此处]` 错因；连续报错自动熔断防刷屏
- **版本化知识库**：6 份结构化文档全量注入模型，覆盖指令语法、报错对照、生存发育、模式与世界机制、方块 ID
- **联网补盲**：遇到知识库未覆盖的细节自动查询 Minecraft Wiki 中文版
- **现代化外部控制台**：浏览器打开 `http://127.0.0.1:8765`，配置 API、编辑目标、启动/急停、查看实时状态与决策流，无需终端
- **本地安全通道**：仅监听 `127.0.0.1:25591`，双向配对 + 会话级随机令牌，断开即松手，急停按钮随时收回控制权

## 📦 资产说明

| 资产 | 内容 |
| --- | --- |
| `aicontrol-<标签版本>.jar` | Fabric 客户端模组本体（与标签一致，已 remap，含 128×128 图标） |
| 源码包 / 仓库 | 外部程序（`tools/autonomous_agent.py`、`tools/agent_webui.py`、`web/index.html`）、知识库（`knowledge/`）、配置模板（`agent/config.example.json`） |

## 🔧 安装

1. 安装与标签版本匹配的 Fabric Loader 与 Fabric API 的 Minecraft Java 版客户端（游戏运行需 JDK 21）
2. 将 `aicontrol-<标签版本>.jar` 放入客户端 `mods/` 目录
3. 启动游戏，模组自动在 `127.0.0.1:25591` 待命
4. 运行外部控制台 `python tools/agent_webui.py`，浏览器打开 `http://127.0.0.1:8765`
5. 在界面里填写你自己的 OpenAI 兼容 API（已预填 Agnes 中国站 `https://api.agnes-ai.cn/v1` / `agnes-3.0-flash`）、写入目标，点「启动自主 Agent」

**构建源码需 JDK 25+**（Fabric Loom 1.20.2 要求），`gradle build` 产出 jar；游戏运行仍需 JDK 21。

## 🔒 隐私

API 密钥只保存在本地 `agent/config.json`（已加入 `.gitignore`）或环境变量 `AGNES_API_KEY` / `AICONTROL_API_KEY`，**不会进入仓库或发布资产**。

## 📄 许可

MIT
