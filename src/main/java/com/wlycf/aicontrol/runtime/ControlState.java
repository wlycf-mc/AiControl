package com.wlycf.aicontrol.runtime;

import com.google.gson.JsonObject;
import com.wlycf.aicontrol.protocol.AiProtocol;

import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicReference;
import java.security.SecureRandom;

/**
 * Thread-safe bridge between the WebSocket thread and the Minecraft client tick.
 * One connection equals one session; disconnect clears all input immediately.
 * Two-way pairing: external /pair requests pend until confirmed in game.
 */
public final class ControlState {
    private final AtomicReference<JsonObject> latestFrame = new AtomicReference<>();
    private final AtomicReference<String> sessionToken = new AtomicReference<>();
    private final AtomicReference<String> permit = new AtomicReference<>(AiProtocol.PERMIT_FULL);
    private final AtomicReference<String> externalRange = new AtomicReference<>("4");
    private final AtomicReference<PairRequest> pendingPair = new AtomicReference<>();
    private final ConcurrentLinkedQueue<JsonObject> pendingReceipts = new ConcurrentLinkedQueue<>();
    private final ConcurrentLinkedQueue<JsonObject> pendingEvents = new ConcurrentLinkedQueue<>();
    private final SecureRandom pairRandom = new SecureRandom();
    private volatile String pairNotice = null;
    private volatile long lastFrameSeq = -1;
    private volatile long frameCounter = 0;
    private volatile boolean active = false;

    /** A pending two-way pairing request. */
    public static final class PairRequest {
        public final String token;
        public final String code;
        public final String clientId;
        public final long deadline;
        public volatile boolean accepted;
        public volatile boolean expired;

        PairRequest(String token, String code, String clientId, long deadline) {
            this.token = token;
            this.code = code;
            this.clientId = clientId;
            this.deadline = deadline;
        }
    }

    /**
     * Opens a pairing request for the given token. With {@code autoPair} the
     * request is accepted immediately (legacy behaviour); otherwise it pends
     * until the player confirms the code in game.
     */
    public PairRequest openPair(String token, String clientId, long ttlMs, boolean autoPair) {
        String code = String.format("%06d", pairRandom.nextInt(1_000_000));
        PairRequest req = new PairRequest(token, code, clientId, System.currentTimeMillis() + ttlMs);
        pendingPair.set(req);
        if (autoPair) {
            req.accepted = true;
            pairNotice = "AiControl：外部程序 " + clientId + " 已自动配对（auto_pair=true）。";
        } else {
            pairNotice = "AiControl 配对请求：来自 " + clientId
                    + "，配对码 " + code + "，60 秒内有效。输入 /aicontrol accept " + code
                    + " 确认，或 /aicontrol deny 拒绝。";
        }
        return req;
    }

    public PairRequest pendingPair() {
        return pendingPair.get();
    }

    /** True when the given token belongs to an accepted pairing request. */
    public boolean isPairAccepted(String token) {
        PairRequest req = pendingPair.get();
        return req != null && req.token.equals(token) && req.accepted && !req.expired;
    }

    /** In-game confirmation. Returns false when the code is wrong or stale. */
    public boolean acceptPair(String code) {
        PairRequest req = pendingPair.get();
        if (req == null || req.accepted || req.expired) {
            return false;
        }
        if (!req.code.equals(code)) {
            return false;
        }
        if (System.currentTimeMillis() > req.deadline) {
            req.expired = true;
            return false;
        }
        req.accepted = true;
        pairNotice = "AiControl 配对已确认，会话激活。";
        return true;
    }

    /** In-game rejection: voids the pending request. */
    public boolean denyPair() {
        PairRequest req = pendingPair.get();
        if (req == null || req.accepted || req.expired) {
            return false;
        }
        req.expired = true;
        pairNotice = "AiControl 配对已拒绝。";
        return true;
    }

    /** Client-tick housekeeping: expire stale requests. */
    public void tickPairExpiry() {
        PairRequest req = pendingPair.get();
        if (req != null && !req.accepted && !req.expired
                && System.currentTimeMillis() > req.deadline) {
            req.expired = true;
            pairNotice = "AiControl 配对已超时作废。";
        }
    }

    /** One-shot local chat notice (shown to the player only). */
    public String peekPairNotice() {
        return pairNotice;
    }

    public void ackPairNotice() {
        pairNotice = null;
    }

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
        PairRequest req = pendingPair.get();
        if (req != null) {
            req.expired = true;
        }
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
