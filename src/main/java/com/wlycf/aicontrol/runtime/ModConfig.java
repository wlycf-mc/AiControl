package com.wlycf.aicontrol.runtime;

import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;

import java.nio.file.Files;
import java.nio.file.Path;

/**
 * Client-side config (config/aicontrol.json), created on first run.
 *
 * <p>{@code auto_pair=false} (default) means two-way pairing: an external /pair
 * request only *pends* until the player confirms with {@code /aicontrol accept <code>}
 * inside the game. {@code auto_pair=true} restores the legacy accept-anything flow.
 * {@code pair_secret} optionally requires external programs to present a shared
 * secret at /pair time.
 *
 * <p>Pure data + IO, no Fabric classes, so it stays testable from a plain JVM.
 */
public final class ModConfig {
    private final boolean autoPair;
    private final String pairSecret;

    private ModConfig(boolean autoPair, String pairSecret) {
        this.autoPair = autoPair;
        this.pairSecret = pairSecret == null ? "" : pairSecret;
    }

    /** Direct constructor for tests and harnesses. */
    public static ModConfig of(boolean autoPair, String pairSecret) {
        return new ModConfig(autoPair, pairSecret);
    }

    /** Loads config from path, writing a default file when absent. */
    public static ModConfig fromPath(Path file) {
        JsonObject obj = null;
        if (Files.exists(file)) {
            try {
                obj = JsonParser.parseString(Files.readString(file)).getAsJsonObject();
            } catch (Exception e) {
                System.err.println("[AiControl] config unreadable, regenerating: " + e.getMessage());
            }
        }
        if (obj == null) {
            obj = defaults();
            try {
                Files.createDirectories(file.getParent());
                Files.writeString(file, new GsonBuilder().setPrettyPrinting().create().toJson(obj));
            } catch (Exception e) {
                System.err.println("[AiControl] config write failed: " + e.getMessage());
            }
        }
        boolean autoPair = obj.has("auto_pair") && obj.get("auto_pair").isJsonPrimitive()
                && obj.get("auto_pair").getAsBoolean();
        String secret = obj.has("pair_secret") && obj.get("pair_secret").isJsonPrimitive()
                ? obj.get("pair_secret").getAsString() : "";
        return new ModConfig(autoPair, secret);
    }

    private static JsonObject defaults() {
        JsonObject obj = new JsonObject();
        obj.addProperty("_hint", "auto_pair=false (recommended): external programs must be confirmed in game with /aicontrol accept <code>. pair_secret: optional shared secret the external program must send with /pair.");
        obj.addProperty("auto_pair", false);
        obj.addProperty("pair_secret", "");
        return obj;
    }

    public boolean autoPair() {
        return autoPair;
    }

    public String pairSecret() {
        return pairSecret;
    }
}
