package de.ladestopp;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.widget.RemoteViews;

/** Startbildschirm-Widget: Ladestand, Zustand und Alter der Daten. Tippen öffnet die App. */
public class LadeWidget extends AppWidgetProvider {
    private static final String NEU_LADEN = "de.ladestopp.NEU_LADEN";

    static boolean vorhanden(Context c) {
        return AppWidgetManager.getInstance(c)
                .getAppWidgetIds(new ComponentName(c, LadeWidget.class)).length > 0;
    }

    @Override
    public void onReceive(Context c, Intent i) {
        super.onReceive(c, i);
        if (NEU_LADEN.equals(i.getAction())) AbrufDienst.jetzt(c);
    }

    @Override
    public void onUpdate(Context c, AppWidgetManager m, int[] ids) {
        zeichne(c);
        AbrufDienst.regelmaessig(c);
        AbrufDienst.jetzt(c);
    }

    @Override
    public void onDisabled(Context c) {
        AbrufDienst.beende(c);
    }

    static void zeichne(Context c) {
        SharedPreferences s = Adresse.speicher(c);
        RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.widget);
        int level = s.getInt("level", -1);
        v.setTextViewText(R.id.level, level < 0 ? "–" : level + " %");
        v.setProgressBar(R.id.balken, 100, Math.max(level, 0), false);
        if (Adresse.host(c) == null) {
            v.setTextViewText(R.id.zeile, "Zum Einrichten tippen");
            v.setTextViewText(R.id.stand, "");
        } else {
            String stand = s.getString("stand", "");
            boolean da = s.getBoolean("erreichbar", true);
            v.setTextViewText(R.id.zeile, s.getString("zeile", "Noch kein Status"));
            v.setTextViewText(R.id.stand, da ? stand : (stand + "  PC nicht erreichbar").trim());
        }
        v.setOnClickPendingIntent(R.id.widget, PendingIntent.getActivity(c, 0,
                new Intent(c, HauptActivity.class), PendingIntent.FLAG_IMMUTABLE));
        v.setOnClickPendingIntent(R.id.neu, PendingIntent.getBroadcast(c, 1,
                new Intent(c, LadeWidget.class).setAction(NEU_LADEN), PendingIntent.FLAG_IMMUTABLE));
        AppWidgetManager.getInstance(c).updateAppWidget(new ComponentName(c, LadeWidget.class), v);
    }
}
