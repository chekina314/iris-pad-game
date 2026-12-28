"""Controle avant compilation d'un projet PadLink Android (ZIP decompresse).
Usage : python3 preflight.py <dossier_projet> [--fix]
 - affiche ERREUR (bloquant), AVERT. (a surveiller), OK
 - --fix : applique les correctifs automatiques connus
Code de sortie : 1 s'il y a au moins une ERREUR.
"""
import pathlib
import re
import subprocess
import sys

root = pathlib.Path(sys.argv[1])
fix = "--fix" in sys.argv
errors, warns = [], []


def err(m): errors.append(m); print("ERREUR :", m)
def warn(m): warns.append(m); print("AVERT. :", m)
def ok(m): print("OK     :", m)


def read(p):
    return p.read_text(encoding="utf-8", errors="ignore")


# ---- structure Gradle ----
gradlew = next((p for p in root.rglob("gradlew") if "node_modules" not in str(p)), None)
if not gradlew:
    err("gradlew introuvable : ce n'est pas un projet Android exporte correctement")
    sys.exit(1)
proj = gradlew.parent
ok(f"projet Gradle dans {proj}")
for name in ("settings.gradle.kts", "settings.gradle"):
    if (proj / name).exists():
        break
else:
    err("settings.gradle(.kts) introuvable")
app_gradle = next((proj / "app" / n for n in ("build.gradle.kts", "build.gradle") if (proj / "app" / n).exists()), None)
if not app_gradle:
    err("app/build.gradle(.kts) introuvable")
    sys.exit(1)
g = read(app_gradle)

# ---- signature debug ----
if "debug.keystore" in g:
    ok("debug.keystore attendu a la racine : sera cree automatiquement par la compilation")
if "KEYSTORE_PATH" in g:
    ok("signature release liee a des variables : ignoree (on compile en debug)")

# ---- Firebase / Google ----
if "google.services" in g or "google-services" in g:
    if not list(proj.rglob("google-services.json")):
        warn("plugin Google Services present mais google-services.json absent : connexion Google/cloud impossible")
else:
    ok("pas de Firebase ni de connexion Google")

# ---- manifeste ----
mans = [m for m in proj.rglob("AndroidManifest.xml") if "/build/" not in str(m)]
man = read(mans[0]) if mans else ""
if not man:
    err("AndroidManifest.xml introuvable")
else:
    if "android.permission.INTERNET" not in man:
        err("permission INTERNET absente du manifeste : aucune connexion reseau ne marchera")
    else:
        ok("permission INTERNET presente")
    uses_bt = "bluetooth" in "".join(read(p).lower() for p in proj.rglob("*.kt"))
    if uses_bt and "BLUETOOTH_CONNECT" not in man:
        warn("Bluetooth utilise mais BLUETOOTH_CONNECT absente (Android 12+ : le Bluetooth echouera)")
    if "ACCESS_NETWORK_STATE" not in man:
        warn("ACCESS_NETWORK_STATE absente (detection du reseau Wi-Fi limitee)")

# ---- code Kotlin ----
kts = [p for p in proj.rglob("*.kt") if "/build/" not in str(p)]
ok(f"{len(kts)} fichiers Kotlin")
allkt = {p: read(p) for p in kts}

# Bluetooth recoit 127.0.0.1 ?
tm = next((p for p in kts if p.name == "TransportManager.kt"), None)
if tm:
    t = allkt[tm]
    if "checkBluetoothAddress" not in t and "getRemoteDevice" in t:
        warn("adresse Bluetooth non validee avant getRemoteDevice (erreur '127.0.0.1 is not a valid Bluetooth address')")
    if "sendMouseMove" in t:
        if "mouseFlushJob" in t:
            ok("mouvements de souris deja regroupes")
        elif fix and (pathlib.Path(__file__).parent / "patch_latency.py").exists():
            r = subprocess.run([sys.executable, str(pathlib.Path(__file__).parent / "patch_latency.py"), str(proj)],
                               capture_output=True, text=True)
            (ok if r.returncode == 0 else warn)("correctif de latence souris : " + (r.stdout.strip() or r.stderr.strip()))
        else:
            warn("un paquet par mouvement de souris (latence elevee) : lancer avec --fix")

# ---- file d'envoi limitee : risque de touche bloquee ----
for p, t in list(allkt.items()):
    m = re.search(r"Channel<(\w+)>\(\s*capacity\s*=\s*\d+\s*\)", t)
    if m:
        if fix:
            p.write_text(re.sub(r"Channel<(\w+)>\(\s*capacity\s*=\s*\d+\s*\)", r"Channel<\1>(Channel.UNLIMITED)", t), encoding="utf-8")
            ok(f"file d'envoi limitee remplacee par une file illimitee dans {p.name} (plus de touche bloquee)")
        else:
            warn(f"file d'envoi limitee dans {p.name} : un 'touche relachee' peut etre perdu (lancer avec --fix)")

# ---- recherche automatique : ports ecoutes par le recepteur ----
RX_DISCOVERY = {4242, 8765, 5000, 9000}
for p, t in allkt.items():
    m = re.search(r"DEFAULT_DISCOVERY_PORTS\s*=\s*listOf\(([^)]*)\)", t)
    if m:
        ports = {int(x) for x in re.findall(r"\d+", m.group(1))}
        miss = ports - RX_DISCOVERY
        (warn if miss else ok)(f"ports de recherche automatique {sorted(ports)}" + (f" : non couverts par le recepteur : {sorted(miss)}" if miss else " : tous ecoutes par le recepteur"))

# ---- compatibilite protocole avec le recepteur PC ----
RX_TYPES = {"state", "mouse_move", "mouse_scroll", "key", "hello", "ping", "discover"}
sent = set()
for t in allkt.values():
    sent |= set(re.findall(r'\\"type\\":\\"([a-z_]+)\\"', t))
    sent |= set(re.findall(r'"type":"([a-z_]+)"', t))
    sent |= set(re.findall(r'put\("type",\s*"([a-z_]+)"\)', t))
unknown = sent - RX_TYPES - {"pong"}
if unknown:
    warn("messages envoyes que le recepteur PC ne comprend pas : " + ", ".join(sorted(unknown)))
elif sent:
    ok("tous les types de messages sont compris par le recepteur PC : " + ", ".join(sorted(sent)))
else:
    warn("aucun message reseau detecte dans le code")
codes = set()
for t in allkt.values():
    codes |= set(re.findall(r'"((?:GP|KEY|MOUSE)_[A-Z0-9_]+)"', t))
gp_ok = {"GP_A", "GP_B", "GP_X", "GP_Y", "GP_LB", "GP_RB", "GP_LT", "GP_RT", "GP_L3", "GP_R3",
         "GP_START", "GP_SELECT", "GP_HOME", "GP_UP", "GP_DOWN", "GP_LEFT", "GP_RIGHT", "GP_DPAD",
         "GP_LS", "GP_RS", "GP_CAPTURE", "GP_MUTE", "GP_TOUCHPAD"}
bad = sorted(c for c in codes if c.startswith("GP_") and c not in gp_ok)
if bad:
    warn("codes de boutons inconnus du recepteur : " + ", ".join(bad))
else:
    ok(f"{len(codes)} codes de boutons, tous compatibles")

# ---- valeurs par defaut IP/port (demande : saisie par l'utilisateur) ----
for p, t in allkt.items():
    if re.search(r'(host|ip|address)\w*\s*[:=]\s*"192\.168\.\d+\.\d+"', t, re.I):
        warn(f"adresse IP par defaut codee en dur dans {p.name}")

print(f"\nRESULTAT : {len(errors)} erreur(s), {len(warns)} avertissement(s)")
sys.exit(1 if errors else 0)
