package de.ladestopp;

import android.content.Context;
import android.content.SharedPreferences;

/** Adresse des PCs im Tailscale-Netz und die zuletzt geladenen Werte für das Widget. */
final class Adresse {
    private Adresse() {}

    static SharedPreferences speicher(Context c) {
        return c.getSharedPreferences("ladestopp", Context.MODE_PRIVATE);
    }

    /** Rechnername ohne https:// oder null, wenn noch nichts eingerichtet ist. */
    static String host(Context c) {
        return speicher(c).getString("host", null);
    }

    /** Macht aus einer Eingabe den Rechnernamen. null: keine gültige Tailscale-Adresse. */
    static String lies(String eingabe) {
        String host = eingabe.trim().toLowerCase(java.util.Locale.ROOT)
                .replaceFirst("^https?://", "").replaceFirst("[/:?#].*$", "");
        return host.matches("([a-z0-9-]+\\.)+ts\\.net") ? host : null;
    }
}
