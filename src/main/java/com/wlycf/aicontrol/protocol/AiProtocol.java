package com.wlycf.aicontrol.protocol;

import com.google.gson.JsonObject;

/** Shared protocol constants and JSON builders for AiControl's local bridge. */
public final class AiProtocol {
    public static final String MOD_ID = "aicontrol";
    public static final String MOD_VERSION = "0.2.0";
    public static final String MC_VERSION = "1.21.11";
    public static final int DEFAULT_PORT = 25591;
    public static final String SCHEMA = "aicontrol/1";

    /** Two-way pairing: external request waits for in-game confirmation this long. */
    public static final long PAIR_TTL_MS = 60_000;

    // Four priority tiers: emergency > chat/command > goal intent > per-frame input
    public static final int PRIORITY_EMERGENCY = 1;
    public static final int PRIORITY_CHAT = 2;
    public static final int PRIORITY_GOAL = 3;
    public static final int PRIORITY_FRAME = 4;

    public static final String PERMIT_FULL = "full";
    public static final String PERMIT_RESTRICTED = "restricted";

    private AiProtocol() {
    }

    public static JsonObject envelope(String type) {
        JsonObject obj = new JsonObject();
        obj.addProperty("schema", SCHEMA);
        obj.addProperty("type", type);
        obj.addProperty("ts", System.currentTimeMillis());
        return obj;
    }

    public static JsonObject ok() {
        JsonObject obj = new JsonObject();
        obj.addProperty("ok", true);
        return obj;
    }

    public static JsonObject fail(String code, String message) {
        JsonObject obj = new JsonObject();
        obj.addProperty("ok", false);
        JsonObject err = new JsonObject();
        err.addProperty("code", code);
        err.addProperty("message", message);
        obj.add("error", err);
        return obj;
    }

    public static String str(JsonObject obj, String key, String fallback) {
        return obj.has(key) && !obj.get(key).isJsonNull() ? obj.get(key).getAsString() : fallback;
    }

    public static int integer(JsonObject obj, String key, int fallback) {
        return obj.has(key) && !obj.get(key).isJsonNull() ? obj.get(key).getAsInt() : fallback;
    }

    public static double decimal(JsonObject obj, String key, double fallback) {
        return obj.has(key) && !obj.get(key).isJsonNull() ? obj.get(key).getAsDouble() : fallback;
    }

    public static boolean bool(JsonObject obj, String key, boolean fallback) {
        return obj.has(key) && !obj.get(key).isJsonNull() ? obj.get(key).getAsBoolean() : fallback;
    }
}
