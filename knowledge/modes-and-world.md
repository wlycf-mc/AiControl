# 游戏模式与世界机制（Java 1.21.11）

## 四种游戏模式（`game_mode` 字段）
| 模式 | 能力 | Agent 策略 |
| --- | --- | --- |
| `survival` 生存 | 有生命/饥饿/背包限制，需采集合成，不能飞行，死亡掉落 | 按 survival-guide.md 发育；先保命再建设；不假设资源凭空存在 |
| `creative` 创造 | 无限物品、可飞行、无敌，可瞬时破坏方块 | 可直接 `give`/`setblock`/`fill` 建造，双击空格飞行；无需采集链 |
| `adventure` 冒险 | 不能破坏/放置方块，只能与实体/特定工具交互 | 不要尝试挖方块；以探索、交互、指令为主 |
| `spectator` 旁观 | 无碰撞可穿墙飞行，不能交互方块 | 只做观察、传送、记录坐标；切回生存/创造再施工 |

## 作弊与指令权限
- 单人世界若创建时未开启作弊，大部分 `/` 指令会报「您没有权限」；服务器看 OP 等级与插件权限。
- 指令权限不足时**立刻改为原版操作**，不要循环重试。
- `cheats` 字段为 true 表示大概率可用指令；为 false 时优先用 `frame` / `attack` / `use` / `place` / GUI 操作。

## 世界信息（`server` 与 `player` 字段）
- `dimension`：主世界 `minecraft:overworld`、下界 `minecraft:the_nether`、末地 `minecraft:the_end`
- `biome`：当前生物群系，如 `minecraft:plains`、`minecraft:forest`、`minecraft:desert`
- `day_time`：游戏日刻度（0=日出，6000=正午，12000=日落，18000=午夜，24000=次日）
- `difficulty`：`peaceful` / `easy` / `normal` / `hard`
- `health` 20 = 满血（10 颗心）；`food` 20 = 饱食；`armor` 为护甲值
- 坐标：Y 范围 -64 ~ 320；主世界海平面 Y=62~63；床/出生点附近较安全

## 时间、天气与光照
- 白天适合伐木、探索；夜晚（`day_time >= 13000`）怪物生成，需火把或返回庇护所。
- `weather rain` 会影响视野但利于灭火；雷暴有闪电风险。
- 光照等级 ≤ 7 会刷怪，插火把可压制。
