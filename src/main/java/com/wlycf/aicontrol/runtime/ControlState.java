package com.wlycf.aicontrol.runtime;

import com.google.gson.JsonObject;
import com.wlycf.aicontrol.protocol.AiProtocol;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicReference;

/**
 * Thread-safe bridge between the WebSocket thread and the Minecraft client tick.
 * One connection equals one session; disconnect clears all input immediately.
 */
public final class ControlState {
    private final AtomicReference<JsonObject> latestFrame = new AtomicReference<>();
    private final AtomicReference<String> sessionToken = new AtomicReference<>();
    private final AtomicReference<String> permit = new AtomicReference<>(AiProtocol.PERMIT_FULL);
    private final AtomicReference<String> externalRange = new AtomicReference<>("4");
    private final ConcurrentLinkedQueue<JsonObject> pendingReceipts = new ConcurrentLinkedQueue<>();
    private final ConcurrentLinkedQueue<JsonObject> pendingEvents = new ConcurrentLinkedQueue<>();
    private volatile long lastFrameSeq = -1;
    private volatile long frameCounter = 0;
    private volatile boolean active = false;

    public boolean startSession(String token) {
        if (token == null || token.isBlank()) {
            return false;
        }
        sessionToken.set(token);
        active = true;
        latestFrame.set(null);
        lastFrameSeq = -1;
        JsonObject event = AiProtocol.envelope("event");
        event.addProperty("event", "session_start");
        pushEvent(event);
        return true;
    }

    /** Called on WebSocket close: immediately release all input, no auto-reconnect. */
    public void endSession() {
        active = false;
        sessionToken.set(null);
        latestFrame.set(null);
        lastFrameSeq = -1;
        JsonObject event = AiProtocol.envelope("event");
        event.addProperty("event", "session_end");
        pushEvent(event);
    }

    public boolean isActive() {
        return active;
    }

    public String sessionToken() {
        return sessionToken.get();
    }

    public boolean matchesToken(String token) {
        String current = sessionToken.get();
        return current != null && current.equals(token);
    }

    public String newSessionToken() {
        return UUID.randomUUID().toString();
    }

    public String permit() {
        return permit.get();
    }

    public void setPermit(String value) {
        if (AiProtocol.PERMIT_FULL.equals(value) || AiProtocol.PERMIT_RESTRICTED.equals(value)) {
            permit.set(value);
        }
    }

    public int rangeRadius() {
        try {
            return Math.max(0, Math.min(16, Integer.parseInt(externalRange.get())));
        } catch (NumberFormatException e) {
            return 4;
        }
    }

    public void setRange(String value) {
        if (value != null && !value.isBlank()) {
            externalRange.set(value.trim());
        }
    }

    /** Accepts a frame only if its seq advances and the session is active. */
    public boolean acceptFrame(JsonObject frame) {
        if (!active || frame == null) {
            return false;
        }
        long seq = AiProtocol.integer(frame, "seq", -1);
        if (seq <= lastFrameSeq) {
            return false;
        }
        lastFrameSeq = seq;
        latestFrame.set(frame.deepCopy());
        return true;
    }

    public JsonObject consumeFrame() {
        return latestFrame.getAndSet(null);
    }

    public long nextSnapshotSeq() {
        return ++frameCounter;
    }

    public void pushReceipt(JsonObject receipt) {
        if (pendingReceipts.size() < 256) {
            pendingReceipts.add(receipt);
        }
    }

    public void pushEvent(JsonObject event) {
        if (pendingEvents.size() < 256) {
            pendingEvents.add(event);
        }
    }

    public List<JsonObject> drainReceipts() {
        return drain(pendingReceipts);
    }

    public List<JsonObject> drainEvents() {
        return drain(pendingEvents);
    }

    private static List<JsonObject> drain(ConcurrentLinkedQueue<JsonObject> queue) {
        List<JsonObject> out = new ArrayList<>();
        JsonObject item;
        while ((item = queue.poll()) != null) {
            out.add(item);
        }
        return out;
    }
}
