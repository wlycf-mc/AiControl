package com.wlycf.aicontrol.bridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.wlycf.aicontrol.protocol.AiProtocol;
import com.wlycf.aicontrol.runtime.ControlState;
import com.wlycf.aicontrol.runtime.ModConfig;

import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.function.Consumer;
import java.util.function.Function;
import java.util.function.Supplier;

/**
 * Minimal, dependency-free local HTTP + WebSocket bridge bound to 127.0.0.1.
 * One WebSocket connection equals one control session; close clears all input.
 */
public final class LocalBridge implements Closeable {
    private static final String WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
    private static final int MAX_HEADER_BYTES = 64 * 1024;
    private static final int MAX_BODY_BYTES = 256 * 1024;
    private static final int MAX_WS_PAYLOAD = 256 * 1024;
    private static final int MAX_OUTGOING = 512;
    private static final Consumer<String> LOG = msg -> System.err.println("[AiControl] " + msg);

    private final int port;
    private final ControlState state;
    private final ModConfig config;
    private final Supplier<JsonObject> stateSupplier;
    private final Function<JsonObject, JsonObject> actionHandler;
    private final Map<String, String> headers = new ConcurrentHashMap<>();
    private final Map<String, WsConnection> connections = new ConcurrentHashMap<>();
    private volatile String pendingToken = null;
    private volatile ServerSocket serverSocket;
    private volatile Thread acceptThread;
    private volatile boolean running = false;

    public LocalBridge(ServerSocket boundSocket, ControlState state, ModConfig config,
                       Supplier<JsonObject> stateSupplier,
                       Function<JsonObject, JsonObject> actionHandler) {
        this.serverSocket = boundSocket;
        this.port = boundSocket.getLocalPort();
        this.state = state;
        this.config = config;
        this.stateSupplier = stateSupplier;
        this.actionHandler = actionHandler;
    }

    public void start() {
        this.running = true;
        this.acceptThread = new Thread(this::acceptLoop, "AiControl-Bridge-Accept");
        this.acceptThread.setDaemon(true);
        this.acceptThread.start();
    }

    public int port() {
        return port;
    }

    public boolean isRunning() {
        return running && serverSocket != null && !serverSocket.isClosed();
    }

    /** Non-blocking fanout from the Minecraft client tick. Old snapshots are dropped under load. */
    public void broadcast(JsonObject message) {
        if (message == null || connections.isEmpty()) {
            return;
        }
        String text = message.toString();
        for (WsConnection conn : connections.values()) {
            conn.enqueue(text);
        }
    }

    private void acceptLoop() {
        while (running && !serverSocket.isClosed()) {
            try {
                Socket client = serverSocket.accept();
                client.setTcpNoDelay(true);
                Thread worker = new Thread(() -> handleConnection(client), "AiControl-Bridge-Conn");
                worker.setDaemon(true);
                worker.start();
            } catch (IOException e) {
                if (running) {
                    LOG.accept("Bridge accept error: " + e.getMessage());
                }
                break;
            }
        }
    }

    private void handleConnection(Socket socket) {
        try (Socket s = socket) {
            InputStream in = s.getInputStream();
            OutputStream out = s.getOutputStream();
            Request req = readRequest(in);
            if (req == null) {
                return;
            }
            String path = req.path.toLowerCase(Locale.ROOT);
            String token = authToken(req);

            if ("GET".equals(req.method) && "/health".equals(path)) {
                JsonObject body = AiProtocol.ok();
                body.addProperty("mod", AiProtocol.MOD_ID);
                body.addProperty("version", AiProtocol.MOD_VERSION);
                body.addProperty("minecraft", AiProtocol.MC_VERSION);
                body.addProperty("session_active", state.isActive());
                body.addProperty("connections", connections.size());
                sendHttp(out, 200, "OK", body.toString());
                return;
            }

            if ("POST".equals(req.method) && "/pair".equals(path)) {
                JsonObject payload = parseOrEmpty(req.body);
                String clientId = AiProtocol.str(payload, "client_id", "external");
                String clientNonce = AiProtocol.str(payload, "nonce", "");
                String expectedSecret = config.pairSecret();
                if (!expectedSecret.isBlank()
                        && !MessageDigest.isEqual(
                                expectedSecret.getBytes(StandardCharsets.UTF_8),
                                AiProtocol.str(payload, "secret", "").getBytes(StandardCharsets.UTF_8))) {
                    sendHttp(out, 403, "Forbidden",
                            AiProtocol.fail("E_PAIR_SECRET", "pair secret mismatch").toString());
                    return;
                }
                String tokenNew = state.newSessionToken();
                ControlState.PairRequest pairReq =
                        state.openPair(tokenNew, clientId, AiProtocol.PAIR_TTL_MS, config.autoPair());
                String serverNonce = UUID.randomUUID().toString();
                headers.put(tokenNew, clientId);
                pendingToken = tokenNew;
                JsonObject body = AiProtocol.ok();
                body.addProperty("token", tokenNew);
                body.addProperty("pairing", !pairReq.accepted);
                if (!pairReq.accepted) {
                    body.addProperty("pair_code", pairReq.code);
                    body.addProperty("expires_in",
                            Math.max(1, (pairReq.deadline - System.currentTimeMillis()) / 1000));
                    body.addProperty("confirm_command", "/aicontrol accept " + pairReq.code);
                }
                body.addProperty("server_nonce", serverNonce);
                body.addProperty("client_nonce", clientNonce);
                body.addProperty("minecraft", AiProtocol.MC_VERSION);
                sendHttp(out, 200, "OK", body.toString());
                return;
            }

            if ("GET".equals(req.method) && "/pair/status".equals(path)) {
                if (pendingToken == null || !pendingToken.equals(token)) {
                    sendHttp(out, 401, "Unauthorized",
                            AiProtocol.fail("E_AUTH", "pair first").toString());
                    return;
                }
                ControlState.PairRequest pairReq = state.pendingPair();
                String status = "none";
                long expiresIn = 0;
                if (pairReq != null && pairReq.token.equals(token)) {
                    if (pairReq.accepted && !pairReq.expired) {
                        status = "accepted";
                    } else if (pairReq.expired || System.currentTimeMillis() > pairReq.deadline) {
                        status = "expired";
                    } else {
                        status = "pending";
                        expiresIn = Math.max(1, (pairReq.deadline - System.currentTimeMillis()) / 1000);
                    }
                }
                JsonObject body = AiProtocol.ok();
                body.addProperty("status", status);
                body.addProperty("expires_in", expiresIn);
                sendHttp(out, 200, "OK", body.toString());
                return;
            }

            if ("GET".equals(req.method) && "/state".equals(path)) {
                if (!state.matchesToken(token)) {
                    sendHttp(out, 401, "Unauthorized", AiProtocol.fail("E_AUTH", "pair and connect first").toString());
                    return;
                }
                sendHttp(out, 200, "OK", stateSupplier.get().toString());
                return;
            }

            if ("POST".equals(req.method) && "/action".equals(path)) {
                if (!state.matchesToken(token)) {
                    sendHttp(out, 401, "Unauthorized", AiProtocol.fail("E_AUTH", "pair and connect first").toString());
                    return;
                }
                JsonObject payload = parseOrEmpty(req.body);
                JsonObject result = actionHandler.apply(payload);
                sendHttp(out, 200, "OK", result.toString());
                return;
            }

            if ("GET".equals(req.method) && "/stream".equals(path)) {
                String upgrade = req.headers.getOrDefault("upgrade", "");
                String key = req.headers.getOrDefault("sec-websocket-key", "");
                if (!upgrade.toLowerCase(Locale.ROOT).contains("websocket") || key.isBlank()) {
                    sendHttp(out, 400, "Bad Request", AiProtocol.fail("E_BAD_HANDSHAKE", "websocket upgrade required").toString());
                    return;
                }
                String expected = pendingToken;
                if (expected == null || !expected.equals(token)) {
                    sendHttp(out, 401, "Unauthorized", AiProtocol.fail("E_AUTH", "valid paired session token required").toString());
                    return;
                }
                if (!state.isPairAccepted(expected)) {
                    sendHttp(out, 401, "Unauthorized", AiProtocol.fail("E_PAIR_PENDING",
                            "pairing awaiting in-game confirmation: /aicontrol accept <code>").toString());
                    return;
                }
                sendWebSocketHandshake(out, key);
                WsConnection conn = new WsConnection(s, expected);
                connections.put(expected, conn);
                // startSession pushes session_start *after* registration so the
                // ticker's drain can never drop it before fanout.
                state.startSession(expected);
                try {
                    conn.run();
                } finally {
                    connections.remove(expected);
                    state.endSession();
                    pendingToken = null;
                    headers.remove(expected);
                }
                return;
            }

            sendHttp(out, 404, "Not Found", AiProtocol.fail("E_NOT_FOUND", "unknown endpoint").toString());
        } catch (Exception e) {
            LOG.accept("Bridge connection ended: " + e.getMessage());
        }
    }

    private String authToken(Request req) {
        String auth = req.headers.getOrDefault("authorization", "");
        if (auth.toLowerCase(Locale.ROOT).startsWith("bearer ")) {
            return auth.substring(7).trim();
        }
        String q = req.query;
        int idx = q.indexOf("token=");
        if (idx >= 0) {
            String value = q.substring(idx + 6);
            int amp = value.indexOf('&');
            return amp >= 0 ? value.substring(0, amp) : value;
        }
        return "";
    }

    private static JsonObject parseOrEmpty(String body) {
        if (body == null || body.isBlank()) {
            return new JsonObject();
        }
        try {
            return JsonParser.parseString(body).getAsJsonObject();
        } catch (Exception e) {
            return new JsonObject();
        }
    }

    private static void sendHttp(OutputStream out, int code, String reason, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        String head = "HTTP/1.1 " + code + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + bytes.length + "\r\n"
                + "Access-Control-Allow-Origin: *\r\n"
                + "Connection: close\r\n\r\n";
        out.write(head.getBytes(StandardCharsets.US_ASCII));
        out.write(bytes);
        out.flush();
    }

    private static void sendWebSocketHandshake(OutputStream out, String key) throws IOException {
        try {
            MessageDigest sha = MessageDigest.getInstance("SHA-1");
            byte[] digest = sha.digest((key + WS_GUID).getBytes(StandardCharsets.US_ASCII));
            String accept = Base64.getEncoder().encodeToString(digest);
            String head = "HTTP/1.1 101 Switching Protocols\r\n"
                    + "Upgrade: websocket\r\n"
                    + "Connection: Upgrade\r\n"
                    + "Sec-WebSocket-Accept: " + accept + "\r\n\r\n";
            out.write(head.getBytes(StandardCharsets.US_ASCII));
            out.flush();
        } catch (Exception e) {
            throw new IOException("websocket handshake failed", e);
        }
    }

    private static Request readRequest(InputStream in) throws IOException {
        ByteArrayOutputStream headerBuf = new ByteArrayOutputStream();
        int b;
        while ((b = in.read()) != -1) {
            headerBuf.write(b);
            if (headerBuf.size() > MAX_HEADER_BYTES) {
                return null;
            }
            byte[] arr = headerBuf.toByteArray();
            int len = arr.length;
            if (len >= 4 && arr[len - 4] == '\r' && arr[len - 3] == '\n'
                    && arr[len - 2] == '\r' && arr[len - 1] == '\n') {
                String raw = new String(arr, 0, len - 4, StandardCharsets.US_ASCII);
                String[] lines = raw.split("\r\n");
                if (lines.length == 0) {
                    return null;
                }
                String[] first = lines[0].split(" ");
                if (first.length < 2) {
                    return null;
                }
                Request req = new Request();
                req.method = first[0];
                String target = first[1];
                int q = target.indexOf('?');
                req.path = q >= 0 ? target.substring(0, q) : target;
                req.query = q >= 0 ? target.substring(q + 1) : "";
                for (int i = 1; i < lines.length; i++) {
                    int colon = lines[i].indexOf(':');
                    if (colon > 0) {
                        req.headers.put(lines[i].substring(0, colon).trim().toLowerCase(Locale.ROOT),
                                lines[i].substring(colon + 1).trim());
                    }
                }
                try {
                    int contentLength = Integer.parseInt(req.headers.getOrDefault("content-length", "0"));
                    if (contentLength > 0 && contentLength <= MAX_BODY_BYTES) {
                        byte[] body = in.readNBytes(contentLength);
                        req.body = new String(body, StandardCharsets.UTF_8);
                    }
                } catch (NumberFormatException ignored) {
                }
                return req;
            }
        }
        return null;
    }

    private static final class Request {
        String method;
        String path;
        String query = "";
        String body = "";
        final Map<String, String> headers = new ConcurrentHashMap<>();
    }

    private final class WsConnection implements Closeable {
        private final Socket socket;
        private final String token;
        private final InputStream in;
        private final OutputStream out;
        private final BlockingQueue<String> outgoing = new LinkedBlockingQueue<>(MAX_OUTGOING);
        private volatile boolean closed = false;
        private final Thread writer;

        WsConnection(Socket socket, String token) throws IOException {
            this.socket = socket;
            this.token = token;
            this.in = socket.getInputStream();
            this.out = socket.getOutputStream();
            this.writer = new Thread(this::writeLoop, "AiControl-Bridge-Writer");
            this.writer.setDaemon(true);
            this.writer.start();
        }

        void enqueue(String text) {
            if (closed) {
                return;
            }
            while (!outgoing.offer(text)) {
                outgoing.poll();
            }
        }

        void run() {
            try {
                while (!closed && !socket.isClosed()) {
                    WsFrame frame = readFrame();
                    if (frame == null) {
                        break;
                    }
                    if (frame.opcode == 0x8) {
                        break;
                    }
                    if (frame.opcode == 0x9) {
                        enqueueRaw(0xA, frame.payload);
                        continue;
                    }
                    if (frame.opcode != 0x1) {
                        continue;
                    }
                    JsonObject msg = parseOrEmpty(new String(frame.payload, StandardCharsets.UTF_8));
                    handleMessage(msg);
                }
            } catch (Exception e) {
                if (!closed) {
                    LOG.accept("WebSocket read ended: " + e.getMessage());
                }
            } finally {
                closed = true;
                writer.interrupt();
                close();
            }
        }

        private void handleMessage(JsonObject msg) {
            String type = AiProtocol.str(msg, "type", "");
            switch (type) {
                case "frame":
                    state.acceptFrame(msg);
                    break;
                case "emergency_stop":
                    enqueue(AiProtocol.ok().toString());
                    close();
                    break;
                case "config":
                    if (msg.has("permit")) {
                        state.setPermit(AiProtocol.str(msg, "permit", AiProtocol.PERMIT_FULL));
                    }
                    if (msg.has("range")) {
                        state.setRange(AiProtocol.str(msg, "range", "4"));
                    }
                    break;
                case "intent":
                case "interact":
                case "action":
                    JsonObject result = actionHandler.apply(msg);
                    if (result != null && result.has("error")) {
                        JsonObject receipt = AiProtocol.envelope("receipt");
                        receipt.add("result", result);
                        state.pushReceipt(receipt);
                    }
                    break;
                default:
                    JsonObject errResult = AiProtocol.fail("E_UNKNOWN_TYPE", "unknown frame type: " + type);
                    JsonObject receipt = AiProtocol.envelope("receipt");
                    receipt.add("result", errResult);
                    state.pushReceipt(receipt);
                    break;
            }
        }

        private void writeLoop() {
            while (!closed && !socket.isClosed()) {
                try {
                    String text = outgoing.take();
                    enqueueRaw(0x1, text.getBytes(StandardCharsets.UTF_8));
                } catch (InterruptedException e) {
                    break;
                } catch (IOException e) {
                    closed = true;
                    break;
                }
            }
        }

        private synchronized void enqueueRaw(int opcode, byte[] payload) throws IOException {
            if (closed || socket.isClosed()) {
                return;
            }
            int len = payload.length;
            out.write(0x80 | opcode);
            if (len < 126) {
                out.write(len);
            } else if (len <= 65535) {
                out.write(126);
                out.write((len >> 8) & 0xFF);
                out.write(len & 0xFF);
            } else {
                out.write(127);
                for (int i = 7; i >= 0; i--) {
                    out.write((len >> (i * 8)) & 0xFF);
                }
            }
            out.write(payload);
            out.flush();
        }

        private WsFrame readFrame() throws IOException {
            int first = in.read();
            if (first < 0) {
                return null;
            }
            int opcode = first & 0x0F;
            int second = in.read();
            if (second < 0) {
                return null;
            }
            boolean masked = (second & 0x80) != 0;
            long len = second & 0x7F;
            if (len == 126) {
                len = ((long) in.read() << 8) | in.read();
            } else if (len == 127) {
                len = 0;
                for (int i = 0; i < 8; i++) {
                    len = (len << 8) | in.read();
                }
            }
            if (len > MAX_WS_PAYLOAD || len < 0) {
                return null;
            }
            byte[] mask = masked ? in.readNBytes(4) : null;
            byte[] payload = in.readNBytes((int) len);
            if (masked) {
                for (int i = 0; i < payload.length; i++) {
                    payload[i] ^= mask[i & 3];
                }
            }
            return new WsFrame(opcode, payload);
        }

        @Override
        public void close() {
            closed = true;
            try {
                socket.close();
            } catch (IOException ignored) {
            }
        }
    }

    private static final class WsFrame {
        final int opcode;
        final byte[] payload;

        WsFrame(int opcode, byte[] payload) {
            this.opcode = opcode;
            this.payload = payload;
        }
    }

    @Override
    public void close() {
        running = false;
        for (WsConnection conn : connections.values()) {
            conn.close();
        }
        connections.clear();
        try {
            if (serverSocket != null) {
                serverSocket.close();
            }
        } catch (IOException ignored) {
        }
        if (acceptThread != null) {
            acceptThread.interrupt();
        }
    }
}
