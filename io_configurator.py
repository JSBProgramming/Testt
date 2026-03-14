#!/usr/bin/env python3
"""
I/O Module REST API Configurator
Configures industrial I/O module ports via REST API using CSV + JSON (IoT standards).

Supported pin modes:
  Pin 2 → Digital Input / Digital Output
  Pin 4 → IO-Link / Digital Input / Digital Output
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

APP_TITLE = "I/O Module REST API Configurator"
DEFAULT_BASE_URL = "http://192.168.1.100"
API_VERSION = "v1"

# Valid modes per pin (IoT / IEC-62541-style)
PIN_CAPABILITIES = {
    "1": ["digital_input", "digital_output"],
    "2": ["digital_input", "digital_output"],
    "3": ["digital_input", "digital_output"],
    "4": ["io_link", "digital_input", "digital_output"],
    "5": ["digital_input", "digital_output"],
    "6": ["digital_input", "digital_output"],
    "7": ["digital_input", "digital_output"],
    "8": ["digital_input", "digital_output"],
}

MODE_LABELS = {
    "digital_input": "Digital Input",
    "digital_output": "Digital Output",
    "io_link": "IO-Link",
}

# Default CSV column headers
CSV_HEADERS = ["port", "pin", "mode", "enabled", "description"]

# IoT REST endpoints
ENDPOINT_CONFIGURE_ALL = "/{api}/iomodule/ports/configure"
ENDPOINT_CONFIGURE_PORT = "/{api}/iomodule/ports/{pin}"
ENDPOINT_STATUS = "/{api}/iomodule/status"
ENDPOINT_UPLOAD_CSV = "/{api}/iomodule/upload/csv"

# ---------------------------------------------------------------------------
# Colour palette (dark-industrial theme)
# ---------------------------------------------------------------------------
BG_MAIN = "#1E2329"
BG_PANEL = "#252B33"
BG_CARD = "#2D3440"
FG_TEXT = "#E8EDF3"
FG_MUTED = "#8B95A3"
ACCENT = "#0078D4"
ACCENT_HOVER = "#1084DE"
SUCCESS = "#28A745"
WARNING = "#FFC107"
ERROR = "#DC3545"
IO_LINK_COLOR = "#9B59B6"


# ---------------------------------------------------------------------------
# Data Model
# ---------------------------------------------------------------------------

def default_port_rows():
    """Return the default 8-port configuration matching the spec."""
    rows = []
    for pin in range(1, 9):
        pin_str = str(pin)
        caps = PIN_CAPABILITIES.get(pin_str, ["digital_input", "digital_output"])
        # Each capability becomes its own row (one mode per row)
        for mode in caps:
            rows.append({
                "port": len(rows) + 1,
                "pin": pin_str,
                "mode": mode,
                "enabled": "true" if pin in (2, 4) else "false",
                "description": f"Pin {pin} – {MODE_LABELS[mode]}",
            })
    return rows


def build_json_payload(rows):
    """Convert list of config rows → IoT-standard JSON payload."""
    ports = {}
    for row in rows:
        pin = str(row.get("pin", ""))
        mode = row.get("mode", "")
        enabled = str(row.get("enabled", "false")).lower() == "true"
        desc = row.get("description", "")

        if pin not in ports:
            ports[pin] = {
                "pin": pin,
                "capabilities": PIN_CAPABILITIES.get(pin, []),
                "modes": [],
                "description": desc,
            }
        if mode and mode not in [m["type"] for m in ports[pin]["modes"]]:
            ports[pin]["modes"].append({
                "type": mode,
                "enabled": enabled,
                "label": MODE_LABELS.get(mode, mode),
            })

    return {
        "schema": "io-module-config/1.0",
        "timestamp": _utc_now(),
        "device": {
            "api_version": API_VERSION,
            "standard": "IEC-62541",
        },
        "ports": list(ports.values()),
    }


def _utc_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# REST API Client
# ---------------------------------------------------------------------------

class IOModuleClient:
    def __init__(self, base_url: str, timeout: int = 10):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "IOModuleConfigurator/1.0",
        })

    def _url(self, endpoint: str) -> str:
        return self.base_url + endpoint.format(api=API_VERSION)

    def get_status(self):
        url = self._url(ENDPOINT_STATUS)
        resp = self.session.get(url, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def configure_all(self, payload: dict):
        url = self._url(ENDPOINT_CONFIGURE_ALL)
        resp = self.session.post(url, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def configure_port(self, pin: str, port_payload: dict):
        url = self._url(ENDPOINT_CONFIGURE_PORT).format(api=API_VERSION, pin=pin)
        resp = self.session.put(url, json=port_payload, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def upload_csv(self, csv_path: str):
        url = self._url(ENDPOINT_UPLOAD_CSV)
        with open(csv_path, "rb") as fh:
            files = {"file": (os.path.basename(csv_path), fh, "text/csv")}
            headers = {k: v for k, v in self.session.headers.items()
                       if k.lower() != "content-type"}
            resp = self.session.post(url, files=files, headers=headers,
                                     timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def read_csv(path: str):
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for r in reader:
            rows.append(dict(r))
    return rows


def write_csv(path: str, rows: list):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_HEADERS)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in CSV_HEADERS})


# ---------------------------------------------------------------------------
# GUI Application
# ---------------------------------------------------------------------------

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1100x780")
        self.minsize(900, 640)
        self.configure(bg=BG_MAIN)
        self.resizable(True, True)

        self._rows: list[dict] = default_port_rows()
        self._client: IOModuleClient | None = None
        self._csv_path: str = ""

        self._apply_styles()
        self._build_ui()
        self._refresh_table()
        self._refresh_json_preview()

    # ------------------------------------------------------------------ styles

    def _apply_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")

        style.configure(".", background=BG_MAIN, foreground=FG_TEXT,
                         fieldbackground=BG_CARD, font=("Segoe UI", 10))

        style.configure("TFrame", background=BG_MAIN)
        style.configure("Card.TFrame", background=BG_PANEL,
                         relief="flat", borderwidth=1)

        style.configure("TLabel", background=BG_MAIN, foreground=FG_TEXT)
        style.configure("Muted.TLabel", background=BG_MAIN, foreground=FG_MUTED,
                         font=("Segoe UI", 9))
        style.configure("Title.TLabel", background=BG_MAIN, foreground=FG_TEXT,
                         font=("Segoe UI", 13, "bold"))
        style.configure("Section.TLabel", background=BG_PANEL, foreground=FG_TEXT,
                         font=("Segoe UI", 10, "bold"))

        style.configure("TEntry", fieldbackground=BG_CARD, foreground=FG_TEXT,
                         insertcolor=FG_TEXT, borderwidth=1, relief="flat")
        style.map("TEntry", fieldbackground=[("focus", BG_CARD)])

        style.configure("TButton", background=ACCENT, foreground="white",
                         borderwidth=0, focusthickness=0, font=("Segoe UI", 10))
        style.map("TButton",
                  background=[("active", ACCENT_HOVER), ("disabled", BG_CARD)],
                  foreground=[("disabled", FG_MUTED)])

        style.configure("Success.TButton", background=SUCCESS, foreground="white")
        style.map("Success.TButton",
                  background=[("active", "#218838")])

        style.configure("Warning.TButton", background=WARNING, foreground=BG_MAIN)
        style.map("Warning.TButton",
                  background=[("active", "#E0A800")])

        style.configure("Danger.TButton", background=ERROR, foreground="white")
        style.map("Danger.TButton",
                  background=[("active", "#C82333")])

        style.configure("TNotebook", background=BG_MAIN, borderwidth=0)
        style.configure("TNotebook.Tab", background=BG_PANEL, foreground=FG_MUTED,
                         padding=[14, 6], font=("Segoe UI", 10))
        style.map("TNotebook.Tab",
                  background=[("selected", BG_CARD)],
                  foreground=[("selected", FG_TEXT)])

        style.configure("Treeview", background=BG_CARD, foreground=FG_TEXT,
                         fieldbackground=BG_CARD, borderwidth=0,
                         font=("Segoe UI", 10), rowheight=28)
        style.configure("Treeview.Heading", background=BG_PANEL, foreground=FG_MUTED,
                         font=("Segoe UI", 9, "bold"), borderwidth=0)
        style.map("Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "white")])

        style.configure("TCombobox", fieldbackground=BG_CARD, foreground=FG_TEXT,
                         selectbackground=ACCENT, selectforeground="white")
        style.configure("TCheckbutton", background=BG_PANEL, foreground=FG_TEXT)

        style.configure("TScrollbar", background=BG_PANEL, troughcolor=BG_MAIN,
                         arrowcolor=FG_MUTED, borderwidth=0)

    # ------------------------------------------------------------------ layout

    def _build_ui(self):
        # Header bar
        hdr = tk.Frame(self, bg=BG_PANEL, height=56)
        hdr.pack(fill="x", side="top")
        hdr.pack_propagate(False)

        tk.Label(hdr, text="  I/O Module REST API Configurator",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 14, "bold")).pack(side="left", pady=10)
        tk.Label(hdr, text="IEC-62541 · JSON · CSV",
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=12, pady=10)

        # Status indicator top-right
        self._conn_dot = tk.Label(hdr, text="● Disconnected",
                                  bg=BG_PANEL, fg=ERROR,
                                  font=("Segoe UI", 9))
        self._conn_dot.pack(side="right", padx=16)

        # Main notebook
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=8)

        self._tab_config = ttk.Frame(nb)
        self._tab_json = ttk.Frame(nb)
        self._tab_log = ttk.Frame(nb)

        nb.add(self._tab_config, text="  Port Configuration  ")
        nb.add(self._tab_json,   text="  JSON Preview  ")
        nb.add(self._tab_log,    text="  Activity Log  ")

        self._build_config_tab(self._tab_config)
        self._build_json_tab(self._tab_json)
        self._build_log_tab(self._tab_log)

        # Bottom status bar
        bar = tk.Frame(self, bg=BG_PANEL, height=28)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self._status_var = tk.StringVar(value="Ready")
        tk.Label(bar, textvariable=self._status_var,
                 bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=10, pady=4)

    # ---------------------------------------------------------------- config tab

    def _build_config_tab(self, parent):
        parent.configure(style="TFrame")

        # ── Connection row ──────────────────────────────────────────────────
        conn_frame = tk.Frame(parent, bg=BG_PANEL, pady=8)
        conn_frame.pack(fill="x", padx=8, pady=(8, 4))

        tk.Label(conn_frame, text="Device URL:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(12, 4), sticky="w")
        self._url_var = tk.StringVar(value=DEFAULT_BASE_URL)
        url_entry = tk.Entry(conn_frame, textvariable=self._url_var, width=34,
                             bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                             relief="flat", font=("Segoe UI", 10))
        url_entry.grid(row=0, column=1, padx=4, ipady=4)

        ttk.Button(conn_frame, text="Test Connection",
                   command=self._test_connection).grid(row=0, column=2, padx=8)

        tk.Label(conn_frame, text="Timeout (s):", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=3, padx=(16, 4))
        self._timeout_var = tk.StringVar(value="10")
        tk.Entry(conn_frame, textvariable=self._timeout_var, width=5,
                 bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                 relief="flat", font=("Segoe UI", 10)).grid(row=0, column=4, ipady=4)

        # ── CSV row ─────────────────────────────────────────────────────────
        csv_frame = tk.Frame(parent, bg=BG_PANEL, pady=6)
        csv_frame.pack(fill="x", padx=8, pady=2)

        tk.Label(csv_frame, text="CSV File:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(12, 4), sticky="w")
        self._csv_var = tk.StringVar(value="(no file loaded — using defaults)")
        tk.Label(csv_frame, textvariable=self._csv_var,
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 9)).grid(row=0, column=1, padx=4, sticky="w")

        ttk.Button(csv_frame, text="Load CSV",
                   command=self._load_csv).grid(row=0, column=2, padx=6)
        ttk.Button(csv_frame, text="Save CSV",
                   command=self._save_csv).grid(row=0, column=3, padx=4)
        ttk.Button(csv_frame, text="Reset Defaults",
                   style="Warning.TButton",
                   command=self._reset_defaults).grid(row=0, column=4, padx=4)

        # ── Separator ───────────────────────────────────────────────────────
        ttk.Separator(parent, orient="horizontal").pack(fill="x", padx=8, pady=4)

        # ── Pin legend ──────────────────────────────────────────────────────
        legend = tk.Frame(parent, bg=BG_MAIN)
        legend.pack(fill="x", padx=12, pady=(0, 4))
        legends = [
            ("● IO-Link", IO_LINK_COLOR),
            ("● Digital Input", "#3498DB"),
            ("● Digital Output", "#2ECC71"),
            ("● Disabled", FG_MUTED),
        ]
        for txt, col in legends:
            tk.Label(legend, text=txt, bg=BG_MAIN, fg=col,
                     font=("Segoe UI", 9)).pack(side="left", padx=10)

        # ── Table ────────────────────────────────────────────────────────────
        tbl_frame = tk.Frame(parent, bg=BG_MAIN)
        tbl_frame.pack(fill="both", expand=True, padx=8, pady=4)

        cols = ("port", "pin", "mode", "label", "enabled", "description")
        self._tree = ttk.Treeview(tbl_frame, columns=cols, show="headings",
                                   selectmode="browse")

        col_cfg = [
            ("port",        "Port",        55),
            ("pin",         "Pin #",       60),
            ("mode",        "Mode (raw)",  130),
            ("label",       "Mode Label",  150),
            ("enabled",     "Enabled",     80),
            ("description", "Description", 340),
        ]
        for cid, heading, width in col_cfg:
            self._tree.heading(cid, text=heading)
            self._tree.column(cid, width=width, anchor="center" if cid != "description" else "w")

        vsb = ttk.Scrollbar(tbl_frame, orient="vertical",
                             command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)

        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self._tree.bind("<Double-1>", self._on_row_double_click)

        # ── Action buttons ───────────────────────────────────────────────────
        btn_frame = tk.Frame(parent, bg=BG_MAIN, pady=8)
        btn_frame.pack(fill="x", padx=8)

        ttk.Button(btn_frame, text="Configure All Ports (POST JSON)",
                   style="Success.TButton",
                   command=self._send_configure_all).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Upload CSV to Device",
                   command=self._send_upload_csv).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Fetch Device Status",
                   command=self._fetch_status).pack(side="left", padx=6)
        ttk.Button(btn_frame, text="Edit Selected Row",
                   style="Warning.TButton",
                   command=self._edit_selected).pack(side="right", padx=6)

    # ----------------------------------------------------------------- json tab

    def _build_json_tab(self, parent):
        parent.configure(style="TFrame")
        hdr = tk.Frame(parent, bg=BG_PANEL, pady=6)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  JSON Payload Preview (sent to REST API)",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=10)
        ttk.Button(hdr, text="Refresh",
                   command=self._refresh_json_preview).pack(side="right", padx=10)
        ttk.Button(hdr, text="Copy to Clipboard",
                   command=self._copy_json).pack(side="right", padx=4)
        ttk.Button(hdr, text="Save JSON",
                   command=self._save_json).pack(side="right", padx=4)

        self._json_text = scrolledtext.ScrolledText(
            parent, font=("Consolas", 10), bg="#0D1117", fg="#C9D1D9",
            insertbackground=FG_TEXT, relief="flat",
            wrap="none", padx=12, pady=8)
        self._json_text.pack(fill="both", expand=True, padx=8, pady=8)

    # ------------------------------------------------------------------ log tab

    def _build_log_tab(self, parent):
        parent.configure(style="TFrame")
        hdr = tk.Frame(parent, bg=BG_PANEL, pady=6)
        hdr.pack(fill="x")
        tk.Label(hdr, text="  Activity Log",
                 bg=BG_PANEL, fg=FG_TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=10)
        ttk.Button(hdr, text="Clear",
                   style="Danger.TButton",
                   command=self._clear_log).pack(side="right", padx=10)

        self._log_text = scrolledtext.ScrolledText(
            parent, font=("Consolas", 10), bg="#0D1117", fg="#C9D1D9",
            insertbackground=FG_TEXT, relief="flat",
            state="disabled", padx=12, pady=8)
        self._log_text.pack(fill="both", expand=True, padx=8, pady=8)

        self._log_text.tag_configure("info",    foreground="#58A6FF")
        self._log_text.tag_configure("success", foreground="#56D364")
        self._log_text.tag_configure("warning", foreground="#E3B341")
        self._log_text.tag_configure("error",   foreground="#F85149")
        self._log_text.tag_configure("muted",   foreground="#8B949E")

    # ---------------------------------------------------------------- helpers

    def _log(self, msg: str, level: str = "info"):
        self._log_text.configure(state="normal")
        self._log_text.insert("end", f"[{_utc_now()}] {msg}\n", level)
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _set_status(self, msg: str):
        self._status_var.set(msg)

    def _get_client(self) -> IOModuleClient:
        url = self._url_var.get().strip()
        try:
            timeout = int(self._timeout_var.get())
        except ValueError:
            timeout = 10
        self._client = IOModuleClient(url, timeout)
        return self._client

    def _refresh_table(self):
        for item in self._tree.get_children():
            self._tree.delete(item)

        for row in self._rows:
            mode = row.get("mode", "")
            enabled = str(row.get("enabled", "false")).lower() == "true"
            label = MODE_LABELS.get(mode, mode)
            pin = str(row.get("pin", ""))

            tag = "disabled"
            if enabled:
                if mode == "io_link":
                    tag = "io_link"
                elif mode == "digital_input":
                    tag = "d_in"
                else:
                    tag = "d_out"

            self._tree.insert("", "end", values=(
                row.get("port", ""),
                pin,
                mode,
                label,
                "Yes" if enabled else "No",
                row.get("description", ""),
            ), tags=(tag,))

        self._tree.tag_configure("io_link",  foreground=IO_LINK_COLOR)
        self._tree.tag_configure("d_in",     foreground="#3498DB")
        self._tree.tag_configure("d_out",    foreground="#2ECC71")
        self._tree.tag_configure("disabled", foreground=FG_MUTED)

    def _refresh_json_preview(self):
        payload = build_json_payload(self._rows)
        txt = json.dumps(payload, indent=2)
        self._json_text.configure(state="normal")
        self._json_text.delete("1.0", "end")
        self._json_text.insert("1.0", txt)
        self._json_text.configure(state="disabled")

    # ---------------------------------------------------------------- actions

    def _load_csv(self):
        path = filedialog.askopenfilename(
            title="Open CSV Configuration",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")])
        if not path:
            return
        try:
            rows = read_csv(path)
            if not rows:
                messagebox.showwarning("Empty File", "The CSV file contains no data rows.")
                return
            # Normalise missing keys
            for i, r in enumerate(rows):
                r.setdefault("port", str(i + 1))
                r.setdefault("pin", "1")
                r.setdefault("mode", "digital_input")
                r.setdefault("enabled", "false")
                r.setdefault("description", "")
            self._rows = rows
            self._csv_path = path
            self._csv_var.set(os.path.basename(path))
            self._refresh_table()
            self._refresh_json_preview()
            self._log(f"Loaded CSV: {path}", "success")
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
            self._csv_var.set(os.path.basename(path))
            self._log(f"Saved CSV: {path}", "success")
            self._set_status(f"Saved to {os.path.basename(path)}")
        except Exception as exc:
            messagebox.showerror("Save Error", str(exc))
            self._log(f"CSV save error: {exc}", "error")

    def _reset_defaults(self):
        self._rows = default_port_rows()
        self._csv_path = ""
        self._csv_var.set("(defaults restored)")
        self._refresh_table()
        self._refresh_json_preview()
        self._log("Configuration reset to defaults.", "warning")

    def _copy_json(self):
        self._refresh_json_preview()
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
            payload = build_json_payload(self._rows)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            self._log(f"JSON saved: {path}", "success")
        except Exception as exc:
            messagebox.showerror("Save Error", str(exc))

    def _clear_log(self):
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.configure(state="disabled")

    # ---------------------------------------------------------------- REST calls (threaded)

    def _run_in_thread(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        t.start()

    def _test_connection(self):
        def task():
            self._set_status("Testing connection…")
            self._log("Testing connection…", "muted")
            try:
                client = self._get_client()
                result = client.get_status()
                self._conn_dot.configure(text="● Connected", fg=SUCCESS)
                self._log(f"Connection OK: {json.dumps(result)}", "success")
                self._set_status("Connected")
            except requests.exceptions.ConnectionError:
                self._conn_dot.configure(text="● Unreachable", fg=ERROR)
                self._log("Connection refused – device unreachable.", "error")
                self._set_status("Connection failed")
            except Exception as exc:
                self._conn_dot.configure(text="● Error", fg=WARNING)
                self._log(f"Connection error: {exc}", "error")
                self._set_status("Connection error")
        self._run_in_thread(task)

    def _send_configure_all(self):
        def task():
            self._set_status("Sending configuration…")
            payload = build_json_payload(self._rows)
            self._log("POST /configure – sending all-ports JSON payload…", "info")
            self._log(json.dumps(payload, indent=2), "muted")
            try:
                client = self._get_client()
                result = client.configure_all(payload)
                self._log(f"Configure All → OK: {json.dumps(result)}", "success")
                self._set_status("All ports configured successfully.")
                messagebox.showinfo("Success",
                    "All ports configured successfully.\n\n"
                    f"Device response:\n{json.dumps(result, indent=2)}")
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable. Is the URL correct?", "error")
                self._set_status("Connection failed.")
                messagebox.showerror("Connection Error",
                    "Could not reach the device.\nCheck the URL and try again.")
            except requests.exceptions.HTTPError as exc:
                self._log(f"HTTP Error: {exc}", "error")
                self._set_status(f"HTTP {exc.response.status_code}")
                messagebox.showerror("HTTP Error", str(exc))
            except Exception as exc:
                self._log(f"Error: {exc}", "error")
                self._set_status("Error.")
                messagebox.showerror("Error", str(exc))
        self._run_in_thread(task)

    def _send_upload_csv(self):
        if not self._csv_path:
            # Save a temp CSV first
            import tempfile
            tmp = tempfile.mktemp(suffix=".csv")
            write_csv(tmp, self._rows)
            self._csv_path = tmp
            self._log(f"No CSV loaded — generated temp file: {tmp}", "warning")

        def task():
            self._set_status("Uploading CSV…")
            self._log(f"POST /upload/csv → {self._csv_path}", "info")
            try:
                client = self._get_client()
                result = client.upload_csv(self._csv_path)
                self._log(f"Upload CSV → OK: {json.dumps(result)}", "success")
                self._set_status("CSV uploaded successfully.")
                messagebox.showinfo("Success", f"CSV uploaded.\n\n{json.dumps(result, indent=2)}")
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable.", "error")
                self._set_status("Connection failed.")
                messagebox.showerror("Connection Error", "Device unreachable.")
            except Exception as exc:
                self._log(f"CSV upload error: {exc}", "error")
                messagebox.showerror("Error", str(exc))
        self._run_in_thread(task)

    def _fetch_status(self):
        def task():
            self._set_status("Fetching status…")
            self._log("GET /status", "info")
            try:
                client = self._get_client()
                result = client.get_status()
                self._log(f"Status: {json.dumps(result, indent=2)}", "success")
                self._set_status("Status fetched.")
                messagebox.showinfo("Device Status",
                    json.dumps(result, indent=2))
            except requests.exceptions.ConnectionError:
                self._log("Device unreachable.", "error")
                self._set_status("Connection failed.")
                messagebox.showerror("Error", "Device unreachable.")
            except Exception as exc:
                self._log(f"Status error: {exc}", "error")
                messagebox.showerror("Error", str(exc))
        self._run_in_thread(task)

    # ---------------------------------------------------------------- row editor

    def _edit_selected(self):
        sel = self._tree.selection()
        if not sel:
            messagebox.showinfo("No Selection", "Select a row first.")
            return
        idx = self._tree.index(sel[0])
        self._open_row_editor(idx)

    def _on_row_double_click(self, event):
        item = self._tree.identify_row(event.y)
        if item:
            idx = self._tree.index(item)
            self._open_row_editor(idx)

    def _open_row_editor(self, idx: int):
        row = self._rows[idx]
        win = tk.Toplevel(self)
        win.title(f"Edit Port — Pin {row.get('pin', '')} / {row.get('mode', '')}")
        win.configure(bg=BG_PANEL)
        win.resizable(False, False)
        win.geometry("420x300")
        win.grab_set()

        fields = [
            ("Port #",       "port"),
            ("Pin #",        "pin"),
            ("Mode (raw)",   "mode"),
            ("Description",  "description"),
        ]
        vars_ = {}
        for i, (label, key) in enumerate(fields):
            tk.Label(win, text=label + ":", bg=BG_PANEL, fg=FG_MUTED,
                     font=("Segoe UI", 9)).grid(row=i, column=0, sticky="e",
                                                 padx=14, pady=8)
            v = tk.StringVar(value=str(row.get(key, "")))
            vars_[key] = v
            if key == "mode":
                pin_str = str(row.get("pin", "1"))
                caps = PIN_CAPABILITIES.get(pin_str, list(MODE_LABELS.keys()))
                cb = ttk.Combobox(win, textvariable=v, values=caps,
                                  state="readonly", width=28)
                cb.grid(row=i, column=1, padx=12, pady=8, sticky="w")
            else:
                state_ = "disabled" if key in ("port",) else "normal"
                e = tk.Entry(win, textvariable=v, width=30,
                             bg=BG_CARD, fg=FG_TEXT, insertbackground=FG_TEXT,
                             relief="flat", font=("Segoe UI", 10),
                             state=state_)
                e.grid(row=i, column=1, padx=12, pady=8, ipady=4, sticky="w")

        # Enabled toggle
        enabled_var = tk.BooleanVar(
            value=str(row.get("enabled", "false")).lower() == "true")
        tk.Label(win, text="Enabled:", bg=BG_PANEL, fg=FG_MUTED,
                 font=("Segoe UI", 9)).grid(row=len(fields), column=0,
                                             sticky="e", padx=14, pady=8)
        ttk.Checkbutton(win, variable=enabled_var,
                        style="TCheckbutton").grid(row=len(fields), column=1,
                                                    padx=12, sticky="w")

        def save():
            for key, v in vars_.items():
                if key != "port":
                    row[key] = v.get()
            row["enabled"] = "true" if enabled_var.get() else "false"
            self._rows[idx] = row
            self._refresh_table()
            self._refresh_json_preview()
            self._log(f"Row {idx+1} updated → pin={row['pin']} mode={row['mode']} "
                      f"enabled={row['enabled']}", "info")
            win.destroy()

        btn_row = len(fields) + 1
        ttk.Button(win, text="Save", style="Success.TButton",
                   command=save).grid(row=btn_row, column=1, sticky="e",
                                       padx=12, pady=14)
        ttk.Button(win, text="Cancel",
                   command=win.destroy).grid(row=btn_row, column=0, sticky="e",
                                              padx=12, pady=14)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
