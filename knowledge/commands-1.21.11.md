# Minecraft Java 1.21.11 指令速查（严格语法）

所有指令经 `ClientPacketListener.sendCommand` 发送，**不带前导 `/`**（Agent 的 `command` 动作会自动去掉 `/`）。
命名空间 ID 格式为 `minecraft:<id>`，可省略 `minecraft:`。权限不足会返回「没有权限执行此命令」。

## 1. /locate —— 最容易用错
Java 1.21.11 **只有三个子命令**，不存在 `/locate <矿石>` 或 `/locate iron_ore`：

- `locate biome <生物群系ID或标签>`  例：`locate biome minecraft:plains`
- `locate poi <兴趣点ID或标签>`  例：`locate poi minecraft:librarian`
- `locate structure <已配置结构ID或标签>`  例：`locate structure minecraft:village`、`locate structure minecraft:mineshaft`

**绝对禁止**：`locate minecraft:iron_ore`、`locate iron_ore`、`execute in minecraft:overworld run locate minecraft:iron_ore` —— 矿石不是可定位对象，只会刷「错误的命令参数」。
找铁矿的正确方式：亲自下矿（主世界 Y=-16~16，山区可裸露）或定位 `locate structure minecraft:mineshaft` 找废弃矿井。

## 2. 常用指令
| 指令 | 语法 | 说明 |
| --- | --- | --- |
| gamemode | `gamemode survival\|creative\|adventure\|spectator [@s]` | 切换模式；单人需开启作弊或在世界创建时启用 |
| tp | `tp @s <x> <y> <z>` / `tp @s ~ ~10 ~` | 传送；相对坐标用 `~`，局部坐标用 `^` |
| give | `give @s <物品ID> [数量] [组件...]` | 1.20.5+ 用组件替代 NBT，如 `give @s minecraft:diamond_pickaxe{Enchantments:[{id:minecraft:efficiency,lvl:3}]}` |
| setblock | `setblock <x> <y> <z> <方块ID> [replace\|destroy]` | 放置单个方块 |
| fill | `fill <x1> <y1> <z1> <x2> <y2> <z2> <方块ID> [replace]` | 批量填充；上限 32768 方块/次 |
| clone | `clone <x1> <y1> <z1> <x2> <y2> <z2> <x> <y> <z>` | 复制区域 |
| time | `time set day\|noon\|night\|midnight\|<刻度>` / `time add <刻度>` | 改时间，24000 刻 = 1 天 |
| weather | `weather clear\|rain\|thunder [秒数]` | 改天气 |
| summon | `summon <实体ID> [~ ~ ~] [NBT/组件]` | 召唤实体，如 `summon minecraft:cow ~ ~1 ~` |
| effect | `effect give @s <效果ID> [秒] [等级]` / `effect clear @s` | 状态效果，如 `effect give @s minecraft:night_vision 600 1` |
| enchant | `enchant @s <附魔ID> [等级]` | 给手持物品附魔；部分附魔有冲突或等级上限 |
| kill | `kill @e[type=minecraft:zombie]` | 击杀实体；**禁止** `kill @a` 或裸 `kill` |
| execute | `execute as @s at @s run <子命令>` | 改变执行者/位置后执行子命令，必须有 `run` |
| gamerule | `gamerule <规则名> <值>` | 需作弊权限；不要随意改 `commandBlockOutput` 等 |
| xp | `xp add @s <数量> [levels\|points]` | 给经验 |
| difficulty | `difficulty peaceful\|easy\|normal\|hard` | 改难度 |
| seed | `seed` | 查询世界种子 |
| data | `data get entity @s Pos` | 读取实体数据，需权限等级 2 |

## 3. 选择器与安全
- `@s` 执行者，`@p` 最近玩家，`@a` 所有玩家，`@e` 所有实体，`@r` 随机玩家。
- **禁止全局破坏性操作**：`/stop`、`/reload`、`/op`、`/deop`、`/ban`、`kill @a`、`fill ... minecraft:air` 大面积清除。
- 指令中不得拼接换行、分号或 shell 元字符。
- 单次指令失败时，立刻读聊天栏报错，**同一条或同一类指令最多重试 1 次**，第 2 次失败必须换策略或改用原版操作，绝不可连续刷屏。
