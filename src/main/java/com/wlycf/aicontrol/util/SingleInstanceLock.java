package com.wlycf.aicontrol.util;

import java.io.Closeable;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.nio.channels.ClosedChannelException;

/**
 * Enforces the single-instance rule by holding the bridge port exclusively.
 * No native APIs, no foreground windows, no filesystem lockfiles.
 */
public final class SingleInstanceLock implements Closeable {
    private final ServerSocket socket;

    private SingleInstanceLock(ServerSocket socket) {
        this.socket = socket;
    }

    public static SingleInstanceLock acquire(int port) throws Exception {
        ServerSocket server = new ServerSocket();
        server.setReuseAddress(false);
        server.bind(new java.net.InetSocketAddress(InetAddress.getByName("127.0.0.1"), port), 1);
        return new SingleInstanceLock(server);
    }

    public ServerSocket socket() {
        return socket;
    }

    public boolean isHeld() {
        return socket != null && !socket.isClosed();
    }

    @Override
    public void close() {
        try {
            socket.close();
        } catch (Exception ignored) {
        }
    }
}
