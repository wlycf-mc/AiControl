package com.wlycf.aicontrol.runtime;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.wlycf.aicontrol.protocol.AiProtocol;
import net.fabricmc.loader.api.FabricLoader;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.components.AbstractWidget;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.components.events.GuiEventListener;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.multiplayer.ClientLevel;
import net.minecraft.client.multiplayer.ServerData;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.network.chat.Component;
import net.minecraft.world.effect.MobEffectInstance;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.player.Inventory;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.level.Level;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.phys.BlockHitResult;
import net.minecraft.world.phys.HitResult;

import java.util.ArrayList;
import java.util.List;

/** Builds the full structured world, player, server and GUI-control snapshot. */
public final class StateCollector {
    private static final int MAX_UI_NODES = 512;
    private static final int MAX_ENTITIES = 128;
    private static final List<String> MOD_IDS = loadModIds();

    private StateCollector() {
    }

    private static List<String> loadModIds() {
        List<String> ids = new ArrayList<>();
        try {
            for (var mod : FabricLoader.getInstance().getAllMods()) {
                ids.add(mod.getMetadata().getId());
            }
        } catch (Throwable ignored) {
        }
        return ids;
    }

    public static JsonObject snapshot(ControlState state) {
        JsonObject root = AiProtocol.envelope("snapshot");
        root.addProperty("seq", state.nextSnapshotSeq());
        root.addProperty("session_active", state.isActive());
        root.addProperty("permit", state.permit());

        Minecraft client = Minecraft.getInstance();
        try {
            root.add("server", serverInfo(client));
            root.add("player", playerInfo(client));
            root.add("world", worldInfo(client, state.rangeRadius()));
            root.add("ui", uiInfo(client));
        } catch (Throwable t) {
            root.addProperty("collector_error", String.valueOf(t.getMessage()));
        }
        return root;
    }

    private static JsonObject serverInfo(Minecraft client) {
        JsonObject obj = new JsonObject();
        obj.addProperty("singleplayer", client.isSingleplayer());
        ServerData data = client.getCurrentServer();
        if (data != null) {
            obj.addProperty("name", safe(data.name));
            obj.addProperty("ip", safe(data.ip));
            obj.addProperty("motd", data.motd != null ? data.motd.getString() : "");
            obj.addProperty("ping", data.ping);
            obj.addProperty("version", data.version != null ? data.version.getString() : "");
            if (data.players != null) {
                obj.addProperty("players_online", data.players.online());
                obj.addProperty("players_max", data.players.max());
            }
        }
        if (client.gameMode != null) {
            obj.addProperty("game_mode", client.gameMode.getPlayerMode().getName());
        }
        if (client.level != null) {
            obj.addProperty("dimension", client.level.dimension().identifier().toString());
            obj.addProperty("day_time", client.level.getDayTime());
            obj.addProperty("difficulty", client.level.getLevelData().getDifficulty().name().toLowerCase(java.util.Locale.ROOT));
            obj.addProperty("hardcore", client.level.getLevelData().isHardcore());
            obj.addProperty("raining", client.level.getLevelData().isRaining());
            LocalPlayer player = client.player;
            if (player != null) {
                BlockPos pos = new BlockPos((int) Math.floor(player.getX()),
                        (int) Math.floor(player.getY()), (int) Math.floor(player.getZ()));
                obj.addProperty("biome", client.level.getBiomeManager().getBiome(pos)
                        .unwrapKey().map(k -> k.identifier().toString()).orElse("unknown"));
            }
        }
        obj.addProperty("minecraft", AiProtocol.MC_VERSION);
        obj.addProperty("loader", FabricLoader.getInstance().getModContainer("fabricloader")
                .map(c -> c.getMetadata().getVersion().toString()).orElse("unknown"));
        JsonArray mods = new JsonArray();
        for (String id : MOD_IDS) {
            mods.add(id);
        }
        obj.add("mods", mods);
        return obj;
    }

    private static JsonObject playerInfo(Minecraft client) {
        JsonObject obj = new JsonObject();
        LocalPlayer player = client.player;
        if (player == null) {
            obj.addProperty("present", false);
            return obj;
        }
        obj.addProperty("present", true);
        obj.addProperty("x", player.getX());
        obj.addProperty("y", player.getY());
        obj.addProperty("z", player.getZ());
        obj.addProperty("yaw", player.getYRot());
        obj.addProperty("pitch", player.getXRot());
        obj.addProperty("vx", player.getDeltaMovement().x);
        obj.addProperty("vy", player.getDeltaMovement().y);
        obj.addProperty("vz", player.getDeltaMovement().z);
        obj.addProperty("on_ground", player.onGround());
        obj.addProperty("in_water", player.isInWater());
        obj.addProperty("health", player.getHealth());
        obj.addProperty("max_health", player.getMaxHealth());
        obj.addProperty("armor", player.getArmorValue());
        obj.addProperty("food", player.getFoodData().getFoodLevel());
        obj.addProperty("experience", player.experienceLevel);

        JsonArray effects = new JsonArray();
        for (MobEffectInstance effect : player.getActiveEffects()) {
            JsonObject e = new JsonObject();
            e.addProperty("id", BuiltInRegistries.MOB_EFFECT.getKey(effect.getEffect().value()).toString());
            e.addProperty("amplifier", effect.getAmplifier());
            e.addProperty("duration", effect.getDuration());
            effects.add(e);
        }
        obj.add("effects", effects);

        Inventory inv = player.getInventory();
        obj.addProperty("selected_slot", inv.getSelectedSlot());
        JsonArray items = new JsonArray();
        for (int i = 0; i < inv.getContainerSize(); i++) {
            items.add(itemInfo(inv.getItem(i)));
        }
        obj.add("inventory", items);
        obj.add("offhand", itemInfo(inv.getItem(Inventory.SLOT_OFFHAND)));
        return obj;
    }

    private static JsonObject itemInfo(ItemStack stack) {
        JsonObject item = new JsonObject();
        if (stack == null || stack.isEmpty()) {
            item.addProperty("id", "minecraft:air");
            item.addProperty("count", 0);
            return item;
        }
        item.addProperty("id", BuiltInRegistries.ITEM.getKey(stack.getItem()).toString());
        item.addProperty("count", stack.getCount());
        return item;
    }

    private static JsonObject worldInfo(Minecraft client, int radius) {
        JsonObject obj = new JsonObject();
        JsonArray blocks = new JsonArray();
        JsonArray entities = new JsonArray();
        ClientLevel level = client.level;
        LocalPlayer player = client.player;
        if (level == null || player == null) {
            obj.add("blocks", blocks);
            obj.add("entities", entities);
            return obj;
        }
        int cx = (int) Math.floor(player.getX());
        int cy = (int) Math.floor(player.getY());
        int cz = (int) Math.floor(player.getZ());
        for (int x = cx - radius; x <= cx + radius; x++) {
            for (int y = cy - radius; y <= cy + radius; y++) {
                for (int z = cz - radius; z <= cz + radius; z++) {
                    BlockPos pos = new BlockPos(x, y, z);
                    BlockState bs = level.getBlockState(pos);
                    JsonObject b = new JsonObject();
                    b.addProperty("x", x);
                    b.addProperty("y", y);
                    b.addProperty("z", z);
                    b.addProperty("block", BuiltInRegistries.BLOCK.getKey(bs.getBlock()).toString());
                    blocks.add(b);
                }
            }
        }
        int count = 0;
        for (Entity entity : level.entitiesForRendering()) {
            if (count++ >= MAX_ENTITIES) {
                break;
            }
            double dx = entity.getX() - player.getX();
            double dy = entity.getY() - player.getY();
            double dz = entity.getZ() - player.getZ();
            if (dx * dx + dy * dy + dz * dz > 16.0 * 16.0) {
                continue;
            }
            JsonObject e = new JsonObject();
            e.addProperty("id", entity.getId());
            e.addProperty("type", BuiltInRegistries.ENTITY_TYPE.getKey(entity.getType()).toString());
            e.addProperty("x", entity.getX());
            e.addProperty("y", entity.getY());
            e.addProperty("z", entity.getZ());
            entities.add(e);
        }
        obj.add("blocks", blocks);
        obj.add("entities", entities);
        obj.add("hit", hitInfo(client.hitResult));
        return obj;
    }

    private static JsonObject hitInfo(HitResult hit) {
        JsonObject obj = new JsonObject();
        if (hit == null) {
            obj.addProperty("type", "none");
            return obj;
        }
        obj.addProperty("type", hit.getType().name());
        obj.addProperty("x", hit.getLocation().x);
        obj.addProperty("y", hit.getLocation().y);
        obj.addProperty("z", hit.getLocation().z);
        if (hit instanceof BlockHitResult bh) {
            JsonObject block = new JsonObject();
            block.addProperty("x", bh.getBlockPos().getX());
            block.addProperty("y", bh.getBlockPos().getY());
            block.addProperty("z", bh.getBlockPos().getZ());
            block.addProperty("face", bh.getDirection().name());
            obj.add("block", block);
        }
        return obj;
    }

    private static JsonObject uiInfo(Minecraft client) {
        JsonObject obj = new JsonObject();
        var window = client.getWindow();
        obj.addProperty("width", window.getGuiScaledWidth());
        obj.addProperty("height", window.getGuiScaledHeight());
        obj.addProperty("pixel_width", window.getWidth());
        obj.addProperty("pixel_height", window.getHeight());
        int scale = window.getGuiScale();
        if (scale <= 0 && window.getGuiScaledWidth() > 0) {
            scale = Math.max(1, window.getWidth() / window.getGuiScaledWidth());
        }
        obj.addProperty("gui_scale", scale);
        Screen screen = client.screen;
        obj.addProperty("screen", screen == null ? "in_game" : screen.getClass().getSimpleName());
        obj.addProperty("title", screen == null ? "" : safe(screen.getTitle().getString()));
        JsonArray elements = new JsonArray();
        if (screen != null) {
            collectChildren(screen, elements, new int[]{0});
        }
        obj.add("elements", elements);
        return obj;
    }

    private static void collectChildren(GuiEventListener node, JsonArray out, int[] counter) {
        if (counter[0] >= MAX_UI_NODES || node == null) {
            return;
        }
        if (node instanceof AbstractWidget widget) {
            JsonObject el = new JsonObject();
            el.addProperty("kind", widget instanceof EditBox ? "edit_box"
                    : (widget instanceof net.minecraft.client.gui.components.Button ? "button" : "widget"));
            el.addProperty("type", widget.getClass().getSimpleName());
            Component msg = widget.getMessage();
            el.addProperty("label", msg != null ? msg.getString() : "");
            if (widget instanceof EditBox box) {
                el.addProperty("value", box.getValue());
            }
            el.addProperty("x", widget.getX());
            el.addProperty("y", widget.getY());
            el.addProperty("w", widget.getWidth());
            el.addProperty("h", widget.getHeight());
            el.addProperty("active", widget.active);
            el.addProperty("visible", widget.visible);
            el.addProperty("focused", widget.isFocused());
            out.add(el);
            counter[0]++;
        }
        if (node instanceof net.minecraft.client.gui.components.events.ContainerEventHandler container) {
            for (GuiEventListener child : container.children()) {
                if (counter[0] >= MAX_UI_NODES) {
                    return;
                }
                collectChildren(child, out, counter);
            }
        }
    }

    private static String safe(String value) {
        return value == null ? "" : value;
    }
}
