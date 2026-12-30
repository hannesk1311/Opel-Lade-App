package de.ladestopp;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.TextView;
import android.widget.Toast;

/** Zeigt die Oberfläche vom PC. Ist er nicht erreichbar, erscheint stattdessen die Einrichtung. */
public class HauptActivity extends Activity {
    private WebView web;
    private View einrichtung;
    private boolean fehlgeschlagen;

    @Override
    protected void onCreate(Bundle zustand) {
        super.onCreate(zustand);
        setContentView(R.layout.haupt);
        web = findViewById(R.id.web);
        einrichtung = findViewById(R.id.einrichtung);

        // Ab Android 15 reicht der Inhalt sonst unter Statusleiste und Tastatur.
        findViewById(R.id.wurzel).setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets r = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(r.left, r.top, r.right, r.bottom);
                return WindowInsets.CONSUMED;
            }
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets.consumeSystemWindowInsets();
        });

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setUserAgentString(s.getUserAgentString() + " Ladestopp/1.3"); // Die Seite prüft, was die App kann.
        // Tabellen des Fahrtenbuchs speichert der Browser, er ist im selben Tailscale-Netz.
        web.setDownloadListener((url, agent, disposition, typ, laenge) -> oeffneAussen(Uri.parse(url)));
        web.setBackgroundColor(getColor(R.color.grund));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri ziel = r.getUrl(); // Nur die eigene Seite, nichts anderes in dieser Ansicht öffnen.
                if ("https".equals(ziel.getScheme()) && String.valueOf(ziel.getHost()).equals(host())) return false;
                if ("geo".equals(ziel.getScheme())) oeffneAussen(ziel);
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) zeigeFehler();
            }

            @Override
            public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse a) {
                if (r.isForMainFrame()) zeigeFehler();
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                if (!fehlgeschlagen) einrichtung.setVisibility(View.GONE);
            }
        });

        findViewById(R.id.verbinden).setOnClickListener(v -> verbinde());
        if (host() == null) {
            zeigeEinrichtung("Mit deinem PC verbinden",
                    "Gib die Adresse ein, die auf dem PC der Befehl „tailscale serve status“ zeigt. "
                            + "Tailscale muss auf diesem Handy eingeschaltet sein.");
        } else {
            lade();
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        AbrufDienst.jetzt(this);
    }

    @Override
    protected void onPause() {
        web.onPause(); // Im Hintergrund nicht weiter abfragen.
        super.onPause();
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        if (fehlgeschlagen) lade();
    }

    /** Schließt erst einen offenen Dialog, geht dann zur Startseite und beendet erst danach die App. */
    @Override
    public void onBackPressed() {
        if (fehlgeschlagen || einrichtung.getVisibility() == View.VISIBLE) {
            super.onBackPressed();
            return;
        }
        web.evaluateJavascript("typeof zurueck === 'function' && zurueck()", erledigt -> {
            if (!"true".equals(erledigt)) finish();
        });
    }

    private void oeffneAussen(Uri ziel) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, ziel));
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "Dafür ist keine App installiert.", Toast.LENGTH_LONG).show();
        }
    }

    private String host() {
        return Adresse.host(this);
    }

    private void lade() {
        fehlgeschlagen = false;
        web.loadUrl("https://" + host() + "/");
    }

    private void verbinde() {
        EditText feld = findViewById(R.id.adresse);
        String host = Adresse.lies(feld.getText().toString());
        if (host == null) {
            feld.setError("Die Adresse muss auf .ts.net enden.");
            return;
        }
        Adresse.speicher(this).edit().putString("host", host).apply();
        zeigeEinrichtung("Verbindung wird aufgebaut", "Das kann beim ersten Mal ein paar Sekunden dauern.");
        AbrufDienst.jetzt(this);
        lade();
    }

    private void zeigeFehler() {
        fehlgeschlagen = true;
        zeigeEinrichtung("PC nicht erreichbar",
                "Prüfe, ob der PC läuft, Ladestopp dort gestartet ist und Tailscale auf dem Handy "
                        + "eingeschaltet ist. Dann tippe auf „Verbinden“.");
    }

    private void zeigeEinrichtung(String titel, String text) {
        ((TextView) findViewById(R.id.titel)).setText(titel);
        ((TextView) findViewById(R.id.erklaerung)).setText(text);
        EditText feld = findViewById(R.id.adresse);
        if (host() != null) feld.setText(host());
        einrichtung.setVisibility(View.VISIBLE);
    }
}
