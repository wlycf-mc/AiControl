# AiControl

<img src="assets/icon.png" alt="AiControl" width="96" align="right">

让外部 AI 程序像真人一样直接、连贯地游玩《我的世界》Java 版客户端的角色与整个游戏窗口。

## 一句话定位

纯客户端 Fabric 模组，装在自己的游戏里，单人世界与直接连进别人服务器的多人模式都能用；AI 既知道当前在玩哪台服务器，也能读取并操作游戏窗口内的所有界面元素。第一阶段不针对第三方模组写专门适配，但预留统一扩展注册表。

## 核心架构

```
云端大模型（自主规划，外部程序内）
        │  外部分层摘要（高频原始流留本地，低频摘要喂模型）
        ▼
外部控制程序（最高权限、统一调控节奏、急停按钮、调试面板、审计日志）
        │  127.0.0.1 本地 HTTP + WebSocket，双向配对、会话级随机令牌
        ▼
AiControl 客户端模组
├── 脊髓：原版输入注入、每 tick 补帧、界面合成点击与文本写入
├── 小脑：插值与视角平滑、本地寻路绕障、进度回报
└── 哨兵：全量状态与控件树回传、聊天栏全量回传、服务器信息上报
        │
        ▼
Minecraft 客户端窗口（角色、世界、主菜单、服务器列表、背包、聊天框、弹窗…）
        │  多人模式直连目标服务器
        ▼
别人开的服务器（原生校验；客户端侧预先自动修正动作到合法范围）
```

## 关键规格速览

| 维度 | 结论 |
| --- | --- |
| 版本与加载器 | Minecraft Java 1.21.11 + Fabric；主攻该版本，预留向下兼容 |
| 工程基线 | Mojang Mappings + Parchment + Fabric API，Loom 1.14+，官方事件优先、Mixin 兜底 |
| 部署形态 | 纯客户端模组，连别人服务器照常用；不给服务器装任何东西 |
| 通道 | 同机 127.0.0.1，HTTP + WebSocket，双向配对，会话级随机令牌，一次连接 = 一个会话 |
| 重连 | 不自动重连；断开即停，需手动点「重新连接」 |
| 待命起点 | 客户端一启动即待命（含主菜单与服务器列表） |
| 频率 | 输入与状态两路尽力拉满，旧帧可丢；性能不设硬限 |
| 感知 | 纯结构化全量数据、不做截图；含周围方块状态与坐标、玩家全量状态、全量控件树与 GUI 逻辑坐标、服务器信息、聊天栏全量消息 |
| 输入落地 | 全走原版输入注入；GUI 按屏幕坐标合成点击，坐标由模组本地换算并上报 |
| 文本输入 | 点击聚焦 + 整段写入字段 + 聊天/指令直发聊天通道 + 冷门控件回退逐字合成 |
| 权限 | 完全 / 限制两档由外部配置；当前外部最高权限、客户端最高权限；对外完全不标识 |
| 抢占 | 四档优先级：外部急停 > 聊天与指令 > 目标级意图 > 单帧输入 |
| 急停 | 仅外部程序紧急接管按钮；游戏内无 HUD、无急停键、无兜底 |
| 禁区 | 不许关闭客户端（退出游戏 / 退出账号 / 关闭客户端）；禁账号与支付界面 |
| 实例 | 只准单实例运行 |
| 日志与调试 | 动作审计日志（外部可配开关与路径）+ 状态流短时缓冲 + 实时调试面板（均在外部）；不做会话回放 |

完整决策见 [design/设计规格.md](design/设计规格.md)，开发与验收路线见 [docs/开发流程.md](docs/开发流程.md)，外部对接见 [docs/协议说明.md](docs/协议说明.md)，每日进展见 [logs/](logs/)。

## 目录结构

```
E:/mod/AiControl/
├── README.md               项目主页
├── build.gradle / gradle.properties / settings.gradle / gradlew*
├── src/main/java/com/wlycf/aicontrol/
│   ├── AiControl.java       Fabric 客户端入口与事件注册
│   ├── bridge/              本地 HTTP + WebSocket 桥（零额外依赖）
│   ├── protocol/            协议常量与 JSON 辅助
│   ├── runtime/             状态、输入注入、动作执行、全量快照、禁区
│   └── util/                单实例锁
├── src/main/resources/fabric.mod.json
├── design/设计规格.md       62 问完整设计决策与协议规格
├── docs/开发流程.md         阶段划分、里程碑与每日记录约定
├── docs/协议说明.md         外部控制程序对接文档（aicontrol/1）
├── tools/BridgeHarness.java 本地桥协议冒烟测试
└── logs/YYYY-MM-DD.md      每日工作日志（做了什么、遇到什么问题、下一步）
```

## 构建与运行

- **构建 JDK**：25+（Fabric Loom 1.20.2 要求）；**运行 JDK**：21（Minecraft 1.21.11）
- 基线：Loader 0.20.1 / Loom 1.20.2 / Fabric API 0.141.7+1.21.11 / Mojang Mappings / Java 21 target
- 构建：`gradle build` → 产物 `build/libs/aicontrol-0.1.0.jar`
- 安装：将 jar 放入 Fabric 1.21.11 客户端的 `mods/` 目录；客户端启动即自动待命并监听 `127.0.0.1:25591`
- 外部程序先 `POST /pair` 取会话级令牌，再 `GET /stream?token=` 升级 WebSocket 后即可控制

## 自主大模型 Agent（推荐用法）

`tools/autonomous_agent.py` 是自主闭环大脑，零第三方依赖（Python 3.10+ 标准库）：**观察 → 决策 → 执行 → 再观察**，不用手动一步步下命令。

1. 复制 `agent/config.example.json` 为 `agent/config.json`，填你自己的大模型 API：
   - `protocol`: `openai_compat`（OpenAI / DeepSeek / Qwen / Kimi / Agnes / OpenRouter / Ollama / 硅基流动等）或 `anthropic`（Claude Messages API），也可先填 `mock` 跑通闭环
   - **已按 Agnes AI 中国站预填**：`base_url=https://api.agnes-ai.cn/v1`，`model=agnes-3.0-flash`；只需填 `api_key`（`sk-` 开头）或设环境变量 `AGNES_API_KEY` / `AICONTROL_API_KEY`，密钥不落盘
   - `observe_ms`：每轮决策间隔；`max_rounds`：0 表示无限自主运行
2. 把高层目标写进 `agent/goal.txt`，运行中改文件即时生效；不写则用 `config.json` 里的默认目标
3. 运行：`python tools/autonomous_agent.py`
4. 急停：创建 `E:/mod/AiControl/build/stop.flag` 或按 Ctrl+C，会发 `emergency_stop` 立即释放会话
5. 决策记录写在 `agent/history.jsonl`（不含密钥）；手动调试仍可用 `tools/ControlConsole.java` + `build/commands.txt`

**分层摘要**：20 Hz 全量快照留在本地环形缓冲，每轮只把紧凑摘要（玩家状态、服务器信息、周围关键方块、控件树与坐标、最近事件与回执）发给大模型；模型输出的 `frame + duration_ms` 在本地展开成 50 ms 连续帧，因此一次决策就能连贯走、转、跳跃，而不需要每帧调 API。

## 发布与上传

见 [RELEASE_NOTES.md](RELEASE_NOTES.md) 与 [docs/发布清单.md](docs/发布清单.md)。`gradle build` 产出的 `build/libs/aicontrol-0.1.0.jar` 供手动上传到 GitHub Release；构建产物与个人密钥均不进入仓库。

## GitHub 与开源

- GitHub 账号：`WLYCF-MC`
- 计划开源仓库：`https://github.com/WLYCF-MC/AiControl`
- 本地 git 身份：`ly w <3880391202@qq.com>`
- 工作流程：本地开发与提交，推送由用户确认后手动执行，不自动 push

## 当前状态

Phase 0–1 完成并通过构建与 11 项协议冒烟测试；已实现模组侧的输入注入、动作执行、全量快照、GUI 操作与本地桥第一版。下一步在游戏内实测 1.21.11 运行时行为，再按验收清单逐项校准。
