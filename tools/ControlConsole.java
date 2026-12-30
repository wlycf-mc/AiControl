import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.wlycf.aicontrol.protocol.AiProtocol;

import java.io.File;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.List;

/**
 * External control console for AiControl. Connects to the local bridge over HTTP+WS,
 * prints live state/event/receipt summaries and executes commands from build/commands.txt.
 *
 * Command file lines:
 *   walk <seconds>              - send continuous forward frames at 20 Hz
 *   frame <seq> <move_z> <yaw_delta>
 *   chat <text>                 - send chat message
 *   cmd <command>               - send slash command (without leading /)
 *   click <x> <y> [text]        - synthetic GUI click at logical coordinates
 *   type <text>                 - type into focused EditBox
 *   hotbar <slot>               - select hotbar slot 0-8
 *   config <full|restricted> <range>
 *   stop                        - emergency stop and exit
 */
public final class ControlConsole {
    private static final int PORT = AiProtocol.DEFAULT_PORT;
    private static final Path ROOT = Path.of(System.getProperty("user.dir", ".")).toAbsolutePath();
    private static final Path CMD_FILE = ROOT.resolve("build").resolve("commands.txt");
    private static final Path SNAP_FILE = ROOT.resolve("build").resolve("last-snapshot.json");
    private static final SecureRandom RNG = new SecureRandom();

    private static OutputStream wsOut;
    private static volatile long seq = 0;
    private static volatile boolean running = true;

    public static void main(String[] args) throws Exception {
        System.out.println("[Console] Pairing with 127.0.0.1:" + PORT);
        String pairRaw = httpPost("{\"client_id\":\"external-console\",\"nonce\":\"console\"}");
        JsonObject pair = JsonParser.parseString(extractBody(pairRaw)).getAsJsonObject();
        if (!pair.has("token")) {
            System.out.println("[Console] Pair failed: " + pairRaw);
            return;
        }
        String token = pair.get("token").getAsString();
        System.out.println("[Console] Paired, session token=" + token);

        try (Socket ws = new Socket("127.0.0.1", PORT)) {
            ws.setSoTimeout(1000);
            wsOut = ws.getOutputStream();
            String key = Base64.getEncoder().encodeToString("ExternalConsoleWSKey01".getBytes(StandardCharsets.US_ASCII));
            String upgrade = "GET /stream?token=" + token + " HTTP/1.1\r\nHost: 127.0.0.1:" + PORT
                    + "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    + "Sec-WebSocket-Key: " + key + "\r\nSec-WebSocket-Version: 13\r\n\r\n";
            wsOut.write(upgrade.getBytes(StandardCharsets.US_ASCII));
            wsOut.flush();
            String head = readHeaders(ws.getInputStream());
            System.out.println("[Console] " + head.split("\r\n")[0]);
            if (!head.startsWith("HTTP/1.1 101")) {
                return;
            }

            Thread reader = new Thread(() -> readLoop(ws), "Console-Reader");
            reader.setDaemon(true);
            reader.start();

            Files.writeString(CMD_FILE, "", StandardCharsets.UTF_8);
            System.out.println("[Console] READY. Write commands to " + CMD_FILE);
            while (running) {
                if (Files.exists(CMD_FILE)) {
                    List<String> lines = Files.readAllLines(CMD_FILE, StandardCharsets.UTF_8);
                    if (!lines.isEmpty()) {
                        Files.writeString(CMD_FILE, "", StandardCharsets.UTF_8);
                        for (String line : lines) {
                            if (!line.isBlank()) {
                                executeCommand(line.trim());
                            }
                        }
                    }
                }
                Thread.sleep(150);
            }
        } finally {
            System.out.println("[Console] Disconnected. Session released.");
        }
    }

    private static void executeCommand(String line) {
        String[] parts = line.split("\\s+", 2);
        String cmd = parts[0].toLowerCase();
        String rest = parts.length > 1 ? parts[1].trim() : "";
        try {
            switch (cmd) {
                case "walk": {
                    double secs = Double.parseDouble(rest.isEmpty() ? "2" : rest);
                    int frames = (int) Math.max(1, Math.min(400, secs * 20));
                    for (int i = 0; i < frames && running; i++) {
                        JsonObject f = AiProtocol.envelope("frame");
                        f.addProperty("seq", ++seq);
                        f.addProperty("move_z", 1.0);
                        f.addProperty("yaw_delta", 0.4);
                        f.addProperty("sprint", true);
                        send(f);
                        Thread.sleep(50);
                    }
                    System.out.println("[Console] walk done (" + frames + " frames)");
                    break;
                }
                case "frame": {
                    String[] a = rest.split("\\s+");
                    JsonObject f = AiProtocol.envelope("frame");
                    f.addProperty("seq", a.length > 0 ? Long.parseLong(a[0]) : ++seq);
                    f.addProperty("move_z", a.length > 1 ? Double.parseDouble(a[1]) : 1.0);
                    f.addProperty("yaw_delta", a.length > 2 ? Double.parseDouble(a[2]) : 0.0);
                    f.addProperty("pitch_delta", a.length > 3 ? Double.parseDouble(a[3]) : 0.0);
                    send(f);
                    break;
                }
                case "chat":
                case "say": {
                    JsonObject m = AiProtocol.envelope("intent");
                    m.addProperty("action", "chat");
                    m.addProperty("text", rest);
                    send(m);
                    break;
                }
                case "cmd":
                case "command": {
                    JsonObject m = AiProtocol.envelope("intent");
                    m.addProperty("action", "command");
                    m.addProperty("text", rest.startsWith("/") ? rest.substring(1) : rest);
                    send(m);
                    break;
                }
                case "click": {
                    String[] a = rest.split("\\s+", 3);
                    JsonObject m = AiProtocol.envelope("interact");
                    m.addProperty("action", "click");
                    m.addProperty("x", Double.parseDouble(a[0]));
                    m.addProperty("y", Double.parseDouble(a[1]));
                    if (a.length > 2) {
                        m.addProperty("text", a[2]);
                    }
                    send(m);
                    break;
                }
                case "type": {
                    JsonObject m = AiProtocol.envelope("interact");
                    m.addProperty("action", "type_text");
                    m.addProperty("text", rest);
                    m.addProperty("submit", true);
                    send(m);
                    break;
                }
                case "hotbar": {
                    JsonObject m = AiProtocol.envelope("intent");
                    m.addProperty("action", "hotbar");
                    m.addProperty("slot", Integer.parseInt(rest));
                    send(m);
                    break;
                }
                case "config": {
                    String[] a = rest.split("\\s+");
                    JsonObject m = AiProtocol.envelope("config");
                    m.addProperty("permit", a.length > 0 ? a[0] : "full");
                    m.addProperty("range", a.length > 1 ? a[1] : "4");
                    send(m);
                    break;
                }
                case "keys": {
                    String snap = Files.readString(SNAP_FILE, StandardCharsets.UTF_8);
                    JsonObject root = JsonParser.parseString(snap).getAsJsonObject();
                    System.out.println("[Console] UI: " + root.getAsJsonObject("ui"));
                    break;
                }
                case "stop":
                case "exit": {
                    send(AiProtocol.envelope("emergency_stop"));
                    running = false;
                    break;
                }
                default:
                    System.out.println("[Console] Unknown command: " + cmd);
            }
        } catch (Exception e) {
            System.out.println("[Console] Command error: " + line + " -> " + e.getMessage());
        }
    }

    private static void readLoop(Socket ws) {
        try {
            InputStream in = ws.getInputStream();
            while (running) {
                String msg = readText(in);
                if (msg == null) {
                    continue;
                }
                JsonObject obj = JsonParser.parseString(msg).getAsJsonObject();
                String type = AiProtocol.str(obj, "type", "");
                if ("snapshot".equals(type)) {
                    Files.writeString(SNAP_FILE, msg, StandardCharsets.UTF_8);
                    System.out.println("[Snapshot #" + AiProtocol.integer(obj, "seq", 0) + "] " + summarize(obj));
                } else if ("event".equals(type)) {
                    System.out.println("[Event] " + msg);
                } else if ("receipt".equals(type)) {
                    System.out.println("[Receipt] " + msg);
                }
            }
        } catch (Exception e) {
            System.out.println("[Console] Reader ended: " + e.getMessage());
        }
    }

    private static String summarize(JsonObject snap) {
        StringBuilder sb = new StringBuilder();
        if (snap.has("server")) {
            JsonObject s = snap.getAsJsonObject("server");
            sb.append("server=").append(AiProtocol.str(s, "name", "singleplayer"))
                    .append(" ip=").append(AiProtocol.str(s, "ip", "-"))
                    .append(" online=").append(s.has("players_online") ? s.get("players_online").getAsString() : "-");
        }
        if (snap.has("player")) {
            JsonObject p = snap.getAsJsonObject("player");
            if (AiProtocol.bool(p, "present", false)) {
                sb.append(" pos=(").append(fmt(p, "x")).append(",").append(fmt(p, "y")).append(",").append(fmt(p, "z"))
                        .append(") yaw=").append(fmt(p, "yaw"));
            }
        }
        if (snap.has("ui")) {
            JsonObject u = snap.getAsJsonObject("ui");
            JsonArray els = u.has("elements") ? u.getAsJsonArray("elements") : new JsonArray();
            sb.append(" screen=").append(AiProtocol.str(u, "screen", "?"))
                    .append(" elements=").append(els.size());
        }
        return sb.toString();
    }

    private static String fmt(JsonObject o, String k) {
        return o.has(k) ? String.format("%.1f", o.get(k).getAsDouble()) : "?";
    }

    private static void send(JsonObject msg) throws Exception {
        byte[] payload = msg.toString().getBytes(StandardCharsets.UTF_8);
        byte[] mask = new byte[4];
        RNG.nextBytes(mask);
        OutputStream out = wsOut;
        out.write(0x81);
        if (payload.length < 126) {
            out.write(0x80 | payload.length);
        } else if (payload.length <= 65535) {
            out.write(0x80 | 126);
            out.write((payload.length >> 8) & 0xFF);
            out.write(payload.length & 0xFF);
        } else {
            out.write(0x80 | 127);
            for (int i = 7; i >= 0; i--) {
                out.write((payload.length >> (i * 8)) & 0xFF);
            }
        }
        out.write(mask);
        for (int i = 0; i < payload.length; i++) {
            out.write(payload[i] ^ mask[i & 3]);
        }
        out.flush();
    }

    private static String readText(InputStream in) throws Exception {
        try {
            return readFrame(in);
        } catch (java.net.SocketTimeoutException e) {
            return null;
        }
    }

    private static String readFrame(InputStream in) throws Exception {
        int first = in.read();
        if (first < 0) {
            running = false;
            return null;
        }
        int opcode = first & 0x0F;
        int second = in.read();
        if (second < 0) {
            running = false;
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
        if (opcode == 0x8 || len > 8 * 1024 * 1024) {
            running = false;
            return null;
        }
        byte[] payload = in.readNBytes((int) len);
        return opcode == 0x1 ? new String(payload, StandardCharsets.UTF_8) : null;
    }

    private static String httpPost(String body) throws Exception {
        try (Socket s = new Socket("127.0.0.1", PORT)) {
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            String req = "POST /pair HTTP/1.1\r\nHost: 127.0.0.1:" + PORT
                    + "\r\nContent-Length: " + bytes.length + "\r\nConnection: close\r\n\r\n";
            s.getOutputStream().write(req.getBytes(StandardCharsets.US_ASCII));
            s.getOutputStream().write(bytes);
            s.getOutputStream().flush();
            return new String(s.getInputStream().readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private static String extractBody(String raw) {
        int idx = raw.indexOf("\r\n\r\n");
        return idx >= 0 ? raw.substring(idx + 4) : raw;
    }

    private static String readHeaders(InputStream in) throws Exception {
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
}
