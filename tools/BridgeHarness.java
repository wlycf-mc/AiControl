import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.wlycf.aicontrol.bridge.LocalBridge;
import com.wlycf.aicontrol.protocol.AiProtocol;
import com.wlycf.aicontrol.runtime.ControlState;
import com.wlycf.aicontrol.runtime.ModConfig;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.Base64;

/**
 * Standalone protocol smoke test for the local HTTP + WebSocket bridge.
 * Does not load Minecraft classes or open any window.
 *
 * Phase 1: legacy auto_pair=true flow (regression).
 * Phase 2: two-way pairing flow (default since 0.2.0).
 */
public final class BridgeHarness {
    public static void main(String[] args) throws Exception {
        runLegacy();
        runTwoWay();
        System.out.println("ALL BRIDGE SMOKE TESTS PASSED");
    }

    private static void runLegacy() throws Exception {
        int port = freePort();
        ControlState state = new ControlState();
        LocalBridge bridge = newBridge(port, state, ModConfig.of(true, ""));
        bridge.start();
        Thread ticker = startTicker(bridge, state);
        try {
            String health = httpGet(port, "/health", "");
            check(health.contains("\"ok\":true") && health.contains("aicontrol"), "GET /health");

            String pair = extractBody(httpPost(port, "/pair", "{\"client_id\":\"harness\",\"nonce\":\"n1\"}"));
            JsonObject pairJson = JsonParser.parseString(pair).getAsJsonObject();
            check(pairJson.has("token") && pairJson.get("pairing").getAsBoolean() == false,
                    "POST /pair auto_pair returns token without pairing");
            String token = pairJson.get("token").getAsString();

            check(httpGet(port, "/state", token).startsWith("HTTP/1.1 401"),
                    "state rejected before websocket session");

            try (Socket ws = new Socket("127.0.0.1", port)) {
                ws.setSoTimeout(1000);
                InputStream in = ws.getInputStream();
                OutputStream out = ws.getOutputStream();
                String key = Base64.getEncoder().encodeToString("0123456789abcdef".getBytes(StandardCharsets.US_ASCII));
                String req = "GET /stream?token=" + token + " HTTP/1.1\r\n"
                        + "Host: 127.0.0.1:" + port + "\r\n"
                        + "Upgrade: websocket\r\n"
                        + "Connection: Upgrade\r\n"
                        + "Sec-WebSocket-Key: " + key + "\r\n"
                        + "Sec-WebSocket-Version: 13\r\n\r\n";
                out.write(req.getBytes(StandardCharsets.US_ASCII));
                out.flush();
                String headers = readHeaders(in);
                check(headers.startsWith("HTTP/1.1 101"), "WebSocket 101 upgrade");
                check(state.isActive(), "session active after upgrade");

                sendText(out, "{\"type\":\"config\",\"permit\":\"full\",\"range\":\"3\"}");
                sendText(out, "{\"type\":\"frame\",\"seq\":1,\"forward\":true,\"yaw_delta\":2.5}");
                sendText(out, "{\"type\":\"intent\",\"action\":\"test_fail\"}");

                boolean gotSnapshot = false;
                boolean gotEvent = false;
                boolean gotReceipt = false;
                long deadline = System.currentTimeMillis() + 3000;
                while (System.currentTimeMillis() < deadline && !(gotSnapshot && gotEvent && gotReceipt)) {
                    String msg = readText(in);
                    if (msg == null) {
                        break;
                    }
                    if (msg.contains("\"type\":\"snapshot\"")) {
                        gotSnapshot = true;
                    } else if (msg.contains("\"event\":\"session_start\"")) {
                        gotEvent = true;
                    } else if (msg.contains("\"type\":\"receipt\"") && msg.contains("E_TEST")) {
                        gotReceipt = true;
                    }
                }
                check(gotSnapshot, "snapshot streamed");
                check(gotEvent, "session_start event streamed");
                check(gotReceipt, "failure-only receipt streamed");
                check(state.rangeRadius() == 3, "config range applied");

                sendText(out, "{\"type\":\"emergency_stop\"}");
            }

            check(waitUntil(() -> !state.isActive(), 1500), "session ended on emergency_stop / close");
            String afterClose = httpGet(port, "/state", token);
            check(afterClose.startsWith("HTTP/1.1 401"), "token invalid after disconnect");
        } finally {
            bridge.close();
            ticker.interrupt();
        }
    }

    private static void runTwoWay() throws Exception {
        int port = freePort();
        ControlState state = new ControlState();
        LocalBridge bridge = newBridge(port, state, ModConfig.of(false, ""));
        bridge.start();
        Thread ticker = startTicker(bridge, state);
        try {
            // 1. pair request pends with a code
            String pair = extractBody(httpPost(port, "/pair", "{\"client_id\":\"harness\",\"nonce\":\"n2\"}"));
            JsonObject pairJson = JsonParser.parseString(pair).getAsJsonObject();
            check(pairJson.get("pairing").getAsBoolean() == true, "two-way /pair reports pairing=true");
            check(pairJson.has("pair_code") && pairJson.getAsJsonPrimitive("pair_code").getAsString().matches("\\d{6}"),
                    "pair code is 6 digits");
            check(pairJson.has("confirm_command"), "confirm command hint present");
            String token = pairJson.get("token").getAsString();
            String code = pairJson.get("pair_code").getAsString();

            // 2. status is pending
            String st = extractBody(httpGet(port, "/pair/status?token=" + token, ""));
            check(st.contains("\"status\":\"pending\""), "pair status pending");

            // 3. websocket upgrade refused while pending
            String refused = wsUpgradeRaw(port, token);
            check(refused.startsWith("HTTP/1.1 401") && refused.contains("E_PAIR_PENDING"),
                    "stream refused with E_PAIR_PENDING while pending");
            check(!state.isActive(), "no session while pending");

            // 4. wrong code does not confirm
            check(!state.acceptPair("000000".equals(code) ? "111111" : "000000"), "wrong code rejected");
            st = extractBody(httpGet(port, "/pair/status?token=" + token, ""));
            check(st.contains("\"status\":\"pending\""), "still pending after wrong code");

            // 5. in-game confirmation unlocks the websocket
            check(state.acceptPair(code), "in-game accept with correct code");
            st = extractBody(httpGet(port, "/pair/status?token=" + token, ""));
            check(st.contains("\"status\":\"accepted\""), "pair status accepted");

            try (Socket ws = new Socket("127.0.0.1", port)) {
                ws.setSoTimeout(1000);
                InputStream in = ws.getInputStream();
                OutputStream out = ws.getOutputStream();
                writeUpgrade(out, port, token);
                String headers = readHeaders(in);
                check(headers.startsWith("HTTP/1.1 101"), "WebSocket 101 after confirmation");
                check(state.isActive(), "session active after confirmed upgrade");
                sendText(out, "{\"type\":\"emergency_stop\"}");
            }
            check(waitUntil(() -> !state.isActive(), 1500), "session ended");

            // 6. deny flow on a fresh request
            String pair2 = extractBody(httpPost(port, "/pair", "{\"client_id\":\"harness2\",\"nonce\":\"n3\"}"));
            JsonObject p2 = JsonParser.parseString(pair2).getAsJsonObject();
            check(state.denyPair(), "in-game deny voids pending request");
            String st2 = extractBody(httpGet(port, "/pair/status?token=" + p2.get("token").getAsString(), ""));
            check(st2.contains("\"status\":\"expired\""), "denied request reports expired");
            String refused2 = wsUpgradeRaw(port, p2.get("token").getAsString());
            check(refused2.startsWith("HTTP/1.1 401"), "stream refused after deny");
        } finally {
            bridge.close();
            ticker.interrupt();
        }
    }

    private static int freePort() throws IOException {
        ServerSocket s = new ServerSocket();
        s.setReuseAddress(false);
        s.bind(new java.net.InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0), 1);
        int port = s.getLocalPort();
        s.close();
        return port;
    }

    private static LocalBridge newBridge(int port, ControlState state, ModConfig config) throws IOException {
        ServerSocket lock = new ServerSocket();
        lock.setReuseAddress(false);
        lock.bind(new java.net.InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 1);
        return new LocalBridge(lock, state, config,
                () -> {
                    JsonObject snap = AiProtocol.envelope("snapshot");
                    snap.addProperty("seq", state.nextSnapshotSeq());
                    snap.addProperty("session_active", state.isActive());
                    return snap;
                },
                action -> {
                    if ("test_fail".equals(AiProtocol.str(action, "action", ""))) {
                        return AiProtocol.fail("E_TEST", "intentional failure");
                    }
                    return AiProtocol.ok();
                });
    }

    private static Thread startTicker(LocalBridge bridge, ControlState state) {
        Thread ticker = new Thread(() -> {
            while (bridge.isRunning()) {
                JsonObject snap = AiProtocol.envelope("snapshot");
                snap.addProperty("seq", state.nextSnapshotSeq());
                snap.addProperty("session_active", state.isActive());
                bridge.broadcast(snap);
                for (JsonObject event : state.drainEvents()) {
                    bridge.broadcast(event);
                }
                for (JsonObject receipt : state.drainReceipts()) {
                    bridge.broadcast(receipt);
                }
                try {
                    Thread.sleep(50);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }, "BridgeHarness-Ticker");
        ticker.setDaemon(true);
        ticker.start();
        return ticker;
    }

    private static void writeUpgrade(OutputStream out, int port, String token) throws IOException {
        String key = Base64.getEncoder().encodeToString("0123456789abcdef".getBytes(StandardCharsets.US_ASCII));
        String req = "GET /stream?token=" + token + " HTTP/1.1\r\n"
                + "Host: 127.0.0.1:" + port + "\r\n"
                + "Upgrade: websocket\r\n"
                + "Connection: Upgrade\r\n"
                + "Sec-WebSocket-Key: " + key + "\r\n"
                + "Sec-WebSocket-Version: 13\r\n\r\n";
        out.write(req.getBytes(StandardCharsets.US_ASCII));
        out.flush();
    }

    /** One-shot raw upgrade: returns the raw HTTP response (status line + body). */
    private static String wsUpgradeRaw(int port, String token) throws IOException {
        try (Socket ws = new Socket("127.0.0.1", port)) {
            ws.setSoTimeout(1000);
            writeUpgrade(ws.getOutputStream(), port, token);
            return readAll(ws.getInputStream());
        }
    }

    private static boolean waitUntil(java.util.function.BooleanSupplier condition, long timeoutMs) throws InterruptedException {
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (System.currentTimeMillis() < deadline) {
            if (condition.getAsBoolean()) {
                return true;
            }
            Thread.sleep(20);
        }
        return condition.getAsBoolean();
    }

    private static void check(boolean condition, String label) {
        if (!condition) {
            throw new AssertionError("FAILED: " + label);
        }
        System.out.println("PASS: " + label);
    }

    private static String httpGet(int port, String path, String bearer) throws IOException {
        try (Socket s = new Socket("127.0.0.1", port)) {
            String auth = bearer.isEmpty() ? "" : "Authorization: Bearer " + bearer + "\r\n";
            String req = "GET " + path + " HTTP/1.1\r\nHost: 127.0.0.1:" + port + "\r\n" + auth + "Connection: close\r\n\r\n";
            s.getOutputStream().write(req.getBytes(StandardCharsets.US_ASCII));
            s.getOutputStream().flush();
            return readAll(s.getInputStream());
        }
    }

    private static String httpPost(int port, String path, String body) throws IOException {
        try (Socket s = new Socket("127.0.0.1", port)) {
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            String req = "POST " + path + " HTTP/1.1\r\nHost: 127.0.0.1:" + port + "\r\n"
                    + "Content-Type: application/json\r\nContent-Length: " + bytes.length + "\r\n"
                    + "Connection: close\r\n\r\n";
            s.getOutputStream().write(req.getBytes(StandardCharsets.US_ASCII));
            s.getOutputStream().write(bytes);
            s.getOutputStream().flush();
            return readAll(s.getInputStream());
        }
    }

    private static String extractBody(String raw) {
        int idx = raw.indexOf("\r\n\r\n");
        return idx >= 0 ? raw.substring(idx + 4) : raw;
    }

    private static String readAll(InputStream in) throws IOException {
        return new String(in.readAllBytes(), StandardCharsets.UTF_8);
    }

    private static String readHeaders(InputStream in) throws IOException {
        StringBuilder sb = new StringBuilder();
        while (!sb.toString().endsWith("\r\n\r\n")) {
            int b = in.read();
            if (b < 0) {
                break;
            }
            sb.append((char) b);
        }
        return sb.toString();
    }

    private static void sendText(OutputStream out, String text) throws IOException {
        byte[] payload = text.getBytes(StandardCharsets.UTF_8);
        byte[] mask = new byte[4];
        new SecureRandom().nextBytes(mask);
        out.write(0x81);
        if (payload.length < 126) {
            out.write(0x80 | payload.length);
        } else {
            out.write(0x80 | 126);
            out.write((payload.length >> 8) & 0xFF);
            out.write(payload.length & 0xFF);
        }
        out.write(mask);
        for (int i = 0; i < payload.length; i++) {
            out.write(payload[i] ^ mask[i & 3]);
        }
        out.flush();
    }

    private static String readText(InputStream in) throws IOException {
        int first = in.read();
        if (first < 0) {
            return null;
        }
        int opcode = first & 0x0F;
        int second = in.read();
        if (second < 0) {
            return null;
        }
        long len = second & 0x7F;
        if (len == 126) {
            len = ((long) in.read() << 8) | in.read();
        } else if (len == 127) {
            len = 0;
            for (int i = 0; i < 8; i++) {
                len = (len << 8) | in.read();
            }
        }
        if (opcode == 0x8) {
            return null;
        }
        byte[] payload = in.readNBytes((int) len);
        return opcode == 0x1 ? new String(payload, StandardCharsets.UTF_8) : null;
    }
}
