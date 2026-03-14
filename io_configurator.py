#!/usr/bin/env python3
"""
I/O Module REST API Configurator
Configures industrial I/O module ports via REST API using CSV + JSON (IoT standards).

5-pin port wiring (per IEC 60947 / IO-Link spec):
  Pin 1 → 24 V supply           (fixed – not configurable)
  Pin 2 → Signal: DI / DO / DI+DO (configurable)
  Pin 3 → GND / 0 V             (fixed – not configurable)
  Pin 4 → IO-Link / DI / DO / Auxiliary (configurable)
  Pin 5 → GND / 0 V             (fixed – not configurable)
"""

import csv
import json
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import requests

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

APP_TITLE    = "I/O Module REST API Configurator"
DEFAULT_URL  = "http://192.168.1.100"
API_VERSION  = "v1"

# ── Pin meta-data ────────────────────────────────────────────────────────────
# Each entry: (pin_label, pin_type, configurable, [available_modes])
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
    "digital_input_output": "Digital Input + Output",
    "io_link":              "IO-Link",
    "auxiliary":            "Auxiliary",
    "24v_power":            "24 V Power",
    "ground":               "GND / 0 V",
}

# Default mode for each configurable pin
PIN_DEFAULT_MODE = {
    "2": "digital_input_output",   # pin 2 defaults to DI+DO
    "4": "io_link",                # pin 4 defaults to IO-Link
}

# Fixed mode for non-configurable pins
PIN_FIXED_MODE = {
    "1": "24v_power",
    "3": "ground",
    "5": "ground",
}

# CSV column headers
CSV_HEADERS = ["port_id", "pin", "pin_label", "pin_type",
               "configurable", "mode", "enabled", "description"]

# REST endpoints
EP_CONFIGURE_ALL  = "/{api}/iomodule/ports/configure"
EP_CONFIGURE_PORT = "/{api}/iomodule/ports/{port_id}"
EP_STATUS         = "/{api}/iomodule/status"
EP_UPLOAD_CSV     = "/{api}/iomodule/upload/csv"

# ---------------------------------------------------------------------------
# Colour palette (dark-industrial)
# ---------------------------------------------------------------------------
BG_MAIN       = "#1E2329"
BG_PANEL      = "#252B33"
BG_CARD       = "#2D3440"
FG_TEXT       = "#E8EDF3"
FG_MUTED      = "#8B95A3"
ACCENT        = "#0078D4"
ACCENT_HOVER  = "#1084DE"
SUCCESS       = "#28A745"
WARNING       = "#FFC107"
ERROR         = "#DC3545"
C_POWER       = "#F4C430"   # 24 V – gold
C_GND         = "#607080"   # GND  – steel grey
C_IO_LINK     = "#9B59B6"   # IO-Link – purple
C_DI          = "#3498DB"   # Digital Input – blue
C_DO          = "#2ECC71"   # Digital Output – green
C_DIO         = "#00BCD4"   # DI+DO – cyan
C_AUX         = "#FF7043"   # Auxiliary – deep orange
C_DISABLED    = FG_MUTED


# ---------------------------------------------------------------------------
# Data Model
# ---------------------------------------------------------------------------

def make_port_rows(port_id: int = 1) -> list[dict]:
    """Return the 5 rows that represent a single port."""
    rows = []
    for pin_str, (pin_label, pin_type, configurable, _) in PIN_DEFS.items():
        if configurable:
            mode = PIN_DEFAULT_MODE[pin_str]
            enabled = "true"
        else:
            mode = PIN_FIXED_MODE[pin_str]
            enabled = "true"   # power & ground are always present

        rows.append({
            "port_id":     str(port_id),
            "pin":         pin_str,
            "pin_label":   pin_label,
            "pin_type":    pin_type,
            "configurable": "yes" if configurable else "no",
            "mode":        mode,
            "enabled":     enabled,
            "description": f"Port {port_id} · Pin {pin_str} – {MODE_LABELS[mode]}",
        })
    return rows


def default_rows(num_ports: int = 1) -> list[dict]:
    rows = []
    for p in range(1, num_ports + 1):
        rows.extend(make_port_rows(p))
    return rows


def build_json_payload(rows: list[dict]) -> dict:
    """
    Aggregate rows into an IoT-standard JSON payload.
    One entry per port_id; each port has a 'pins' array.
    """
    ports: dict[str, dict] = {}
    for row in rows:
        pid  = str(row.get("port_id", "1"))
        pin  = str(row.get("pin", ""))
        mode = row.get("mode", "")
        enabled = str(row.get("enabled", "true")).lower() == "true"
        pin_type = row.get("pin_type", "")
        configurable = row.get("configurable", "no") == "yes"

        if pid not in ports:
            ports[pid] = {"port_id": pid, "pins": []}

        pin_entry = {
            "pin":          pin,
            "pin_label":    row.get("pin_label", ""),
            "pin_type":     pin_type,
            "configurable": configurable,
            "mode":         mode,
            "mode_label":   MODE_LABELS.get(mode, mode),
            "enabled":      enabled,
            "description":  row.get("description", ""),
        }
        ports[pid]["pins"].append(pin_entry)

    return {
        "schema":    "io-module-config/1.0",
        "timestamp": _utc_now(),
        "standard":  "IEC-60947 / IO-Link Rev 1.1",
        "api":       API_VERSION,
        "ports":     list(ports.values()),
    }


def _utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# REST Client
# ---------------------------------------------------------------------------

class IOModuleClient:
    def __init__(self, base_url: str, timeout: int = 10):
        self.base_url = base_url.rstrip("/")
        self.timeout  = timeout
        self.session  = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept":       "application/json",
            "User-Agent":   "IOModuleConfigurator/1.0",
        })

    def _url(self, tpl: str, **kw) -> str:
        return self.base_url + tpl.format(api=API_VERSION, **kw)

    def get_status(self) -> dict:
        r = self.session.get(self._url(EP_STATUS), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def configure_all(self, payload: dict) -> dict:
        r = self.session.post(self._url(EP_CONFIGURE_ALL),
                              json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def configure_port(self, port_id: str, payload: dict) -> dict:
        r = self.session.put(self._url(EP_CONFIGURE_PORT, port_id=port_id),
                             json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def upload_csv(self, csv_path: str) -> dict:
        url = self._url(EP_UPLOAD_CSV)
        with open(csv_path, "rb") as fh:
            hdrs  = {k: v for k, v in self.session.headers.items()
                     if k.lower() != "content-type"}
            files = {"file": (os.path.basename(csv_path), fh, "text/csv")}
            r = self.session.post(url, files=files,
                                  headers=hdrs, timeout=self.timeout)
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------

def read_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def write_csv(path: str, rows: list[dict]):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_HEADERS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in CSV_HEADERS})


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1160x800")
        self.minsize(960, 660)
        self.configure(bg=BG_MAIN)
        self.resizable(True, True)

        self._rows: list[dict]           = default_rows(1)
        self._client: IOModuleClient | None = None
        self._csv_path: str              = ""

        self._apply_styles()
        self._build_ui()
        self._refresh_table()
        self._refresh_json_preview()

    # ── styles ───────────────────────────────────────────────────────────────

    def _apply_styles(self):
        s = ttk.Style(self)
        s.theme_use("clam")

        s.configure(".",        background=BG_MAIN,  foreground=FG_TEXT,
                    fieldbackground=BG_CARD, font=("Segoe UI", 10))
        s.configure("TFrame",  background=BG_MAIN)
        s.configure("TLabel",  background=BG_MAIN,  foreground=FG_TEXT)
        s.configure("Muted.TLabel", background=BG_PANEL, foreground=FG_MUTED,
                    font=("Segoe UI", 9))

        s.configure("TEntry", fieldbackground=BG_CARD, foreground=FG_TEXT,
                    insertcolor=FG_TEXT, borderwidth=1, relief="flat")

        for name, bg, fg, active in [
            ("TButton",         ACCENT,   "white",  ACCENT_HOVER),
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
                    font=("Segoe UI", 10), rowheight=30)
        s.configure("Treeview.Heading", background=BG_PANEL, foreground=FG_MUTED,
                    font=("Segoe UI", 9, "bold"), borderwidth=0)
        s.map("Treeview",
              background=[("selected", ACCENT)],
              foreground=[("selected", "white")])

        s.configure("TCombobox",
                    fieldbackground=BG_CARD, foreground=FG_TEXT,
                    selectbackground=ACCENT, selectforeground="white")
        s.configure("TCheckbutton", background=BG_PANEL, foreground=FG_TEXT)
        s.configure("TScrollbar", background=BG_PANEL, troughcolor=BG_MAIN,
                    arrowcolor=FG_MUTED, borderwidth=0)

    # ── top-level layout ─────────────────────────────────────────────────────

    def _build_ui(self):
        # Header
        hdr = tk.Frame(self, bg=BG_PANEL, height=58)
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="  I/O Module REST API Configurator",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 14, "bold")).pack(side="left", pady=12)
        tk.Label(hdr, text="5-pin port · IEC-60947 · IO-Link · JSON/CSV",
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=12)

        self._conn_lbl = tk.Label(hdr, text="● Disconnected",
                                  bg=BG_PANEL, fg=ERROR, font=("Segoe UI", 9))
        self._conn_lbl.pack(side="right", padx=16)

        # Notebook
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=8)

        self._tab_cfg  = ttk.Frame(nb)
        self._tab_json = ttk.Frame(nb)
        self._tab_log  = ttk.Frame(nb)

        nb.add(self._tab_cfg,  text="  Port Configuration  ")
        nb.add(self._tab_json, text="  JSON Preview  ")
        nb.add(self._tab_log,  text="  Activity Log  ")

        self._build_config_tab(self._tab_cfg)
        self._build_json_tab(self._tab_json)
        self._build_log_tab(self._tab_log)

        # Status bar
        bar = tk.Frame(self, bg=BG_PANEL, height=28)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self._status_var = tk.StringVar(value="Ready")
        tk.Label(bar, textvariable=self._status_var,
                 bg=BG_PANEL, fg=FG_MUTED, font=("Segoe UI", 9)
                 ).pack(side="left", padx=10, pady=4)

    # ── config tab ───────────────────────────────────────────────────────────

    def _build_config_tab(self, parent):

        # ── connection bar ──────────────────────────────────────────────────
        cf = tk.Frame(parent, bg=BG_PANEL, pady=8)
        cf.pack(fill="x", padx=8, pady=(8, 4))

        tk.Label(cf, text="Device URL:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(12, 4), sticky="w")
        self._url_var = tk.StringVar(value=DEFAULT_URL)
        tk.Entry(cf, textvariable=self._url_var, width=34,
                 bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                 relief="flat", font=("Segoe UI", 10)
                 ).grid(row=0, column=1, padx=4, ipady=4)
        ttk.Button(cf, text="Test Connection",
                   command=self._test_connection
                   ).grid(row=0, column=2, padx=8)
        tk.Label(cf, text="Timeout (s):", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=3, padx=(16, 4))
        self._timeout_var = tk.StringVar(value="10")
        tk.Entry(cf, textvariable=self._timeout_var, width=5,
                 bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                 relief="flat", font=("Segoe UI", 10)
                 ).grid(row=0, column=4, ipady=4)

        # ── port-count row ──────────────────────────────────────────────────
        pf = tk.Frame(parent, bg=BG_PANEL, pady=6)
        pf.pack(fill="x", padx=8, pady=2)

        tk.Label(pf, text="Number of ports:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(12, 4), sticky="w")
        self._nports_var = tk.StringVar(value="1")
        tk.Entry(pf, textvariable=self._nports_var, width=5,
                 bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                 relief="flat", font=("Segoe UI", 10)
                 ).grid(row=0, column=1, padx=4, ipady=4, sticky="w")
        ttk.Button(pf, text="Apply",
                   command=self._apply_num_ports
                   ).grid(row=0, column=2, padx=6)

        tk.Label(pf, text="(each port = 5 pins: 24V · DI/DO/DIO · GND · IO-Link/DI/DO/Aux · GND)",
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 8, "italic")
                 ).grid(row=0, column=3, padx=(16, 0), sticky="w")

        # ── CSV bar ─────────────────────────────────────────────────────────
        xf = tk.Frame(parent, bg=BG_PANEL, pady=6)
        xf.pack(fill="x", padx=8, pady=2)

        tk.Label(xf, text="CSV:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(12, 4), sticky="w")
        self._csv_lbl_var = tk.StringVar(value="(no file – using defaults)")
        tk.Label(xf, textvariable=self._csv_lbl_var,
                 bg=BG_PANEL, fg=FG_TEXT, font=("Segoe UI", 9)
                 ).grid(row=0, column=1, padx=4, sticky="w")
        ttk.Button(xf, text="Load CSV",
                   command=self._load_csv).grid(row=0, column=2, padx=6)
        ttk.Button(xf, text="Save CSV",
                   command=self._save_csv).grid(row=0, column=3, padx=4)
        ttk.Button(xf, text="Reset Defaults", style="Warning.TButton",
                   command=self._reset_defaults).grid(row=0, column=4, padx=4)

        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=8, pady=4)

        # ── legend ──────────────────────────────────────────────────────────
        leg = tk.Frame(parent, bg=BG_MAIN)
        leg.pack(fill="x", padx=12, pady=(0, 6))
        items = [
            ("● 24V Power",           C_POWER),
            ("● GND / 0V",            C_GND),
            ("● IO-Link",             C_IO_LINK),
            ("● Digital Input",       C_DI),
            ("● Digital Output",      C_DO),
            ("● DI + DO",             C_DIO),
            ("● Auxiliary",           C_AUX),
            ("● Disabled",            C_DISABLED),
        ]
        for txt, col in items:
            tk.Label(leg, text=txt, bg=BG_MAIN, fg=col,
                     font=("Segoe UI", 9)).pack(side="left", padx=8)

        # ── pin diagram (static reference) ──────────────────────────────────
        diag = tk.Frame(parent, bg=BG_CARD, pady=6, padx=12)
        diag.pack(fill="x", padx=8, pady=(0, 6))
        tk.Label(diag, text="5-Pin Port Wiring (M12, A-coded):",
                 bg=BG_CARD, fg=FG_MUTED,
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 16))
        pin_info = [
            ("Pin 1", "24 V",             C_POWER),
            ("Pin 2", "DI / DO / DI+DO",  C_DIO),
            ("Pin 3", "GND / 0 V",        C_GND),
            ("Pin 4", "IO-Link / DI / DO / Aux", C_IO_LINK),
            ("Pin 5", "GND / 0 V",        C_GND),
        ]
        for pn, pl, col in pin_info:
            cell = tk.Frame(diag, bg=BG_CARD)
            cell.pack(side="left", padx=10)
            tk.Label(cell, text=pn, bg=BG_CARD, fg=FG_MUTED,
                     font=("Segoe UI", 8, "bold")).pack()
            tk.Label(cell, text=pl, bg=BG_CARD, fg=col,
                     font=("Segoe UI", 8)).pack()

        # ── table ────────────────────────────────────────────────────────────
        tbl = tk.Frame(parent, bg=BG_MAIN)
        tbl.pack(fill="both", expand=True, padx=8, pady=4)

        cols = ("port_id", "pin", "pin_label", "pin_type",
                "mode", "mode_label", "configurable", "enabled", "description")
        self._tree = ttk.Treeview(tbl, columns=cols, show="headings",
                                  selectmode="browse")
        col_cfg = [
            ("port_id",     "Port",         56),
            ("pin",         "Pin #",        50),
            ("pin_label",   "Pin Label",   110),
            ("pin_type",    "Type",         76),
            ("mode",        "Mode (raw)",  150),
            ("mode_label",  "Mode Label",  170),
            ("configurable","Config?",      68),
            ("enabled",     "Enabled",      68),
            ("description", "Description", 310),
        ]
        for cid, hd, w in col_cfg:
            self._tree.heading(cid, text=hd)
            self._tree.column(cid, width=w,
                              anchor="w" if cid == "description" else "center")

        vsb = ttk.Scrollbar(tbl, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self._tree.bind("<Double-1>", self._on_row_dblclick)

        # ── action buttons ───────────────────────────────────────────────────
        bf = tk.Frame(parent, bg=BG_MAIN, pady=8)
        bf.pack(fill="x", padx=8)
        ttk.Button(bf, text="Configure All Ports  ▶  POST JSON",
                   style="Success.TButton",
                   command=self._send_configure_all).pack(side="left", padx=6)
        ttk.Button(bf, text="Upload CSV to Device",
                   command=self._send_upload_csv).pack(side="left", padx=6)
        ttk.Button(bf, text="Fetch Device Status",
                   command=self._fetch_status).pack(side="left", padx=6)
        ttk.Button(bf, text="Edit Selected Row",
                   style="Warning.TButton",
                   command=self._edit_selected).pack(side="right", padx=6)

    # ── json tab ─────────────────────────────────────────────────────────────

    def _build_json_tab(self, parent):
        hdr = tk.Frame(parent, bg=BG_PANEL, pady=6)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  JSON Payload  (IoT REST body sent to device)",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=10)
        ttk.Button(hdr, text="Refresh",
                   command=self._refresh_json_preview).pack(side="right", padx=10)
        ttk.Button(hdr, text="Copy",
                   command=self._copy_json).pack(side="right", padx=4)
        ttk.Button(hdr, text="Save JSON",
                   command=self._save_json).pack(side="right", padx=4)

        self._json_txt = scrolledtext.ScrolledText(
            parent, font=("Consolas", 10), bg="#0D1117", fg="#C9D1D9",
            insertbackground=FG_TEXT, relief="flat",
            wrap="none", padx=12, pady=8)
        self._json_txt.pack(fill="both", expand=True, padx=8, pady=8)

    # ── log tab ──────────────────────────────────────────────────────────────

    def _build_log_tab(self, parent):
        hdr = tk.Frame(parent, bg=BG_PANEL, pady=6)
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

    # ── table helpers ─────────────────────────────────────────────────────────

    def _row_tag(self, row: dict) -> str:
        mode = row.get("mode", "")
        pin  = row.get("pin", "")
        en   = str(row.get("enabled", "true")).lower() == "true"
        if pin in ("1",):
            return "power"
        if pin in ("3", "5"):
            return "gnd"
        if not en:
            return "disabled"
        return {
            "io_link":              "io_link",
            "digital_input":        "d_in",
            "digital_output":       "d_out",
            "digital_input_output": "d_io",
            "auxiliary":            "aux",
        }.get(mode, "disabled")

    def _refresh_table(self):
        for item in self._tree.get_children():
            self._tree.delete(item)

        for row in self._rows:
            mode = row.get("mode", "")
            tag  = self._row_tag(row)
            self._tree.insert("", "end", values=(
                row.get("port_id",     ""),
                row.get("pin",         ""),
                row.get("pin_label",   ""),
                row.get("pin_type",    ""),
                mode,
                MODE_LABELS.get(mode, mode),
                row.get("configurable",""),
                "Yes" if str(row.get("enabled","true")).lower()=="true" else "No",
                row.get("description", ""),
            ), tags=(tag,))

        self._tree.tag_configure("power",    foreground=C_POWER)
        self._tree.tag_configure("gnd",      foreground=C_GND)
        self._tree.tag_configure("io_link",  foreground=C_IO_LINK)
        self._tree.tag_configure("d_in",     foreground=C_DI)
        self._tree.tag_configure("d_out",    foreground=C_DO)
        self._tree.tag_configure("d_io",     foreground=C_DIO)
        self._tree.tag_configure("aux",      foreground=C_AUX)
        self._tree.tag_configure("disabled", foreground=C_DISABLED)

    def _refresh_json_preview(self):
        payload = build_json_payload(self._rows)
        txt = json.dumps(payload, indent=2)
        self._json_txt.configure(state="normal")
        self._json_txt.delete("1.0", "end")
        self._json_txt.insert("1.0", txt)
        self._json_txt.configure(state="disabled")

    # ── logging / status ─────────────────────────────────────────────────────

    def _log(self, msg: str, level: str = "info"):
        self._log_txt.configure(state="normal")
        self._log_txt.insert("end", f"[{_utc_now()}]  {msg}\n", level)
        self._log_txt.see("end")
        self._log_txt.configure(state="disabled")

    def _set_status(self, msg: str):
        self._status_var.set(msg)

    def _clear_log(self):
        self._log_txt.configure(state="normal")
        self._log_txt.delete("1.0", "end")
        self._log_txt.configure(state="disabled")

    # ── CSV / file actions ────────────────────────────────────────────────────

    def _apply_num_ports(self):
        try:
            n = int(self._nports_var.get())
            if n < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid Input", "Enter a positive integer.")
            return
        self._rows = default_rows(n)
        self._csv_lbl_var.set(f"({n} port(s) – defaults)")
        self._refresh_table()
        self._refresh_json_preview()
        self._log(f"Generated default config for {n} port(s).", "info")

    def _load_csv(self):
        path = filedialog.askopenfilename(
            title="Open CSV Configuration",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            rows = read_csv(path)
            if not rows:
                messagebox.showwarning("Empty File", "CSV has no data rows.")
                return
            for i, r in enumerate(rows):
                r.setdefault("port_id",     "1")
                r.setdefault("pin",         "1")
                r.setdefault("pin_label",   "")
                r.setdefault("pin_type",    "")
                r.setdefault("configurable","no")
                r.setdefault("mode",        "digital_input")
                r.setdefault("enabled",     "false")
                r.setdefault("description", "")
            self._rows = rows
            self._csv_path = path
            self._csv_lbl_var.set(os.path.basename(path))
            self._refresh_table()
            self._refresh_json_preview()
            self._log(f"Loaded CSV ({len(rows)} rows): {path}", "success")
            self._set_status(f"Loaded {len(rows)} rows from {os.path.basename(path)}")
        except Exception as exc:
            messagebox.showerror("CSV Error", str(exc))
            self._log(f"CSV load error: {exc}", "error")

    def _save_csv(self):
        path = filedialog.asksaveasfilename(
            title="Save CSV Configuration",
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")])
        if not path:
            return
        try:
            write_csv(path, self._rows)
            self._csv_path = path
            self._csv_lbl_var.set(os.path.basename(path))
            self._log(f"CSV saved: {path}", "success")
            self._set_status(f"Saved → {os.path.basename(path)}")
        except Exception as exc:
            messagebox.showerror("Save Error", str(exc))
            self._log(f"CSV save error: {exc}", "error")

    def _reset_defaults(self):
        try:
            n = max(1, int(self._nports_var.get()))
        except ValueError:
            n = 1
        self._rows = default_rows(n)
        self._csv_path = ""
        self._csv_lbl_var.set("(defaults restored)")
        self._refresh_table()
        self._refresh_json_preview()
        self._log("Reset to defaults.", "warning")

    def _copy_json(self):
        payload = build_json_payload(self._rows)
        self.clipboard_clear()
        self.clipboard_append(json.dumps(payload, indent=2))
        self._set_status("JSON copied to clipboard.")

    def _save_json(self):
        path = filedialog.asksaveasfilename(
            title="Save JSON Payload",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(build_json_payload(self._rows), fh, indent=2)
            self._log(f"JSON saved: {path}", "success")
        except Exception as exc:
            messagebox.showerror("Save Error", str(exc))

    # ── REST actions (threaded) ───────────────────────────────────────────────

    def _bg(self, fn):
        threading.Thread(target=fn, daemon=True).start()

    def _get_client(self) -> IOModuleClient:
        try:
            timeout = int(self._timeout_var.get())
        except ValueError:
            timeout = 10
        return IOModuleClient(self._url_var.get().strip(), timeout)

    def _test_connection(self):
        def task():
            self._set_status("Testing connection…")
            self._log("Testing connection…", "muted")
            try:
                result = self._get_client().get_status()
                self._conn_lbl.configure(text="● Connected", fg=SUCCESS)
                self._log(f"Connected  ✓  {json.dumps(result)}", "success")
                self._set_status("Connected")
            except requests.exceptions.ConnectionError:
                self._conn_lbl.configure(text="● Unreachable", fg=ERROR)
                self._log("Device unreachable – check URL.", "error")
                self._set_status("Unreachable")
            except Exception as exc:
                self._conn_lbl.configure(text="● Error", fg=WARNING)
                self._log(f"Connection error: {exc}", "error")
                self._set_status("Error")
        self._bg(task)

    def _send_configure_all(self):
        def task():
            payload = build_json_payload(self._rows)
            self._set_status("Sending configuration…")
            self._log("POST /configure  →  all-ports JSON payload", "info")
            self._log(json.dumps(payload, indent=2), "muted")
            try:
                result = self._get_client().configure_all(payload)
                self._log(f"Configure All  ✓  {json.dumps(result)}", "success")
                self._set_status("All ports configured.")
                messagebox.showinfo("Success",
                    "All ports configured successfully.\n\n"
                    f"Response:\n{json.dumps(result, indent=2)}")
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable.", "error")
                self._set_status("Connection failed.")
                messagebox.showerror("Connection Error",
                    "Cannot reach device.\nVerify URL and network.")
            except requests.exceptions.HTTPError as exc:
                self._log(f"HTTP {exc.response.status_code}: {exc}", "error")
                messagebox.showerror("HTTP Error", str(exc))
            except Exception as exc:
                self._log(f"Error: {exc}", "error")
                messagebox.showerror("Error", str(exc))
        self._bg(task)

    def _send_upload_csv(self):
        if not self._csv_path:
            import tempfile
            tmp = tempfile.mktemp(suffix=".csv")
            write_csv(tmp, self._rows)
            self._csv_path = tmp
            self._log(f"Auto-generated CSV: {tmp}", "warning")

        def task():
            self._set_status("Uploading CSV…")
            self._log(f"POST /upload/csv  →  {self._csv_path}", "info")
            try:
                result = self._get_client().upload_csv(self._csv_path)
                self._log(f"Upload  ✓  {json.dumps(result)}", "success")
                self._set_status("CSV uploaded.")
                messagebox.showinfo("Success",
                    f"CSV uploaded.\n\n{json.dumps(result, indent=2)}")
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable.", "error")
                messagebox.showerror("Error", "Device unreachable.")
            except Exception as exc:
                self._log(f"Upload error: {exc}", "error")
                messagebox.showerror("Error", str(exc))
        self._bg(task)

    def _fetch_status(self):
        def task():
            self._set_status("Fetching status…")
            self._log("GET /status", "info")
            try:
                result = self._get_client().get_status()
                self._log(f"Status:\n{json.dumps(result, indent=2)}", "success")
                self._set_status("Status fetched.")
                messagebox.showinfo("Device Status",
                    json.dumps(result, indent=2))
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable.", "error")
                messagebox.showerror("Error", "Device unreachable.")
            except Exception as exc:
                self._log(f"Status error: {exc}", "error")
                messagebox.showerror("Error", str(exc))
        self._bg(task)

    # ── row editor ────────────────────────────────────────────────────────────

    def _edit_selected(self):
        sel = self._tree.selection()
        if not sel:
            messagebox.showinfo("No Selection", "Select a row to edit.")
            return
        self._open_editor(self._tree.index(sel[0]))

    def _on_row_dblclick(self, event):
        item = self._tree.identify_row(event.y)
        if item:
            self._open_editor(self._tree.index(item))

    def _open_editor(self, idx: int):
        row = self._rows[idx]
        pin_str      = str(row.get("pin", "1"))
        configurable = row.get("configurable", "no") == "yes"

        win = tk.Toplevel(self)
        win.title(f"Pin {pin_str}  ·  Port {row.get('port_id','?')}")
        win.configure(bg=BG_PANEL)
        win.resizable(False, False)
        win.grab_set()

        def lbl(text, r, fg=FG_MUTED):
            tk.Label(win, text=text, bg=BG_PANEL, fg=fg,
                     font=("Segoe UI", 9)).grid(row=r, column=0,
                                                 sticky="e", padx=16, pady=8)

        # Read-only fields
        for i, (label, key) in enumerate([("Port ID:", "port_id"),
                                           ("Pin #:",   "pin"),
                                           ("Label:",   "pin_label"),
                                           ("Type:",    "pin_type")]):
            lbl(label, i)
            tk.Label(win, text=str(row.get(key, "")),
                     bg=BG_CARD, fg=FG_TEXT, font=("Segoe UI", 10),
                     width=30, anchor="w", padx=6
                     ).grid(row=i, column=1, padx=12, pady=6, ipady=3, sticky="w")

        row_offset = 4

        if configurable:
            # Mode selector
            lbl("Mode:", row_offset)
            _, _, _, modes = PIN_DEFS[pin_str]
            mode_var = tk.StringVar(value=row.get("mode", modes[0]))
            cb = ttk.Combobox(win, textvariable=mode_var,
                              values=modes, state="readonly", width=30)
            cb.grid(row=row_offset, column=1, padx=12, pady=8, sticky="w")
            row_offset += 1

            # Enabled toggle
            lbl("Enabled:", row_offset)
            en_var = tk.BooleanVar(
                value=str(row.get("enabled", "true")).lower() == "true")
            ttk.Checkbutton(win, variable=en_var
                            ).grid(row=row_offset, column=1,
                                   padx=12, sticky="w")
            row_offset += 1

            # Description
            lbl("Description:", row_offset)
            desc_var = tk.StringVar(value=row.get("description", ""))
            tk.Entry(win, textvariable=desc_var, width=32,
                     bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                     relief="flat", font=("Segoe UI", 10)
                     ).grid(row=row_offset, column=1, padx=12, pady=8,
                            ipady=4, sticky="w")
            row_offset += 1

            def save():
                row["mode"]        = mode_var.get()
                row["enabled"]     = "true" if en_var.get() else "false"
                row["description"] = desc_var.get()
                # Keep mode_label in sync inside description auto-update
                if not desc_var.get().strip():
                    row["description"] = (
                        f"Port {row['port_id']} · Pin {pin_str} – "
                        f"{MODE_LABELS.get(mode_var.get(), mode_var.get())}"
                    )
                self._rows[idx] = row
                self._refresh_table()
                self._refresh_json_preview()
                self._log(
                    f"Updated Port {row['port_id']} Pin {pin_str}: "
                    f"mode={row['mode']}  enabled={row['enabled']}", "info")
                win.destroy()
        else:
            # Fixed pin – inform user
            tk.Label(win,
                     text=f"Pin {pin_str} is fixed ({MODE_LABELS.get(row.get('mode',''), '')})\n"
                          "and cannot be reconfigured.",
                     bg=BG_PANEL, fg=WARNING,
                     font=("Segoe UI", 10, "italic"),
                     justify="left"
                     ).grid(row=row_offset, column=0, columnspan=2,
                            padx=16, pady=12, sticky="w")
            row_offset += 1

            def save():
                win.destroy()

        # Buttons
        ttk.Button(win, text="Save Changes" if configurable else "Close",
                   style="Success.TButton",
                   command=save).grid(row=row_offset, column=1,
                                      sticky="e", padx=12, pady=14)
        if configurable:
            ttk.Button(win, text="Cancel",
                       command=win.destroy
                       ).grid(row=row_offset, column=0,
                              sticky="e", padx=12, pady=14)

        # Size to content
        win.update_idletasks()
        win.geometry(f"460x{win.winfo_reqheight() + 20}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    App().mainloop()


if __name__ == "__main__":
    main()
