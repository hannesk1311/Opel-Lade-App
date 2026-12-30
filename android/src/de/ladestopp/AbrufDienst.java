package de.ladestopp;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.SharedPreferences;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import org.json.JSONException;
import org.json.JSONObject;

/** Holt den Status vom PC für das Widget. Der PC fragt das Auto dadurch nicht öfter ab. */
public class AbrufDienst extends JobService {
    private static final int EINMAL = 1, REGELMAESSIG = 2;
    private static final long VIERTELSTUNDE = 15 * 60 * 1000L; // kürzer erlaubt Android nicht

    static void jetzt(Context c) {
        if (Adresse.host(c) == null || !LadeWidget.vorhanden(c)) return;
        c.getSystemService(JobScheduler.class).schedule(
                new JobInfo.Builder(EINMAL, new ComponentName(c, AbrufDienst.class))
                        .setOverrideDeadline(0).build());
    }

    static void regelmaessig(Context c) {
        JobScheduler js = c.getSystemService(JobScheduler.class);
        if (js.getPendingJob(REGELMAESSIG) != null) return;
        js.schedule(new JobInfo.Builder(REGELMAESSIG, new ComponentName(c, AbrufDienst.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(VIERTELSTUNDE).build());
    }

    static void beende(Context c) {
        c.getSystemService(JobScheduler.class).cancel(REGELMAESSIG);
    }

    @Override
    public boolean onStartJob(JobParameters p) {
        new Thread(() -> {
            hole();
            LadeWidget.zeichne(this);
            jobFinished(p, false);
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters p) {
        return false;
    }

    private void hole() {
        String host = Adresse.host(this);
        if (host == null) return;
        SharedPreferences.Editor e = Adresse.speicher(this).edit();
        try {
            JSONObject s = new JSONObject(lies("https://" + host + "/api/status"));
            e.putBoolean("erreichbar", true);
            e.putInt("level", s.isNull("ladestand") ? -1 : (int) Math.round(s.getDouble("ladestand")));
            e.putString("zeile", zeile(s));
            e.putString("stand", s.isNull("alter_min") ? "" : "Stand " + new SimpleDateFormat("HH:mm", Locale.GERMANY)
                    .format(new Date(System.currentTimeMillis() - s.getLong("alter_min") * 60000)));
        } catch (IOException | JSONException f) {
            e.putBoolean("erreichbar", false); // Die alten Werte bleiben mit ihrer Uhrzeit stehen.
        }
        e.apply();
    }

    private static String zeile(JSONObject s) throws JSONException {
        JSONObject klima = s.optJSONObject("klima"), auto = s.optJSONObject("auto");
        if (klima != null && "an".equals(klima.optString("zustand"))) return "Wird klimatisiert";
        if (auto != null && auto.optBoolean("faehrt")) return "Unterwegs";
        if (!s.isNull("laedt_ab")) return "Lädt ab " + s.optString("laedt_ab");
        switch (s.optString("ladezustand")) {
            case "InProgress":
                if (s.optBoolean("stopp_wird_geprueft")) return "Wird gestoppt";
                String text = "Lädt bis " + s.getInt("limit") + " %";
                return s.isNull("fertig") ? text : text + ", etwa " + s.getString("fertig");
            case "Stopped": return "Laden gestoppt";
            case "Finished": return "Laden beendet";
            case "Failure": return "Ladefehler";
            case "Disconnected": return "Nicht angesteckt";
            default: return "Noch kein Status";
        }
    }

    private static String lies(String url) throws IOException {
        HttpURLConnection v = (HttpURLConnection) new URL(url).openConnection();
        v.setConnectTimeout(10000);
        v.setReadTimeout(10000);
        v.setInstanceFollowRedirects(false);
        try {
            if (v.getResponseCode() != 200) throw new IOException("HTTP " + v.getResponseCode());
            try (InputStream in = v.getInputStream()) {
                ByteArrayOutputStream aus = new ByteArrayOutputStream();
                byte[] puffer = new byte[8192];
                for (int n; (n = in.read(puffer)) > 0; ) aus.write(puffer, 0, n);
                return aus.toString("UTF-8");
            }
        } finally {
            v.disconnect();
        }
    }
}
