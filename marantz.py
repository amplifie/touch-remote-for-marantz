"""Gemeinsamer Baustein: spricht mit dem Marantz SR7010.

Befehle gehen per HTTP raus (formiPhoneAppDirect = gleiche Befehle wie Telnet).
Den Grundzustand liefert eine XML-Seite des Receivers; Audyssey- und
Kanalpegel-Werte gibt es nur über Telnet (Port 23) – dort wird kurz
verbunden, abgefragt und wieder getrennt.
"""
import html
import os

import i18n
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

RECEIVER = ""   # wird automatisch im Heimnetz gesucht und in ~/.config/marantz/receiver gemerkt
MARANTZ_MAC_PREFIX = "00:06:78"   # Hersteller-Kennung (D&M Holdings = Marantz/Denon)
SAVE_FILE = os.path.expanduser("~/.config/marantz/receiver")
SEARCH_PAUSE = 20  # höchstens alle 20 s neu suchen
MAX_VOL = 90  # Obergrenze Hauptlautstärke (Anzeige-Skala 0–98)
LOUD = 80     # ab hier "sehr laut": sanfter Stopp + Hinweis

# Pegel-Skala des Receivers: 50 = 0 dB, 38 = −12 dB, 62 = +12 dB
LEVEL_MIN, LEVEL_MAX = 38.0, 62.0

CHANNELS = [  # (Code, Anzeigename)
    ("FL", "Front links"), ("FR", "Front rechts"), ("C", "Center"),
    ("SW", "Subwoofer"), ("SL", "Surround links"), ("SR", "Surround rechts"),
    ("FHL", "Höhe vorne links"), ("FHR", "Höhe vorne rechts"),
    ("RHL", "Höhe hinten links"), ("RHR", "Höhe hinten rechts"),
]

INPUTS = [("SITV", "TV Audio"), ("SIGAME", "Game"), ("SISERVER", "Mediaserver")]

MODES = [("MSAUTO", "Auto", "auto"), ("MSSTEREO", "Stereo", "stereo"),
         ("MSDIRECT", "Direct", "direct"), ("MSPURE DIRECT", "Pure Direct", "pure"),
         ("MSDOLBY DIGITAL", "Dolby", "dolby"), ("MSDOLBY SURROUND", "Dolby Surround / Atmos", "ds"),
         ("MSDTS SURROUND", "DTS", "dts"), ("MSNEURAL:X", "Neural:X", "neuralx"),
         ("MSAUDYSSEY DSX", "A-DSX", "dsx"), ("MSMCH STEREO", "Multi Ch Stereo", "mch"),
         ("MSVIRTUAL", "Virtual", "virtual")]
# Sound-Mode-Tasten wie auf der Original-Fernbedienung (schalten innerhalb der Gruppe weiter)
MODE_GROUPS = [("MSMOVIE", "Film"), ("MSMUSIC", "Musik"), ("MSGAME", "Spiel"), ("MSPURE DIRECT", "Pure")]

# Szenen: Liste von (Befehl, Wartezeit danach in Sekunden)
SCENES = {
    "film": [("ZMON", 0), ("SITV", 1.5), ("MSDOLBY DIGITAL", 1.0), ("MV55", 0)],
    "musik": [("ZMON", 0), ("SISERVER", 1.5), ("MSDIRECT", 1.0), ("MV40", 0)],
    "aus": [("ZMOFF", 0)],
}

_CH = "|".join(c for c, _ in CHANNELS)
_LEVEL = r"((3[89]|[45]\d|6[01])[05]?|620?)"   # Pegel 38…62 (= −12…+12 dB), auch halbe Schritte
ALLOWED = re.compile(
    r"^(ZMON|ZMOFF|PWON|MUON|MUOFF|MVDOWN|MV\d{2,3}|"
    r"SI(TV|GAME|SERVER|BD|DVD|BT|IRADIO|USB/IPOD|SAT/CBL|MPLAY|AUX1|AUX2|CD|PHONO|TUNER|FAVORITES|NET)|"
    r"MS(STEREO|AUTO|DIRECT|PURE DIRECT|DOLBY DIGITAL|DOLBY SURROUND|DOLBY ATMOS|DTS SURROUND|"
    r"NEURAL:X|AUDYSSEY DSX|VIRTUAL|MCH STEREO|MOVIE|MUSIC|GAME)|"
    r"PSMULTEQ:(AUDYSSEY|BYP\.LR|FLAT|OFF)|PSDYNEQ (ON|OFF)|PSREFLEV (0|5|10|15)|"
    r"PSDYNVOL (OFF|LIT|MED|HEV)|PSCINEMA EQ\.(ON|OFF)|"
    r"PSSWL (ON|OFF|DOWN|" + _LEVEL + r")|"
    r"PSTONE CTRL (ON|OFF)|PSBAS (UP|DOWN|4[4-9]|5[0-6])|PSTRE (UP|DOWN|4[4-9]|5[0-6])|PSGEQ (ON|OFF)|"
    r"CV(" + _CH + r") (DOWN|" + _LEVEL + r")|"
    r"NS9[0-4A-EXY]|"
    r"MNMEN (ON|OFF)|MNCUP|MNCDN|MNCLT|MNCRT|MNENT|MNRTN|MNOPT|MNINF)\Z",  # Setup-Menü am TV
    re.ASCII)  # \Z: kein Zeilenumbruch am Ende; ASCII: \d meint nur 0–9. Kein „UP“ ohne Zielwert (ginge über die Grenzen)

_status_lock = threading.Lock()
_telnet_lock = threading.Lock()
_cache = {"t": 0.0, "data": None}
_search_lock = threading.Lock()
_last_search = 0.0

try:  # zuletzt gefundene Adresse merken
    with open(SAVE_FILE) as f:
        _saved = f.read().strip()
    if re.match(r"^\d+\.\d+\.\d+\.\d+$", _saved):
        RECEIVER = _saved
except OSError:
    pass


MAX_REPLY = 2 * 1024 * 1024   # größere Antworten aus dem Netz werden abgewiesen (Speicher schonen)


def read_limited(resp, limit: int = MAX_REPLY) -> bytes:
    """Antwort lesen, aber höchstens limit Bytes (OSError, wenn sie größer ist)."""
    data = resp.read(limit + 1)
    if len(data) > limit:
        raise OSError("Antwort aus dem Netz ist zu groß")
    return data


# ---------- Receiver im Netz finden ----------
def _is_marantz(ip: str) -> bool:
    try:
        raw = read_limited(urllib.request.urlopen(
            f"http://{ip}/goform/formMainZone_MainZoneXml.xml", timeout=2))
        return b"MARANTZ" in raw.upper()
    except Exception:  # noqa: BLE001
        return False


def _ssdp_candidates() -> list:
    """Geräte im Netz fragen, wer UPnP spricht (der Receiver antwortet darauf)."""
    found = []
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(0.5)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
               'MAN: "ssdp:discover"\r\nMX: 2\r\nST: upnp:rootdevice\r\n\r\n').encode()
        for _ in range(2):
            s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + 3
        while time.time() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            if addr[0] in found:
                continue
            # Marantz/Denon-Geräte zuerst prüfen
            if b"KnOS" in data or b"marantz" in data.lower():
                found.insert(0, addr[0])
            else:
                found.append(addr[0])
    finally:
        s.close()
    return found


def _arp_candidates() -> list:
    """Geräte mit Marantz-Hersteller-Kennung aus der Nachbarschaftstabelle."""
    out = []
    try:
        with open("/proc/net/arp") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[3].lower().startswith(MARANTZ_MAC_PREFIX):
                    out.append(parts[0])
    except OSError:
        pass
    return out


def find_receiver() -> bool:
    """Receiver neu suchen. True, wenn er (evtl. unter neuer Adresse) gefunden wurde."""
    global RECEIVER, _last_search
    with _search_lock:
        if time.time() - _last_search < SEARCH_PAUSE:
            return False
        _last_search = time.time()
        candidates = _arp_candidates() + _ssdp_candidates()
        for ip in dict.fromkeys(candidates):  # Reihenfolge behalten, doppelte weg
            if _is_marantz(ip):
                if ip != RECEIVER:
                    RECEIVER = ip
                    try:
                        os.makedirs(os.path.dirname(SAVE_FILE), exist_ok=True)
                        with open(SAVE_FILE, "w") as f:
                            f.write(ip + "\n")
                    except OSError:
                        pass
                    return True
                return False  # gleiche Adresse – Receiver war nur kurz weg
        return False


def _ensure_receiver() -> None:
    if not RECEIVER:
        find_receiver()
        if not RECEIVER:
            raise OSError("Marantz-Receiver im Netz nicht gefunden")


def _get(path: str, timeout: float = 4) -> bytes:
    """HTTP-Abruf beim Receiver; ist er nicht erreichbar, wird er einmal gesucht."""
    _ensure_receiver()
    try:
        return read_limited(urllib.request.urlopen(f"http://{RECEIVER}{path}", timeout=timeout))
    except OSError:
        if find_receiver():
            return read_limited(urllib.request.urlopen(f"http://{RECEIVER}{path}", timeout=timeout))
        raise


# ---------- Hilfen für die Pegel-Skala ----------
def parse_level(s: str) -> float:
    """'50' → 50.0, '435' → 43.5"""
    return int(s) / 10 if len(s) == 3 else float(int(s))


def fmt_level(v: float) -> str:
    """50.0 → '50', 43.5 → '435'"""
    v = max(LEVEL_MIN, min(LEVEL_MAX, round(v * 2) / 2))
    return "%02d" % v if v == int(v) else "%03d" % round(v * 10)


def level_db(v: float) -> str:
    """Anzeige als dB-Text, z. B. 43.5 → '−6,5 dB'"""
    d = v - 50
    txt = ("%+.1f" % d).replace(".", i18n.DEC).replace("-", "−")
    return "0 dB" if d == 0 else txt.replace(i18n.DEC + "0", "") + " dB"


# ---------- Befehle ----------
def send(cmd: str) -> None:
    if not ALLOWED.match(cmd):
        raise ValueError("Befehl nicht erlaubt: " + cmd)
    if cmd.startswith("MV") and cmd[2:].isdigit():
        # drei Ziffern = halbe Schritte ("455" = 45,5); über dem Maximum wird gekappt
        value = int(cmd[2:]) / (10 if len(cmd) == 5 else 1)
        if value > MAX_VOL:
            cmd = "MV%02d" % MAX_VOL
    if cmd != "MSPURE DIRECT" and any(c == cmd for c, _, _k in MODES):
        set_mode(cmd)                    # Szenen/Profile: wie die Klangmodus-Tasten wählen
        return
    _send_raw(cmd)


def _send_raw(cmd: str) -> None:
    _get("/goform/formiPhoneAppDirect.xml?" + urllib.parse.quote(cmd))
    _cache["t"] = 0  # Status beim nächsten Abruf frisch holen
    if cmd in GROUP_BTNS:
        _cycle[cmd]["last"] = time.time()
        _cycle["group"] = cmd


# Upmix-Modi (Dolby Surround, Neural:X, Audyssey DSX) nimmt der SR7010 per Netzwerk nicht
# direkt an – nur über die Gruppentasten MOVIE/MUSIC/GAME, die im Kreis weiterschalten
# (die Marantz-App macht es genauso). Regeln (am Gerät gemessen):
# - Nach >5 s Pause zeigt der 1. Druck nur an; Drücke < ~4 s auseinander schalten je eins weiter.
# - Schnell hintereinander gedrückt, schaltet der Receiver erst ~2 s nach dem letzten Druck um,
#   direkt auf das Ziel – die Modi dazwischen werden nie aktiv. Der Status meldet sie auch nicht,
#   also werden die Schritte vorher ausgerechnet und das Ergebnis danach geprüft.
# - Jede Gruppe hat einen eigenen Zeiger (zuletzt über ihre Taste gewählter Modus); direkt
#   gewählte Modi (Stereo, Dolby, Multi Ch Stereo, Virtual) verschieben ihn nicht – deshalb
#   wählt set_mode in einer Gruppe alles im Kreis über die Taste, dann gilt Zeiger = Modus.
# - Reihenfolge (Dolby-5.1-Signal, in allen drei Gruppen gleich):
CYCLE_MODES = {"MSDOLBY SURROUND", "MSNEURAL:X", "MSAUDYSSEY DSX"}
GROUP_BTNS = ("MSMOVIE", "MSMUSIC", "MSGAME")
_DEFAULT_ORDER = ["mch", "virtual", "stereo", "dolby", "ds", "neuralx", "dsx"]
_cycle = {b: {"order": list(_DEFAULT_ORDER), "last": 0.0} for b in GROUP_BTNS}
FAST_GAP = 0.15          # s zwischen schnellen Drücken
SLOW_GAP = 1.5           # s beim langsamen Durchschalten (Notlösung, lernt die Reihenfolge)
SHOW_PAUSE = 5.5         # s ohne Druck: danach zeigt der 1. Druck nur an (gemessen: ab ~5 s)
STEP_WINDOW = 3.2        # s: so kurz nach einem Druck springt schon der 1. Druck weiter (bis ~4 s)


def _mode_now() -> str:
    _cache["t"] = 0
    return mode_key(status().get("surround", ""))


def _settle(want: str, secs: float = 3.5) -> str:
    """Warten, bis der Receiver nach den Drücken umgeschaltet hat (oder `want` meldet)."""
    end = time.time() + secs
    key = _mode_now()
    while time.time() < end and key != want:
        time.sleep(0.4)
        key = _mode_now()
    return key


def _press(btn: str, steps: int) -> None:
    """Gruppentaste so oft schnell drücken, dass es genau `steps` Schritte weitergeht."""
    idle = time.time() - _cycle[btn]["last"]
    if STEP_WINDOW <= idle < SHOW_PAUSE:
        time.sleep(SHOW_PAUSE - idle)    # unklarer Zeitraum: abwarten, dann gilt die Regel sicher
        idle = SHOW_PAUSE
    presses = steps if idle < STEP_WINDOW else steps + 1
    for i in range(presses):
        if i:
            time.sleep(FAST_GAP)
        _send_raw(btn)


def _cycle_fast(btn: str, want: str, key: str) -> str:
    """Bis zu zwei schnelle Sprünge; gibt den erreichten Modus zurück. Der Zeiger der Taste
    steht auf dem laufenden Modus, weil die App Modi im Kreis nur über die Taste wählt."""
    c = _cycle[btn]
    for _ in range(2):
        order = c["order"]
        if key == want or key not in order or want not in order:
            return key
        _press(btn, (order.index(want) - order.index(key)) % len(order))
        key = _settle(want)
    return key


def _cycle_slow(btn: str, want: str, key: str) -> str:
    """Notlösung: einzeln weiterschalten (hörbar) und dabei die Reihenfolge lernen."""
    c = _cycle[btn]
    seen = [key]
    time.sleep(max(0.0, SHOW_PAUSE - (time.time() - c["last"])))
    _send_raw(btn)                       # 1. Druck nach Pause zeigt nur an
    time.sleep(0.3)
    for _ in range(10):
        _send_raw(btn)
        time.sleep(SLOW_GAP)
        key = _mode_now()
        if key in seen:                  # Runde komplett → Reihenfolge merken
            if key == seen[0] and len(seen) > 2 and all(seen):
                c["order"] = seen
            break
        seen.append(key)
        if key == want:
            break
    return key


def _active_group() -> str:
    for _ in range(3):                   # Telnet erlaubt nur eine Verbindung → ggf. kurz warten
        group = sound_group(status().get("surround", ""))
        if group:
            return group
        time.sleep(0.7)
    return ""


# Schnelle Tastendrücke dürfen nicht durch eine gleichzeitige Telnet-Abfrage (speakers())
# gebremst werden: sonst liegen zwischen zwei Drücken >1 s, der Receiver schaltet jeden
# Zwischenmodus hörbar durch. Beides wartet deshalb aufeinander.
_mode_lock = threading.Lock()


def set_mode(cmd: str) -> bool:
    """Klangmodus wählen und prüfen, ob der Receiver ihn übernimmt. Bleibt in der aktiven
    Gruppe (Film/Musik/Spiel). False: beim aktuellen Signal nicht verfügbar (dann bleibt der
    vorige Modus)."""
    with _mode_lock:
        return _set_mode(cmd)


def press_group(btn: str) -> None:
    """Gruppentaste (Film/Musik/Spiel/Pure) einmal drücken – der Reihe nach mit set_mode()."""
    with _mode_lock:
        _send_raw(btn)


def _set_mode(cmd: str) -> bool:
    want = next((k for c, _, k in MODES if c == cmd), "")
    if not want:
        _send_raw(cmd)
        return True
    before = key = _mode_now()
    if key == want:
        return True
    group = _active_group()
    in_group = group in GROUP_BTNS
    if group in GROUP_BTNS:
        _cycle["group"] = group
    btn = group if in_group else (_cycle.get("group") or "MSMOVIE")
    # Direkt wählen: Modi außerhalb des Kreises (Direct, Pure, Auto, DTS) – und, wenn gerade
    # keine Gruppe aktiv ist (Pure), auch die direkt wählbaren Modi im Kreis (Stereo, Dolby …).
    # In einer Gruppe nie direkt: das würde den Zeiger der Gruppentaste verstellen.
    if cmd not in CYCLE_MODES and (want not in _cycle[btn]["order"] or not in_group):
        _send_raw(cmd)
        key = _settle(want, 3.0)
        if key == want or want not in _cycle[btn]["order"]:
            return key == want
    if key not in _cycle[btn]["order"] or group != btn:
        # z. B. aus Direct/Pure: 1. Druck wechselt nur in die Gruppe (auf deren letzten Modus)
        _send_raw(btn)
        end = time.time() + 2.8          # warten, bis der Receiver den neuen Modus meldet
        while time.time() < end:
            time.sleep(0.3)
            key = _mode_now()
            if key != before:
                break
    key = _cycle_fast(btn, want, key)
    if key != want:
        key = _cycle_slow(btn, want, key)
        if key != want:
            key = _cycle_fast(btn, want, key)    # mit neu gelernter Reihenfolge
    if key == want:
        return True
    back = next((c for c, _, k in MODES if k == before), None)
    if back and back not in CYCLE_MODES and _mode_now() != before:
        _send_raw(back)                  # nicht verfügbar: vorigen Modus wiederherstellen
    return False


def change_volume(delta: int) -> int:
    """Lautstärke ändern. Sanfter Stopp bei LOUD: über 80 nur, wenn man schon bei 80 ist."""
    cur = int(round(status()["volume"] or 0))
    new = max(0, min(MAX_VOL, cur + delta))
    if cur < LOUD < new:
        new = LOUD
    send("MV%02d" % new)
    return new


def run_scene(name: str) -> None:
    steps = SCENES[name]
    was_off = not status()["power"]
    for i, (cmd, wait) in enumerate(steps):
        send(cmd)
        if i == 0 and was_off and cmd == "ZMON":
            time.sleep(4)  # Receiver braucht nach dem Einschalten etwas
        time.sleep(wait)


# ---------- Mediaserver-Menü (Netzwerk-Quellen) ----------
# NS90 hoch · NS91 runter · NS92 zurück · NS93 rechts · NS94 Enter
# NS9X Seite vor · NS9Y Seite zurück · NS9A Play · NS9B Pause · NS9C Stop · NS9D Weiter · NS9E Zurück
def net_status() -> dict:
    """Was der Receiver gerade im Netzwerk-Menü anzeigt (Titel, 7 Zeilen, Cursor, Position)."""
    root = ET.fromstring(_get("/goform/formNetAudio_StatusXml.xml"))
    lines = [html.unescape((v.text or "").strip()) for v in root.findall("szLine/value")]
    flags = [(v.text or "0").strip() for v in root.findall("chFlag/value")]
    lines += [""] * (10 - len(lines))
    cursor = next((i for i in range(1, 8) if i < len(flags) and flags[i] == "8"), None)
    pos = re.search(r"\[\s*(\d+)\s*/\s*(\d+)\s*\]", lines[8])
    return {
        "title": lines[0],
        "items": lines[1:8],
        "cursor": cursor,                     # 1–7 oder None (z. B. Wiedergabe-Anzeige)
        "pos": int(pos.group(1)) if pos else None,
        "total": int(pos.group(2)) if pos else None,
        "extra": lines[8] if not pos else "",
    }


def net_select(row: int) -> None:
    """Zeile 1–7 antippen: Cursor dorthin bewegen und öffnen/abspielen."""
    st = net_status()
    cur = st["cursor"]
    if cur is None or not st["items"][row - 1]:
        return
    step = "NS91" if row > cur else "NS90"
    for _ in range(abs(row - cur)):
        send(step)
        time.sleep(0.25)
    time.sleep(0.2)
    send("NS94")
    # Wurde ein Titel gewählt, startet der Receiver manchmal nur pausiert.
    # Dann prüfen, ob die Zeit läuft – wenn nicht, Play senden.
    time.sleep(2.5)
    if net_status()["title"] == "Now Playing":
        a = now_playing().get("elapsed")
        time.sleep(1.5)
        b = now_playing().get("elapsed")
        if a is not None and a == b:
            send("NS9A")


# ---------- Grafik-EQ (über die Einstellungs-Webseite des Receivers) ----------
# Getestet 2026-11-26: Gruppe umschalten (Übernehmen = aus) ändert nichts, Übernehmen = "Set" setzt Werte.
GEQ_PAGE = "/SETUP/AUDIO/GRAPHICEQ"
GEQ_BANDS = ["63", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
GEQ_MIN, GEQ_MAX = -20.0, 6.0
_geq_lock = threading.Lock()


def _geq_page() -> dict:
    t = _get(GEQ_PAGE + "/d_audio.asp", timeout=8).decode("utf-8", "ignore")
    grp = re.search(r"name='listGEQAdjustEQ'(.*?)</select>", t, re.S | re.I).group(1)
    groups = re.findall(r"value='(\w+)'[^>]*>([^<]+)<", grp)
    sel = re.search(r"value='(\w+)' selected", grp).group(1)
    sp = re.search(r"name='listGEQSpSelection'.*?value='(\w+)' selected", t, re.S).group(1)
    on = re.search(r"name='radioGraphicEQ' value='(\w+)'[^>]*checked", t).group(1)
    vals = dict(re.findall(r"name='textGEQ(\w+)' value='([-0-9.]+)'", t))
    hidden = dict(re.findall(r"name='(set(?:PureDirectOn|SetupLock))' value='(\w+)'", t))
    return {"group": sel, "groups": groups, "sp": sp, "on": on == "ON",
            "vals": {b: float(vals[b]) for b in GEQ_BANDS}, "hidden": hidden}


def _geq_post(st: dict, group: str, vals: dict, apply: bool) -> None:
    form = {"setPureDirectOn": st["hidden"].get("setPureDirectOn", "OFF"),
            "setSetupLock": st["hidden"].get("setSetupLock", "OFF"),
            "radioGraphicEQ": "ON" if st["on"] else "OFF", "listGEQSpSelection": st["sp"],
            "listGEQAdjustEQ": group,
            **{f"textGEQ{b}": "%.1f" % max(GEQ_MIN, min(GEQ_MAX, round(vals[b] * 2) / 2))
               for b in GEQ_BANDS},
            "setAdjustEQ": "Set" if apply else "off", "setGEQCurveCopy": "off",
            "setGEQSetDefaults": "off"}
    data = urllib.parse.urlencode(form).encode()
    read_limited(urllib.request.urlopen(f"http://{RECEIVER}{GEQ_PAGE}/s_audio.asp", data=data,
                                        timeout=8))
    time.sleep(0.8)


def geq_read(group: str = None) -> dict:
    """Werte einer Lautsprecher-Gruppe lesen (FRO, CEN, SUR, FRH, RHE)."""
    if group and group not in GEQ_GROUPS:
        raise ValueError("Ungültige EQ-Gruppe")
    with _geq_lock:
        st = _geq_page()
        if group and group != st["group"]:
            _geq_post(st, group, st["vals"], apply=False)   # nur Auswahl umschalten
            st = _geq_page()
        st.pop("hidden", None)
        return st


GEQ_GROUPS = ("FRO", "CEN", "SUR", "FRH", "RHE")


def geq_set(group: str, vals: dict) -> dict:
    """9 Bänder einer Gruppe setzen (dB, −20…+6, 0,5er-Schritte)."""
    if group not in GEQ_GROUPS or set(vals) != set(GEQ_BANDS):
        raise ValueError("Ungültige EQ-Gruppe oder Bänder")
    with _geq_lock:
        st = _geq_page()
        if group != st["group"]:
            _geq_post(st, group, st["vals"], apply=False)
            st = _geq_page()
        _geq_post(st, group, vals, apply=True)
        st = _geq_page()
        st.pop("hidden", None)
        return st


# ---------- Alle Eingänge ----------
# Feste deutsche Namen für Quellen ohne eigenen Namen im Receiver
SOURCE_NAMES = {"TV": "TV Audio", "BD": "Blu-ray", "DVD": "DVD", "SAT/CBL": "CBL/SAT",
                "MPLAY": "Media Player", "GAME": "Game", "AUX1": "AUX1", "AUX2": "AUX2", "CD": "CD",
                "PHONO": "Phono", "TUNER": "Tuner", "BT": "Bluetooth", "USB/IPOD": "USB / iPod",
                "IRADIO": "Internetradio", "FAVORITES": "Favoriten", "SERVER": "Mediaserver"}
SOURCE_ORDER = ["TV", "BD", "DVD", "SAT/CBL", "MPLAY", "GAME", "SERVER", "IRADIO", "FAVORITES",
                "BT", "USB/IPOD", "TUNER", "CD", "PHONO", "AUX1", "AUX2"]
_sources = {"t": 0.0, "list": None}


def sources() -> list:
    """Alle benutzten Eingänge als [(Befehl, Name)] – Namen so, wie sie im Receiver heißen."""
    if _sources["list"] and time.time() - _sources["t"] < 600:
        return _sources["list"]
    raw = _telnet(["SSFUN ?", "SSSOD ?"], b"SSSODSERVER", wait=3)
    names, used = {}, set()
    for line in raw.split("\r"):
        line = line.strip()
        if line.startswith("SSFUN"):
            code, _, name = line[5:].partition(" ")
            if name.strip():
                names[code] = name.strip()
        elif line.startswith("SSSOD") and line.endswith(" USE"):
            used.add(line[5:-4])
    if not used:
        used = set(SOURCE_ORDER)
    out = [("SI" + c, names.get(c, SOURCE_NAMES.get(c, c))) for c in SOURCE_ORDER if c in used]
    _sources.update(t=time.time(), list=out)
    return out


# ---------- Jetzt läuft ----------
TELNET_MAX = 64 * 1024


def _telnet(queries: list, until: bytes, wait: float = 2.5) -> str:
    """Kurz per Telnet verbinden, Fragen stellen, Antworten sammeln."""
    _ensure_receiver()
    with _telnet_lock:
        s = socket.create_connection((RECEIVER, 23), timeout=3)
        buf = b""
        try:
            for q in queries:
                s.sendall(q.encode() + b"\r")
                time.sleep(0.1)
            s.settimeout(0.4)
            end = time.time() + wait
            while time.time() < end:
                try:
                    d = s.recv(4096)
                except socket.timeout:
                    if until in buf:
                        break
                    continue
                if not d:
                    break
                buf += d
                if len(buf) > TELNET_MAX:    # echte Antworten sind wenige KB
                    break
        finally:
            s.close()
    return buf.decode("utf-8", errors="ignore")


def _secs(t: str):
    parts = [int(x) for x in t.split(":")]
    v = 0
    for p_ in parts:
        v = v * 60 + p_
    return v


def now_playing() -> dict:
    """Abspielzeit, Tonformat und Titelnummer (über Telnet, Bildschirm-Zeilen NSE)."""
    raw = _telnet(["NSE"], b"NSE8")
    out = {"elapsed": None, "quality": "", "track": None, "tracks": None}
    for line in raw.split("\r"):
        if not line.startswith("NSE") or len(line) < 4:
            continue
        n, text = line[3], line[4:].lstrip("\x00\x01\x02\x03\x08").strip()
        if n == "3" and re.search(r"\d+(\.\d+)?\s*kHz", text):
            out["quality"] = text
        elif n == "5":
            m_ = re.search(r"(\d+:\d{2}(?::\d{2})?)", text)
            if m_:
                out["elapsed"] = _secs(m_.group(1))
        elif n == "8":
            m_ = re.search(r"\[\s*(\d+)\s*/\s*(\d+)\s*\]", text)
            if m_:
                out["track"], out["tracks"] = int(m_.group(1)), int(m_.group(2))
    return out


def track_duration():
    """Länge des aktuellen Titels in Sekunden (über UPnP), sonst None."""
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            '<u:GetPositionInfo xmlns:u="urn:schemas-upnp-org:service:AVTransport:1">'
            '<InstanceID>0</InstanceID></u:GetPositionInfo></s:Body></s:Envelope>').encode()
    req = urllib.request.Request(
        f"http://{RECEIVER}:8080/AVTransport/ctrl", data=body,
        headers={"Content-Type": 'text/xml; charset="utf-8"',
                 "SOAPACTION": '"urn:schemas-upnp-org:service:AVTransport:1#GetPositionInfo"'})
    raw = read_limited(urllib.request.urlopen(req, timeout=3)).decode("utf-8", "ignore")
    m_ = re.search(r"<TrackDuration>(\d+:\d{2}:\d{2})</TrackDuration>", raw)
    if not m_:
        return None
    d = _secs(m_.group(1))
    return d or None


def cover_art() -> bytes:
    """Albumcover als JPEG (leer, wenn keins da ist)."""
    try:
        return _get("/NetAudio/art.asp-jpg?%d" % int(time.time()), timeout=4)
    except Exception:  # noqa: BLE001
        return b""


# ---------- Zustand lesen ----------
def status() -> dict:
    """Grundzustand (höchstens 1× pro Sekunde wirklich beim Receiver)."""
    with _status_lock:
        if _cache["data"] and time.time() - _cache["t"] < 1.0:
            return _cache["data"]
        raw = _get("/goform/formMainZone_MainZoneXml.xml")
        root = ET.fromstring(raw)

        def val(tag):
            el = root.find(f"{tag}/value")
            return (el.text or "").strip() if el is not None else ""

        try:
            vol = round(float(val("MasterVolume")) + 80, 1)  # relativ → Anzeige-Skala
        except ValueError:
            vol = None
        inp = val("InputFuncSelect")
        # Beim Mediaserver meldet der Receiver "Online Music" und nur im Feld
        # NetFuncSelect "SERVER" – daraus machen wir einen klaren Namen.
        if val("NetFuncSelect").upper() == "SERVER" and inp.lower().replace(" ", "") in (
                "onlinemusic", "network", "net", "mediaserver", "server"):
            inp = "Mediaserver"
        data = {
            "power": val("ZonePower") == "ON",
            "input": inp,
            "surround": " ".join(val("selectSurround").split()),
            "volume": vol,
            "mute": val("Mute").lower() == "on",
        }
        _cache.update(t=time.time(), data=data)
        return data


def mode_key(surround: str) -> str:
    s = " ".join((surround or "").lower().split())
    if "pure" in s: return "pure"
    if "direct" in s: return "direct"
    if "dsx" in s: return "dsx"
    if "neural" in s: return "neuralx"
    if "dolby surround" in s or s.replace(" ", "").endswith("+ds"): return "ds"
    if "multi" in s or "mch" in s or "m ch" in s: return "mch"
    if "virtual" in s: return "virtual"
    if "dts" in s: return "dts"
    if "dolby" in s or "atmos" in s: return "dolby"
    if "stereo" in s: return "stereo"
    if "auto" in s: return "auto"
    return ""


GROUP_CODES = {"MOV": "MSMOVIE", "MUS": "MSMUSIC", "GAM": "MSGAME", "PUR": "MSPURE DIRECT"}


def sound_group(surround: str = "") -> str:
    """Aktive Sound-Mode-Gruppe als Befehl (z. B. "MSMOVIE"). Receiver meldet sie per Telnet
    („SSSMG MOV“); falls nicht, gehören Direct/Pure Direct zur Gruppe Pure."""
    try:
        raw = _telnet(["SSSMG ?"], b"SSSMG", wait=1.5)
        m_ = re.search(r"SSSMG\s*([A-Z]{3})", raw)
        if m_ and m_.group(1) in GROUP_CODES:
            return GROUP_CODES[m_.group(1)]
    except OSError:
        pass
    return "MSPURE DIRECT" if mode_key(surround) in ("pure", "direct") else ""


# ---------- Lautsprecher: welche gibt es, welche spielen gerade? ----------
# Am SR7010 gemessen (2026-11-28):
# - „SSSPC ?“ meldet die Lautsprecher-Einstellung je Gruppe (LAR/SMA = vorhanden, NON = keiner;
#   SBK und SWF zusätzlich die Anzahl 1SP/2SP).
# - „CV?“ listet genau die Kanäle, die im aktuellen Klangmodus spielen
#   (Stereo: FL FR SW, Virtual: FL FR, Dolby Surround mit 5.1.4: alle zehn).
# - „SSINFAISSIG ?“ meldet das Eingangssignal (Nummern siehe SIGNALS).
# - „OPINFASP ?“ (active speaker): je Stelle 2 = spielt, 1 = vorhanden/still, 0 = keine Box.
#   Direkt nach einem Umschalten meldet er kurz nur 1en (und CV? noch den alten Stand) –
#   dann kurz warten und neu fragen. Stellen (am SR7010 bestätigt): ASP_POS.
# Die 13 Plätze der Raum-Ansicht; Höhen-Plätze werden mit dem gemeldeten Kanal beschriftet.
SPEAKER_SLOTS = ["FL", "FR", "C", "SL", "SR", "SBL", "SBR",
                 "FHL", "FHR", "RHL", "RHR", "SW1", "SW2"]
# SSSPC-Gruppe → Kanalcodes (wie bei CV?/SSLEV)
_SPC_CHANNELS = {
    "FRO": ("FL", "FR"), "CEN": ("C",), "SUA": ("SL", "SR"), "SBK": ("SBL", "SBR"),
    "FRH": ("FHL", "FHR"), "TFR": ("TFL", "TFR"), "TPM": ("TML", "TMR"), "FRD": ("FDL", "FDR"),
    "FRW": ("FWL", "FWR"), "SUD": ("SDL", "SDR"), "TPR": ("TRL", "TRR"), "RHE": ("RHL", "RHR"),
    "BKD": ("BDL", "BDR"), "SWF": ("SW",),
}
# Höhenkanäle: vorne oben / hinten oben (je nach Einstellung am Receiver unterschiedlich benannt)
_HEIGHT_FRONT = ("FH", "TF", "FD", "TM")
_HEIGHT_REAR = ("RH", "TR", "SD", "BD", "TM")
_FLOOR = {"FL", "FR", "C", "SL", "SR", "SBL", "SBR", "SB", "FWL", "FWR"}
# Eingangssignal (Tabelle aus dem FHEM-Modul 70_DENON_AVR.pm; 04 am SR7010 bestätigt)
SIGNALS = {"01": "Analog", "02": "PCM", "03": "Dolby Digital", "04": "Dolby Digital Plus",
           "05": "Dolby TrueHD", "06": "DTS", "08": "DTS-HD Hi Res", "09": "DTS-HD MA",
           "12": "Dolby Digital", "13": "PCM Zero", "23": "Dolby Atmos (TrueHD)",
           "15": "Netzwerk-Stream", "24": "Dolby Atmos (DD+)", "25": "Dolby Atmos", "32": "DTS:X"}
_DOLBY_SIG = {"Dolby Digital", "Dolby Digital Plus", "Dolby TrueHD", "Dolby Atmos (TrueHD)",
              "Dolby Atmos (DD+)", "Dolby Atmos"}
_DTS_SIG = {"DTS", "DTS-HD Hi Res", "DTS-HD MA", "DTS:X"}


def mode_channels(key: str, signal: str, present=None):
    """Welche Kanäle spielen im Klangmodus `key` (wie mode_key) beim Signal `signal`?
    None = Modus bei diesem Signal nicht möglich. Am SR7010 gemessen (2026-11-28):
               Dolby DD+ 5.1      Netzwerk-Stream (Stereo)
    Stereo     2.1                2.1
    Direct/Pure 5.1 (Quelle)      2.1
    DS/Neural:X alle (5.1.4)      alle (5.1.4)
    MCh Stereo Boden + SW (5.1)   Boden ohne SW (5.0)
    Virtual    FL FR (2.0)        FL FR (2.0)
    Dolby      5.1 (Quelle)       nicht möglich
    A-DSX      5.1.2 (vorne oben) nicht möglich;   DTS, Auto: nicht möglich beim Stream.
    Gleich in allen drei Gruppen (Film/Musik/Spiel). Mehrkanal-Quellen werden als 5.1 angenommen."""
    present = set(_spc["present"] if present is None else present)
    multi = signal in _DOLBY_SIG or signal in _DTS_SIG
    subs = present & {"SW", "SW2"}
    floor = present & _FLOOR
    source = (present & {"FL", "FR", "C", "SL", "SR"} if multi else present & {"FL", "FR"}) | subs
    if key in ("stereo",):
        return present & {"FL", "FR"} | subs
    if key in ("direct", "pure"):
        return source
    if key in ("ds", "neuralx"):
        return set(present)
    if key == "mch":
        return floor | (subs if multi else set())
    if key == "virtual":
        return present & {"FL", "FR"}
    if key == "dolby":
        return source if signal in _DOLBY_SIG else None
    if key == "dts":
        return source if signal in _DTS_SIG else None
    if key == "dsx":                             # nur mit Mehrkanal-Signal; vordere Höhen oder Breite
        front_up = {c for c in present if c[:2] in _HEIGHT_FRONT[:3] or c in ("FWL", "FWR")}
        return (floor | subs | front_up) if multi and front_up else None
    if key == "auto":
        return source if multi else None
    return None
ASP_POS = {0: "FL", 1: "FR", 2: "C", 3: "SW", 4: "SL", 5: "SR", 9: "FHL", 10: "FHR",
           15: "RHL", 16: "RHR"}
_spc = {"t": 0.0, "present": set()}   # Lautsprecher-Einstellung ändert sich selten → 10 min merken
SPC_MAX_AGE = 600


def _parse_spc(lines: list) -> set:
    """SSSPC-Zeilen → vorhandene Kanalcodes."""
    size, count = {}, {}
    for line in lines:
        m_ = re.match(r"^SSSPC([A-Z]{3}) ([A-Z0-9]{3})$", line)
        if not m_:
            continue
        grp, val = m_.groups()
        (count if val in ("1SP", "2SP") else size)[grp] = val
    present = set()
    for grp, val in size.items():
        chans = _SPC_CHANNELS.get(grp)
        if not chans or val == "NON":
            continue
        if grp == "SBK" and count.get("SBK") == "1SP":
            chans = ("SB",)                       # nur eine Surround-Back-Box
        present.update(chans)
    sw = count.get("SWF") or ("1SP" if size.get("SWF") not in (None, "NON") else "")
    if sw in ("1SP", "2SP"):
        present.add("SW")
    if sw == "2SP":
        present.add("SW2")
    return present


def _slot_map(channels: set) -> dict:
    """Kanalcodes des Receivers → {Platz: Kanal}. Höhen auf die Plätze vorne/hinten oben."""
    out = {}
    for c in ("FL", "FR", "C", "SL", "SR", "SBL", "SBR"):
        if c in channels:
            out[c] = c
    if "SB" in channels:
        out.setdefault("SBL", "SB")
    if "SW" in channels:
        out["SW1"] = "SW"
    if "SW2" in channels:
        out["SW2"] = "SW2"
    for slot, prefixes in (("FH", _HEIGHT_FRONT), ("RH", _HEIGHT_REAR)):
        for p in prefixes:
            if p + "L" in channels and slot + "L" not in out and p + "L" not in out.values():
                out[slot + "L"], out[slot + "R"] = p + "L", p + "R"
                break
    return out


def layout_text(channels) -> str:
    """Kanäle → Layout wie „5.1.4“ (Boden . Subwoofer . Höhe); leer, wenn keine."""
    channels = set(channels)
    if not channels:
        return ""
    floor = len(channels & _FLOOR)
    subs = len(channels & {"SW", "SW2"})
    height = len(channels - _FLOOR - {"SW", "SW2"})
    return f"{floor}.{subs}.{height}" if height else f"{floor}.{subs}"


def speakers(power: bool = True, surround: str = "") -> dict:
    """Lautsprecher, Eingangssignal und Sound-Mode-Gruppe – alles mit einer Telnet-Verbindung.
    speakers: {Platz: "aktiv" | "vorhanden" | "fehlt"} für alle 13 Plätze,
    labels: {Platz: Kanalname wie vom Receiver gemeldet}, layout: aktives Layout („5.1.4“),
    setup: Layout aller vorhandenen Boxen, signal: Klartext („PCM“), group: z. B. „MSMOVIE“."""
    out = {"speakers": {s: "fehlt" for s in SPEAKER_SLOTS},
           "labels": {s: s for s in SPEAKER_SLOTS}, "layout": "", "setup": "",
           "signal": "", "rate": "", "group": ""}
    if not power:                          # Receiver aus → alles „nicht angeschlossen“
        return out
    ask_spc = not _spc["present"] or time.time() - _spc["t"] > SPC_MAX_AGE
    queries = (["SSSPC ?"] if ask_spc else []) + ["OPINFASP ?", "CV?", "SSINFAISSIG ?",
                                                   "SSINFAISFSV ?", "SSSMG ?"]
    for settle in range(4):
        for attempt in range(4):   # Telnet erlaubt nur eine Verbindung, direkt danach kurz gesperrt
            try:
                with _mode_lock:     # nie während schneller Tastendrücke
                    raw = _telnet(queries, b"SSSMG", wait=3)
                break
            except ConnectionRefusedError:
                if attempt == 3:
                    raise
                time.sleep(0.8)
        lines = [ln.strip() for ln in raw.split("\r") if ln.strip()]
        asp = next((ln[8:].strip() for ln in lines if ln.startswith("OPINFASP")), "")
        if not asp or "2" in asp or "1" not in asp:
            break                  # fertig umgeschaltet (oder Receiver kennt OPINFASP nicht)
        if ask_spc and not _spc["present"]:
            _spc.update(t=time.time(), present=_parse_spc(lines))
        queries = [q for q in queries if q != "SSSPC ?"]
        time.sleep(1.2)            # schaltet gerade um: nur 1en → gleich nochmal fragen
    if ask_spc and not (_spc["present"] and time.time() - _spc["t"] < 5):
        present = _parse_spc(lines)
        if present:
            _spc.update(t=time.time(), present=present)
    active = {ln[2:].split()[0] for ln in lines
              if re.match(r"^CV[A-Z0-9]+ \d{2,3}$", ln)}
    if asp and "2" in asp:         # OPINFASP gilt vor CV? (CV? hängt nach dem Umschalten nach)
        for i, chan in ASP_POS.items():
            if i < len(asp):
                if asp[i] == "2":
                    active.add(chan)
                else:
                    active.discard(chan)
    present = set(_spc["present"]) | active  # was spielt, ist auch vorhanden
    for ln in lines:
        if ln.startswith("SSINFAISSIG "):
            code = ln[12:].strip()
            out["signal"] = SIGNALS.get(code, code)
        elif ln.startswith("SSINFAISFSV "):
            out["rate"] = "" if ln[12:].strip() == "NON" else ln[12:].strip()
        elif ln.startswith("SSSMG "):
            out["group"] = GROUP_CODES.get(ln[6:9], "")
    if not out["group"] and mode_key(surround) in ("pure", "direct"):
        out["group"] = "MSPURE DIRECT"     # wie sound_group()
    slots = _slot_map(present)
    for slot, chan in slots.items():
        if not slot.startswith("SW"):     # Subwoofer bleiben „SW1“/„SW2“
            out["labels"][slot] = chan
        out["speakers"][slot] = "aktiv" if chan in active else "vorhanden"
    out["layout"] = layout_text(active & set(slots.values()))
    out["setup"] = layout_text(set(slots.values()))
    return out


# ---------- Einstellungen: frei belegbare Szenen und Eingangsleiste ----------
CONFIG_FILE = os.path.expanduser("~/.config/marantz/config.json")
DEFAULT_CONFIG = {
    "profiles": [
        {"name": "Filmabend", "power": "on", "input": "SITV", "mode": "MSDOLBY DIGITAL", "volume": 55},
        {"name": "Musik", "power": "on", "input": "SISERVER", "mode": "MSDIRECT", "volume": 40},
        {"name": "Alles aus", "power": "off"},
    ],
    "inputs": ["SITV", "SIGAME", "SISERVER"],
}
MAX_INPUTS = 5


def _clean_profile(p, default: dict) -> dict:
    """Eine Szene aus der Datei: Unbrauchbares weglassen statt abzustürzen."""
    if not isinstance(p, dict):
        return default
    p = dict(p)
    for key in ("name", "power", "input", "mode"):
        if key in p and not isinstance(p[key], str):
            del p[key]
    v = p.get("volume")
    if "volume" in p and not (type(v) in (int, float) and -1000 < v < 1000):    # auch NaN, unendlich
        del p["volume"]
    return p


def load_config() -> dict:
    import json
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    for p in cfg["profiles"]:                  # Startnamen in der Sprache des Systems
        p["name"] = i18n._(p["name"])
    try:
        with open(CONFIG_FILE) as f:
            user = json.load(f)
        if not isinstance(user, dict):
            return cfg
        if isinstance(user.get("profiles"), list) and len(user["profiles"]) == 3:
            cfg["profiles"] = [_clean_profile(p, d) for p, d in zip(user["profiles"], cfg["profiles"])]
        if user.get("language") in ("auto", "de", "en"):
            cfg["language"] = user["language"]
        cp = user.get("center_prev")              # Center-Pegel vor „Center +“
        if isinstance(cp, (int, float)) and LEVEL_MIN <= cp <= LEVEL_MAX:
            cfg["center_prev"] = float(cp)
        if isinstance(user.get("inputs"), list) and user["inputs"]:
            inputs = [c for c in user["inputs"]
                      if isinstance(c, str) and c.startswith("SI") and ALLOWED.match(c)][:MAX_INPUTS]
            cfg["inputs"] = inputs or cfg["inputs"]
    except (OSError, ValueError, RecursionError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    import json
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=1, ensure_ascii=False)
    os.replace(tmp, CONFIG_FILE)


def source_name(code: str) -> str:
    c = code[2:] if code.startswith("SI") else code
    for sc, name in (_sources.get("list") or []):
        if sc == code:
            return name
    return SOURCE_NAMES.get(c, c)


def profile_subtitle(p: dict) -> str:
    if p.get("power") == "off":
        return "Standby"
    inp = str(p.get("input") or "")
    return source_name(inp) if inp.startswith("SI") and ALLOWED.match(inp) else "Eingang bleibt"


def run_profile(p: dict, volume_changed=None) -> None:
    """Eine frei belegte Szene ausführen. volume_changed() = True, wenn inzwischen von Hand an
    der Lautstärke gedreht wurde – dann überschreibt die Szene sie nicht mehr."""
    if p.get("power") == "off":
        send("ZMOFF")
        return
    was_off = not status()["power"]
    send("ZMON")
    if was_off:
        time.sleep(4)                      # Receiver braucht nach dem Einschalten etwas
    if p.get("input") and str(p["input"]).startswith("SI") and ALLOWED.match(p["input"]):
        send(p["input"])
        time.sleep(1.5)
    if p.get("mode") and str(p["mode"]).startswith("MS") and ALLOWED.match(p["mode"]):
        send(p["mode"])
        time.sleep(1.0)
    if isinstance(p.get("volume"), (int, float)) and not (volume_changed and volume_changed()):
        send("MV%02d" % max(0, min(LOUD, int(p["volume"]))))


_model = {"name": None}


def model_name() -> str:
    """Modellname des Receivers (z. B. „SR7010“) aus seiner UPnP-Beschreibung."""
    if _model["name"]:
        return _model["name"]
    _ensure_receiver()
    raw = read_limited(urllib.request.urlopen(f"http://{RECEIVER}:8080/description.xml", timeout=4))
    m_ = re.search(rb"<modelName>\*?([^<]+)</modelName>", raw)
    _model["name"] = m_.group(1).decode("utf-8", "ignore").strip() if m_ else "Receiver"
    return _model["name"]


def settings() -> dict:
    """Audyssey- und Pegel-Werte über Telnet abfragen."""
    queries = ["PSMULTEQ: ?", "PSDYNEQ ?", "PSREFLEV ?", "PSDYNVOL ?",
               "PSCINEMA EQ. ?", "PSSWL ?", "PSTONE CTRL ?", "PSBAS ?", "PSTRE ?", "PSGEQ ?", "CV?"]
    _ensure_receiver()
    with _telnet_lock:
        for attempt in range(2):
            try:
                s = socket.create_connection((RECEIVER, 23), timeout=3)
                break
            except OSError:
                if attempt:
                    raise
                if not find_receiver():
                    time.sleep(1)  # Telnet erlaubt nur eine Verbindung – kurz warten
        buf = b""
        try:
            for q in queries:
                s.sendall(q.encode() + b"\r")
                time.sleep(0.15)
            s.settimeout(0.6)
            end = time.time() + 3
            while time.time() < end:
                try:
                    d = s.recv(4096)
                except socket.timeout:
                    if b"CVEND" in buf:
                        break
                    continue
                if not d:
                    break
                buf += d
                if len(buf) > TELNET_MAX:    # echte Antworten sind wenige KB
                    break
        finally:
            s.close()

    out = {"multeq": "", "dyneq": None, "reflev": None, "dynvol": "",
           "cinemaeq": None, "swl_on": None, "levels": {}}
    for line in buf.decode(errors="ignore").split("\r"):
        line = line.strip()
        if line.startswith("PSMULTEQ:"):
            out["multeq"] = line[9:]
        elif line.startswith("PSDYNEQ "):
            out["dyneq"] = line[8:] == "ON"
        elif line.startswith("PSREFLEV "):
            out["reflev"] = line[9:]
        elif line.startswith("PSDYNVOL "):
            out["dynvol"] = line[9:]
        elif line.startswith("PSCINEMA EQ."):
            out["cinemaeq"] = line[12:] == "ON"
        elif line.startswith("PSTONE CTRL "):
            out["tone"] = line.endswith("ON")
        elif re.match(r"^PSBAS \d{2}$", line):
            out["bass"] = int(line[6:])
        elif re.match(r"^PSTRE \d{2}$", line):
            out["treble"] = int(line[6:])
        elif line in ("PSGEQ ON", "PSGEQ OFF"):
            out["geq"] = line == "PSGEQ ON"
        elif line in ("PSSWL ON", "PSSWL OFF"):
            out["swl_on"] = line == "PSSWL ON"
        elif re.match(r"^PSSWL \d{2,3}$", line):
            out["swl"] = parse_level(line[6:])
        elif line.startswith("CV") and line != "CVEND":
            m = re.match(r"^CV([A-Z]+) (\d{2,3})$", line)
            if m:
                out["levels"][m.group(1)] = parse_level(m.group(2))
    return out
