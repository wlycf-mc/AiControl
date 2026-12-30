package com.wlycf.aicontrol.runtime;

import java.util.Locale;

/** Blocks client shutdown and account/payment surfaces (design spec section 1). */
public final class ForbiddenGuard {
    private static final String[] FORBIDDEN_LABELS = {
            "exit game", "quit game", "quit", "save and quit",
            "退出游戏", "保存并退出", "断开连接",
            "microsoft", "sign in", "log in", "account", "purchase", "buy minecraft",
            "微软账户", "登录", "账号", "购买", "充值", "支付"
    };

    private ForbiddenGuard() {
    }

    public static boolean isForbiddenAction(String action) {
        if (action == null) {
            return false;
        }
        String a = action.toLowerCase(Locale.ROOT);
        return a.equals("close_client") || a.equals("quit") || a.equals("exit")
                || a.equals("shutdown") || a.equals("disconnect_and_quit");
    }

    public static boolean isForbiddenLabel(String text) {
        if (text == null || text.isBlank()) {
            return false;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        for (String keyword : FORBIDDEN_LABELS) {
            if (lower.contains(keyword)) {
                return true;
            }
        }
        return false;
    }

    public static boolean isForbiddenChat(String text) {
        if (text == null) {
            return false;
        }
        String lower = text.toLowerCase(Locale.ROOT);
        return lower.contains("/stop") || lower.contains("/reload") || lower.contains("/op ")
                || lower.contains("/deop ") || lower.contains("/ban ");
    }
}
