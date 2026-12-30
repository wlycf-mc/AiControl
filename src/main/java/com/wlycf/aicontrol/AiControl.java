package com.wlycf.aicontrol;

import com.google.gson.JsonObject;
import com.wlycf.aicontrol.bridge.LocalBridge;
import com.wlycf.aicontrol.protocol.AiProtocol;
import com.wlycf.aicontrol.runtime.ControlState;
import com.wlycf.aicontrol.runtime.InputController;
import com.wlycf.aicontrol.runtime.StateCollector;
import com.wlycf.aicontrol.util.SingleInstanceLock;
import net.fabricmc.api.ClientModInitializer;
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

        ControlState state = new ControlState();
        ConcurrentLinkedQueue<JsonObject> pendingActions = new ConcurrentLinkedQueue<>();
        LocalBridge bridge = new LocalBridge(lock.socket(), state,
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
                + " (session token required)");

        ClientTickEvents.START_CLIENT_TICK.register(client -> {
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

        ClientReceiveMessageEvents.CHAT.register((component, message, profile, bound, instant) ->
                pushChat(state, "chat", component));
        ClientReceiveMessageEvents.GAME.register((component, overlay) ->
                pushChat(state, "game", component));
        ClientPlayConnectionEvents.JOIN.register((handler, sender, client) ->
                pushEvent(state, "server_join", client.getCurrentServer()));
        ClientPlayConnectionEvents.DISCONNECT.register((handler, client) ->
                pushEvent(state, "server_disconnect", null));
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
