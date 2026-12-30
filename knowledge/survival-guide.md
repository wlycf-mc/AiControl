# 生存发育路线（Java 1.21.11）

## 核心原则
- 先确认 `player` 里的 `hotbar` 与 `inventory`，以及 `world.hit`（准星指向的方块）——用原版动作 `frame` 走近、`attack` 挖/打、`use` 放置/使用，`hotbar` 切工具。
- **生存模式**没有创造飞行和无限物品，禁止凭空假设资源已存在；先看背包再决定做什么。
- **创造模式**可以直接 `hotbar` 选物品、`use`/`place` 建造，或 `give` 拿材料，不必按生存流程发育。

## 阶段路线
1. **木头与工作台**：撸橡树/桦树原木 → 按 `E` 开背包合成木板 → 合成 `minecraft:crafting_table` → 放置并右键打开。
2. **木器**：木棍 + 木板 → 木镐（挖石头）、木斧、木剑。
3. **石器**：挖 `minecraft:cobblestone`（圆石）→ 石镐/石斧/石剑/石铲 → 熔炉（8 圆石围一圈）。
4. **煤炭与铁**：挖 `minecraft:coal_ore`（煤）作燃料；下矿到 **Y = -16 ~ 16** 找 `minecraft:iron_ore`（深板岩层更多）→ 熔炉烧成 `minecraft:iron_ingot` → 铁镐、铁剑、铁盔甲、盾牌（`minecraft:shield`）。
5. **食物与安全感**：打牛/猪/羊得生肉，用熔炉烤熟；种小麦或找村庄（`locate structure minecraft:village`）补给的面包/胡萝卜；天黑前盖 3×3 小屋（木板/圆石 + 门 + 火把 `minecraft:torch`）。
6. **铜、金、红石、青金石、钻石**：
   - 铜 `minecraft:copper_ore`：Y=-16~112，可造避雷针/望远镜
   - 金 `minecraft:gold_ore`：Y=-64~32（下界更多）
   - 红石 `minecraft:redstone_ore`：Y=-64~16
   - 青金石 `minecraft:lapis_ore`：Y=-64~64（附魔用）
   - 钻石 `minecraft:diamond_ore`：Y=-64~16，Y=-59 附近最密集；**铁镐才能挖**
7. **下界**：用黑曜石（4 块，钻石镐挖）搭 4×5 门框并右键打火石点燃 → 找 `minecraft:nether_fortress` 取烈焰棒 → 酿造台 → 末影之眼。
8. **末地**：要塞（`locate structure minecraft:stronghold`）里的末地传送门 → 末影龙 → 返回portal。

## 常见误区
- 不要在地表用 `/locate iron_ore` 找矿（指令不存在）；要下矿或找废弃矿井。
- 挖矿注意脚下：不要直挖脚下方块；遇到岩浆立刻后撤，可用水桶（`minecraft:water_bucket`）降温。
- 饥饿值低于 6 无法冲刺，生命值低时优先吃食物与躲怪，不要硬刚。
- 夜晚怪物生成：插火把（`minecraft:torch`）照亮，或 `time set day`（有权限时）。
