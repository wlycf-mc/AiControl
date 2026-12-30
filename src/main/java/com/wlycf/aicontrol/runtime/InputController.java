package com.wlycf.aicontrol.runtime;

import com.google.gson.JsonObject;
import com.wlycf.aicontrol.protocol.AiProtocol;
import net.minecraft.client.Minecraft;
import net.minecraft.client.gui.components.EditBox;
import net.minecraft.client.gui.components.events.GuiEventListener;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.client.input.KeyEvent;
import net.minecraft.client.input.MouseButtonEvent;
import net.minecraft.client.input.MouseButtonInfo;
import net.minecraft.client.multiplayer.ClientPacketListener;
import net.minecraft.client.player.LocalPlayer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.world.InteractionHand;
import net.minecraft.world.entity.Entity;
import net.minecraft.world.entity.player.Input;
import net.minecraft.world.phys.BlockHitResult;

/** Applies frames and executes discrete actions strictly on the Minecraft client thread. */
public final class InputController {
    private static final java.util.concurrent.atomic.AtomicReference<String> LAST_COMMAND =
            new java.util.concurrent.atomic.AtomicReference<>("");
    private static final java.util.concurrent.atomic.AtomicBoolean MINING =
            new java.util.concurrent.atomic.AtomicBoolean(false);

    private InputController() {
    }

    /** Last command sent by the bridge, paired with chat error events for self-correction. */
    public static String lastCommand() {
        return LAST_COMMAND.get();
    }

    public static void stopMining() {
        MINING.set(false);
    }

    /** Called every client tick: holds left-click so survival mining actually progresses. */
    public static void tickMining(Minecraft client, boolean sessionActive) {
        if (!sessionActive) {
            stopMining();
            return;
        }
        if (!MINING.get() || client.screen != null || client.player == null || client.gameMode == null) {
            return;
        }
        if (!client.gameMode.isDestroying()) {
            MINING.set(false);
            return;
        }
        if (client.hitResult instanceof BlockHitResult hit) {
            client.gameMode.continueDestroyBlock(hit.getBlockPos(), hit.getDirection());
        } else {
            client.gameMode.stopDestroyBlock();
            MINING.set(false);
        }
    }

    /** Called from ClientTickEvents.START_CLIENT_TICK before the player ticks. */
    public static void applyFrame(JsonObject frame, Minecraft client) {
        if (frame == null || client.player == null) {
            return;
        }
        LocalPlayer player = client.player;
        // GUI/editor focus takes priority: silence movement and view input while a screen is open.
        if (client.screen != null) {
            player.input.keyPresses = Input.EMPTY;
            MINING.set(false);
            return;
        }

        float yaw = player.getYRot();
        float pitch = player.getXRot();
        if (frame.has("yaw")) {
            double value = AiProtocol.decimal(frame, "yaw", yaw);
            yaw = AiProtocol.bool(frame, "relative", false) ? yaw + (float) value : (float) value;
        }
        if (frame.has("yaw_delta")) {
            yaw += (float) AiProtocol.decimal(frame, "yaw_delta", 0);
        }
        if (frame.has("pitch")) {
            double value = AiProtocol.decimal(frame, "pitch", pitch);
            pitch = AiProtocol.bool(frame, "relative", false) ? pitch + (float) value : (float) value;
        }
        if (frame.has("pitch_delta")) {
            pitch += (float) AiProtocol.decimal(frame, "pitch_delta", 0);
        }
        player.setYRot(yaw);
        player.setXRot(Math.max(-90.0F, Math.min(90.0F, pitch)));

        boolean forward = AiProtocol.bool(frame, "forward", false)
                || AiProtocol.decimal(frame, "move_z", 0) > 0.15;
        boolean backward = AiProtocol.bool(frame, "backward", false)
                || AiProtocol.decimal(frame, "move_z", 0) < -0.15;
        boolean left = AiProtocol.bool(frame, "left", false)
                || AiProtocol.decimal(frame, "move_x", 0) < -0.15;
        boolean right = AiProtocol.bool(frame, "right", false)
                || AiProtocol.decimal(frame, "move_x", 0) > 0.15;
        boolean jump = AiProtocol.bool(frame, "jump", false);
        boolean sneak = AiProtocol.bool(frame, "sneak", false)
                || AiProtocol.bool(frame, "shift", false);
        boolean sprint = AiProtocol.bool(frame, "sprint", false);

        player.input.keyPresses = new Input(forward, backward, left, right, jump, sneak, sprint);
    }

    /** Executes one discrete intent on the client thread; returns ok or structured failure. */
    public static JsonObject execute(JsonObject msg, Minecraft client, ControlState state) {
        String action = AiProtocol.str(msg, "action", AiProtocol.str(msg, "type", ""));
        if (ForbiddenGuard.isForbiddenAction(action)) {
            return AiProtocol.fail("E_FORBIDDEN", "client shutdown is not permitted");
        }
        if (AiProtocol.PERMIT_RESTRICTED.equals(state.permit()) && isRestrictedBlocked(action)) {
            return AiProtocol.fail("E_PERMIT_DENY", "action blocked by restricted permit: " + action);
        }
        try {
            switch (action) {
                case "frame":
                case "move":
                case "look":
                    applyFrame(msg, client);
                    return AiProtocol.ok();
                case "hotbar":
                    return hotbar(msg, client);
                case "chat":
                    return chat(msg, client);
                case "command":
                    return command(msg, client);
                case "break":
                    return breakBlock(msg, client);
                case "place":
                    return placeBlock(msg, client);
                case "use":
                    if (client.player == null || client.gameMode == null) {
                        return AiProtocol.fail("E_NO_PLAYER", "not in game");
                    }
                    client.gameMode.useItem(client.player, InteractionHand.MAIN_HAND);
                    return AiProtocol.ok();
                case "attack":
                case "mine":
                    return attack(msg, client);
                case "stop_mining":
                    stopMining();
                    if (client.gameMode != null) {
                        client.gameMode.stopDestroyBlock();
                    }
                    return AiProtocol.ok();
                case "click":
                    return click(msg, client);
                case "type_text":
                    return typeText(msg, client);
                case "emergency_stop":
                    stopMining();
                    return AiProtocol.ok();
                default:
                    return AiProtocol.fail("E_UNKNOWN_ACTION", "unknown action: " + action);
            }
        } catch (Throwable t) {
            return AiProtocol.fail("E_EXECUTION_ERROR", String.valueOf(t.getMessage()));
        }
    }

    private static boolean isRestrictedBlocked(String action) {
        return "click".equals(action) || "type_text".equals(action)
                || "break".equals(action) || "place".equals(action) || "attack".equals(action);
    }

    private static JsonObject hotbar(JsonObject msg, Minecraft client) {
        if (client.player == null) {
            return AiProtocol.fail("E_NO_PLAYER", "not in game");
        }
        int raw = AiProtocol.integer(msg, "slot", -1);
        int slot = Math.max(0, Math.min(8, raw));
        JsonObject result = AiProtocol.ok();
        if (raw != slot) {
            result.addProperty("corrected", true);
            result.addProperty("correction", "slot clamped to [0,8]");
        }
        client.player.getInventory().setSelectedSlot(slot);
        return result;
    }

    private static JsonObject chat(JsonObject msg, Minecraft client) {
        ClientPacketListener conn = client.getConnection();
        if (conn == null) {
            return AiProtocol.fail("E_NO_CONNECTION", "no active server connection");
        }
        String text = AiProtocol.str(msg, "text", "");
        if (text.isBlank() || ForbiddenGuard.isForbiddenChat(text)) {
            return AiProtocol.fail("E_FORBIDDEN", "chat content rejected");
        }
        conn.sendChat(text);
        return AiProtocol.ok();
    }

    private static JsonObject command(JsonObject msg, Minecraft client) {
        ClientPacketListener conn = client.getConnection();
        if (conn == null) {
            return AiProtocol.fail("E_NO_CONNECTION", "no active server connection");
        }
        String cmd = AiProtocol.str(msg, "text", AiProtocol.str(msg, "command", ""));
        if (cmd.startsWith("/")) {
            cmd = cmd.substring(1);
        }
        if (cmd.isBlank() || ForbiddenGuard.isForbiddenChat("/" + cmd)) {
            return AiProtocol.fail("E_FORBIDDEN", "command rejected");
        }
        conn.sendCommand(cmd);
        LAST_COMMAND.set("/" + cmd);
        return AiProtocol.ok();
    }

    private static JsonObject breakBlock(JsonObject msg, Minecraft client) {
        if (client.player == null || client.gameMode == null || client.level == null) {
            return AiProtocol.fail("E_NO_PLAYER", "not in game");
        }
        BlockPos pos = posFrom(msg);
        if (pos == null) {
            return AiProtocol.fail("E_PARAM_INVALID", "x/y/z required");
        }
        double dist = client.player.getEyePosition().distanceTo(
                new net.minecraft.world.phys.Vec3(pos.getX() + 0.5, pos.getY() + 0.5, pos.getZ() + 0.5));
        if (dist > 5.5) {
            return AiProtocol.fail("E_OUT_OF_REACH", "block beyond reach (" + String.format("%.1f", dist) + " blocks)");
        }
        boolean ok = client.gameMode.destroyBlock(pos);
        return ok ? AiProtocol.ok() : AiProtocol.fail("E_BRIDGE_REJECTED", "server refused block break");
    }

    private static JsonObject placeBlock(JsonObject msg, Minecraft client) {
        if (client.player == null || client.gameMode == null || client.level == null) {
            return AiProtocol.fail("E_NO_PLAYER", "not in game");
        }
        BlockPos pos = posFrom(msg);
        if (pos == null) {
            return AiProtocol.fail("E_PARAM_INVALID", "x/y/z required");
        }
        double dist = client.player.getEyePosition().distanceTo(
                new net.minecraft.world.phys.Vec3(pos.getX() + 0.5, pos.getY() + 0.5, pos.getZ() + 0.5));
        if (dist > 5.5) {
            return AiProtocol.fail("E_OUT_OF_REACH", "block beyond reach (" + String.format("%.1f", dist) + " blocks)");
        }
        Direction dir = parseDirection(AiProtocol.str(msg, "face", "UP"));
        BlockHitResult hit = new BlockHitResult(
                new net.minecraft.world.phys.Vec3(pos.getX() + 0.5 + dir.getStepX() * 0.5,
                        pos.getY() + 0.5 + dir.getStepY() * 0.5,
                        pos.getZ() + 0.5 + dir.getStepZ() * 0.5),
                dir, pos, false);
        client.gameMode.useItemOn(client.player, InteractionHand.MAIN_HAND, hit);
        return AiProtocol.ok();
    }

    private static JsonObject attack(JsonObject msg, Minecraft client) {
        if (client.player == null || client.gameMode == null) {
            return AiProtocol.fail("E_NO_PLAYER", "not in game");
        }
        Entity target = client.crosshairPickEntity;
        if (target != null) {
            client.gameMode.attack(client.player, target);
            return AiProtocol.ok();
        }
        if (client.hitResult instanceof BlockHitResult hit) {
            if (client.gameMode.startDestroyBlock(hit.getBlockPos(), hit.getDirection())) {
                MINING.set(true);
                return AiProtocol.ok();
            }
            return AiProtocol.fail("E_BRIDGE_REJECTED", "cannot destroy block in this game mode");
        }
        return AiProtocol.fail("E_NO_TARGET", "no entity or block under crosshair");
    }

    private static JsonObject click(JsonObject msg, Minecraft client) {
        Screen screen = client.screen;
        if (screen == null) {
            return AiProtocol.fail("E_NO_SCREEN", "no gui screen open");
        }
        double rawX = AiProtocol.decimal(msg, "x", -1);
        double rawY = AiProtocol.decimal(msg, "y", -1);
        if (rawX < 0 || rawY < 0) {
            return AiProtocol.fail("E_PARAM_INVALID", "x/y required");
        }
        double x = Math.max(0, Math.min(screen.width, rawX));
        double y = Math.max(0, Math.min(screen.height, rawY));
        JsonObject result = AiProtocol.ok();
        if (x != rawX || y != rawY) {
            result.addProperty("corrected", true);
            result.addProperty("correction", "click coordinates clamped to screen bounds");
        }
        GuiEventListener target = screen.getChildAt(x, y).orElse(null);
        String label = labelOf(target);
        if (ForbiddenGuard.isForbiddenLabel(label)) {
            return AiProtocol.fail("E_FORBIDDEN", "forbidden gui target: " + label);
        }
        MouseButtonEvent event = new MouseButtonEvent(x, y, new MouseButtonInfo(0, 0));
        screen.mouseClicked(event, false);
        screen.mouseReleased(event);
        if (msg.has("text")) {
            return typeText(msg, client);
        }
        return result;
    }

    private static JsonObject typeText(JsonObject msg, Minecraft client) {
        Screen screen = client.screen;
        if (screen == null) {
            return AiProtocol.fail("E_NO_SCREEN", "no gui screen open");
        }
        String text = AiProtocol.str(msg, "text", "");
        GuiEventListener focused = screen.getFocused();
        if (!(focused instanceof EditBox box)) {
            return AiProtocol.fail("E_NO_INPUT", "no EditBox focused; click an input first");
        }
        if (ForbiddenGuard.isForbiddenLabel(text)) {
            return AiProtocol.fail("E_FORBIDDEN", "forbidden input text");
        }
        box.setValue(text);
        if (AiProtocol.bool(msg, "submit", false)) {
            screen.keyPressed(new KeyEvent(256, 0, 0));
        }
        return AiProtocol.ok();
    }

    private static String labelOf(GuiEventListener node) {
        if (node instanceof net.minecraft.client.gui.components.AbstractWidget widget) {
            if (widget.getMessage() != null) {
                return widget.getMessage().getString();
            }
        }
        return "";
    }

    private static BlockPos posFrom(JsonObject msg) {
        if (!msg.has("x") || !msg.has("y") || !msg.has("z")) {
            return null;
        }
        return new BlockPos(AiProtocol.integer(msg, "x", 0),
                AiProtocol.integer(msg, "y", 0),
                AiProtocol.integer(msg, "z", 0));
    }

    private static Direction parseDirection(String name) {
        try {
            return Direction.valueOf(name.toUpperCase(java.util.Locale.ROOT));
        } catch (Exception e) {
            return Direction.UP;
        }
    }
}
