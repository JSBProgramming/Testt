#!/usr/bin/env python3
"""
I/O Module REST API Configurator – Impact67 Pro style
Mimics the visual appearance of the Murrelektronik Impact67 Pro
with clickable M12 port connectors and per-pin zoom configuration.
"""

import csv
import json
import math
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import requests

# ─── App / API ───────────────────────────────────────────────────────────────
APP_TITLE   = "I/O Module Configurator – Impact67 Pro"
DEFAULT_URL = "http://192.168.1.100"
API_VERSION = "v1"

# ─── Pin definitions ─────────────────────────────────────────────────────────
PIN_DEFS = {
    "1": ("24V Supply",    "power",  False, []),
    "2": ("Signal",        "signal", True,  ["digital_input",
                                             "digital_output",
                                             "digital_input_output"]),
    "3": ("GND / 0 V",     "ground", False, []),
    "4": ("Signal / C/Q",  "signal", True,  ["io_link",
                                             "digital_input",
                                             "digital_output",
                                             "auxiliary"]),
    "5": ("GND / 0 V",     "ground", False, []),
}

MODE_LABELS = {
    "digital_input":        "Digital Input",
    "digital_output":       "Digital Output",
    "digital_input_output": "DI + DO",
    "io_link":              "IO-Link",
    "auxiliary":            "Auxiliary",
    "24v_power":            "24V Power",
    "ground":               "GND / 0V",
}

PIN_DEFAULT_MODE = {"2": "digital_input_output", "4": "io_link"}
PIN_FIXED_MODE   = {"1": "24v_power", "3": "ground", "5": "ground"}

CSV_HEADERS = ["port_id", "pin", "pin_label", "pin_type",
               "configurable", "mode", "enabled", "description"]

EP_CONFIGURE_ALL  = "/{api}/iomodule/ports/configure"
EP_CONFIGURE_PORT = "/{api}/iomodule/ports/{port_id}"
EP_STATUS         = "/{api}/iomodule/status"
EP_UPLOAD_CSV     = "/{api}/iomodule/upload/csv"

# ─── UI colours ──────────────────────────────────────────────────────────────
BG_MAIN   = "#1E2329"
BG_PANEL  = "#252B33"
BG_CARD   = "#2D3440"
FG_TEXT   = "#E8EDF3"
FG_MUTED  = "#8B95A3"
ACCENT    = "#0078D4"
SUCCESS   = "#28A745"
WARNING   = "#FFC107"
ERROR     = "#DC3545"

# ─── Device body colours (steel/industrial grey palette) ─────────────────────
DEV_BODY    = "#8A9199"
DEV_DARK    = "#5A6169"
DEV_LIGHT   = "#B0B8C0"
DEV_HOVER   = "#9DAAB5"

# ─── Connector colours ───────────────────────────────────────────────────────
CONN_BEZEL  = "#C0C8D0"
CONN_FACE   = "#D4DCE4"
CONN_INNER  = "#BCC8D4"
CONN_RIDGE  = "#8898A8"

# ─── Pin-mode colours ────────────────────────────────────────────────────────
MODE_COLORS = {
    "24v_power":            "#F4C430",   # gold
    "ground":               "#607080",   # steel grey
    "io_link":              "#9B59B6",   # purple
    "digital_input":        "#3498DB",   # blue
    "digital_output":       "#2ECC71",   # green
    "digital_input_output": "#00BCD4",   # cyan
    "auxiliary":            "#FF7043",   # orange
    "disabled":             "#3A4450",   # dark
}

# LED colours
LED_ON  = "#00FF55"
LED_OFF = "#1A3020"

# ─── M12 pin positions (clockwise from 12 o'clock) ───────────────────────────
PIN_ANGLES = {"1": 0, "2": 72, "3": 144, "4": 216, "5": 288}

def pin_xy(cx, cy, radius, pin_str):
    """Canvas (x, y) of a pin on an M12 connector face."""
    rad = math.radians(PIN_ANGLES[pin_str] - 90)
    return cx + radius * math.cos(rad), cy + radius * math.sin(rad)


# ─── Data helpers ────────────────────────────────────────────────────────────
def make_port_rows(port_id=1):
    rows = []
    for pin_str, (pin_label, pin_type, configurable, _) in PIN_DEFS.items():
        mode = PIN_DEFAULT_MODE[pin_str] if configurable else PIN_FIXED_MODE[pin_str]
        rows.append({
            "port_id":      str(port_id),
            "pin":          pin_str,
            "pin_label":    pin_label,
            "pin_type":     pin_type,
            "configurable": "yes" if configurable else "no",
            "mode":         mode,
            "enabled":      "true",
            "description":  f"Port {port_id} · Pin {pin_str} – {MODE_LABELS[mode]}",
        })
    return rows


def default_rows(num_ports=8):
    rows = []
    for p in range(1, num_ports + 1):
        rows.extend(make_port_rows(p))
    return rows


def build_json_payload(rows):
    from datetime import datetime, timezone
    ports = {}
    for row in rows:
        pid = str(row.get("port_id", "1"))
        if pid not in ports:
            ports[pid] = {"port_id": pid, "pins": []}
        mode = row.get("mode", "")
        ports[pid]["pins"].append({
            "pin":          str(row.get("pin", "")),
            "pin_label":    row.get("pin_label", ""),
            "pin_type":     row.get("pin_type", ""),
            "configurable": row.get("configurable", "no") == "yes",
            "mode":         mode,
            "mode_label":   MODE_LABELS.get(mode, mode),
            "enabled":      str(row.get("enabled", "true")).lower() == "true",
            "description":  row.get("description", ""),
        })
    return {
        "schema":    "io-module-config/1.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "standard":  "IEC-60947 / IO-Link Rev 1.1",
        "api":       API_VERSION,
        "ports":     list(ports.values()),
    }


def _utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_HEADERS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in CSV_HEADERS})


# ─── REST client ─────────────────────────────────────────────────────────────
class IOModuleClient:
    def __init__(self, base_url, timeout=10):
        self.base_url = base_url.rstrip("/")
        self.timeout  = timeout
        self.session  = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept":       "application/json",
            "User-Agent":   "IOModuleConfigurator/1.0",
        })

    def _url(self, tpl, **kw):
        return self.base_url + tpl.format(api=API_VERSION, **kw)

    def get_status(self):
        r = self.session.get(self._url(EP_STATUS), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def configure_all(self, payload):
        r = self.session.post(self._url(EP_CONFIGURE_ALL),
                              json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def configure_port(self, port_id, payload):
        r = self.session.put(self._url(EP_CONFIGURE_PORT, port_id=port_id),
                             json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def upload_csv(self, csv_path):
        url = self._url(EP_UPLOAD_CSV)
        with open(csv_path, "rb") as fh:
            hdrs  = {k: v for k, v in self.session.headers.items()
                     if k.lower() != "content-type"}
            files = {"file": (os.path.basename(csv_path), fh, "text/csv")}
            r = self.session.post(url, files=files,
                                  headers=hdrs, timeout=self.timeout)
        r.raise_for_status()
        return r.json()


# ─── M12 Connector Widget ────────────────────────────────────────────────────
class M12Widget(tk.Canvas):
    """
    Small canvas that draws one M12 5-pin connector face.
    Pins are coloured by mode. Hover highlights. Click opens zoom dialog.
    """
    SZ = 76   # canvas size in pixels

    def __init__(self, parent, port_id, rows, on_click, bg_color=DEV_BODY, **kw):
        super().__init__(parent, width=self.SZ, height=self.SZ,
                         bg=bg_color, highlightthickness=0, cursor="hand2", **kw)
        self.port_id  = port_id
        self.rows     = rows
        self.on_click = on_click
        self._bg      = bg_color
        self._draw()
        self.bind("<Button-1>", lambda _e: on_click(port_id))
        self.bind("<Enter>",    self._hover_on)
        self.bind("<Leave>",    self._hover_off)

    def update_rows(self, rows):
        self.rows = rows
        self.delete("all")
        self._draw()

    def _hover_on(self, _e):
        self.configure(bg=DEV_HOVER)
        self.delete("all")
        self._draw(highlight=True)

    def _hover_off(self, _e):
        self.configure(bg=self._bg)
        self.delete("all")
        self._draw(highlight=False)

    def _draw(self, highlight=False):
        s  = self.SZ
        cx = cy = s // 2
        ro = s // 2 - 3   # outer ring radius
        rf = ro - 6        # face radius
        ri = rf - 5        # inner ring
        rp = 6             # pin dot radius
        rpp = ri - rp - 3  # pin position radius

        # Drop shadow
        self._circle(cx+1, cy+1, ro, DEV_DARK)
        # Bezel
        bezel = DEV_LIGHT if highlight else CONN_BEZEL
        self._circle(cx, cy, ro, bezel)
        # Connector face
        self._circle(cx, cy, rf, CONN_FACE)
        # Inner ring
        self._circle(cx, cy, ri, CONN_INNER, outline=CONN_RIDGE)
        # Center hole
        self._circle(cx, cy, 5, "#354050")
        self._circle(cx, cy, 3, "#1A2030")

        # Pin dots
        for pin_str in ["1", "2", "3", "4", "5"]:
            row   = next((r for r in self.rows if str(r.get("pin")) == pin_str), {})
            mode  = row.get("mode", "disabled")
            en    = str(row.get("enabled", "true")).lower() == "true"
            color = MODE_COLORS.get(mode, MODE_COLORS["disabled"]) if en \
                    else MODE_COLORS["disabled"]
            px, py = pin_xy(cx, cy, rpp, pin_str)
            self._circle(px, py, rp + 1, "#1A2030")
            self._circle(px, py, rp, color)
            self.create_text(px, py, text=pin_str,
                             font=("Segoe UI", 5, "bold"),
                             fill="white" if color not in ("#F4C430", "#607080") else "#202020")

    def _circle(self, cx, cy, r, fill, outline=""):
        self.create_oval(cx - r, cy - r, cx + r, cy + r,
                         fill=fill, outline=outline)


# ─── Port Zoom / Editor Dialog ───────────────────────────────────────────────
class PortZoomDialog(tk.Toplevel):
    """
    Large zoomed M12 connector view with per-pin configuration dropdowns.
    """
    C_SZ = 280   # connector canvas size

    def __init__(self, parent, port_id, rows, on_save):
        super().__init__(parent)
        self.port_id  = port_id
        self.rows     = [dict(r) for r in rows]
        self.on_save  = on_save
        self._mode_vars = {}
        self._en_vars   = {}
        self._swatches  = {}

        self.title(f"Port {port_id}  ·  M12 5-Pin A-Coded")
        self.configure(bg=BG_PANEL)
        self.resizable(False, False)
        self.grab_set()
        self._build()
        self.update_idletasks()
        # Center over parent
        px = parent.winfo_rootx() + parent.winfo_width()  // 2
        py = parent.winfo_rooty() + parent.winfo_height() // 2
        w  = self.winfo_reqwidth()
        h  = self.winfo_reqheight()
        self.geometry(f"+{px - w // 2}+{py - h // 2}")

    def _pin_row(self, pin_str):
        return next((r for r in self.rows if str(r.get("pin")) == pin_str), {})

    def _build(self):
        # ── Header ──────────────────────────────────────────────────────────
        hdr = tk.Frame(self, bg=DEV_DARK, height=44)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        tk.Label(hdr, text=f"  ⊙  Port {self.port_id}",
                 bg=DEV_DARK, fg=FG_TEXT,
                 font=("Segoe UI", 13, "bold")).pack(side="left", padx=14, pady=8)
        tk.Label(hdr, text="M12  ·  A-coded  ·  5-pin  ·  IEC 61076-2-101",
                 bg=DEV_DARK, fg=FG_MUTED,
                 font=("Segoe UI", 9)).pack(side="left")

        # ── Body ────────────────────────────────────────────────────────────
        body = tk.Frame(self, bg=BG_PANEL)
        body.pack(fill="both", padx=20, pady=14)

        # Left: large connector canvas
        left = tk.Frame(body, bg=BG_PANEL)
        left.pack(side="left", padx=(0, 24))

        tk.Label(left, text="Connector Face View",
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 8)).pack(pady=(0, 6))

        self._cvs = tk.Canvas(left, width=self.C_SZ, height=self.C_SZ,
                              bg=BG_CARD,
                              highlightthickness=2,
                              highlightbackground=ACCENT)
        self._cvs.pack()
        self._draw_large_connector()

        # Wiring legend below connector
        leg = tk.Frame(left, bg=BG_PANEL)
        leg.pack(pady=(10, 0))
        tk.Label(leg, text="Pin layout (face view, clockwise from 12 o'clock):",
                 bg=BG_PANEL, fg=FG_MUTED, font=("Segoe UI", 7)).pack(anchor="w")
        for pin_str, label_text in [
            ("1", "Pin 1 – 12 o'clock"),
            ("2", "Pin 2 – 72°"),
            ("3", "Pin 3 – 144°"),
            ("4", "Pin 4 – 216°"),
            ("5", "Pin 5 – 288°"),
        ]:
            row   = self._pin_row(pin_str)
            mode  = row.get("mode", "disabled")
            color = MODE_COLORS.get(mode, MODE_COLORS["disabled"])
            f = tk.Frame(leg, bg=BG_PANEL)
            f.pack(anchor="w", pady=1)
            c = tk.Canvas(f, width=12, height=12, bg=BG_PANEL, highlightthickness=0)
            c.pack(side="left", padx=(0, 4))
            c.create_oval(1, 1, 11, 11, fill=color, outline="")
            tk.Label(f, text=label_text, bg=BG_PANEL, fg=FG_MUTED,
                     font=("Segoe UI", 7)).pack(side="left")

        # Right: pin config table
        right = tk.Frame(body, bg=BG_PANEL)
        right.pack(side="left", fill="both", expand=True)

        tk.Label(right, text="Pin Configuration",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 10))

        # Table header
        for col, (hd, w) in enumerate([("Pin", 36), ("Label / Type", 120),
                                        ("Mode", 200), ("On", 36)]):
            tk.Label(right, text=hd, bg=BG_CARD, fg=FG_MUTED,
                     font=("Segoe UI", 8, "bold"), width=w // 8,
                     anchor="w", padx=6, pady=4
                     ).grid(row=1, column=col, padx=2, pady=1, sticky="ew")

        # Pin rows
        for i, pin_str in enumerate(["1", "2", "3", "4", "5"]):
            row  = self._pin_row(pin_str)
            conf = row.get("configurable", "no") == "yes"
            mode = row.get("mode", "disabled")
            en   = str(row.get("enabled", "true")).lower() == "true"
            clr  = MODE_COLORS.get(mode, MODE_COLORS["disabled"])
            r_idx = i + 2

            # Pin swatch (coloured dot + number)
            sw = tk.Canvas(right, width=32, height=32, bg=BG_PANEL,
                           highlightthickness=0)
            sw.grid(row=r_idx, column=0, padx=(0, 4), pady=3)
            sw.create_oval(3, 3, 29, 29, fill=clr, outline="#101820", width=1)
            sw.create_text(16, 16, text=pin_str,
                           font=("Segoe UI", 10, "bold"),
                           fill="white" if clr not in ("#F4C430",) else "#202020")
            self._swatches[pin_str] = sw

            # Label
            pin_info = f"{row.get('pin_label','')}\n{row.get('pin_type','')}"
            tk.Label(right, text=pin_info, bg=BG_CARD, fg=FG_TEXT,
                     font=("Segoe UI", 9), anchor="w", padx=6, width=14,
                     justify="left"
                     ).grid(row=r_idx, column=1, padx=2, pady=3, sticky="ew")

            if conf:
                _, _, _, modes = PIN_DEFS[pin_str]
                mv = tk.StringVar(value=mode)
                self._mode_vars[pin_str] = mv
                cb = ttk.Combobox(right, textvariable=mv, values=modes,
                                  state="readonly", width=22)
                cb.grid(row=r_idx, column=2, padx=2, pady=3)
                cb.bind("<<ComboboxSelected>>",
                        lambda _e, ps=pin_str: self._on_mode_change(ps))

                ev = tk.BooleanVar(value=en)
                self._en_vars[pin_str] = ev
                ttk.Checkbutton(right, variable=ev).grid(
                    row=r_idx, column=3, padx=4)
            else:
                tk.Label(right,
                         text=MODE_LABELS.get(mode, mode),
                         bg=BG_CARD, fg=FG_MUTED,
                         font=("Segoe UI", 9), anchor="w", padx=6, width=22
                         ).grid(row=r_idx, column=2, padx=2, pady=3, sticky="ew")
                tk.Label(right, text="fixed", bg=BG_CARD, fg=FG_MUTED,
                         font=("Segoe UI", 8)
                         ).grid(row=r_idx, column=3, padx=4)

        # Mode colour legend
        leg2 = tk.LabelFrame(right, text=" Mode Colours ",
                             bg=BG_PANEL, fg=FG_MUTED,
                             font=("Segoe UI", 8))
        leg2.grid(row=8, column=0, columnspan=4, pady=(14, 4), sticky="ew")
        legend_items = [
            ("24V Power", "#F4C430"), ("GND",  "#607080"),
            ("IO-Link",   "#9B59B6"), ("DI",   "#3498DB"),
            ("DO",        "#2ECC71"), ("DI+DO","#00BCD4"),
            ("Aux",       "#FF7043"),
        ]
        for j, (lbl, clr) in enumerate(legend_items):
            f = tk.Frame(leg2, bg=BG_PANEL)
            f.grid(row=j // 4, column=j % 4, padx=6, pady=3, sticky="w")
            c = tk.Canvas(f, width=10, height=10, bg=BG_PANEL, highlightthickness=0)
            c.pack(side="left", padx=(0, 3))
            c.create_oval(1, 1, 9, 9, fill=clr, outline="")
            tk.Label(f, text=lbl, bg=BG_PANEL, fg=FG_MUTED,
                     font=("Segoe UI", 7)).pack(side="left")

        # ── Buttons ─────────────────────────────────────────────────────────
        btn = tk.Frame(self, bg=BG_PANEL)
        btn.pack(fill="x", padx=20, pady=(0, 16))
        ttk.Button(btn, text="Save Changes", style="Success.TButton",
                   command=self._save).pack(side="right", padx=4)
        ttk.Button(btn, text="Cancel",
                   command=self.destroy).pack(side="right", padx=4)

    def _draw_large_connector(self):
        c  = self._cvs
        s  = self.C_SZ
        cx = cy = s // 2
        ro  = s // 2 - 14   # outer ring
        rf  = ro - 8         # face
        ri  = rf - 10        # inner ring
        rpp = ri - 20        # pin position ring
        rp  = 17             # pin dot radius

        c.delete("all")

        # Outer metal bezel
        c.create_oval(cx-ro-3, cy-ro-3, cx+ro+3, cy+ro+3,
                      fill=DEV_DARK, outline="")
        c.create_oval(cx-ro, cy-ro, cx+ro, cy+ro,
                      fill=CONN_BEZEL, outline=DEV_DARK, width=2)
        # Connector face
        c.create_oval(cx-rf, cy-rf, cx+rf, cy+rf,
                      fill=CONN_FACE, outline=CONN_RIDGE, width=3)
        # Inner ring
        c.create_oval(cx-ri, cy-ri, cx+ri, cy+ri,
                      fill=CONN_INNER, outline=CONN_RIDGE, width=2)
        # Center locating pin
        c.create_oval(cx-9,  cy-9,  cx+9,  cy+9,  fill="#3A4858", outline="")
        c.create_oval(cx-6,  cy-6,  cx+6,  cy+6,  fill="#1A2430", outline="")

        # Notch at top (keying feature)
        c.create_rectangle(cx-5, cy-ro-2, cx+5, cy-ro+8, fill=DEV_DARK, outline="")

        # Pins
        for pin_str in ["1", "2", "3", "4", "5"]:
            row   = self._pin_row(pin_str)
            mode  = row.get("mode", "disabled")
            en    = str(row.get("enabled", "true")).lower() == "true"
            color = MODE_COLORS.get(mode, MODE_COLORS["disabled"]) if en \
                    else MODE_COLORS["disabled"]
            px, py = pin_xy(cx, cy, rpp, pin_str)

            # Shadow
            c.create_oval(px-rp-2, py-rp-2, px+rp+2, py+rp+2,
                          fill="#101820", outline="")
            # Pin body
            c.create_oval(px-rp, py-rp, px+rp, py+rp,
                          fill=color, outline="#080E18", width=1.5)
            # Highlight glint
            glint_x = px - rp * 0.28
            glint_y = py - rp * 0.28
            gw = rp * 0.35
            c.create_oval(glint_x-gw, glint_y-gw,
                          glint_x+gw, glint_y+gw,
                          fill="white", outline="", stipple="gray25")
            # Pin number
            c.create_text(px, py, text=pin_str,
                          font=("Segoe UI", 11, "bold"),
                          fill="white" if color not in ("#F4C430",) else "#202020")

            # External pin label outside the connector ring
            lx, ly = pin_xy(cx, cy, ro + 18, pin_str)
            lbl    = row.get("pin_label", f"Pin {pin_str}")
            c.create_text(lx, ly, text=f"P{pin_str}\n{lbl}",
                          font=("Segoe UI", 7),
                          fill=FG_MUTED,
                          justify="center")

    def _on_mode_change(self, pin_str):
        mode  = self._mode_vars[pin_str].get()
        color = MODE_COLORS.get(mode, MODE_COLORS["disabled"])
        sw = self._swatches[pin_str]
        sw.delete("all")
        sw.create_oval(3, 3, 29, 29, fill=color, outline="#101820", width=1)
        sw.create_text(16, 16, text=pin_str,
                       font=("Segoe UI", 10, "bold"),
                       fill="white" if color not in ("#F4C430",) else "#202020")
        # Update rows for live redraw
        for r in self.rows:
            if str(r.get("pin")) == pin_str:
                r["mode"] = mode
        self._draw_large_connector()

    def _save(self):
        for pin_str, mv in self._mode_vars.items():
            for r in self.rows:
                if str(r.get("pin")) == pin_str:
                    r["mode"]    = mv.get()
                    r["enabled"] = "true" if self._en_vars[pin_str].get() else "false"
                    r["description"] = (
                        f"Port {self.port_id} · Pin {pin_str} – "
                        f"{MODE_LABELS.get(mv.get(), mv.get())}"
                    )
        self.on_save(self.port_id, self.rows)
        self.destroy()


# ─── Device Panel ─────────────────────────────────────────────────────────────
class DevicePanel(tk.Frame):
    """
    Renders the Impact67 Pro device body with M12 connectors.
    8 I/O ports in 2 columns, bus connector top, power connectors bottom.
    """
    IO_PORTS = 8

    def __init__(self, parent, rows, on_port_click, **kw):
        super().__init__(parent, bg=DEV_BODY, **kw)
        self._rows          = rows
        self._on_port_click = on_port_click
        self._widgets: dict[int, M12Widget] = {}
        self._build()

    def _port_rows(self, port_id):
        return [r for r in self._rows if str(r.get("port_id")) == str(port_id)]

    def _build(self):
        # ── Top handle ──────────────────────────────────────────────────────
        handle = tk.Frame(self, bg=DEV_DARK, height=20)
        handle.pack(fill="x")
        # Oval handle shape simulation
        tk.Canvas(handle, width=40, height=16, bg=DEV_DARK,
                  highlightthickness=0).pack(pady=2)

        # ── Brand bar ───────────────────────────────────────────────────────
        brand = tk.Frame(self, bg=DEV_DARK, height=32)
        brand.pack(fill="x")
        brand.pack_propagate(False)
        tk.Label(brand, text="Impact67 Pro",
                 bg=DEV_DARK, fg="#E0E8F0",
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=10, pady=6)
        tk.Label(brand, text="Murrelektronik",
                 bg=DEV_DARK, fg="#7A8898",
                 font=("Segoe UI", 7)).pack(side="right", padx=8)

        # ── Bus connector (top, M23 / PROFIBUS style) ────────────────────
        bus_frame = tk.Frame(self, bg=DEV_BODY, pady=6)
        bus_frame.pack(fill="x")
        self._draw_bus_connector(bus_frame)

        # ── Separator ───────────────────────────────────────────────────────
        tk.Frame(self, bg=DEV_DARK, height=2).pack(fill="x", padx=6, pady=2)

        # ── I/O port grid ───────────────────────────────────────────────────
        grid_frame = tk.Frame(self, bg=DEV_BODY, padx=8, pady=4)
        grid_frame.pack()

        for i in range(1, self.IO_PORTS + 1):
            row_idx = (i - 1) // 2
            col_idx = (i - 1) % 2

            cell = tk.Frame(grid_frame, bg=DEV_BODY, padx=4, pady=2)
            cell.grid(row=row_idx, column=col_idx, padx=6, pady=4)

            p_rows = self._port_rows(i) or make_port_rows(i)

            # White label above connector
            lbl_f = tk.Frame(cell, bg="#F2F2F2", width=80, height=18)
            lbl_f.pack_propagate(False)
            lbl_f.pack()
            tk.Label(lbl_f, text=f"Port {i}",
                     bg="#F2F2F2", fg="#1A1A1A",
                     font=("Segoe UI", 7, "bold")).pack(expand=True)

            # M12 connector widget
            w = M12Widget(cell, i, p_rows, self._on_port_click, bg_color=DEV_BODY)
            w.pack(pady=(1, 0))
            self._widgets[i] = w

            # Status LED dot
            led = tk.Canvas(cell, width=14, height=10, bg=DEV_BODY,
                            highlightthickness=0)
            led.pack()
            active = any(str(r.get("enabled", "true")).lower() == "true"
                         and r.get("configurable", "no") == "yes"
                         for r in p_rows)
            led.create_oval(3, 1, 11, 9, fill=LED_ON if active else LED_OFF,
                            outline="")

        # ── Status LED bar ───────────────────────────────────────────────────
        tk.Frame(self, bg=DEV_DARK, height=2).pack(fill="x", padx=6, pady=4)
        led_bar = tk.Frame(self, bg=DEV_BODY, pady=4)
        led_bar.pack()
        for lbl, clr in [("PWR", "#F4C430"), ("RUN", SUCCESS), ("ERR", LED_OFF)]:
            f = tk.Frame(led_bar, bg=DEV_BODY)
            f.pack(side="left", padx=10)
            c = tk.Canvas(f, width=14, height=14, bg=DEV_BODY, highlightthickness=0)
            c.pack()
            c.create_oval(1, 1, 13, 13, fill=clr, outline="")
            tk.Label(f, text=lbl, bg=DEV_BODY, fg=FG_MUTED,
                     font=("Segoe UI", 6)).pack()

        # ── Separator ───────────────────────────────────────────────────────
        tk.Frame(self, bg=DEV_DARK, height=2).pack(fill="x", padx=6, pady=4)

        # ── Power connectors (bottom) ────────────────────────────────────────
        pwr = tk.Frame(self, bg=DEV_BODY, pady=6)
        pwr.pack()
        self._draw_power_connectors(pwr)

        # ── Bottom handle ───────────────────────────────────────────────────
        tk.Frame(self, bg=DEV_DARK, height=20).pack(fill="x")

    def _draw_bus_connector(self, parent):
        """Large M23 fieldbus connector at top."""
        c = tk.Canvas(parent, width=180, height=64, bg=DEV_BODY,
                      highlightthickness=0)
        c.pack()
        cx, cy = 56, 32
        # Outer
        c.create_oval(cx-30, cy-30, cx+30, cy+30, fill=DEV_DARK,  outline="")
        c.create_oval(cx-28, cy-28, cx+28, cy+28, fill=CONN_BEZEL, outline="")
        c.create_oval(cx-22, cy-22, cx+22, cy+22, fill=CONN_FACE,  outline=CONN_RIDGE, width=2)
        c.create_oval(cx-14, cy-14, cx+14, cy+14, fill=CONN_INNER, outline="")
        c.create_oval(cx-4,  cy-4,  cx+4,  cy+4,  fill="#303840",  outline="")
        # 5-pin dots in M23 arrangement (larger)
        for ang in [0, 72, 144, 216, 288]:
            rad = math.radians(ang - 90)
            px  = cx + 10 * math.cos(rad)
            py  = cy + 10 * math.sin(rad)
            c.create_oval(px-3, py-3, px+3, py+3, fill="#9B59B6", outline="#080E18")
        # Label
        c.create_text(cx + 50, cy - 8, text="FIELDBUS",
                      fill=FG_MUTED, font=("Segoe UI", 8, "bold"), anchor="w")
        c.create_text(cx + 50, cy + 8, text="M23  ·  5-pin",
                      fill=FG_MUTED, font=("Segoe UI", 7), anchor="w")

    def _draw_power_connectors(self, parent):
        """Two power connectors (IN / OUT)."""
        for lbl in ("V-IN", "V-OUT"):
            f = tk.Frame(parent, bg=DEV_BODY)
            f.pack(side="left", padx=14)
            c = tk.Canvas(f, width=58, height=58, bg=DEV_BODY, highlightthickness=0)
            c.pack()
            cx = cy = 29
            c.create_oval(cx-26, cy-26, cx+26, cy+26, fill=DEV_DARK,  outline="")
            c.create_oval(cx-24, cy-24, cx+24, cy+24, fill=CONN_BEZEL, outline="")
            c.create_oval(cx-18, cy-18, cx+18, cy+18, fill=CONN_FACE,  outline=CONN_RIDGE, width=2)
            for ang in [45, 135, 225, 315]:
                rad = math.radians(ang)
                px  = cx + 10 * math.cos(rad)
                py  = cy + 10 * math.sin(rad)
                c.create_oval(px-4, py-4, px+4, py+4,
                              fill="#F4C430", outline="#202020", width=1)
            c.create_oval(cx-3, cy-3, cx+3, cy+3, fill="#303840", outline="")
            tk.Label(f, text=lbl, bg=DEV_BODY, fg=FG_MUTED,
                     font=("Segoe UI", 7)).pack()

    def refresh(self, rows):
        self._rows = rows
        for port_id, w in self._widgets.items():
            p_rows = [r for r in rows if str(r.get("port_id")) == str(port_id)]
            if p_rows:
                w.update_rows(p_rows)


# ─── Main Application ─────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1340x840")
        self.minsize(1100, 720)
        self.configure(bg=BG_MAIN)

        self._rows: list[dict] = default_rows(8)
        self._csv_path = ""

        self._apply_styles()
        self._build_ui()

    # ── Styles ────────────────────────────────────────────────────────────────
    def _apply_styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(".", background=BG_MAIN, foreground=FG_TEXT,
                    fieldbackground=BG_CARD, font=("Segoe UI", 10))
        s.configure("TFrame",  background=BG_MAIN)
        s.configure("TLabel",  background=BG_MAIN, foreground=FG_TEXT)
        s.configure("TEntry",  fieldbackground=BG_CARD, foreground=FG_TEXT,
                    insertcolor=FG_TEXT, borderwidth=1, relief="flat")
        for name, bg, fg, active in [
            ("TButton",         ACCENT,   "white",  "#1084DE"),
            ("Success.TButton", SUCCESS,  "white",  "#218838"),
            ("Warning.TButton", WARNING,  BG_MAIN,  "#E0A800"),
            ("Danger.TButton",  ERROR,    "white",  "#C82333"),
        ]:
            s.configure(name, background=bg, foreground=fg,
                        borderwidth=0, focusthickness=0, font=("Segoe UI", 10))
            s.map(name, background=[("active", active), ("disabled", BG_CARD)],
                  foreground=[("disabled", FG_MUTED)])
        s.configure("TNotebook", background=BG_MAIN, borderwidth=0)
        s.configure("TNotebook.Tab", background=BG_PANEL, foreground=FG_MUTED,
                    padding=[14, 6], font=("Segoe UI", 10))
        s.map("TNotebook.Tab",
              background=[("selected", BG_CARD)],
              foreground=[("selected", FG_TEXT)])
        s.configure("Treeview", background=BG_CARD, foreground=FG_TEXT,
                    fieldbackground=BG_CARD, borderwidth=0,
                    font=("Segoe UI", 10), rowheight=28)
        s.configure("Treeview.Heading", background=BG_PANEL, foreground=FG_MUTED,
                    font=("Segoe UI", 9, "bold"), borderwidth=0)
        s.map("Treeview",
              background=[("selected", ACCENT)],
              foreground=[("selected", "white")])
        s.configure("TCombobox", fieldbackground=BG_CARD, foreground=FG_TEXT,
                    selectbackground=ACCENT, selectforeground="white")
        s.configure("TScrollbar", background=BG_PANEL, troughcolor=BG_MAIN,
                    arrowcolor=FG_MUTED, borderwidth=0)

    # ── Build UI ──────────────────────────────────────────────────────────────
    def _build_ui(self):
        # Header
        hdr = tk.Frame(self, bg=BG_PANEL, height=52)
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)
        tk.Label(hdr, text="  Impact67 Pro  ·  I/O Module REST Configurator",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 13, "bold")).pack(side="left", pady=10)
        tk.Label(hdr, text="Murrelektronik  |  IEC-60947  |  IO-Link Rev 1.1",
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=16)
        self._conn_lbl = tk.Label(hdr, text="● Disconnected",
                                  bg=BG_PANEL, fg=ERROR, font=("Segoe UI", 9))
        self._conn_lbl.pack(side="right", padx=16)

        # Main: scrollable device on left, config tabs on right
        main = tk.Frame(self, bg=BG_MAIN)
        main.pack(fill="both", expand=True, padx=8, pady=8)

        # Scrollable device panel
        dev_outer = tk.Frame(main, bg=DEV_DARK, relief="flat", bd=2)
        dev_outer.pack(side="left", fill="y", padx=(0, 10))

        dev_canvas = tk.Canvas(dev_outer, bg=DEV_BODY,
                               width=226, highlightthickness=0)
        dev_scroll  = ttk.Scrollbar(dev_outer, orient="vertical",
                                    command=dev_canvas.yview)
        dev_canvas.configure(yscrollcommand=dev_scroll.set)
        dev_scroll.pack(side="right", fill="y")
        dev_canvas.pack(side="left", fill="both", expand=True)

        inner = tk.Frame(dev_canvas, bg=DEV_BODY)
        dev_canvas.create_window((0, 0), window=inner, anchor="nw")

        self._device = DevicePanel(inner, self._rows, self._on_port_click)
        self._device.pack(fill="both", expand=True)

        inner.bind("<Configure>",
                   lambda e: dev_canvas.configure(scrollregion=dev_canvas.bbox("all")))
        dev_canvas.bind("<MouseWheel>",
                        lambda e: dev_canvas.yview_scroll(-1 * (e.delta // 120), "units"))

        # Right panel
        right = tk.Frame(main, bg=BG_MAIN)
        right.pack(side="left", fill="both", expand=True)

        self._build_control_bar(right)

        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True, pady=(6, 0))

        tab_ports = ttk.Frame(nb)
        tab_json  = ttk.Frame(nb)
        tab_log   = ttk.Frame(nb)
        nb.add(tab_ports, text="  Port Table  ")
        nb.add(tab_json,  text="  JSON Payload  ")
        nb.add(tab_log,   text="  Activity Log  ")

        self._build_port_table(tab_ports)
        self._build_json_tab(tab_json)
        self._build_log_tab(tab_log)
        self._refresh_table()
        self._refresh_json_preview()

        # Status bar
        bar = tk.Frame(self, bg=BG_PANEL, height=26)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self._status_var = tk.StringVar(
            value="Ready  –  Click any port connector to configure pins")
        tk.Label(bar, textvariable=self._status_var,
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=10, pady=3)

    def _build_control_bar(self, parent):
        cf = tk.Frame(parent, bg=BG_PANEL, pady=6)
        cf.pack(fill="x")

        tk.Label(cf, text="Device URL:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(10, 4))
        self._url_var = tk.StringVar(value=DEFAULT_URL)
        tk.Entry(cf, textvariable=self._url_var, width=26,
                 bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                 relief="flat", font=("Segoe UI", 10)
                 ).grid(row=0, column=1, padx=4, ipady=4)
        ttk.Button(cf, text="Test Connection",
                   command=self._test_connection
                   ).grid(row=0, column=2, padx=6)
        tk.Label(cf, text="Ports:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=3, padx=(12, 4))
        self._nports_var = tk.StringVar(value="8")
        tk.Entry(cf, textvariable=self._nports_var, width=4,
                 bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                 relief="flat", font=("Segoe UI", 10)
                 ).grid(row=0, column=4, ipady=4)
        ttk.Button(cf, text="Apply",
                   command=self._apply_num_ports
                   ).grid(row=0, column=5, padx=4)

        xf = tk.Frame(parent, bg=BG_PANEL, pady=4)
        xf.pack(fill="x")
        self._csv_lbl_var = tk.StringVar(value="(default – 8 ports)")
        tk.Label(xf, textvariable=self._csv_lbl_var,
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(10, 8))
        ttk.Button(xf, text="Load CSV",
                   command=self._load_csv).grid(row=0, column=1, padx=3)
        ttk.Button(xf, text="Save CSV",
                   command=self._save_csv).grid(row=0, column=2, padx=3)
        ttk.Button(xf, text="Save JSON",
                   command=self._save_json).grid(row=0, column=3, padx=3)
        ttk.Button(xf, text="Reset", style="Warning.TButton",
                   command=self._reset_defaults).grid(row=0, column=4, padx=3)
        ttk.Button(xf, text="Configure All  ▶  POST",
                   style="Success.TButton",
                   command=self._send_configure_all
                   ).grid(row=0, column=5, padx=6)

    def _build_port_table(self, parent):
        cols = ("port_id", "pin", "pin_label", "mode",
                "mode_label", "enabled", "description")
        self._tree = ttk.Treeview(parent, columns=cols,
                                  show="headings", selectmode="browse")
        for cid, hd, w in [
            ("port_id",    "Port",        50),
            ("pin",        "Pin",         40),
            ("pin_label",  "Label",      110),
            ("mode",       "Mode",       170),
            ("mode_label", "Mode Label", 160),
            ("enabled",    "Enabled",     68),
            ("description","Description",280),
        ]:
            self._tree.heading(cid, text=hd)
            self._tree.column(cid, width=w,
                              anchor="w" if cid == "description" else "center")
        vsb = ttk.Scrollbar(parent, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._tree.bind("<Double-1>", lambda _e: self._edit_from_table())
        for mode, color in MODE_COLORS.items():
            self._tree.tag_configure(mode, foreground=color)

    def _build_json_tab(self, parent):
        hdr = tk.Frame(parent, bg=BG_PANEL, pady=5)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  JSON Payload  (IoT REST body sent to device)",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=10)
        ttk.Button(hdr, text="Refresh",
                   command=self._refresh_json_preview).pack(side="right", padx=6)
        ttk.Button(hdr, text="Copy",
                   command=self._copy_json).pack(side="right", padx=4)
        self._json_txt = scrolledtext.ScrolledText(
            parent, font=("Consolas", 10), bg="#0D1117", fg="#C9D1D9",
            insertbackground=FG_TEXT, relief="flat", wrap="none", padx=12, pady=8)
        self._json_txt.pack(fill="both", expand=True, padx=8, pady=8)

    def _build_log_tab(self, parent):
        hdr = tk.Frame(parent, bg=BG_PANEL, pady=5)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  Activity Log",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=10)
        ttk.Button(hdr, text="Clear", style="Danger.TButton",
                   command=self._clear_log).pack(side="right", padx=10)
        self._log_txt = scrolledtext.ScrolledText(
            parent, font=("Consolas", 10), bg="#0D1117", fg="#C9D1D9",
            insertbackground=FG_TEXT, relief="flat",
            state="disabled", padx=12, pady=8)
        self._log_txt.pack(fill="both", expand=True, padx=8, pady=8)
        for tag, col in [("info",    "#58A6FF"), ("success", "#56D364"),
                         ("warning", "#E3B341"), ("error",   "#F85149"),
                         ("muted",   "#8B949E")]:
            self._log_txt.tag_configure(tag, foreground=col)

    # ── Port interaction ──────────────────────────────────────────────────────
    def _on_port_click(self, port_id):
        p_rows = [r for r in self._rows if str(r.get("port_id")) == str(port_id)]
        if not p_rows:
            p_rows = make_port_rows(port_id)
        PortZoomDialog(self, port_id, p_rows, self._on_port_save)
        self._set_status(f"Editing Port {port_id} …")

    def _on_port_save(self, port_id, updated_rows):
        self._rows = [r for r in self._rows
                      if str(r.get("port_id")) != str(port_id)]
        self._rows.extend(updated_rows)
        self._rows.sort(key=lambda r: (int(r.get("port_id", 1)),
                                        int(r.get("pin", 1))))
        self._device.refresh(self._rows)
        self._refresh_table()
        self._refresh_json_preview()
        self._log(f"Port {port_id} saved.", "success")
        self._set_status(f"Port {port_id} configuration saved.")

    def _edit_from_table(self):
        sel = self._tree.selection()
        if not sel:
            return
        row = self._rows[self._tree.index(sel[0])]
        self._on_port_click(int(row.get("port_id", 1)))

    # ── Table ─────────────────────────────────────────────────────────────────
    def _refresh_table(self):
        for item in self._tree.get_children():
            self._tree.delete(item)
        for row in self._rows:
            mode = row.get("mode", "")
            self._tree.insert("", "end", values=(
                row.get("port_id", ""),
                row.get("pin", ""),
                row.get("pin_label", ""),
                mode,
                MODE_LABELS.get(mode, mode),
                "Yes" if str(row.get("enabled", "true")).lower() == "true" else "No",
                row.get("description", ""),
            ), tags=(mode,))

    # ── JSON ──────────────────────────────────────────────────────────────────
    def _refresh_json_preview(self):
        txt = json.dumps(build_json_payload(self._rows), indent=2)
        self._json_txt.configure(state="normal")
        self._json_txt.delete("1.0", "end")
        self._json_txt.insert("1.0", txt)
        self._json_txt.configure(state="disabled")

    def _copy_json(self):
        self.clipboard_clear()
        self.clipboard_append(json.dumps(build_json_payload(self._rows), indent=2))
        self._set_status("JSON copied to clipboard.")

    def _save_json(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("JSON files", "*.json")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(build_json_payload(self._rows), fh, indent=2)
        self._log(f"JSON saved: {path}", "success")

    # ── Log ───────────────────────────────────────────────────────────────────
    def _log(self, msg, level="info"):
        self._log_txt.configure(state="normal")
        self._log_txt.insert("end", f"[{_utc_now()}]  {msg}\n", level)
        self._log_txt.see("end")
        self._log_txt.configure(state="disabled")

    def _set_status(self, msg):
        self._status_var.set(msg)

    def _clear_log(self):
        self._log_txt.configure(state="normal")
        self._log_txt.delete("1.0", "end")
        self._log_txt.configure(state="disabled")

    # ── CSV ───────────────────────────────────────────────────────────────────
    def _apply_num_ports(self):
        try:
            n = int(self._nports_var.get())
            if n < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid", "Enter a positive integer.")
            return
        self._rows = default_rows(n)
        self._csv_lbl_var.set(f"({n} ports – defaults)")
        self._device.refresh(self._rows)
        self._refresh_table()
        self._refresh_json_preview()
        self._log(f"Generated default config for {n} port(s).", "info")

    def _load_csv(self):
        path = filedialog.askopenfilename(
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            rows = read_csv(path)
            for r in rows:
                r.setdefault("port_id", "1"); r.setdefault("pin", "1")
                r.setdefault("pin_label", ""); r.setdefault("pin_type", "")
                r.setdefault("configurable", "no")
                r.setdefault("mode", "digital_input")
                r.setdefault("enabled", "true")
                r.setdefault("description", "")
            self._rows     = rows
            self._csv_path = path
            self._csv_lbl_var.set(os.path.basename(path))
            self._device.refresh(rows)
            self._refresh_table()
            self._refresh_json_preview()
            self._log(f"Loaded {len(rows)} rows: {path}", "success")
        except Exception as exc:
            messagebox.showerror("CSV Error", str(exc))
            self._log(f"CSV error: {exc}", "error")

    def _save_csv(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        write_csv(path, self._rows)
        self._log(f"CSV saved: {path}", "success")

    def _reset_defaults(self):
        try:
            n = max(1, int(self._nports_var.get()))
        except ValueError:
            n = 8
        self._rows = default_rows(n)
        self._csv_lbl_var.set("(defaults restored)")
        self._device.refresh(self._rows)
        self._refresh_table()
        self._refresh_json_preview()
        self._log("Reset to defaults.", "warning")

    # ── REST ──────────────────────────────────────────────────────────────────
    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _get_client(self):
        return IOModuleClient(self._url_var.get().strip())

    def _test_connection(self):
        def task():
            self._log("Testing connection…", "muted")
            try:
                result = self._get_client().get_status()
                self._conn_lbl.configure(text="● Connected", fg=SUCCESS)
                self._log(f"Connected ✓  {json.dumps(result)}", "success")
                self._set_status("Connected")
            except requests.exceptions.ConnectionError:
                self._conn_lbl.configure(text="● Unreachable", fg=ERROR)
                self._log("Device unreachable.", "error")
            except Exception as exc:
                self._conn_lbl.configure(text="● Error", fg=WARNING)
                self._log(f"Error: {exc}", "error")
        self._bg(task)

    def _send_configure_all(self):
        def task():
            payload = build_json_payload(self._rows)
            self._log("POST /configure  →  all-ports JSON", "info")
            try:
                result = self._get_client().configure_all(payload)
                self._log(f"Configure All ✓  {json.dumps(result)}", "success")
                self._set_status("All ports configured.")
                messagebox.showinfo("Success",
                    f"All ports configured.\n\n{json.dumps(result, indent=2)}")
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable.", "error")
                messagebox.showerror("Error", "Cannot reach device.")
            except Exception as exc:
                self._log(f"Error: {exc}", "error")
                messagebox.showerror("Error", str(exc))
        self._bg(task)


# ─── Entry point ──────────────────────────────────────────────────────────────
def main():
    App().mainloop()


if __name__ == "__main__":
    main()
