"""Raum-Ansicht der Bedienungs-Seite: angedeuteter Raum mit allen 13 Lautsprecher-Plätzen.

Zeichnet mit Cairo in eine Fläche; die App legt das Ergebnis als Bild ab und zeichnet es nur
neu, wenn sich Größe oder Zustand der Boxen ändert (der Surface 3 ist langsam).
Maße und Farben wie im Konzept (Referenz: Raum 1324 × 910 px bei 1920 × 1280), alles wird mit
der Raumgröße skaliert.
"""
import math

import cairo
import gi
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

REF_W, REF_H = 1324.0, 910.0      # Raum im Konzept
FONT = "Ubuntu Sans, Ubuntu, Noto Sans, sans-serif"

# Plätze relativ zum Raumrechteck (0…1)
POS = {
    "C": (0.500, 0.036),
    "FHL": (0.070, 0.086), "FHR": (0.930, 0.086),
    "SW1": (0.178, 0.088), "SW2": (0.822, 0.088),
    "FL": (0.070, 0.208), "FR": (0.930, 0.208),
    "SL": (0.070, 0.557), "SR": (0.930, 0.557),
    "RHL": (0.070, 0.802), "RHR": (0.930, 0.802),
    "SBL": (0.070, 0.906), "SBR": (0.930, 0.906),
}
RING_POS = (0.500, 0.535)
KIND = {"C": "center", "FL": "tower", "FR": "tower", "SL": "shelf", "SR": "shelf",
        "SBL": "shelf", "SBR": "shelf", "FHL": "height", "FHR": "height", "RHL": "height",
        "RHR": "height", "SW1": "sub", "SW2": "sub"}
# Höhenbox → Bodenbox darunter (gestrichelte Linie) und deren halbe Höhe bis zur Oberkante
# Anzeigenamen der Plätze (KONZEPT.md); Englisch über i18n.EN
NAMES = {"FL": "Front links", "FR": "Front rechts", "C": "Center",
         "SL": "Surround links", "SR": "Surround rechts",
         "SBL": "Surround hinten links", "SBR": "Surround hinten rechts",
         "FHL": "Höhe vorne links", "FHR": "Höhe vorne rechts",
         "RHL": "Höhe hinten links", "RHR": "Höhe hinten rechts",
         "SW1": "Subwoofer 1", "SW2": "Subwoofer 2"}
PARENT = {"FHL": "FL", "FHR": "FR", "RHL": "SBL", "RHR": "SBR"}
PARENT_TOP = {"FL": 60, "FR": 60, "SBL": 33, "SBR": 33}
HALF = {"tower": 64, "center": 72, "shelf": 38, "height": 34, "sub": 40}   # für Halo und Wellen
SIZE = {"tower": (54, 126), "center": (140, 46), "shelf": (46, 66), "height": (58, 45), "sub": (66, 71)}


def _rgba(h, a=1.0):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


_W = (236 / 255, 235 / 255, 232 / 255)
STROKE = {"aktiv": _rgba("ecd09a"), "vorhanden": _W + (0.24,), "fehlt": _W + (0.09,)}
LABEL = {"aktiv": _rgba("f0d6a2"), "vorhanden": _W + (0.34,), "fehlt": _W + (0.13,)}
CAB = {"aktiv": (_rgba("4a3d26"), _rgba("241e14")), "vorhanden": (_rgba("1f2125"), _rgba("141518")),
       "fehlt": ((1, 1, 1, 0.02), (1, 1, 1, 0.0))}
CONE = {"aktiv": (_rgba("4a3e2a"), _rgba("14110c")), "vorhanden": (_rgba("2c2e33"), _rgba("0f1012")),
        "fehlt": ((1, 1, 1, 0.02), (0, 0, 0, 0.0))}
WAVE = _rgba("e2c48c")


# ---------- Geometrie ----------
def room_rect(W, H):
    """Raumrechteck in der Zeichenfläche: oben Platz für den Fernseher."""
    top = max(24.0, 0.05 * H)
    return 1.0, top, W - 2.0, H - top - 1.0


def scale(W, H):
    _x, _y, w, h = room_rect(W, H)
    return min(w / REF_W, h / REF_H)


def ring_geometry(W, H):
    """Mittelpunkt und Radius des Lautstärke-Rings im Raum (Konzept: ~0,29 der Breite)."""
    x0, y0, w, h = room_rect(W, H)
    cx, cy = x0 + RING_POS[0] * w, y0 + RING_POS[1] * h
    r = max(20.0, min(0.29 * w, 0.42 * h))
    return cx, cy, r


def speaker_pos(W, H, slot):
    x0, y0, w, h = room_rect(W, H)
    px, py = POS[slot]
    return x0 + px * w, y0 + py * h


def hit_rects(W, H):
    """Tippflächen der Boxen: {Platz: (x, y, b, h)} in Pixeln."""
    s = scale(W, H)
    out = {}
    for slot in POS:
        x, y = speaker_pos(W, H, slot)
        bw, bh = SIZE[KIND[slot]]
        bw, bh = max(bw, 70) * s, (bh + 30) * s       # etwas größer als die Box, inkl. Beschriftung
        out[slot] = (x - bw / 2, y - bh / 2, bw, bh)
    return out


# ---------- Zeichnen ----------
def _rrect(c, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


def _lin(y1, y2, stops):
    g = cairo.LinearGradient(0, y1, 0, y2)
    g.add_color_stop_rgba(0, *stops[0])
    g.add_color_stop_rgba(1, *stops[1])
    return g


def _stroke(c, st, width, dash):
    c.set_source_rgba(*STROKE[st])
    c.set_line_width(width)
    c.set_dash([4, 4] if dash else [])
    c.stroke()


def _cabinet(c, x, y, w, h, st, rx=7):
    _rrect(c, x - w / 2, y - h / 2, w, h, rx)
    c.set_source(_lin(y - h / 2, y + h / 2, CAB[st]))
    c.fill_preserve()
    _stroke(c, st, 1.6, st == "fehlt")


def _cone(c, x, y, r, st):
    g = cairo.RadialGradient(x, y, 0, x, y, r)
    g.add_color_stop_rgba(0, *CONE[st][0])
    g.add_color_stop_rgba(1, *CONE[st][1])
    return g


def _woofer(c, x, y, r, st):
    ghost = st == "fehlt"
    c.arc(x, y, r, 0, 2 * math.pi)
    c.set_source(_cone(c, x, y, r, st))
    c.fill_preserve()
    _stroke(c, st, 1.4, ghost)
    c.arc(x, y, 0.78 * r, 0, 2 * math.pi)
    col = STROKE[st]
    c.set_source_rgba(*col[:3], col[3] * 0.7)
    c.set_line_width(0.9)
    c.set_dash([4, 4] if ghost else [])
    c.stroke()
    c.arc(x, y, 0.3 * r, 0, 2 * math.pi)
    c.set_source_rgba(*col[:3], col[3] * (0.15 if ghost else 0.55))
    c.fill()


def _tweeter(c, x, y, r, st):
    ghost = st == "fehlt"
    c.arc(x, y, r, 0, 2 * math.pi)
    c.set_source(_cone(c, x, y, r, st))
    c.fill_preserve()
    _stroke(c, st, 1.2, ghost)
    c.arc(x, y, 0.45 * r, 0, 2 * math.pi)
    col = STROKE[st]
    c.set_source_rgba(*col[:3], col[3] * (0.15 if ghost else 0.6))
    c.fill()


def _text(c, txt, x, y_base, st, size=14, spacing=2.5, rgba=None, align="center"):
    """Beschriftung mit Buchstabenabstand; y_base = Grundlinie (wie SVG)."""
    lay = PangoCairo.create_layout(c)
    fd = Pango.FontDescription.from_string(FONT)
    fd.set_weight(Pango.Weight.SEMIBOLD)
    fd.set_absolute_size(size * Pango.SCALE)
    lay.set_font_description(fd)
    attrs = Pango.AttrList()
    attrs.insert(Pango.attr_letter_spacing_new(int(spacing * Pango.SCALE)))
    lay.set_attributes(attrs)
    lay.set_text(txt, -1)
    w = lay.get_pixel_extents()[1].width - spacing      # letzter Abstand zählt nicht
    base = lay.get_baseline() / Pango.SCALE
    left = x - w / 2 if align == "center" else (x if align == "left" else x - w)
    c.move_to(left, y_base - base)
    c.set_source_rgba(*(rgba or LABEL[st]))
    PangoCairo.show_layout(c, lay)


def _halo(c, x, y, rx, ry=None):
    ry = ry or rx
    c.save()
    c.translate(x, y)
    c.scale(1, ry / rx)
    g = cairo.RadialGradient(0, 0, 0, 0, 0, rx)
    g.add_color_stop_rgba(0, *WAVE[:3], 0.34)
    g.add_color_stop_rgba(1, *WAVE[:3], 0)
    c.set_source(g)
    c.arc(0, 0, rx, 0, 2 * math.pi)
    c.fill()
    c.restore()


def draw_speaker(c, kind, x, y, st, label, toward=None):
    """Eine Box in Referenz-Maßen (Kontext ist schon skaliert). toward = Ringmitte (für Wellen)."""
    c.set_line_join(cairo.LINE_JOIN_ROUND)
    half = HALF[kind]
    # Hintergrund-Effekte
    if st == "aktiv":
        if kind == "height":
            _halo(c, x, y, 56, 48)
        elif kind == "sub":
            for i in range(3):
                d = 8 * (i + 1)
                _rrect(c, x - 33 - d, y - 33 - d, 66 + 2 * d, 66 + 2 * d, 12 + 6 * i)
                c.set_source_rgba(*WAVE[:3], 0.4 - i * 0.12)
                c.set_line_width(1.4)
                c.set_dash([])
                c.stroke()
        else:
            _halo(c, x, y, half * 1.5)
            if toward:
                ang = math.atan2(toward[1] - y, toward[0] - x)
                c.set_line_cap(cairo.LINE_CAP_ROUND)
                c.set_dash([])
                for i in range(3):
                    r = half + 10 + i * 11
                    c.new_sub_path()
                    c.arc(x, y, r, ang - math.radians(24), ang + math.radians(24))
                    c.set_source_rgba(*WAVE[:3], 0.55 - i * 0.17)
                    c.set_line_width(1.8)
                    c.stroke()
                c.set_line_cap(cairo.LINE_CAP_BUTT)
    ghost = st == "fehlt"
    if kind == "tower":
        w, h = 46, 120
        _cabinet(c, x, y, w, h, st)
        _rrect(c, x - w / 2 - 4, y + h / 2 - 1, w + 8, 6, 2)          # Sockel
        c.set_source(_lin(y + h / 2 - 1, y + h / 2 + 5, CAB[st]))
        c.fill_preserve()
        _stroke(c, st, 1.2, ghost)
        _tweeter(c, x, y - h / 2 + 17, 6.5, st)
        _woofer(c, x, y - h / 2 + 45, 14, st)
        _woofer(c, x, y - h / 2 + 78, 14, st)
        _rrect(c, x - 9, y + h / 2 - 17, 18, 6, 3)                     # Bassreflex
        c.set_source_rgba(0, 0, 0, 0.5)
        c.fill_preserve()
        _stroke(c, st, 1.0, ghost)
        _text(c, label, x, y + h / 2 + 26, st)
    elif kind == "center":
        w, h = 140, 46
        _cabinet(c, x, y, w, h, st)
        _woofer(c, x - 44, y, 15, st)
        _woofer(c, x + 44, y, 15, st)
        _tweeter(c, x, y, 7, st)
        _text(c, label, x, y - h / 2 - 12, st)
    elif kind == "shelf":
        w, h = 46, 66
        _cabinet(c, x, y, w, h, st)
        _tweeter(c, x, y - h / 2 + 16, 6, st)
        _woofer(c, x, y + 8, 15, st)
        _text(c, label, x, y + h / 2 + 22, st)
    elif kind == "height":
        w, h = 58, 36
        col = STROKE[st]
        _rrect(c, x - 10, y - h / 2 - 9, 20, 4, 1.5)                   # Wandhalterung
        c.set_source_rgba(*col[:3], col[3] * 0.7)
        c.fill()
        c.move_to(x, y - h / 2 - 5)
        c.line_to(x, y - h / 2)
        c.set_source_rgba(*col)
        c.set_line_width(2)
        c.set_dash([])
        c.stroke()
        t, b, l, r = y - h / 2, y + h / 2, x - w / 2, x + w / 2        # Trapez, unten schmaler
        c.move_to(l, t + 3)
        c.curve_to(l, t + 1, l + 1.5, t, l + 4, t)
        c.line_to(r - 4, t)
        c.curve_to(r - 1.5, t, r, t + 1, r, t + 3)
        c.line_to(r - 4, b - 3)
        c.curve_to(r - 4.5, b - 1, r - 6, b, r - 8, b)
        c.line_to(l + 8, b)
        c.curve_to(l + 6, b, l + 4.5, b - 1, l + 4, b - 3)
        c.close_path()
        c.set_source(_lin(t, b, CAB[st]))
        c.fill_preserve()
        _stroke(c, st, 1.6, ghost)
        _tweeter(c, x - 14, y, 5.5, st)
        _woofer(c, x + 9, y, 11.5, st)
        _text(c, "▲ " + label, x, y - h / 2 - 18, st)
    else:  # Subwoofer
        w = h = 66
        _cabinet(c, x, y, w, h, st, rx=9)
        col = STROKE[st]
        for fx in (x - w / 2 + 5, x + w / 2 - 13):                     # Füße
            _rrect(c, fx, y + h / 2, 8, 5, 1.5)
            c.set_source_rgba(*col[:3], col[3] * 0.6)
            c.fill()
        _woofer(c, x, y, 25, st)
        _text(c, label, x, y + h / 2 + 38, st)


def draw_room(c, W, H, states, labels):
    """Raum, Boden, Fernseher, Lautsprecher. states/labels: {Platz: …} (siehe marantz.speakers)."""
    x0, y0, w, h = room_rect(W, H)
    s = scale(W, H)
    rcx, rcy, _r = ring_geometry(W, H)

    # Fernseher mit schwachem bläulichem Lichtkegel
    tv_w, tv_h = 280 * s, 9 * s
    tx, ty = x0 + w / 2 - tv_w / 2, y0 - 33 * s
    cone_h = 150 * s
    c.move_to(tx + 6 * s, ty + tv_h)
    c.line_to(tx + tv_w - 6 * s, ty + tv_h)
    c.line_to(tx + tv_w + 60 * s, ty + tv_h + cone_h)
    c.line_to(tx - 60 * s, ty + tv_h + cone_h)
    c.close_path()
    g = cairo.LinearGradient(0, ty + tv_h, 0, ty + tv_h + cone_h)
    g.add_color_stop_rgba(0, 159 / 255, 184 / 255, 224 / 255, 0.16)
    g.add_color_stop_rgba(1, 159 / 255, 184 / 255, 224 / 255, 0)
    c.set_source(g)
    c.fill()
    _rrect(c, tx, ty, tv_w, tv_h, tv_h / 2)
    c.set_source_rgba(*_rgba("24262c"))
    c.fill_preserve()
    c.set_source_rgba(159 / 255, 184 / 255, 224 / 255, 0.35)
    c.set_line_width(1)
    c.stroke()
    c.save()
    c.translate(tx + tv_w + 14 * s, ty + tv_h)
    c.scale(s, s)
    _text(c, "TV", 0, 2, "vorhanden", size=12, spacing=3, rgba=_W + (0.30,), align="left")
    c.restore()

    # Raumumriss
    _rrect(c, x0 + 0.75, y0 + 0.75, w - 1.5, h - 1.5, 34 * s)
    c.set_source_rgba(*_W, 0.07)
    c.set_line_width(1.5)
    c.stroke()

    # Bodenraster: zur Mitte sichtbar, zum Rand ausgeblendet
    step = 34 * s
    mx, my = x0 + w / 2, y0 + h / 2
    c.set_source_rgba(1, 1, 1, 1)
    nx, ny = int(w / step), int(h / step)
    for i in range(1, nx + 1):
        for j in range(1, ny + 1):
            px, py = x0 + (w - nx * step) / 2 + (i - 0.5) * step, y0 + (h - ny * step) / 2 + (j - 0.5) * step
            d = math.hypot((px - mx) / (w / 2), (py - my) / (h / 2))
            a = 0.07 * max(0.0, 1.0 - d) ** 0.8
            if a < 0.004:
                continue
            c.set_source_rgba(*_W, a)
            c.arc(px, py, max(0.6, 1.0 * s), 0, 2 * math.pi)
            c.fill()

    pos = {slot: (x0 + px * w, y0 + py * h) for slot, (px, py) in POS.items()}

    # gestrichelte Linien Höhenbox → Bodenbox
    for hs, base in PARENT.items():
        hx, hy = pos[hs]
        bx, by = pos[base]
        st = states.get(hs, "fehlt")
        col = STROKE[st]
        c.move_to(hx, hy + 20 * s)
        c.line_to(bx, by - (PARENT_TOP[base] + 4) * s)
        c.set_source_rgba(*col[:3], col[3] * 0.8)
        c.set_line_width(1.2)
        c.set_dash([2 * s, 4 * s])
        c.stroke()
    c.set_dash([])

    # Lautsprecher: erst die stillen, dann die spielenden (deren Schein liegt oben)
    order = sorted(POS, key=lambda k: states.get(k, "fehlt") == "aktiv")
    for slot in order:
        x, y = pos[slot]
        c.save()
        c.translate(x, y)
        c.scale(s, s)
        draw_speaker(c, KIND[slot], 0, 0, states.get(slot, "fehlt"), labels.get(slot, slot),
                     toward=((rcx - x) / s, (rcy - y) / s))
        c.restore()
