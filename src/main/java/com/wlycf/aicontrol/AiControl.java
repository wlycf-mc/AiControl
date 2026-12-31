package com.wlycf.aicontrol;

import com.google.gson.JsonObject;
import com.mojang.brigadier.arguments.StringArgumentType;
import com.wlycf.aicontrol.bridge.LocalBridge;
import com.wlycf.aicontrol.protocol.AiProtocol;
import com.wlycf.aicontrol.runtime.ControlState;
import com.wlycf.aicontrol.runtime.InputController;
import com.wlycf.aicontrol.runtime.ModConfig;
import com.wlycf.aicontrol.runtime.StateCollector;
import com.wlycf.aicontrol.util.SingleInstanceLock;
import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.command.v2.ClientCommandManager;
import net.fabricmc.fabric.api.client.command.v2.ClientCommandRegistrationCallback;
import net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents;
import net.fabricmc.fabric.api.client.message.v1.ClientReceiveMessageEvents;
import net.fabricmc.fabric.api.client.networking.v1.ClientPlayConnectionEvents;
import net.minecraft.client.Minecraft;
import net.minecraft.network.chat.Component;

import java.util.List;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.function.Consumer;

/** AiControl client entrypoint: one instance, one local bridge, one active session. */
public final class AiControl implements ClientModInitializer {
    public static Consumer<String> LOG_WARN = msg -> System.err.println("[AiControl] " + msg);
    public static Consumer<String> LOG_INFO = msg -> System.out.println("[AiControl] " + msg);

    private static final int MAX_ACTIONS_PER_TICK = 64;

    @Override
    public void onInitializeClient() {
        SingleInstanceLock lock;
        try {
            lock = SingleInstanceLock.acquire(AiProtocol.DEFAULT_PORT);
        } catch (Exception e) {
            LOG_WARN.accept("Another AiControl instance holds port " + AiProtocol.DEFAULT_PORT
                    + "; this client will run without the bridge. " + e.getMessage());
            return;
        }

        ModConfig config = ModConfig.fromPath(
                net.fabricmc.loader.api.FabricLoader.getInstance().getConfigDir().resolve("aicontrol.json"));
        ControlState state = new ControlState();
        ConcurrentLinkedQueue<JsonObject> pendingActions = new ConcurrentLinkedQueue<>();
        LocalBridge bridge = new LocalBridge(lock.socket(), state, config,
                () -> StateCollector.snapshot(state),
                action -> {
                    if (pendingActions.size() < 512) {
                        pendingActions.add(action);
                    }
                    JsonObject queued = AiProtocol.ok();
                    queued.addProperty("queued", true);
                    return queued;
                });
        bridge.start();
        LOG_INFO.accept("Local bridge ready on http://127.0.0.1:" + bridge.port()
                + " (two-way pairing " + (config.autoPair() ? "disabled: auto_pair=true" : "enabled") + ")");

        ClientTickEvents.START_CLIENT_TICK.register(client -> {
            state.tickPairExpiry();
            String notice = state.peekPairNotice();
            if (notice != null && client.player != null) {
                client.player.displayClientMessage(Component.literal(notice), false);
                state.ackPairNotice();
            }
            int processed = 0;
            JsonObject action;
            while (processed++ < MAX_ACTIONS_PER_TICK && (action = pendingActions.poll()) != null) {
                JsonObject result = InputController.execute(action, client, state);
                emitReceiptIfNeeded(state, result);
            }
            JsonObject frame = state.consumeFrame();
            if (frame != null) {
                InputController.applyFrame(frame, client);
            }
            InputController.tickMining(client, state.isActive());
            bridge.broadcast(StateCollector.snapshot(state));
            for (JsonObject event : state.drainEvents()) {
                bridge.broadcast(event);
            }
            for (JsonObject receipt : state.drainReceipts()) {
                bridge.broadcast(receipt);
            }
        });

        registerPairCommand(state);

        ClientReceiveMessageEvents.CHAT.register((component, message, profile, bound, instant) ->
                pushChat(state, "chat", component));
        ClientReceiveMessageEvents.GAME.register((component, overlay) ->
                pushChat(state, "game", component));
        ClientPlayConnectionEvents.JOIN.register((handler, sender, client) ->
                pushEvent(state, "server_join", client.getCurrentServer()));
        ClientPlayConnectionEvents.DISCONNECT.register((handler, client) ->
                pushEvent(state, "server_disconnect", null));
    }

    /** /aicontrol accept <code> | deny | status — two-way pairing confirmation. */
    private void registerPairCommand(ControlState state) {
        ClientCommandRegistrationCallback.EVENT.register((dispatcher, registryAccess) -> dispatcher.register(
                ClientCommandManager.literal("aicontrol")
                        .then(ClientCommandManager.literal("accept")
                                .then(ClientCommandManager.argument("code", StringArgumentType.word())
                                        .executes(ctx -> {
                                            String code = StringArgumentType.getString(ctx, "code");
                                            if (state.acceptPair(code)) {
                                                ctx.getSource().sendFeedback(Component.literal(
                                                        "[AiControl] 配对确认成功，等待外部程序连接。"));
                                            } else {
                                                ControlState.PairRequest req = state.pendingPair();
                                                ctx.getSource().sendError(Component.literal(
                                                        req == null ? "[AiControl] 当前没有待确认的配对请求。"
                                                                : req.expired ? "[AiControl] 配对请求已失效，请让外部程序重新配对。"
                                                                : "[AiControl] 配对码不正确，请核对游戏内提示。"));
                                            }
                                            return 1;
                                        })))
                        .then(ClientCommandManager.literal("deny").executes(ctx -> {
                            ctx.getSource().sendFeedback(Component.literal(state.denyPair()
                                    ? "[AiControl] 配对请求已拒绝。"
                                    : "[AiControl] 当前没有待确认的配对请求。"));
                            return 1;
                        }))
                        .then(ClientCommandManager.literal("status").executes(ctx -> {
                            ControlState.PairRequest req = state.pendingPair();
                            if (req == null) {
                                ctx.getSource().sendFeedback(Component.literal(
                                        "[AiControl] 无待确认配对。会话状态：" + (state.isActive() ? "活动中" : "空闲")));
                            } else if (req.accepted && !req.expired) {
                                ctx.getSource().sendFeedback(Component.literal(
                                        "[AiControl] 配对已确认（来自 " + req.clientId + "），等待外部程序连接。"));
                            } else if (req.expired) {
                                ctx.getSource().sendFeedback(Component.literal("[AiControl] 配对请求已失效。"));
                            } else {
                                long left = Math.max(0, (req.deadline - System.currentTimeMillis()) / 1000);
                                ctx.getSource().sendFeedback(Component.literal(
                                        "[AiControl] 待确认配对：来自 " + req.clientId + "，配对码 "
                                                + req.code + "，剩余 " + left + " 秒。"));
                            }
                            return 1;
                        }))));
    }

    private static void emitReceiptIfNeeded(ControlState state, JsonObject result) {
        if (result == null || (!result.has("error") && !AiProtocol.bool(result, "corrected", false))) {
            return;
        }
        JsonObject receipt = AiProtocol.envelope("receipt");
        receipt.add("result", result);
        state.pushReceipt(receipt);
    }

    private static final String[] ERROR_MARKERS = {
            "错误的命令参数", "未知或不完整的命令", "未知命令", "没有权限", "没有找到对象",
            "incorrect argument", "unknown or incomplete command", "unknown command",
            "no permission", "syntax error", "expected"
    };

    private static void pushChat(ControlState state, String kind, Component component) {
        String text = component == null ? "" : component.getString();
        JsonObject event = AiProtocol.envelope("event");
        event.addProperty("event", "chat");
        event.addProperty("channel", kind);
        event.addProperty("text", text);
        String lower = text.toLowerCase(java.util.Locale.ROOT);
        boolean isError = "game".equals(kind);
        if (isError) {
            for (String marker : ERROR_MARKERS) {
                if (lower.contains(marker)) {
                    event.addProperty("kind", "command_error");
                    event.addProperty("last_command", InputController.lastCommand());
                    break;
                }
            }
        }
        if (!event.has("kind")) {
            event.addProperty("kind", "chat");
        }
        state.pushEvent(event);
    }

    private static void pushEvent(ControlState state, String name, Object detail) {
        JsonObject event = AiProtocol.envelope("event");
        event.addProperty("event", name);
        if (detail instanceof com.google.gson.JsonElement element) {
            event.add("detail", element);
        }
        state.pushEvent(event);
    }
}
