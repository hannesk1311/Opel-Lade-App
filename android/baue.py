"""Baut ladestopp.apk ohne Gradle. Aufruf: python android/baue.py [Werkzeugordner]"""

import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HIER = Path(__file__).resolve().parent
WERKZEUGE = Path(sys.argv[1] if len(sys.argv) > 1 else r"D:\android-werkzeuge")
JAVA = next(WERKZEUGE.glob("jdk/jdk-*")) / "bin"
BT = next(WERKZEUGE.glob("build-tools/android-*"))
PLATTFORM = next(WERKZEUGE.glob("platform/android-*")) / "android.jar"
SCHLUESSEL, PASSWORT = HIER / "schluessel.p12", HIER / "schluessel-passwort.txt"


def rufe(*befehl):
    subprocess.run([str(b) for b in befehl], check=True)


def main():
    if not SCHLUESSEL.exists():
        # Nur mit demselben Schlüssel nimmt das Handy spätere Versionen als Update an.
        PASSWORT.write_text(secrets.token_urlsafe(24), encoding="ascii")
        rufe(JAVA / "keytool", "-genkeypair", "-keystore", SCHLUESSEL, "-storetype", "PKCS12",
             "-storepass:file", PASSWORT, "-alias", "ladestopp", "-keyalg", "RSA", "-keysize", "2048",
             "-validity", "10000", "-dname", "CN=Ladestopp")
    with tempfile.TemporaryDirectory() as ordner:
        t = Path(ordner)
        rufe(BT / "aapt2", "compile", "--dir", HIER / "res", "-o", t / "res.zip")
        rufe(BT / "aapt2", "link", "-I", PLATTFORM, "--manifest", HIER / "AndroidManifest.xml",
             "--java", t / "gen", "-o", t / "roh.apk", t / "res.zip")
        quellen = [*(HIER / "src").rglob("*.java"), *(t / "gen").rglob("*.java")]
        rufe(JAVA / "javac", "-encoding", "UTF-8", "--release", "11", "-Xlint:-options", "-cp", PLATTFORM,
             "-d", t / "klassen", *quellen)
        rufe(JAVA / "java", "-cp", BT / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release",
             "--min-api", "29", "--lib", PLATTFORM, "--output", t, *(t / "klassen").rglob("*.class"))
        with zipfile.ZipFile(t / "roh.apk", "a", zipfile.ZIP_DEFLATED) as apk:
            apk.write(t / "classes.dex", "classes.dex")
        rufe(BT / "zipalign", "-f", "4", t / "roh.apk", t / "fertig.apk")
        rufe(JAVA / "java", "-jar", BT / "lib" / "apksigner.jar", "sign", "--ks", SCHLUESSEL,
             "--ks-pass", f"file:{PASSWORT}", t / "fertig.apk")
        rufe(JAVA / "java", "-jar", BT / "lib" / "apksigner.jar", "verify", "--verbose", t / "fertig.apk")
        shutil.copyfile(t / "fertig.apk", HIER / "ladestopp.apk")
    print("Fertig:", HIER / "ladestopp.apk")


if __name__ == "__main__":
    main()
