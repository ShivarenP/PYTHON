from collections import defaultdict
import ctypes
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import glob
import json
import os
from pathlib import Path
import queue
import random
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import urllib.request

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None


BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
SAMPLES_DIR = BASE_DIR / "saved_samples"
TUBE_MEMORY_FILE = BASE_DIR / "tube_memory.json"
SETTINGS_FILE = BASE_DIR / "settings.json"

APP_VERSION = "1.5.8"
GITHUB_REPO = "ShivarenP/PYTHON"
CHIRON_ROOT_DIR = Path(r"C:\chiron")

COMMON_TUBES = [
    "EDTA1",
    "SST1",
    "FLU1",
    "CIT1",
    "HEP1",
    "URINE1",
    "PLAIN1",
    "(Default Barcode)",
]

DEFAULT_CODE_MAP = {
    "hb": "HGB",
    "haemoglobin": "HGB",
    "hemoglobin": "HGB",
    "platelets": "PLT",
    "rbc": "RBC",
    "red blood cells": "RBC",
    "hct": "HCT",
    "haematocrit": "HCT",
    "hematocrit": "HCT",
    "mcv": "MCV",
    "mch": "MCH",
    "mchc": "MCHC",
    "rdw": "RDW",
    "wbc": "WBC",
    "white blood cells": "WBC",
    "neutrophil count": "NEU#",
    "neutrophil percentage": "NEU%",
    "lymphocyte count": "LYM#",
    "lymphocyte percentage": "LYM%",
    "monocyte count": "MONO#",
    "monocyte percentage": "MONO%",
    "eosinophil count": "EOS#",
    "eosinophil percentage": "EOS%",
    "basophil count": "BASO#",
    "basophil percentage": "BASO%",
}

PROTOCOLS = {
    "1": "ASTM (Standard E1381/E1394)",
    "2": "HL7 (v2.x MLLP)",
    "3": "Beckman AU Native ASCII",
    "4": "Cobas e411 / c311 (Roche ASTM)",
    "5": "Siemens CA-600 / CS-2500 (Bidir ASTM)",
}

PROTOCOL_BY_LABEL = {v: k for k, v in PROTOCOLS.items()}

PROTOCOL_DRIVER_DIRS = {
    "1": r"C:\chiron\Chiron.Instrument.BeckmanDxH500",
    "2": r"C:\chiron",
    "3": r"C:\chiron\Chiron.Instrument.BeckmanAU",
    "4": r"C:\chiron\Chiron.Instrument.CobasC311",
    "5": r"C:\chiron\Chiron.Instrument.SiemensCA600",
}

UNIVERSAL_FAULTS = [
    "Wire: Corrupt Checksum (Expect NAK 0x15)",
    "Wire: ENQ Line Collision (Send 0x05 on Host ENQ)",
    "Wire: Mid-Transmission Socket Drop (Before EOT)",
    "Wire: 16s Inter-Frame Timeout Stall",
]

PROTOCOL_FAULTS: dict[str, list[str]] = {
    "1": [
        "None (Normal Clean Wire)",
        "ASTM: Rerun Flag & Vote-Out ('R' + '----')",
        "ASTM: Missing Patient (P) Record",
    ] + UNIVERSAL_FAULTS,
    "2": [
        "None (Normal Clean Wire)",
        "HL7: Below-Linearity String OBX ('ST' + '<0.5')",
        "HL7: Duplicate MSH-10 Control ID",
    ] + UNIVERSAL_FAULTS,
    "3": [
        "None (Normal Clean Wire)",
        "Beckman AU: Truncated Header (Missing 'E' marker)",
    ] + UNIVERSAL_FAULTS,
    "4": [
        "None (Normal Clean Wire)",
        "Cobas: Sample Short Alarm ('S' + C-record)",
        "Cobas: Barcode No-Read (Rack/Cup fallback)",
        "Cobas: Multi-Frame ETB (0x17) Split Record",
    ] + UNIVERSAL_FAULTS,
    "5": [
        "None (Normal Clean Wire)",
        "CA-600: Clot Error ('-----' + Abnormal 'A')",
        "CA-600: Manual Unbarcoded Rack ('^M' + blank ID)",
        "CA-600: Auto-Dilution Factor ('^2' instead of '^1')",
        "CA-600: Reject Host Order (NAK 0x15 on O frame)",
    ] + UNIVERSAL_FAULTS,
}

ENQ = b"\x05"
ACK = b"\x06"
NAK = b"\x15"
EOT = b"\x04"

SAMPLE_PANELS = {
    "1": [
        ("WBC", 4.0, 11.0, 1, "10^9/L"),
        ("RBC", 4.2, 5.8, 2, "10^12/L"),
        ("HGB", 12.0, 17.5, 1, "g/dL"),
        ("HCT", 36.0, 52.0, 1, "%"),
        ("PLT", 150, 400, 0, "10^9/L"),
    ],
    "2": [
        ("GLU", 3.9, 6.1, 1, "mmol/L"),
        ("NA", 135, 145, 0, "mmol/L"),
        ("K", 3.5, 5.1, 1, "mmol/L"),
        ("UREA", 2.5, 7.1, 1, "mmol/L"),
        ("CREAT", 60, 110, 0, "umol/L"),
    ],
    "3": [
        ("ALT", 7, 55, 0, "U/L"),
        ("AST", 8, 48, 0, "U/L"),
        ("ALP", 40, 129, 0, "U/L"),
        ("CHOL", 3.0, 5.2, 2, "mmol/L"),
        ("TRIG", 0.5, 1.7, 2, "mmol/L"),
    ],
    "4": [
        ("TSH", 0.40, 4.20, 2, "uIU/mL"),
        ("FT4", 12.0, 22.0, 1, "pmol/L"),
        ("FERR", 30, 300, 0, "ng/mL"),
        ("VITD", 50.0, 125.0, 1, "nmol/L"),
        ("HBA1C", 4.5, 6.4, 1, "%"),
    ],
    "5": [
        ("040", 10.5, 13.5, 1, "sec"),
        ("044", 0.90, 1.15, 2, "INR"),
        ("050", 25.0, 36.0, 1, "sec"),
        ("060", 2.00, 4.00, 2, "g/L"),
        ("610", 0.10, 0.50, 2, "ug/mL"),
    ],
}

THEMES = {
    "light": {
        "bg": "#f1f5f9",
        "panel": "#ffffff",
        "fg": "#0f172a",
        "muted": "#475569",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "input_bg": "#ffffff",
        "input_fg": "#0f172a",
        "border": "#cbd5e1",
        "select_bg": "#dbeafe",
        "select_fg": "#1e3a8a",
        "log_bg": "#0f172a",
        "log_fg": "#e2e8f0",
        "err": "#f87171",
        "ok": "#4ade80",
        "warn": "#facc15",
        "driver": "#38bdf8",
        "tip_bg": "#1e293b",
        "tip_fg": "#f8fafc",
    },
    "dark": {
        "bg": "#09090b",
        "panel": "#18181b",
        "fg": "#f4f4f5",
        "muted": "#a1a1aa",
        "accent": "#3b82f6",
        "accent_hover": "#2563eb",
        "input_bg": "#121215",
        "input_fg": "#f4f4f5",
        "border": "#27272a",
        "select_bg": "#27272a",
        "select_fg": "#ffffff",
        "log_bg": "#050507",
        "log_fg": "#e4e4e7",
        "err": "#f87171",
        "ok": "#4ade80",
        "warn": "#facc15",
        "driver": "#38bdf8",
        "tip_bg": "#27272a",
        "tip_fg": "#fafafa",
    },
}


def load_settings() -> dict:
    try:
        if SETTINGS_FILE.exists():
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def save_settings(data: dict) -> None:
    try:
        SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


# =====================================================================
# WINDOWS DRIVER DISCOVERY & ELEVATED PROCESS CONTROL
# =====================================================================

if os.name == "nt":
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _shell32.ShellExecuteW.argtypes = [
        wintypes.HWND,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        ctypes.c_int,
    ]
    _shell32.ShellExecuteW.restype = wintypes.HINSTANCE
else:
    _shell32 = None


def is_process_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def discover_chiron_drivers(root_dir: Path = CHIRON_ROOT_DIR) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not root_dir.exists():
        return found
    for exe_path in sorted(root_dir.glob("**/Chiron.Instrument.*.exe")):
        if exe_path.is_file() and ".vshost." not in exe_path.name.lower():
            label = f"{exe_path.stem}  ({exe_path.parent.name})"
            found[label] = exe_path
    return found


def is_exe_running(exe_name: str) -> bool:
    if os.name != "nt" or not exe_name:
        return False
    stem = Path(exe_name).stem
    try:
        out = subprocess.check_output(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                f"if (Get-Process -Name '{stem}' -ErrorAction SilentlyContinue) {{ 'RUNNING' }}",
            ],
            creationflags=subprocess.CREATE_NO_WINDOW,
            text=True,
            errors="replace",
        )
        return "RUNNING" in out
    except Exception:
        return False


def launch_exe_as_admin(exe_path: Path) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Unsupported OS"
    resolved = Path(exe_path).resolve()
    if not resolved.exists():
        return False, f"File not found: {resolved}"

    try:
        if is_process_admin():
            subprocess.Popen(
                [str(resolved)],
                cwd=str(resolved.parent),
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
            return True, "Started (inherited Admin)"

        if _shell32 is not None:
            rc = _shell32.ShellExecuteW(
                None,
                "runas",
                str(resolved),
                None,
                str(resolved.parent),
                1,
            )
            code = int(rc) if rc is not None else 0
            if code > 32:
                return True, f"Started elevated (code {code})"
        else:
            code = 0

        ps_cmd = (
            f"Start-Process -FilePath '{str(resolved)}' "
            f"-WorkingDirectory '{str(resolved.parent)}' -Verb RunAs"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
            text=True,
        )
        if res.returncode == 0:
            return True, "Started elevated via PowerShell"
        return False, f"ShellExecuteW={code}, PS={res.stderr.strip()}"
    except Exception as exc:
        return False, str(exc)


def stop_exe_as_admin(exe_name: str, wait_timeout: float = 6.0) -> bool:
    if os.name != "nt" or not exe_name:
        return False
    if not is_exe_running(exe_name):
        return True

    stem = Path(exe_name).stem
    try:
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                f"Stop-Process -Name '{stem}' -Force -ErrorAction SilentlyContinue",
            ],
            creationflags=subprocess.CREATE_NO_WINDOW,
            capture_output=True,
        )
    except Exception:
        pass

    if is_exe_running(exe_name):
        if _shell32 is not None:
            rc = _shell32.ShellExecuteW(
                None,
                "runas",
                "cmd.exe",
                f'/c taskkill /F /T /IM "{exe_name}"',
                None,
                0,
            )
            if int(rc or 0) <= 32:
                return False
        else:
            return False

    deadline = time.time() + wait_timeout
    while time.time() < deadline:
        if not is_exe_running(exe_name):
            time.sleep(0.3)
            return True
        time.sleep(0.2)

    return not is_exe_running(exe_name)


# =====================================================================
# HOVER TOOLTIP WIDGET
# =====================================================================

class ToolTip:
    def __init__(self, widget: tk.Widget, text: str, delay_ms: int = 450):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.tip_window: tk.Toplevel | None = None
        self.after_id: str | None = None

        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._cancel()
        self.after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self) -> None:
        if self.after_id is not None:
            try:
                self.widget.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None

    def _show(self) -> None:
        if self.tip_window or not self.widget.winfo_exists():
            return
        root = self.widget.winfo_toplevel()
        theme = THEMES["dark" if getattr(root, "dark_mode", False) else "light"]

        x = self.widget.winfo_rootx() + 14
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6

        tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_attributes("-topmost", True)
        tw.configure(bg=theme["border"], padx=1, pady=1)

        lbl = tk.Label(
            tw,
            text=self.text,
            justify=tk.LEFT,
            wraplength=340,
            bg=theme["tip_bg"],
            fg=theme["tip_fg"],
            font=("Segoe UI", 8),
            padx=8,
            pady=5,
        )
        lbl.pack()
        tw.update_idletasks()

        screen_w = tw.winfo_screenwidth()
        screen_h = tw.winfo_screenheight()
        if x + tw.winfo_width() > screen_w - 12:
            x = max(8, screen_w - tw.winfo_width() - 12)
        if y + tw.winfo_height() > screen_h - 12:
            y = max(8, self.widget.winfo_rooty() - tw.winfo_height() - 6)

        tw.wm_geometry(f"+{x}+{y}")
        self.tip_window = tw

    def _hide(self, _event=None) -> None:
        self._cancel()
        if self.tip_window is not None:
            try:
                self.tip_window.destroy()
            except Exception:
                pass
            self.tip_window = None


def attach_tooltip(widget: tk.Widget, text: str) -> ToolTip:
    return ToolTip(widget, text)


# =====================================================================
# TUBE MEMORY & BARCODE RESOLUTION ENGINE
# =====================================================================

def load_tube_memory() -> dict[str, str]:
    if TUBE_MEMORY_FILE.exists():
        try:
            data = json.loads(TUBE_MEMORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k).upper(): str(v) for k, v in data.items()}
        except Exception:
            pass
    return {}


def save_tube_memory(memory: dict[str, str]) -> None:
    try:
        TUBE_MEMORY_FILE.write_text(json.dumps(memory, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        pass


def split_base_and_tube(default_sample_id: str) -> tuple[str, str]:
    sid = default_sample_id.strip()
    if "-" in sid:
        base, tube = sid.rsplit("-", 1)
        return base.strip(), tube.strip()
    return sid, "EDTA1"


def resolve_barcode(default_sample_id: str, override: str) -> str:
    ov = override.strip()
    if not ov or ov == "(Default Barcode)":
        return default_sample_id.strip()
    if "-" in ov or not default_sample_id.strip():
        return ov
    base = default_sample_id.strip().rsplit("-", 1)[0]
    return f"{base}-{ov}"


def calculate_astm_checksum(frame_body: str) -> str:
    return f"{sum(ord(c) for c in frame_body) % 256:02X}"


def escape_hercules_macros(text: str) -> str:
    return text.replace("#", "##").replace("$", "$$").replace("<", "<<")


def normalize_host_code(raw_name: str) -> str:
    cleaned = re.sub(r"\(.*\)", "", raw_name).strip()
    return DEFAULT_CODE_MAP.get(cleaned.lower(), cleaned)


def parse_smart_line(line: str) -> tuple[str, str, str, str] | None:
    cleaned = line.strip()
    if not cleaned:
        return None

    if "\t" in cleaned:
        cols = [c.strip() for c in cleaned.split("\t")]
        if len(cols) >= 3:
            code = normalize_host_code(cols[0])
            unit = cols[1]
            val_col = cols[2]
            num_match = re.match(r"^([+-]\d+(:\.\d+))\s+", val_col)
            val = num_match.group(1) if num_match else val_col
            barcode_ov = cols[3] if len(cols) > 3 else ""
            return (code, val, unit, barcode_ov)

    for delim in ("|", ","):
        if delim in cleaned:
            parts = [p.strip() for p in cleaned.split(delim)]
            code = normalize_host_code(parts[0])
            val = parts[1] if len(parts) > 1 else ""
            unit = parts[2] if len(parts) > 2 else ""
            barcode_ov = parts[3] if len(parts) > 3 else ""
            return (code, val, unit, barcode_ov)

    cleaned = cleaned.replace("=", " ")
    parts = cleaned.split()
    code = normalize_host_code(parts[0])
    val = parts[1] if len(parts) > 1 else ""
    unit = parts[2] if len(parts) > 2 else ""
    barcode_ov = parts[3] if len(parts) > 3 else ""
    return (code, val, unit, barcode_ov)


def parse_results_block(text: str, non_numeric_mode: str = "skip") -> list[tuple[str, str, str, str]]:
    results: list[tuple[str, str, str, str]] = []
    for raw_line in text.splitlines():
        sub_lines = raw_line.split(";") if (";" in raw_line and "\t" not in raw_line) else [raw_line]
        for line in sub_lines:
            parsed = parse_smart_line(line)
            if not parsed or not parsed[0]:
                continue
            code, val, unit, barcode_ov = parsed
            try:
                float(val)
            except ValueError:
                if non_numeric_mode == "skip":
                    continue
                if non_numeric_mode == "dashes":
                    val = "-----"
            results.append((code, val, unit, barcode_ov))
    return results


def group_by_barcode(
    default_sample_id: str, results: list[tuple[str, str, str, str]]
) -> list[tuple[str, list[tuple[str, str, str]]]]:
    grouped: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for code, val, unit, barcode_ov in results:
        resolved = resolve_barcode(default_sample_id, barcode_ov)
        grouped[resolved].append((code, val, unit))
    return list(grouped.items())


# =====================================================================
# STRICT SYSMEX CA-600 PROTOCOL VALIDATOR (Supports Single & Multi-Record Frames)
# =====================================================================

VALID_CA600_CODES = {"040", "041", "044", "050", "060", "610", "700"}


def validate_ca600_frame(raw_frame: bytes, expected_fn: int) -> tuple[bool, str]:
    """Enforces exact Sysmex CA-600 ASTM E1381/E1394 Class B receiver rules."""
    if len(raw_frame) < 7 or raw_frame[0] != 0x02 or not raw_frame.endswith(b"\r\n"):
        return False, "Invalid STX or CRLF framing"
    if raw_frame[-6:-4] != b"\r\x03":
        return False, "Missing <CR><ETX> before checksum"

    body = raw_frame[1:-4]  # <FN><RECORD(s)><CR><ETX>
    calc_cs = f"{sum(body) & 0xFF:02X}".encode("ascii")
    wire_cs = raw_frame[-4:-2].upper()
    if calc_cs != wire_cs:
        return False, f"Checksum mismatch (got {wire_cs.decode()}, expected {calc_cs.decode()})"

    fn_char = chr(body[0])
    if not fn_char.isdigit() or int(fn_char) != expected_fn:
        return False, f"Frame sequence mismatch (got {fn_char}, expected {expected_fn})"

    raw_records = body[1:-2].decode("ascii", errors="replace").split("\r")
    for record in raw_records:
        record = record.strip()
        if not record:
            continue
        fields = record.split("|")
        rec_type = fields[0]

        if rec_type == "H":
            if len(fields) < 12 or fields[1] != r"\^&":
                return False, "Malformed H delimiters"
            if fields[4].strip() != "" or (len(fields) > 9 and fields[9].strip() != ""):
                return False, f"CA-600 rejects non-empty Sender/Receiver in H record: {record}"
            if len(fields) > 13 and fields[13].strip() != "":
                return False, f"CA-600 rejects timestamp in H Field 14: {record}"

        elif rec_type == "O":
            if len(fields) < 12:
                return False, "Truncated O record (<12 fields)"
            if fields[2].strip() != "":
                return False, f"CA-600 expects empty O Field 3 (SampleID), got '{fields[2]}'"
            if not re.match(r"^\d{6}\^\d{2}\^.{15}\^[BME]$", fields[3]):
                return False, f"Invalid CA-600 O Field 4 (Rack^Pos^15CharBarcode^Attr): '{fields[3]}'"
            if fields[4].strip() != "":
                for assay in fields[4].split("\\"):
                    m = re.match(r"^\^\^\^(\d{3})\^(.{8})\^100$", assay)
                    if not m or m.group(1) not in VALID_CA600_CODES:
                        return False, f"CA-600 rejects invalid/unmapped assay '{assay}'"
            if fields[11].strip() != "N":
                return False, f"CA-600 expects ActionCode 'N', got '{fields[11]}'"

    return True, "OK"


# =====================================================================
# PER-BARCODE PROTOCOL BUILDERS + PROTOCOL-AWARE FAULT INJECTION
# =====================================================================

def wrap_astm_records(records: list[str], corrupt_checksum: bool = False) -> list[bytes]:
    frames: list[bytes] = []
    for i, rec in enumerate(records, start=1):
        frame_num = i % 8
        body = f"{frame_num}{rec}\r\x03"
        cs = calculate_astm_checksum(body)
        if corrupt_checksum and i == 2:
            bad_val = (int(cs, 16) ^ 0xFF) & 0xFF
            cs = f"{bad_val:02X}"
        frames.append(f"\x02{body}{cs}\r\n".encode("ascii"))
    return frames


def get_message_timestamp(age_hours: float = 0.0) -> str:
    return (datetime.now() - timedelta(hours=age_hours)).strftime("%Y%m%d%H%M%S")


def build_astm_frames(
    source_uid: str,
    barcode: str,
    items: list[tuple[str, str, str]],
    use_carets: bool = False,
    ts: str | None = None,
    fault: str = "None (Normal Clean Wire)",
) -> list[bytes]:
    ts = ts or datetime.now().strftime("%Y%m%d%H%M%S")
    prefix = "^^^" if use_carets else ""
    suffix = "^" if use_carets else ""
    test_ids = "\\".join(f"{prefix}{c.lstrip('^')}{suffix}" for c, _, _ in items)
    form_no = barcode.split("-")[0] if "-" in barcode else barcode

    records: list[str] = [rf"H|\^&|||{source_uid}|||||||P|1|{ts}"]

    if fault != "ASTM: Missing Patient (P) Record":
        records.append(f"P|1|{form_no}")

    if fault == "Cobas: Barcode No-Read (Rack/Cup fallback)":
        records.append(f"O|1||0^0^1^^SAMPLE^SC|{test_ids}|||||||N")
    else:
        records.append(f"O|1|0001^01^{barcode}^B|{barcode}|{test_ids}|||||||N")

    for res_seq, (code, val, unit) in enumerate(items, start=1):
        clean_code = code.lstrip("^")
        flag = "N"
        out_val = val
        if fault == "ASTM: Rerun Flag & Vote-Out ('R' + '----')":
            if res_seq == 1:
                flag = "R"
            else:
                out_val = "----"
                flag = "A"
        elif fault == "Cobas: Sample Short Alarm ('S' + C-record)":
            flag = "S"

        records.append(f"R|{res_seq}|{prefix}{clean_code}{suffix}|{out_val}|{unit}||{flag}||F||||{ts}")

        if fault == "Cobas: Sample Short Alarm ('S' + C-record)" and res_seq == 1:
            records.append("C|1|I|52^Sample Short|I")

    records.append("L|1|N")

    if fault == "Cobas: Multi-Frame ETB (0x17) Split Record" and len(records) >= 4:
        frames: list[bytes] = []
        fn = 1
        for rec in records:
            if rec.startswith("R|1|") and len(rec) > 16:
                mid = len(rec) // 2
                part1 = f"{fn}{rec[:mid]}\x17"
                cs1 = calculate_astm_checksum(part1)
                frames.append(f"\x02{part1}{cs1}\r\n".encode("ascii"))
                fn = (fn + 1) % 8

                part2 = f"{fn}{rec[mid:]}\r\x03"
                cs2 = calculate_astm_checksum(part2)
                frames.append(f"\x02{part2}{cs2}\r\n".encode("ascii"))
                fn = (fn + 1) % 8
            else:
                body = f"{fn}{rec}\r\x03"
                cs = calculate_astm_checksum(body)
                frames.append(f"\x02{body}{cs}\r\n".encode("ascii"))
                fn = (fn + 1) % 8
        return frames

    return wrap_astm_records(records, corrupt_checksum=(fault == "Wire: Corrupt Checksum (Expect NAK 0x15)"))


def build_ca600_frames(
    source_uid: str,
    barcode: str,
    items: list[tuple[str, str, str]],
    ts: str | None = None,
    fault: str = "None (Normal Clean Wire)",
) -> list[bytes]:
    ts = ts or datetime.now().strftime("%Y%m%d%H%M%S")
    assay_names = {
        "040": "PT",
        "041": "PT%",
        "044": "PT INR",
        "050": "PTT",
        "060": "Fbg",
        "610": "DDi",
        "700": "+DDi",
    }

    if fault == "CA-600: Manual Unbarcoded Rack ('^M' + blank ID)":
        spec_field = f"000001^01^{' ' * 15}^M"
    else:
        bc_15 = barcode.strip()[:15].rjust(15, " ")
        spec_field = f"000001^01^{bc_15}^B"

    dilution_suffix = "^2" if fault == "CA-600: Auto-Dilution Factor ('^2' instead of '^1')" else "^1"

    def fmt_utid(raw_code: str, with_dilution: bool) -> str:
        clean = raw_code.strip().lstrip("^").split("^")[0]
        name = assay_names.get(clean, clean).ljust(8, " ")[:8]
        base = f"^^^{clean}^{name}^100"
        return f"{base}{dilution_suffix}" if with_dilution else base

    test_ids = "\\".join(fmt_utid(c, False) for c, _, _ in items)
    records = [
        r"H|\^&|||CA-600^ 00-07||||||||1",
        "P|1",
        f"O|1||{spec_field}|{test_ids}|R||||||N",
    ]
    for res_seq, (code, val, unit) in enumerate(items, start=1):
        out_val = val
        flag = "N"
        if fault == "CA-600: Clot Error ('-----' + Abnormal 'A')":
            out_val = "-----"
            flag = "A"
        records.append(f"R|{res_seq}|{fmt_utid(code, True)}|{out_val}|{unit}||{flag}||F||||{ts}")
    records.append("L|1|N")
    return wrap_astm_records(records, corrupt_checksum=(fault == "Wire: Corrupt Checksum (Expect NAK 0x15)"))


def build_query_frames(
    proto: str,
    source_uid: str,
    barcode: str,
    rack: str = "000001",
    pos: str = "01",
    ts: str | None = None,
    fault: str = "None (Normal Clean Wire)",
) -> list[bytes]:
    ts = ts or datetime.now().strftime("%Y%m%d%H%M%S")
    if proto == "5":
        rack_fmt = rack.strip().zfill(6)[-6:]
        pos_fmt = pos.strip().zfill(2)[-2:]
        if fault == "CA-600: Manual Unbarcoded Rack ('^M' + blank ID)":
            spec_field = f"{rack_fmt}^{pos_fmt}^{' ' * 15}^M"
        else:
            bc_15 = barcode.strip()[:15].rjust(15, " ")
            spec_field = f"{rack_fmt}^{pos_fmt}^{bc_15}^B"
        records = [
            r"H|\^&|||CA-600^ 00-07||||||||1",
            f"Q|1|{spec_field}||^^^ALL||||||||N",
            "L|1|N",
        ]
    else:
        records = [
            rf"H|\^&|||{source_uid}|||||||P|1|{ts}",
            f"Q|1|^{barcode}||^^^ALL||||||||O",
            "L|1|N",
        ]
    return wrap_astm_records(records, corrupt_checksum=(fault == "Wire: Corrupt Checksum (Expect NAK 0x15)"))


def build_hl7(
    source_uid: str,
    barcode: str,
    items: list[tuple[str, str, str]],
    ts: str | None = None,
    fault: str = "None (Normal Clean Wire)",
) -> bytes:
    ts = ts or datetime.now().strftime("%Y%m%d%H%M%S")
    ctrl_id = "DUP-MSG-0001" if fault == "HL7: Duplicate MSH-10 Control ID" else barcode
    segments = [
        f"MSH|^~\\&|{source_uid}|LAB|CHIRON|LIS|{ts}||ORU^R01|{ctrl_id}|P|2.5",
        "PID|1",
        f"OBR|1|{barcode}|{barcode}|PANEL|||{ts}",
    ]
    for idx, (code, val, unit) in enumerate(items, start=1):
        if fault == "HL7: Below-Linearity String OBX ('ST' + '<0.5')" and idx == 1:
            segments.append(f"OBX|{idx}|ST|{code}||<0.5|{unit}||L|||F|||{ts}")
        else:
            segments.append(f"OBX|{idx}|NM|{code}||{val}|{unit}|||||F|||{ts}")
    body = "\r".join(segments) + "\r"
    if fault == "Wire: Corrupt Checksum (Expect NAK 0x15)":
        return b"\x0b" + body.encode("ascii", errors="replace") + b"\r"
    return b"\x0b" + body.encode("ascii", errors="replace") + b"\x1c\r"


def build_single_beckman_frame(
    barcode: str,
    items: list[tuple[str, str, str]],
    ts: str | None = None,
    fault: str = "None (Normal Clean Wire)",
) -> bytes:
    padded_sample = f"{barcode:<26}"[:26]
    demographics_pad = " " * 126
    blocks = [f"{c:>3}"[:3] + f"{v:>6}"[:6] + " " for c, v, _ in items]
    if fault == "Beckman AU: Truncated Header (Missing 'E' marker)":
        payload = f"D 01000101 0001{padded_sample[:14]}" + "".join(blocks)
    else:
        payload = f"D 01000101 0001{padded_sample}00001{demographics_pad}E" + "".join(blocks)
    return b"\x02" + payload.encode("ascii") + b"\x03"


def build_payload(
    proto: str,
    source_uid: str,
    default_sample_id: str,
    results: list[tuple[str, str, str, str]],
    use_carets: bool,
    ts: str | None = None,
    fault: str = "None (Normal Clean Wire)",
) -> list[tuple[str, list[bytes] | bytes]]:
    batches: list[tuple[str, list[bytes] | bytes]] = []
    for barcode, items in group_by_barcode(default_sample_id, results):
        if proto == "5":
            batches.append((barcode, build_ca600_frames(source_uid, barcode, items, ts=ts, fault=fault)))
        elif proto in ("1", "4"):
            batches.append(
                (barcode, build_astm_frames(source_uid, barcode, items, True if proto == "4" else use_carets, ts=ts, fault=fault))
            )
        elif proto == "2":
            batches.append((barcode, build_hl7(source_uid, barcode, items, ts=ts, fault=fault)))
        elif proto == "3":
            batches.append((barcode, build_single_beckman_frame(barcode, items, ts=ts, fault=fault)))
    return batches


# =====================================================================
# TRANSPORTS (With Optional Moxa NPort Serial-to-Ethernet Fragmentation)
# =====================================================================

def send_with_optional_moxa(raw_send_fn, data: bytes, moxa_mode: bool) -> None:
    if not moxa_mode or len(data) <= 12:
        raw_send_fn(data)
        return
    idx = 0
    while idx < len(data):
        chunk_len = random.randint(12, 28)
        chunk = data[idx : idx + chunk_len]
        raw_send_fn(chunk)
        idx += chunk_len
        time.sleep(len(chunk) * 0.00105)


class TcpClientSession:
    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock: socket.socket | None = None

    def open(self, log_fn) -> None:
        if self.sock is not None:
            return
        log_fn(f"[*] Connecting TCP Client -> {self.host}:{self.port}...")
        self.sock = socket.create_connection((self.host, self.port), timeout=5.0)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(15.0)
        time.sleep(0.25)

    def reconnect(self, log_fn) -> None:
        self.close()
        time.sleep(1.0)
        self.open(log_fn)

    def send(self, data: bytes) -> None:
        if self.sock is None:
            raise OSError("Socket is closed")
        self.sock.sendall(data)

    def recv(self, size: int = 1) -> bytes:
        if self.sock is None:
            return b""
        try:
            data = self.sock.recv(size)
            if data == b"":
                self.close()
            return data
        except socket.timeout:
            return b""
        except OSError:
            self.close()
            return b""

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


# =====================================================================
# PRE-FLIGHT TUBE ASSIGNMENT MODAL
# =====================================================================

class TubeAssignmentDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Tk,
        default_sample_id: str,
        results: list[tuple[str, str, str, str]],
        tube_memory: dict[str, str],
    ):
        super().__init__(parent)
        self.title("Assign Tubes & Review Batch Barcodes")
        self.geometry("760x500")
        self.minsize(680, 380)
        self.transient(parent)
        self.grab_set()

        self.theme = THEMES["dark" if getattr(parent, "dark_mode", False) else "light"]
        self.configure(bg=self.theme["bg"])

        self.default_sample_id = default_sample_id.strip()
        self.base_req, self.default_tube = split_base_and_tube(self.default_sample_id)
        self.tube_memory = tube_memory
        self.confirmed_results: list[tuple[str, str, str, str]] | None = None
        self.row_widgets: list[dict] = []

        self._build_ui(results)
        self.bind("<Return>", lambda _e: self._on_confirm())
        self.bind("<Escape>", lambda _e: self.destroy())

        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

    def _build_ui(self, results: list[tuple[str, str, str, str]]) -> None:
        top_bar = ttk.Frame(self, padding=(14, 12, 14, 6))
        top_bar.pack(fill=tk.X)

        ttk.Label(
            top_bar,
            text=f"Base Barcode: {self.default_sample_id or '(None)'}",
            font=("Segoe UI", 10, "bold"),
        ).pack(side=tk.LEFT)

        bulk_frame = ttk.Frame(top_bar)
        bulk_frame.pack(side=tk.RIGHT)
        ttk.Label(bulk_frame, text="Set all checked to:").pack(side=tk.LEFT, padx=(0, 6))
        self.bulk_tube_var = tk.StringVar(value=self.default_tube or "EDTA1")
        ttk.Combobox(
            bulk_frame, textvariable=self.bulk_tube_var, values=COMMON_TUBES, width=16
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(bulk_frame, text="Apply", command=self._apply_bulk_tube).pack(side=tk.LEFT)

        container = ttk.Frame(self, padding=(14, 4, 14, 4))
        container.pack(fill=tk.BOTH, expand=True)

        header = ttk.Frame(container)
        header.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(header, text="Send", width=6, font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="Test Code", width=14, font=("Segoe UI", 9, "bold")).grid(row=0, column=1, sticky="w")
        ttk.Label(header, text="Value", width=12, font=("Segoe UI", 9, "bold")).grid(row=0, column=2, sticky="w")
        ttk.Label(header, text="Unit", width=12, font=("Segoe UI", 9, "bold")).grid(row=0, column=3, sticky="w")
        ttk.Label(header, text="Tube / Barcode", width=18, font=("Segoe UI", 9, "bold")).grid(row=0, column=4, sticky="w")
        ttk.Label(header, text="Resolved Barcode", width=24, font=("Segoe UI", 9, "bold")).grid(row=0, column=5, sticky="w")

        canvas = tk.Canvas(container, bg=self.theme["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(container, orient=tk.VERTICAL, command=canvas.yview)
        scroll_inner = ttk.Frame(canvas)

        scroll_inner.bind(
            "<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        win_id = canvas.create_window((0, 0), window=scroll_inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        def _on_mousewheel(event: tk.Event) -> None:
            if canvas.winfo_exists():
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        canvas.bind_all("<MouseWheel>", _on_mousewheel)
        self.bind("<Destroy>", lambda _e: canvas.unbind_all("<MouseWheel>"), add="+")

        for idx, (code, val, unit, explicit_ov) in enumerate(results):
            include_var = tk.BooleanVar(value=True)
            remembered = self.tube_memory.get(code.upper(), "")
            initial_tube = explicit_ov or remembered or self.default_tube or "EDTA1"

            tube_var = tk.StringVar(value=initial_tube)
            preview_var = tk.StringVar(value=resolve_barcode(self.default_sample_id, initial_tube))

            ttk.Checkbutton(scroll_inner, variable=include_var).grid(row=idx, column=0, padx=(4, 14), pady=3, sticky="w")
            ttk.Label(scroll_inner, text=code, width=14, font=("Consolas", 10, "bold")).grid(row=idx, column=1, pady=3, sticky="w")
            ttk.Label(scroll_inner, text=val, width=12, font=("Consolas", 10)).grid(row=idx, column=2, pady=3, sticky="w")
            ttk.Label(scroll_inner, text=unit, width=12, font=("Consolas", 9)).grid(row=idx, column=3, pady=3, sticky="w")

            combo = ttk.Combobox(scroll_inner, textvariable=tube_var, values=COMMON_TUBES, width=16)
            combo.grid(row=idx, column=4, padx=(0, 12), pady=3, sticky="w")

            lbl_prev = ttk.Label(scroll_inner, textvariable=preview_var, width=26, font=("Consolas", 9), foreground=self.theme["accent"])
            lbl_prev.grid(row=idx, column=5, pady=3, sticky="w")

            def _make_updater(t_var=tube_var, p_var=preview_var):
                def _update(*_args):
                    p_var.set(resolve_barcode(self.default_sample_id, t_var.get()))
                return _update

            updater = _make_updater()
            tube_var.trace_add("write", updater)
            combo.bind("<<ComboboxSelected>>", updater)

            self.row_widgets.append(
                {
                    "include": include_var,
                    "code": code,
                    "value": val,
                    "unit": unit,
                    "tube": tube_var,
                }
            )

        footer = ttk.Frame(self, padding=(14, 10, 14, 14))
        footer.pack(fill=tk.X)

        sel_btns = ttk.Frame(footer)
        sel_btns.pack(side=tk.LEFT)
        ttk.Button(sel_btns, text="Check All", command=lambda: self._set_all_checks(True)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(sel_btns, text="Uncheck All", command=lambda: self._set_all_checks(False)).pack(side=tk.LEFT)

        act_btns = ttk.Frame(footer)
        act_btns.pack(side=tk.RIGHT)
        ttk.Button(act_btns, text="Cancel", command=self.destroy).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(act_btns, text="Confirm & Push Batch", command=self._on_confirm).pack(side=tk.LEFT)

    def _set_all_checks(self, state: bool) -> None:
        for row in self.row_widgets:
            row["include"].set(state)

    def _apply_bulk_tube(self) -> None:
        chosen = self.bulk_tube_var.get().strip()
        if not chosen:
            return
        for row in self.row_widgets:
            if row["include"].get():
                row["tube"].set(chosen)

    def _on_confirm(self) -> None:
        selected: list[tuple[str, str, str, str]] = []
        for row in self.row_widgets:
            code = row["code"]
            tube = row["tube"].get().strip()
            if tube and tube != "(Default Barcode)":
                self.tube_memory[code.upper()] = tube
            if row["include"].get():
                ov = "" if tube == "(Default Barcode)" else tube
                selected.append((code, row["value"], row["unit"], ov))

        if not selected:
            messagebox.showwarning("Nothing Selected", "Check at least one test row to transmit.", parent=self)
            return

        save_tube_memory(self.tube_memory)
        self.confirmed_results = selected
        self.destroy()


# =====================================================================
# BUILT-IN USER MANUAL & PROTOCOL REFERENCE MODAL
# =====================================================================

class UserManualDialog(tk.Toplevel):
    SECTIONS = {
        "1. How to Use (Step-by-Step)": """CHIRON LIS SIMULATOR \u2014 EASY STEP-BY-STEP GUIDE

Follow these 4 simple steps to test any lab analyzer with Chiron:

STEP 1: START THE CHIRON DRIVER (Section 0)
  1. Pick your driver from the 'Driver EXE' dropdown (for example, SiemensCA600).
  2. Click '\u25b6 Start (Admin)'. The status badge will turn green ('\u25cf Running').
  3. If you ever change a driver DLL or config file, click '\u21bb Restart'.

STEP 2: PICK YOUR ANALYZER & BARCODE (Section 1)
  1. Choose your analyzer in 'Protocol' (for example, Siemens CA-600 or Cobas c311).
  2. Type the sample barcode in 'Default Barcode':
     \u2022 Full tube barcode:  85308841-CIT1
     \u2022 Requisition only:   85308841  (automatically checks all 7 tube types)

STEP 3: DOWNLOAD ORDERS OR ENTER RESULTS (Section 2)
  \u2022 To download pending orders from Chiron:
    Click 'QUERY ORDERS' in Section 3. Any tests ordered in Chiron will appear in
    the Results box automatically.
  \u2022 To fill in test numbers quickly:
    Click 'Generate Results' to auto-fill realistic lab numbers (or type your own
    lines like:  040|12.4|sec).

STEP 4: SEND RESULTS TO CHIRON (Section 3)
  1. Make sure 'Mode' is set to 'TCP Client' and Host/Port match the driver config
     (usually 127.0.0.1 or the driver PC IP, Port 7060 for CA-600 / 7080 for Cobas).
  2. Click 'PUSH SAMPLE' (blue button).
  3. Watch Section 4 (Live Wire Log): when you see '[✓] [DRIVER] Upload of result...
     complete', the results are inside Chiron!""",

        "2. Moxa Box Testing": """HOW TO TEST WITH THE MOXA NPORT SIMULATOR

Real hospital analyzers connect over an RS-232 serial cable into a Moxa NPort box,
which converts serial bytes into TCP network packets for Chiron.

HOW TO RUN THE FULL 3-PART TEST (Analyzer -> Moxa -> Chiron):
  1. Click '\U0001f50c Moxa Sim' in the top bar to open the Moxa NPort Simulator.
  2. In Moxa Sim, click 'Preset: Clean Lab' (or 'Preset: Clinic 1ms Bug' to test
     1ms packet splitting), then click '\u25b6 Start NPort Bridge'.
  3. Point your Chiron driver config to Moxa's Host port (127.0.0.1, Port 50550,
     ServerMode="false") and restart the driver.
  4. In this LIS Simulator (Section 3), set Host = 127.0.0.1 and Port = 50551
     (Moxa's Analyzer Bridge port).
  5. Click 'QUERY ORDERS' or 'PUSH SAMPLE' \u2014 traffic now flows through the Moxa
     bridge into Chiron just like a real clinic setup!

QUICK SINGLE-APP OPTION:
  \u2022 If you don't need full Moxa settings, simply tick 'Moxa 9600-Baud Bridge' in
    Section 1 to split outbound frames into small 9600-baud chunks.""",

        "3. Fault & Error Testing": """TESTING ERRORS & EDGE CASES (FAULT INJECTION)

Use the 'Fault Injection' dropdown in Section 1 to test how Chiron handles bad
samples, clot errors, or network drops without needing a broken analyzer:

  \u2022 None (Normal Clean Wire):
    Standard clean communication (use this for normal testing).

  \u2022 CA-600 Clot Error ('-----' + Abnormal 'A'):
    Simulates a clotted blood sample where the analyzer sends dashes instead of a
    number. Verify that Chiron flags/handles the error cleanly.

  \u2022 CA-600 Manual Unbarcoded Rack ('^M' + blank ID):
    Simulates a tube run without a barcode label.

  \u2022 CA-600 Auto-Dilution Factor ('^2'):
    Simulates an analyzer automatically diluting and re-running a high sample.

  \u2022 Wire: Corrupt Checksum / Mid-Transmission Socket Drop / 16s Stall:
    Tests that the Chiron driver properly rejects corrupted frames (NAK 0x15) and
    recovers when a Moxa box reboots or drops connection mid-stream.""",

        "4. Troubleshooting": """COMMON PROBLEMS & QUICK FIXES

1. 'No ACK to ENQ' / Handshake Failed:
   \u2022 Check that the Chiron driver is actually running (green '\u25cf Running' in Section 0).
   \u2022 Check that 'Host / IP' and 'Port' in Section 3 match the driver's .exe.config
     (CA-600 default = 7060, Cobas = 7080, DxH500 = 7010).
   \u2022 If the driver has ServerMode="false", switch Section 3 'Mode' to 'TCP Server'.

2. 'Chiron returned no pending orders' on QUERY ORDERS:
   \u2022 Make sure the order is actually requested/pending in Chiron for that exact
     tube suffix (e.g. -CIT1 for coagulation, -SST1 for chemistry, -EDTA1 for FBC).
   \u2022 Check 'Strict CA-600 NAK' in Section 4 log: if Chiron sent unmapped tests or
     the wrong header, the simulator will show '[CA-600 REJECT -> NAK 0x15]' with
     the exact reason why the physical CA-600 rejected it.

3. Results Sent, But Not Appearing in Chiron:
   \u2022 Check 'Source UID' in Section 1 \u2014 it must match the Instrument SourceUID
     configured in Chiron (for example, 'CA-600' or 'Cobas_c311').
   \u2022 Click 'Expand Log' at the bottom right to read the full driver trace, or
     click 'Save Log' to export a .txt file for debugging.""",
    }

    def __init__(self, parent: tk.Tk):
        super().__init__(parent)
        self.title(f"User Manual & Protocol Reference \u2014 Chiron LIS Simulator v{APP_VERSION}")
        self.geometry("760x540")
        self.minsize(640, 420)
        self.transient(parent)

        self.theme = THEMES["dark" if getattr(parent, "dark_mode", False) else "light"]
        self.configure(bg=self.theme["bg"])

        outer = ttk.Frame(self, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        hdr = ttk.Frame(outer)
        hdr.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(
            hdr,
            text="Chiron LIS Simulator \u2014 User Manual & Wire Reference",
            font=("Segoe UI", 12, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Label(
            hdr,
            text=f"v{APP_VERSION}",
            font=("Segoe UI", 9, "bold"),
            foreground=self.theme["accent"],
        ).pack(side=tk.RIGHT)

        notebook = ttk.Notebook(outer)
        notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        for tab_title, content in self.SECTIONS.items():
            tab = ttk.Frame(notebook, padding=8)
            notebook.add(tab, text=tab_title)

            txt = scrolledtext.ScrolledText(
                tab,
                font=("Consolas", 9),
                wrap=tk.WORD,
                bg=self.theme["input_bg"],
                fg=self.theme["input_fg"],
                insertbackground=self.theme["input_fg"],
                highlightbackground=self.theme["border"],
                padx=10,
                pady=10,
            )
            txt.pack(fill=tk.BOTH, expand=True)
            txt.insert("1.0", content.strip())
            txt.configure(state=tk.DISABLED)

        footer = ttk.Frame(outer)
        footer.pack(fill=tk.X)
        ttk.Label(
            footer,
            text="Tip: Hover over any button, checkbox, or field in the main window for quick inline help.",
            font=("Segoe UI", 8),
            foreground=self.theme["muted"],
        ).pack(side=tk.LEFT)
        ttk.Button(footer, text="Close Manual", command=self.destroy).pack(side=tk.RIGHT)

        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")


# =====================================================================
# FORCED AUTO-UPDATER (Multi-EXE Release Asset Support) & CHANGELOG DIALOG
# =====================================================================

def _parse_semver(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v)
    return tuple(int(n) for n in nums) if nums else (0,)


def fetch_latest_github_release(repo: str) -> dict | None:
    if not repo or "YOUR_GITHUB_USERNAME" in repo:
        return None
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Chiron-LIS-Simulator-Updater",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = str(data.get("tag_name", "")).strip()
        changelog = str(data.get("body", "")).strip() or "No release notes provided."
        assets = data.get("assets", [])

        exe_assets: dict[str, str] = {}
        for asset in assets:
            name = str(asset.get("name", "")).strip()
            if name.lower().endswith(".exe") and "setup" not in name.lower():
                exe_assets[name] = str(asset.get("browser_download_url", ""))

        primary_url = next(
            (u for n, u in exe_assets.items() if "moxa" not in n.lower()),
            next(iter(exe_assets.values()), ""),
        )
        companion_exes = {
            n: u for n, u in exe_assets.items() if u != primary_url
        }

        if tag and primary_url and _parse_semver(tag) > _parse_semver(APP_VERSION):
            return {
                "version": tag,
                "changelog": changelog,
                "download_url": primary_url,
                "companions": companion_exes,
            }
    except Exception:
        pass
    return None


def fetch_all_github_releases(repo: str) -> list[dict]:
    if not repo or "YOUR_GITHUB_USERNAME" in repo:
        return []
    api_url = f"https://api.github.com/repos/{repo}/releasesper_page=20"
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Chiron-LIS-Simulator-Updater",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            items = json.loads(resp.read().decode("utf-8"))
        releases: list[dict] = []
        for item in items:
            if item.get("draft"):
                continue
            tag = str(item.get("tag_name", "")).strip()
            body = str(item.get("body", "")).strip() or "No release notes provided."
            published = str(item.get("published_at", ""))[:10]
            if tag:
                releases.append({"version": tag, "date": published, "changelog": body})
        return releases
    except Exception:
        return []


class ForcedUpdateDialog(tk.Toplevel):
    """Non-dismissible modal that downloads primary + companion EXEs and restarts."""

    def __init__(self, parent: tk.Tk, release_info: dict):
        super().__init__(parent)
        self.title(f"Mandatory Update Required ({release_info['version']})")
        self.geometry("560x420")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", lambda: None)

        self.release_info = release_info
        self._build_ui()

        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

        self.after(300, self._start_download)

    def _build_ui(self) -> None:
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text=f"A new version ({self.release_info['version']}) is required",
            font=("Segoe UI", 12, "bold"),
            foreground="#b71c1c",
        ).pack(anchor="w")

        companions = list(self.release_info.get("companions", {}).keys())
        extra_txt = f"  (+ {', '.join(companions)})" if companions else ""
        ttk.Label(
            frame,
            text=f"Installed: v{APP_VERSION}  \u2192  Latest: {self.release_info['version']}{extra_txt}",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(2, 10))

        ttk.Label(frame, text="Changelog / What's New:", font=("Segoe UI", 9, "bold")).pack(anchor="w")

        notes_box = scrolledtext.ScrolledText(
            frame, height=12, font=("Segoe UI", 9), wrap=tk.WORD, bg="#f8f9fa"
        )
        notes_box.pack(fill=tk.BOTH, expand=True, pady=(4, 12))
        notes_box.insert("1.0", self.release_info["changelog"])
        notes_box.configure(state=tk.DISABLED)

        self.status_var = tk.StringVar(value="Preparing download...")
        ttk.Label(frame, textvariable=self.status_var, font=("Segoe UI", 9)).pack(anchor="w")

        self.progress = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, pady=(4, 10))

        self.retry_btn = ttk.Button(frame, text="Retry Download", command=self._start_download)

    def _start_download(self) -> None:
        self.retry_btn.pack_forget()
        self.progress["value"] = 0
        self.status_var.set("Downloading update...")
        threading.Thread(target=self._download_worker, daemon=True).start()

    def _download_worker(self) -> None:
        if not getattr(sys, "frozen", False):
            self.after(
                0,
                lambda: self.status_var.set(
                    "Running from .py source \u2014 build .exe to test binary self-replacement."
                ),
            )
            return

        current_exe = Path(sys.executable).resolve()
        staged_exe = current_exe.with_name(current_exe.name + ".new")
        url = self.release_info["download_url"]
        companions: dict[str, str] = self.release_info.get("companions", {})

        try:
            # 1. Download any companion executables (e.g. Moxa-NPort-Simulator.exe)
            for comp_name, comp_url in companions.items():
                target_path = current_exe.with_name(comp_name)
                self.after(0, lambda n=comp_name: self.status_var.set(f"Downloading companion tool: {n}..."))
                req_c = urllib.request.Request(comp_url, headers={"User-Agent": "Chiron-LIS-Simulator-Updater"})
                with urllib.request.urlopen(req_c, timeout=30.0) as resp_c:
                    with target_path.open("wb") as out_c:
                        while True:
                            chunk = resp_c.read(65536)
                            if not chunk:
                                break
                            out_c.write(chunk)

            # 2. Download primary Chiron-LIS-Simulator.exe
            req = urllib.request.Request(url, headers={"User-Agent": "Chiron-LIS-Simulator-Updater"})
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                with staged_exe.open("wb") as out_f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = min(100, int(downloaded * 100 / total))
                            self.after(
                                0,
                                lambda p=pct, d=downloaded, t=total: (
                                    self.progress.configure(value=p),
                                    self.status_var.set(
                                        f"Downloading {current_exe.name}... {p}% ({d // 1024:,} KB / {t // 1024:,} KB)"
                                    ),
                                ),
                            )

            self.after(0, lambda: self.status_var.set("Installing update & restarting..."))
            self.after(400, lambda: self._apply_and_restart(current_exe, staged_exe))

        except Exception as exc:
            self.after(
                0,
                lambda e=exc: (
                    self.status_var.set(f"Download failed: {e}"),
                    self.retry_btn.pack(anchor="e"),
                ),
            )

    def _apply_and_restart(self, current_exe: Path, staged_exe: Path) -> None:
        bat_path = current_exe.with_name("_chiron_sim_update.bat")
        bat_script = f"""@echo off
set /a tries=0
:retry
timeout /t 1 /nobreak >nul
set /a tries+=1
del /f /q "{current_exe}" >nul 2>&1
if exist "{current_exe}" (
    if %tries% LSS 20 goto retry
    exit /b 1
)
move /y "{staged_exe}" "{current_exe}" >nul 2>&1
if not exist "{current_exe}" exit /b 1
start "" /d "{current_exe.parent}" "{current_exe}"
del "%~f0"
"""
        bat_path.write_text(bat_script, encoding="utf-8")
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("_PYI_", "_MEI", "TCL_", "TK_"))
        }
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            cwd=str(current_exe.parent),
            env=clean_env,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS,
            close_fds=True,
        )
        os._exit(0)


class ChangelogHistoryDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk):
        super().__init__(parent)
        self.title(f"Release History & Changelogs (Current: v{APP_VERSION})")
        self.geometry("620x480")
        self.minsize(500, 360)
        self.transient(parent)

        self.theme = THEMES["dark" if getattr(parent, "dark_mode", False) else "light"]
        self.configure(bg=self.theme["bg"])

        frame = ttk.Frame(self, padding=14)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text=f"Chiron LIS Simulator \u2014 Release Notes (Installed: v{APP_VERSION})",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        self.text_box = scrolledtext.ScrolledText(
            frame,
            font=("Segoe UI", 9),
            wrap=tk.WORD,
            bg=self.theme["input_bg"],
            fg=self.theme["input_fg"],
            insertbackground=self.theme["input_fg"],
            highlightbackground=self.theme["border"],
        )
        self.text_box.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        self.text_box.tag_config("ver_hdr", font=("Segoe UI", 11, "bold"), foreground=self.theme["accent"])
        self.text_box.tag_config("meta", font=("Segoe UI", 8), foreground=self.theme["muted"])

        self.text_box.insert("1.0", "Loading release history from GitHub...")
        self.text_box.configure(state=tk.DISABLED)

        ttk.Button(frame, text="Close", command=self.destroy).pack(anchor="e")

        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{max(0, x)}+{max(0, y)}")

        threading.Thread(target=self._load_worker, daemon=True).start()

    def _load_worker(self) -> None:
        releases = fetch_all_github_releases(GITHUB_REPO)
        self.after(0, lambda: self._populate(releases))

    def _populate(self, releases: list[dict]) -> None:
        if not self.winfo_exists():
            return
        self.text_box.configure(state=tk.NORMAL)
        self.text_box.delete("1.0", tk.END)
        if not releases:
            self.text_box.insert("1.0", "Could not load release notes (check internet connection or GitHub releases).")
        else:
            for idx, rel in enumerate(releases):
                if idx > 0:
                    self.text_box.insert(tk.END, "\n" + ("\u2500" * 58) + "\n\n")
                current_badge = "  (Current)" if rel["version"].lstrip("vV") == APP_VERSION.lstrip("vV") else ""
                self.text_box.insert(tk.END, f"{rel['version']}{current_badge}\n", "ver_hdr")
                if rel["date"]:
                    self.text_box.insert(tk.END, f"Released: {rel['date']}\n\n", "meta")
                self.text_box.insert(tk.END, rel["changelog"] + "\n")
        self.text_box.configure(state=tk.DISABLED)


# =====================================================================
# DESKTOP GUI APPLICATION
# =====================================================================

class LisSimulatorGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Universal LIS / Chiron Protocol & Transport Simulator (v{APP_VERSION})")
        self.geometry("1220x740")
        self.minsize(980, 620)

        SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
        self.tube_memory = load_tube_memory()
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.io_lock = threading.Lock()
        self._closing = False

        self.tcp_session: TcpClientSession | None = None
        self.tcp_session_key: tuple[str, int] | None = None
        self.tcp_server_sock: socket.socket | None = None
        self.tcp_server_conn: socket.socket | None = None
        self.serial_session = None
        self.is_connected: bool = False
        self.push_counter: dict[str, int] = {}
        self.saved_files: list[Path] = []
        self.filtered_files: list[Path] = []
        self.driver_map: dict[str, Path] = {}

        self.settings = load_settings()
        self.dark_mode = bool(self.settings.get("dark_mode", False))
        self.watched_dir = PROTOCOL_DRIVER_DIRS.get("5", r"C:\chiron\Chiron.Instrument.SiemensCA600")

        self._build_ui()
        self._apply_theme()
        self._refresh_driver_list()
        self._refresh_sample_list()
        self.after(100, self._drain_log_queue)
        self.after(1500, self._poll_driver_status)
        self._start_chiron_log_watcher()
        self.after(500, self._check_forced_update_async)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._update_result_count()

    # ---------------- THEME & PERSISTENCE ----------------

    def _toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._persist_settings()
        self._apply_theme()

    def _persist_settings(self) -> None:
        self.settings["dark_mode"] = self.dark_mode
        if hasattr(self, "proto_var"):
            self.settings["protocol"] = PROTOCOL_BY_LABEL.get(self.proto_var.get(), "5")
        if hasattr(self, "uid_var"):
            self.settings["source_uid"] = self.uid_var.get().strip()
        if hasattr(self, "transport_var"):
            self.settings["transport"] = self.transport_var.get()
        if hasattr(self, "host_var"):
            self.settings["host"] = self.host_var.get().strip()
        if hasattr(self, "port_var"):
            self.settings["port"] = self.port_var.get().strip()
        if hasattr(self, "com_var"):
            self.settings["com_port"] = self.com_var.get().strip()
        if hasattr(self, "baud_var"):
            self.settings["baud"] = self.baud_var.get().strip()
        if hasattr(self, "moxa_var"):
            self.settings["moxa_mode"] = self.moxa_var.get()
        if hasattr(self, "driver_var"):
            self.settings["selected_driver"] = self.driver_var.get()
        save_settings(self.settings)

    def _apply_theme(self) -> None:
        t = THEMES["dark" if self.dark_mode else "light"]
        if hasattr(self, "theme_btn"):
            self.theme_btn.configure(text="\u2600 Light Mode" if self.dark_mode else "\u263e Dark Mode")

        style = ttk.Style(self)
        style.theme_use("clam")

        self.configure(bg=t["bg"])
        style.configure("TPanedwindow", background=t["bg"])

        style.configure("TFrame", background=t["bg"])
        style.configure("Header.TFrame", background=t["panel"])
        style.configure("Header.TLabel", background=t["panel"], foreground=t["fg"])
        style.configure("HeaderMuted.TLabel", background=t["panel"], foreground=t["muted"])

        style.configure("TLabelframe", background=t["bg"], bordercolor=t["border"], relief="groove")
        style.configure("TLabelframe.Label", background=t["bg"], foreground=t["fg"], font=("Segoe UI", 9, "bold"))

        style.configure("TLabel", background=t["bg"], foreground=t["fg"], font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background=t["bg"], foreground=t["muted"], font=("Segoe UI", 8))
        style.configure("TCheckbutton", background=t["bg"], foreground=t["fg"], font=("Segoe UI", 9))
        style.map("TCheckbutton", background=[("active", t["bg"])])

        style.configure("TButton", background=t["panel"], foreground=t["fg"], bordercolor=t["border"], padding=(9, 4), font=("Segoe UI", 9))
        style.map("TButton", background=[("active", t["select_bg"])], foreground=[("active", t["select_fg"])])

        style.configure("Accent.TButton", background=t["accent"], foreground="#ffffff", bordercolor=t["accent"], padding=(10, 4), font=("Segoe UI", 9, "bold"))
        style.map("Accent.TButton", background=[("active", t["accent_hover"])], foreground=[("active", "#ffffff")])

        style.configure("TEntry", fieldbackground=t["input_bg"], foreground=t["input_fg"], bordercolor=t["border"], insertcolor=t["input_fg"], padding=(4, 3))
        style.configure("TCombobox", fieldbackground=t["input_bg"], background=t["panel"], foreground=t["input_fg"], arrowcolor=t["fg"], bordercolor=t["border"], padding=(4, 3))
        style.map("TCombobox", fieldbackground=[("readonly", t["input_bg"])], foreground=[("readonly", t["input_fg"])])

        self.sample_listbox.configure(
            bg=t["input_bg"],
            fg=t["input_fg"],
            selectbackground=t["select_bg"],
            selectforeground=t["select_fg"],
            highlightbackground=t["border"],
            highlightthickness=1,
        )
        self.results_text.configure(
            bg=t["input_bg"],
            fg=t["input_fg"],
            insertbackground=t["input_fg"],
            selectbackground=t["select_bg"],
            selectforeground=t["select_fg"],
            highlightbackground=t["border"],
            highlightthickness=1,
        )
        self.log_box.configure(
            bg=t["log_bg"],
            fg=t["log_fg"],
            insertbackground=t["log_fg"],
            highlightbackground=t["border"],
            highlightthickness=1,
        )
        self.log_box.tag_config("error", foreground=t["err"])
        self.log_box.tag_config("success", foreground=t["ok"])
        self.log_box.tag_config("warn", foreground=t["warn"])
        self.log_box.tag_config("driver", foreground=t["driver"])

    def _check_forced_update_async(self) -> None:
        guard_file = BASE_DIR / ".update_attempted"
        if guard_file.exists():
            try:
                age = time.time() - guard_file.stat().st_mtime
                guard_file.unlink(missing_ok=True)
                if age < 30:
                    return
            except OSError:
                pass

        def _worker():
            release = fetch_latest_github_release(GITHUB_REPO)
            if release:
                try:
                    guard_file.write_text(release["version"], encoding="utf-8")
                except OSError:
                    pass
                self.after(0, lambda r=release: ForcedUpdateDialog(self, r))

        threading.Thread(target=_worker, daemon=True).start()

    # ---------------- UI CONSTRUCTION ----------------

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        # TOP APPLICATION HEADER BAR
        top_header = ttk.Frame(self, style="Header.TFrame", padding=(12, 8))
        top_header.pack(fill=tk.X)

        title_box = ttk.Frame(top_header, style="Header.TFrame")
        title_box.pack(side=tk.LEFT)
        ttk.Label(
            title_box,
            text="Chiron LIS & Analyzer Wire Simulator",
            style="Header.TLabel",
            font=("Segoe UI", 11, "bold"),
        ).pack(side=tk.LEFT)
        admin_badge = "  \u2022  [ADMIN MODE]" if is_process_admin() else ""
        ttk.Label(
            title_box,
            text=f"   v{APP_VERSION}  \u2022  ASTM / HL7 / Sysmex CA-600 / Roche Cobas{admin_badge}",
            style="HeaderMuted.TLabel",
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT, pady=(2, 0))

        header_actions = ttk.Frame(top_header, style="Header.TFrame")
        header_actions.pack(side=tk.RIGHT)

        moxa_btn = ttk.Button(header_actions, text="\U0001f50c Moxa Sim", command=self._launch_moxa_simulator)
        moxa_btn.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(moxa_btn, "Launch the companion Moxa NPort 5110/5150 Serial-to-Ethernet Hardware Simulator.")

        manual_btn = ttk.Button(header_actions, text="\U0001f4d6 User Manual", command=lambda: UserManualDialog(self))
        manual_btn.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(
            manual_btn,
            "Open the built-in User Manual, wire protocol reference, Fault Injection guide, and troubleshooting tips.",
        )

        changelog_btn = ttk.Button(header_actions, text="Changelogs", command=lambda: ChangelogHistoryDialog(self))
        changelog_btn.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(changelog_btn, "View release notes and version history from GitHub.")

        self.theme_btn = ttk.Button(header_actions, text="\u263e Dark Mode", command=self._toggle_theme)
        self.theme_btn.pack(side=tk.LEFT)
        attach_tooltip(self.theme_btn, "Switch between Light Mode and Dark Mode.")

        # MAIN HORIZONTAL SPLIT PANE
        main_pane = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        main_pane.pack(fill=tk.BOTH, expand=True, padx=10, pady=(8, 4))

        # ---------------- LEFT SIDEBAR: SAVED SAMPLES ----------------
        left_frame = ttk.LabelFrame(main_pane, text="Saved Samples", padding=8)
        main_pane.add(left_frame, weight=0)

        search_row = ttk.Frame(left_frame)
        search_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(search_row, text="Filter:", style="Muted.TLabel").pack(side=tk.LEFT, padx=(0, 4))
        self.sample_search_var = tk.StringVar()
        self.sample_search_var.trace_add("write", lambda *_a: self._filter_sample_list())
        search_entry = ttk.Entry(search_row, textvariable=self.sample_search_var, width=22)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        attach_tooltip(search_entry, "Filter saved sample templates by Source UID or barcode.")

        self.sample_listbox = tk.Listbox(left_frame, width=32, font=("Consolas", 9), activestyle="none")
        self.sample_listbox.pack(fill=tk.BOTH, expand=True)
        self.sample_listbox.bind("<<ListboxSelect>>", self._on_select_saved)
        attach_tooltip(self.sample_listbox, "Click any saved sample to load its protocol, barcode, and test rows.")

        sb_btns = ttk.Frame(left_frame)
        sb_btns.pack(fill=tk.X, pady=(6, 0))
        ref_btn = ttk.Button(sb_btns, text="Refresh", command=self._refresh_sample_list)
        ref_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))
        attach_tooltip(ref_btn, "Reload saved JSON samples from the saved_samples/ folder.")

        del_btn = ttk.Button(sb_btns, text="Delete", command=self._delete_selected_sample)
        del_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(3, 0))
        attach_tooltip(del_btn, "Delete the currently selected sample file from saved_samples/.")

        # ---------------- RIGHT WORKSPACE ----------------
        right_frame = ttk.Frame(main_pane)
        main_pane.add(right_frame, weight=1)

        # 0. Chiron Driver Launcher & Process Manager
        self.drv_frame = ttk.LabelFrame(right_frame, text="0. Chiron Instrument Driver Manager (C:\\chiron)", padding=8)
        self.drv_frame.pack(fill=tk.X, pady=(0, 4))
        self.drv_frame.columnconfigure(1, weight=1)

        ttk.Label(self.drv_frame, text="Driver EXE:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.driver_var = tk.StringVar(value=self.settings.get("selected_driver", ""))
        self.driver_combo = ttk.Combobox(
            self.drv_frame, textvariable=self.driver_var, state="readonly", width=36
        )
        self.driver_combo.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        self.driver_combo.bind("<<ComboboxSelected>>", self._on_driver_selected)
        attach_tooltip(
            self.driver_combo,
            "Auto-discovered Chiron driver executables in C:\\chiron. Selecting one updates the watched log folder, protocol, and available Fault Injections.",
        )

        self.driver_status_var = tk.StringVar(value="\u25cf Stopped")
        self.driver_status_lbl = ttk.Label(
            self.drv_frame, textvariable=self.driver_status_var, foreground="#dc2626", font=("Segoe UI", 9, "bold")
        )
        self.driver_status_lbl.grid(row=0, column=2, sticky="w", padx=(0, 10))

        drv_btns = ttk.Frame(self.drv_frame)
        drv_btns.grid(row=0, column=3, sticky="e")

        btn_drv_start = ttk.Button(drv_btns, text="\u25b6 Start (Admin)", command=self._on_start_driver)
        btn_drv_start.pack(side=tk.LEFT, padx=(0, 4))
        attach_tooltip(btn_drv_start, "Launch the selected Chiron driver as Administrator with its working folder set automatically.")

        btn_drv_restart = ttk.Button(drv_btns, text="\u21bb Restart", command=self._on_restart_driver)
        btn_drv_restart.pack(side=tk.LEFT, padx=(0, 4))
        attach_tooltip(btn_drv_restart, "Stop the running driver and immediately relaunch it as Administrator (handy after swapping a DLL).")

        btn_drv_stop = ttk.Button(drv_btns, text="\u25a0 Stop", command=self._on_stop_driver)
        btn_drv_stop.pack(side=tk.LEFT, padx=(0, 4))
        attach_tooltip(btn_drv_stop, "Force-stop the selected Chiron driver process.")

        btn_drv_browse = ttk.Button(drv_btns, text="Browse...", command=self._on_browse_driver)
        btn_drv_browse.pack(side=tk.LEFT, padx=(0, 4))
        attach_tooltip(btn_drv_browse, "Select any Chiron driver .exe outside C:\\chiron.")

        btn_drv_folder = ttk.Button(drv_btns, text="\U0001f4c2", width=3, command=self._on_open_driver_folder)
        btn_drv_folder.pack(side=tk.LEFT)
        attach_tooltip(btn_drv_folder, "Open the selected driver's folder in Windows Explorer.")

        # 1. Protocol & Sample Metadata
        self.meta_frame = ttk.LabelFrame(right_frame, text="1. Analyzer & Default Barcode Configuration", padding=6)
        self.meta_frame.pack(fill=tk.X, pady=(0, 4))
        self.meta_frame.columnconfigure(1, weight=2)
        self.meta_frame.columnconfigure(3, weight=1)

        saved_proto = self.settings.get("protocol", "5")
        if saved_proto not in PROTOCOLS:
            saved_proto = "5"

        ttk.Label(self.meta_frame, text="Protocol:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.proto_var = tk.StringVar(value=PROTOCOLS[saved_proto])
        self.proto_combo = ttk.Combobox(
            self.meta_frame, textvariable=self.proto_var, values=list(PROTOCOLS.values()), state="readonly", width=28
        )
        self.proto_combo.grid(row=0, column=1, sticky="ew", padx=(0, 14))
        self.proto_combo.bind("<<ComboboxSelected>>", self._on_proto_changed)
        attach_tooltip(
            self.proto_combo,
            "Select the analyzer wire protocol. Automatically switches the watched Chiron driver log folder, default port, and Fault Injection list.",
        )

        ttk.Label(self.meta_frame, text="Source UID:").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.uid_var = tk.StringVar(value=self.settings.get("source_uid", "CA-600"))
        uid_entry = ttk.Entry(self.meta_frame, textvariable=self.uid_var, width=16)
        uid_entry.grid(row=0, column=3, sticky="ew")
        attach_tooltip(
            uid_entry,
            "Instrument identifier placed in the ASTM H-record / HL7 MSH header (must match Chiron's Branch Instrument SourceUID when SourceUIDBinding is off).",
        )

        ttk.Label(self.meta_frame, text="Default Barcode:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(4, 0))
        self.sample_var = tk.StringVar(value="85308841-CIT1")
        sample_entry = ttk.Entry(self.meta_frame, textvariable=self.sample_var, width=22)
        sample_entry.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=(4, 0))
        attach_tooltip(
            sample_entry,
            "Enter a full tube barcode (e.g. 85308841-CIT1) or a bare requisition # (e.g. 85308841) to query all 7 standard tube suffixes.",
        )

        ttk.Label(self.meta_frame, text="Non-numeric:").grid(row=1, column=2, sticky="w", padx=(0, 6), pady=(4, 0))
        self.non_num_var = tk.StringVar(value="skip")
        non_num_combo = ttk.Combobox(
            self.meta_frame, textvariable=self.non_num_var, values=["skip", "dashes", "keep"], state="readonly", width=10
        )
        non_num_combo.grid(row=1, column=3, sticky="w", pady=(4, 0))
        attach_tooltip(
            non_num_combo,
            "How non-numeric test values are handled when parsing the results box: skip row, replace with '-----', or keep raw text.",
        )

        # Row 2: Protocol-Aware Fault Injection Dropdown
        ttk.Label(self.meta_frame, text="Fault Injection:").grid(row=2, column=0, sticky="w", padx=(0, 6), pady=(4, 0))
        initial_faults = PROTOCOL_FAULTS.get(saved_proto, [])
        self.fault_var = tk.StringVar(value=initial_faults[0] if initial_faults else "")
        self.fault_combo = ttk.Combobox(
            self.meta_frame,
            textvariable=self.fault_var,
            values=tuple(initial_faults),
            state="readonly" if initial_faults else tk.DISABLED,
            width=40,
        )
        self.fault_combo.grid(row=2, column=1, sticky="ew", padx=(0, 14), pady=(4, 0))
        attach_tooltip(
            self.fault_combo,
            "Inject realistic analyzer-specific or RS-232/Moxa wire faults. Empty/disabled if the selected instrument has no fault profiles implemented.",
        )

        ttk.Label(self.meta_frame, text="Age (hrs ago):").grid(row=2, column=2, sticky="w", padx=(0, 6), pady=(4, 0))
        self.age_hours_var = tk.StringVar(value="0")
        age_entry = ttk.Entry(self.meta_frame, textvariable=self.age_hours_var, width=8)
        age_entry.grid(row=2, column=3, sticky="w", pady=(4, 0))
        attach_tooltip(age_entry, "Backdate the message timestamp by N hours (useful for testing specimen date-window matching).")

        # Row 3: Clean option checkboxes
        opts_row = ttk.Frame(self.meta_frame)
        opts_row.grid(row=3, column=0, columnspan=4, sticky="w", pady=(5, 0))

        self.carets_var = tk.BooleanVar(value=True)
        self.carets_chk = ttk.Checkbutton(opts_row, text="Prefix '^^^'", variable=self.carets_var)
        self.carets_chk.pack(side=tk.LEFT, padx=(0, 14))
        attach_tooltip(self.carets_chk, "Wrap test codes in ASTM Universal Test ID carets (^^^CODE^). Locked ON for Cobas and CA-600.")

        self.dedup_var = tk.BooleanVar(value=True)
        dedup_chk = ttk.Checkbutton(opts_row, text="Auto Dedup-Bypass", variable=self.dedup_var)
        dedup_chk.pack(side=tk.LEFT, padx=(0, 14))
        attach_tooltip(
            dedup_chk,
            "On repeat pushes of the same barcode, nudges the first numeric result by +0.001 so Chiron does not ignore duplicate results.",
        )

        self.ask_tubes_var = tk.BooleanVar(value=True)
        tubes_chk = ttk.Checkbutton(opts_row, text="Assign Tubes pop-up", variable=self.ask_tubes_var)
        tubes_chk.pack(side=tk.LEFT, padx=(0, 14))
        attach_tooltip(tubes_chk, "Show the per-test Tube Assignment review modal before transmitting results.")

        self.strict_ca600_var = tk.BooleanVar(value=True)
        strict_chk = ttk.Checkbutton(opts_row, text="Strict CA-600 NAK", variable=self.strict_ca600_var)
        strict_chk.pack(side=tk.LEFT, padx=(0, 14))
        attach_tooltip(
            strict_chk,
            "Enforces exact Sysmex CA-600 receiver rules during QUERY ORDERS and replies with NAK (0x15) if Chiron sends invalid H/O fields or unmapped assays.",
        )

        self.moxa_var = tk.BooleanVar(value=bool(self.settings.get("moxa_mode", False)))
        moxa_chk = ttk.Checkbutton(
            opts_row, text="Moxa 9600-Baud Bridge", variable=self.moxa_var, command=self._persist_settings
        )
        moxa_chk.pack(side=tk.LEFT)
        attach_tooltip(
            moxa_chk,
            "Simulates a Moxa NPort RS-232-to-Ethernet converter by splitting outbound frames into 12\u201328 byte TCP chunks at 9600-baud pacing.",
        )

        # 2. Results Input Area
        self.res_frame = ttk.LabelFrame(
            right_frame,
            text="2. Results (Smart Paste: Code | Value | Unit  OR  Lab Table)",
            padding=10,
        )
        self.res_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 4))

        self.results_text = scrolledtext.ScrolledText(self.res_frame, height=3, font=("Consolas", 10))
        self.results_text.pack(fill=tk.BOTH, expand=True)
        self.results_text.insert(
            "1.0",
            "040|12.4|sec\n050|29.6|sec\n",
        )
        attach_tooltip(
            self.results_text,
            "Format: Code|Value|Unit|OptionalBarcode (e.g., 040|12.4|sec|85308841-CIT1). Also supports pasting tab-separated lab tables.",
        )

        def _on_results_modified(_event: tk.Event) -> None:
            if self.results_text.edit_modified():
                self._update_result_count()
                self.results_text.edit_modified(False)

        self.results_text.bind("<<Modified>>", _on_results_modified)
        self.results_text.edit_modified(False)

        res_toolbar = ttk.Frame(self.res_frame)
        res_toolbar.pack(fill=tk.X, pady=(8, 0))

        btn_clean = ttk.Button(res_toolbar, text="Format / Clean Table", command=self._clean_results_box)
        btn_clean.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(btn_clean, "Normalize pasted lab rows into clean Pipe-delimited Code|Value|Unit lines.")

        btn_new = ttk.Button(res_toolbar, text="New Sample", command=self._new_sample)
        btn_new.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(btn_new, "Clear the barcode and results editor to start a fresh sample.")

        btn_gen = ttk.Button(res_toolbar, text="Generate Results", command=self._generate_results)
        btn_gen.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(
            btn_gen,
            "Auto-fill realistic values (including ~25% random abnormals) for downloaded host orders or the selected protocol's default panel.",
        )

        btn_save = ttk.Button(res_toolbar, text="Save Sample", command=self._save_current_sample)
        btn_save.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(btn_save, "Save the current protocol, barcode, and test rows to saved_samples/ for quick reuse.")

        btn_herc = ttk.Button(res_toolbar, text="Copy Hercules Frames", command=self._copy_hercules)
        btn_herc.pack(side=tk.LEFT)
        attach_tooltip(btn_herc, "Copy raw wire frames formatted with $02/$0D/$03 hex escapes for Hercules Terminal.")

        # 3. Transport Settings & Transmit Controls
        self.trans_frame = ttk.LabelFrame(right_frame, text="3. Transport & Transmit", padding=6)
        self.trans_frame.pack(fill=tk.X, pady=(0, 4))
        self.trans_frame.columnconfigure(3, weight=1)
        self.trans_frame.columnconfigure(5, weight=1)

        self.transport_var = tk.StringVar(value=self.settings.get("transport", "TCP Client"))
        ttk.Label(self.trans_frame, text="Mode:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        t_combo = ttk.Combobox(
            self.trans_frame,
            textvariable=self.transport_var,
            values=["TCP Client", "TCP Server", "Serial COM"],
            state="readonly",
            width=13,
        )
        t_combo.grid(row=0, column=1, sticky="w", padx=(0, 14))
        t_combo.bind("<<ComboboxSelected>>", self._on_transport_changed)
        attach_tooltip(
            t_combo,
            "TCP Client: Simulator connects to Chiron (ServerMode=true). TCP Server: Chiron connects to Simulator (ServerMode=false). Serial COM: Direct RS-232.",
        )

        ttk.Label(self.trans_frame, text="Host / IP:").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.host_var = tk.StringVar(value=self.settings.get("host", "172.16.106.181"))
        self.host_entry = ttk.Entry(self.trans_frame, textvariable=self.host_var, width=18)
        self.host_entry.grid(row=0, column=3, sticky="ew", padx=(0, 14))
        attach_tooltip(self.host_entry, "IP address of the Chiron driver PC (TCP Client) or 0.0.0.0 to bind all interfaces (TCP Server).")

        ttk.Label(self.trans_frame, text="Port:").grid(row=0, column=4, sticky="w", padx=(0, 6))
        self.port_var = tk.StringVar(value=self.settings.get("port", "7060"))
        self.port_entry = ttk.Entry(self.trans_frame, textvariable=self.port_var, width=9)
        self.port_entry.grid(row=0, column=5, sticky="w")
        attach_tooltip(self.port_entry, "TCP port number (e.g., 7060 for CA-600, 7080 for Cobas c 311, 50551 for Moxa Sim Bridge).")

        ttk.Label(self.trans_frame, text="COM:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(4, 0))
        com_defaults = self._detect_com_ports()
        saved_com = self.settings.get("com_port", "COM11" if "COM11" in com_defaults else com_defaults[0])
        self.com_var = tk.StringVar(value=saved_com)
        self.com_combo = ttk.Combobox(self.trans_frame, textvariable=self.com_var, values=com_defaults, width=11)
        self.com_combo.grid(row=1, column=1, sticky="w", padx=(0, 14), pady=(4, 0))
        attach_tooltip(self.com_combo, "Serial COM port when Mode is set to Serial COM.")

        ttk.Label(self.trans_frame, text="Baud:").grid(row=1, column=2, sticky="w", padx=(0, 6), pady=(4, 0))
        self.baud_var = tk.StringVar(value=self.settings.get("baud", "9600"))
        self.baud_combo = ttk.Combobox(
            self.trans_frame, textvariable=self.baud_var, values=["9600", "19200", "38400", "115200"], width=10
        )
        self.baud_combo.grid(row=1, column=3, sticky="w", pady=(4, 0))
        attach_tooltip(self.baud_combo, "Serial baud rate (Sysmex CA-600 default is 9600).")

        self.conn_status_var = tk.StringVar(value="\u25cf Disconnected")
        self.conn_status_lbl = ttk.Label(
            self.trans_frame, textvariable=self.conn_status_var, foreground="#dc2626", font=("Segoe UI", 9, "bold")
        )
        self.conn_status_lbl.grid(row=1, column=3, sticky="e", padx=(0, 10), pady=(4, 0))

        btn_box = ttk.Frame(self.trans_frame)
        btn_box.grid(row=1, column=4, columnspan=2, sticky="e", pady=(4, 0))

        self.connect_btn = ttk.Button(btn_box, text="Connect", command=self._on_connect_toggle)
        self.connect_btn.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(self.connect_btn, "Open or close the persistent TCP / Serial transport connection.")

        self.query_btn = ttk.Button(btn_box, text="QUERY ORDERS", command=self._on_query_clicked)
        self.query_btn.pack(side=tk.LEFT, padx=(0, 6))
        attach_tooltip(
            self.query_btn,
            "Send an ASTM Host Inquiry (Q frame) for the Default Barcode and download pending orders from Chiron.",
        )

        self.push_btn = ttk.Button(btn_box, text="PUSH SAMPLE", style="Accent.TButton", command=self._on_push_clicked)
        self.push_btn.pack(side=tk.LEFT)
        attach_tooltip(self.push_btn, "Transmit the test results in Section 2 to the connected Chiron driver.")

        self._on_proto_changed(init=True)
        self._on_transport_changed()

        # 4. Live Wire Monitor Log
        self.log_frame = ttk.LabelFrame(right_frame, text="4. Live Wire & Chiron Driver Log", padding=6)
        self.log_frame.pack(fill=tk.BOTH, expand=True)

        log_btns = ttk.Frame(self.log_frame)
        log_btns.pack(side=tk.BOTTOM, fill=tk.X, pady=(5, 0))

        self.watched_lbl_var = tk.StringVar(value=f"Driver Log: {self.watched_dir}")
        ttk.Label(log_btns, textvariable=self.watched_lbl_var, style="Muted.TLabel").pack(side=tk.LEFT)

        btn_clear = ttk.Button(log_btns, text="Clear Log", command=self._clear_log)
        btn_clear.pack(side=tk.RIGHT)
        attach_tooltip(btn_clear, "Clear the Live Wire Log window.")

        btn_copy_log = ttk.Button(log_btns, text="Copy Log", command=self._copy_log)
        btn_copy_log.pack(side=tk.RIGHT, padx=(0, 6))
        attach_tooltip(btn_copy_log, "Copy the full Live Wire Log to the clipboard.")

        btn_save_log = ttk.Button(log_btns, text="Save Log", command=self._save_log_to_txt)
        btn_save_log.pack(side=tk.RIGHT, padx=(0, 6))
        attach_tooltip(btn_save_log, "Export the Live Wire Log to a .txt file.")

        self.log_expanded = False
        self.expand_log_btn = ttk.Button(log_btns, text="Expand Log", command=self._toggle_expand_log)
        self.expand_log_btn.pack(side=tk.RIGHT, padx=(0, 6))
        attach_tooltip(self.expand_log_btn, "Expand the Live Wire Log to fill the full window, or restore the normal view.")

        self.log_box = scrolledtext.ScrolledText(
            self.log_frame, height=11, font=("Consolas", 9), bg="#0f172a", fg="#e2e8f0", state=tk.DISABLED
        )
        self.log_box.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # BOTTOM STATUS BAR
        status_bar = ttk.Frame(self, padding=(12, 3, 12, 6))
        status_bar.pack(fill=tk.X)
        self.footer_var = tk.StringVar(
            value="Ready  \u2022  Click '\U0001f50c Moxa Sim' to open the Moxa NPort 5110/5150 Serial<->Ethernet Bridge Simulator."
        )
        ttk.Label(status_bar, textvariable=self.footer_var, style="Muted.TLabel").pack(side=tk.LEFT)

    # ---------------- LAUNCH COMPANION MOXA SIMULATOR ----------------

    def _launch_moxa_simulator(self) -> None:
        moxa_exe = BASE_DIR / "Moxa-NPort-Simulator.exe"
        moxa_py = BASE_DIR / "Moxa-NPort-Simulator.py"
        if moxa_exe.exists():
            subprocess.Popen([str(moxa_exe)], cwd=str(BASE_DIR))
            self.log(f"[\u2713] Launched {moxa_exe.name}")
        elif moxa_py.exists():
            subprocess.Popen([sys.executable, str(moxa_py)], cwd=str(BASE_DIR))
            self.log(f"[\u2713] Launched {moxa_py.name}")
        else:
            messagebox.showinfo(
                "Moxa Simulator Not Found",
                f"Could not find Moxa-NPort-Simulator.exe or Moxa-NPort-Simulator.py in:\n{BASE_DIR}",
            )

    # ---------------- DRIVER LAUNCHER & PROCESS MANAGER ----------------

    def _refresh_driver_list(self, select_path: Path | None = None) -> None:
        self.driver_map = discover_chiron_drivers(CHIRON_ROOT_DIR)
        if select_path and select_path.exists():
            lbl = f"{select_path.stem}  ({select_path.parent.name})"
            self.driver_map[lbl] = select_path

        labels = list(self.driver_map.keys())
        self.driver_combo.configure(values=labels)

        if select_path:
            lbl = f"{select_path.stem}  ({select_path.parent.name})"
            if lbl in self.driver_map:
                self.driver_var.set(lbl)
        elif self.driver_var.get() not in self.driver_map and labels:
            self.driver_var.set(labels[0])

        self._on_driver_selected()

    def _get_selected_driver_path(self) -> Path | None:
        return self.driver_map.get(self.driver_var.get())

    def _on_driver_selected(self, _event=None) -> None:
        exe_path = self._get_selected_driver_path()
        if exe_path:
            self.watched_dir = str(exe_path.parent)
            if hasattr(self, "watched_lbl_var"):
                self.watched_lbl_var.set(f"Driver Log: {self.watched_dir}")

            name_low = exe_path.stem.lower()
            matched_proto = None
            if "ca600" in name_low or "cs2500" in name_low or "sysmex" in name_low:
                matched_proto = "5"
            elif "cobas" in name_low or "c311" in name_low or "e411" in name_low:
                matched_proto = "4"
            elif "beckmanau" in name_low or "au480" in name_low or "au680" in name_low:
                matched_proto = "3"
            elif "hl7" in name_low:
                matched_proto = "2"
            elif "dxh" in name_low or "astm" in name_low:
                matched_proto = "1"

            if matched_proto:
                if PROTOCOL_BY_LABEL.get(self.proto_var.get()) != matched_proto:
                    self.proto_var.set(PROTOCOLS[matched_proto])
                self._on_proto_changed()
            elif hasattr(self, "fault_combo"):
                self.fault_combo["values"] = ()
                self.fault_var.set("")
                self.fault_combo.configure(state=tk.DISABLED)

        self._persist_settings()
        self._update_driver_status_now()

    def _update_driver_status_now(self) -> None:
        exe_path = self._get_selected_driver_path()
        if not exe_path:
            self.driver_status_var.set("\u25cf Not Found")
            self.driver_status_lbl.configure(foreground="#64748b")
            return
        running = is_exe_running(exe_path.name)
        if running:
            self.driver_status_var.set("\u25cf Running")
            self.driver_status_lbl.configure(foreground="#16a34a")
        else:
            self.driver_status_var.set("\u25cf Stopped")
            self.driver_status_lbl.configure(foreground="#dc2626")

    def _poll_driver_status(self) -> None:
        if self._closing:
            return
        exe_path = self._get_selected_driver_path()
        if exe_path:
            def _check(p=exe_path):
                running = is_exe_running(p.name)
                if not self._closing:
                    self.after(
                        0,
                        lambda r=running: (
                            self.driver_status_var.set("\u25cf Running" if r else "\u25cf Stopped"),
                            self.driver_status_lbl.configure(foreground="#16a34a" if r else "#dc2626"),
                        ),
                    )
            threading.Thread(target=_check, daemon=True).start()
        self.after(2500, self._poll_driver_status)

    def _on_start_driver(self) -> None:
        exe_path = self._get_selected_driver_path()
        if not exe_path or not exe_path.exists():
            messagebox.showwarning("Driver Not Found", "Select a valid Chiron driver executable first.")
            return
        if is_exe_running(exe_path.name):
            self.log(f"[*] {exe_path.name} is already running.")
            self._update_driver_status_now()
            return
        self.watched_dir = str(exe_path.parent)
        self.watched_lbl_var.set(f"Driver Log: {self.watched_dir}")
        ok, detail = launch_exe_as_admin(exe_path)
        if ok:
            self.log(f"[\u2713] Launched {exe_path.name} ({detail}) [cwd: {exe_path.parent}]")
            self.after(1000, self._update_driver_status_now)
        else:
            self.log(f"[!] Failed to launch {exe_path.name}: {detail}")

    def _on_restart_driver(self) -> None:
        exe_path = self._get_selected_driver_path()
        if not exe_path or not exe_path.exists():
            messagebox.showwarning("Driver Not Found", "Select a valid Chiron driver executable first.")
            return

        def _worker():
            self._disconnect_transport(silent=True)
            if is_exe_running(exe_path.name):
                self.log(f"[*] Stopping {exe_path.name}...")
                if not stop_exe_as_admin(exe_path.name):
                    self.log(f"[!] Aborted restart: {exe_path.name} is still running (UAC cancelled or access denied).")
                    if not self._closing:
                        self.after(0, self._update_driver_status_now)
                    return

            self.watched_dir = str(exe_path.parent)
            self.after(0, lambda: self.watched_lbl_var.set(f"Driver Log: {self.watched_dir}"))
            ok, detail = launch_exe_as_admin(exe_path)
            if ok:
                self.log(f"[\u2713] Restarted {exe_path.name} ({detail}).")
            else:
                self.log(f"[!] Could not relaunch {exe_path.name}: {detail}")
            time.sleep(0.8)
            if not self._closing:
                self.after(0, self._update_driver_status_now)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_stop_driver(self) -> None:
        exe_path = self._get_selected_driver_path()
        if not exe_path:
            return
        if not is_exe_running(exe_path.name):
            self.log(f"[*] {exe_path.name} is not running.")
            self._update_driver_status_now()
            return

        def _worker():
            self._disconnect_transport(silent=True)
            self.log(f"[*] Stopping {exe_path.name}...")
            if stop_exe_as_admin(exe_path.name):
                self.log(f"[\u2713] Stopped {exe_path.name}.")
            else:
                self.log(f"[!] Could not stop {exe_path.name} (UAC cancelled or access denied).")
            if not self._closing:
                self.after(0, self._update_driver_status_now)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_browse_driver(self) -> None:
        chosen = filedialog.askopenfilename(
            title="Select Chiron Instrument Driver Executable",
            initialdir=str(CHIRON_ROOT_DIR) if CHIRON_ROOT_DIR.exists() else "C:\\",
            filetypes=[("Executable Files", "*.exe"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        p = Path(chosen)
        self._refresh_driver_list(select_path=p)

    def _on_open_driver_folder(self) -> None:
        exe_path = self._get_selected_driver_path()
        target = exe_path.parent if exe_path and exe_path.parent.exists() else CHIRON_ROOT_DIR
        if target.exists():
            os.startfile(str(target))

    # ---------------- UI EVENT HANDLERS ----------------

    def _detect_com_ports(self) -> list[str]:
        if list_ports:
            ports = [p.device for p in list_ports.comports()]
            if ports:
                return ports
        return ["COM11", "COM10", "COM1", "COM3"]

    def _on_proto_changed(self, _event=None, init: bool = False) -> None:
        proto = PROTOCOL_BY_LABEL[self.proto_var.get()]
        default_dir = PROTOCOL_DRIVER_DIRS.get(proto, r"C:\chiron")
        self.watched_dir = default_dir
        if hasattr(self, "watched_lbl_var"):
            self.watched_lbl_var.set(f"Driver Log: {self.watched_dir}")

        if hasattr(self, "fault_combo"):
            fault_list = PROTOCOL_FAULTS.get(proto, [])
            if fault_list:
                self.fault_combo["values"] = tuple(fault_list)
                self.fault_combo.configure(state="readonly")
                if self.fault_var.get() not in fault_list:
                    self.fault_var.set(fault_list[0])
            else:
                self.fault_combo["values"] = ()
                self.fault_var.set("")
                self.fault_combo.configure(state=tk.DISABLED)

        if hasattr(self, "driver_map") and self.driver_map:
            for lbl, p in self.driver_map.items():
                if str(p.parent).lower() == default_dir.lower():
                    self.driver_var.set(lbl)
                    self._update_driver_status_now()
                    break

        if proto in ("4", "5"):
            self.carets_var.set(True)
            self.carets_chk.configure(state=tk.DISABLED)
            if not init:
                if proto == "5":
                    self.uid_var.set("CA-600")
                    if hasattr(self, "port_var"):
                        self.port_var.set("7060")
                elif proto == "4":
                    self.uid_var.set("Cobas_c311")
                    if hasattr(self, "port_var"):
                        self.port_var.set("7080")
        elif proto == "1":
            self.carets_chk.configure(state=tk.NORMAL)
        else:
            self.carets_var.set(False)
            self.carets_chk.configure(state=tk.DISABLED)

        if not init:
            self._persist_settings()

    def _on_transport_changed(self, _event=None) -> None:
        if getattr(self, "is_connected", False):
            self._disconnect_transport(silent=True)
        mode = self.transport_var.get()
        is_serial = mode == "Serial COM"
        self.host_entry.configure(state=tk.DISABLED if is_serial else tk.NORMAL)
        self.port_entry.configure(state=tk.DISABLED if is_serial else tk.NORMAL)
        self.com_combo.configure(state=tk.NORMAL if is_serial else tk.DISABLED)
        self.baud_combo.configure(state=tk.NORMAL if is_serial else tk.DISABLED)
        if mode == "TCP Server" and self.host_var.get() == "172.16.106.181":
            self.host_var.set("0.0.0.0")
        elif mode == "TCP Client" and self.host_var.get() == "0.0.0.0":
            self.host_var.set("172.16.106.181")
        self._persist_settings()

    def _clean_results_box(self) -> None:
        raw = self.results_text.get("1.0", tk.END)
        parsed = parse_results_block(raw, self.non_num_var.get())
        if not parsed:
            messagebox.showwarning("No Results", "No valid result rows found to format.")
            return

        formatted_lines = [
            f"{c}|{v}|{u}|{ov}" if ov else f"{c}|{v}|{u}"
            for c, v, u, ov in parsed
        ]
        self.results_text.delete("1.0", tk.END)
        self.results_text.insert("1.0", "\n".join(formatted_lines) + "\n")
        self.log(f"[*] Formatted & cleaned {len(formatted_lines)} result row(s).")
        self._update_result_count()

    def _update_result_count(self) -> None:
        if not hasattr(self, "res_frame"):
            return
        lines = [
            ln.strip()
            for ln in self.results_text.get("1.0", tk.END).splitlines()
            if ln.strip()
        ]
        count = len(lines)
        label = "1 row" if count == 1 else f"{count} rows"
        self.res_frame.configure(
            text=f"2. Results (Smart Paste: Code | Value | Unit  OR  Lab Table)  \u2014  {label}"
        )

    def _refresh_sample_list(self) -> None:
        self.saved_files = sorted(SAMPLES_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        self._filter_sample_list()

    def _filter_sample_list(self) -> None:
        if not hasattr(self, "sample_listbox"):
            return
        query = self.sample_search_var.get().strip().lower() if hasattr(self, "sample_search_var") else ""
        self.sample_listbox.delete(0, tk.END)
        self.filtered_files = []
        for fpath in self.saved_files:
            try:
                data = json.loads(fpath.read_text(encoding="utf-8"))
                label = f"{data.get('source_uid', '')} | {data.get('sample_id', '')} ({len(data.get('results', []))})"
            except Exception:
                label = fpath.name
            if not query or query in label.lower() or query in fpath.name.lower():
                self.filtered_files.append(fpath)
                self.sample_listbox.insert(tk.END, label)

    def _on_select_saved(self, _event=None) -> None:
        sel = self.sample_listbox.curselection()
        if not sel:
            return
        fpath = self.filtered_files[sel[0]]
        try:
            data = json.loads(fpath.read_text(encoding="utf-8"))
        except Exception as exc:
            messagebox.showerror("Load Error", f"Could not read {fpath.name}: {exc}")
            return

        proto_code = data.get("protocol", "1")
        if proto_code in PROTOCOLS:
            self.proto_var.set(PROTOCOLS[proto_code])
        self.uid_var.set(data.get("source_uid", "INSTRUMENT"))
        self.sample_var.set(data.get("sample_id", ""))
        self.carets_var.set(bool(data.get("use_carets", False)))
        self._on_proto_changed(init=True)

        lines = [
            f"{r['code']}|{r['value']}|{r.get('unit', '')}|{r['barcode']}"
            if r.get("barcode")
            else f"{r['code']}|{r['value']}|{r.get('unit', '')}"
            for r in data.get("results", [])
        ]
        self.results_text.delete("1.0", tk.END)
        self.results_text.insert("1.0", "\n".join(lines) + "\n")
        self.log(f"[*] Loaded saved sample: {fpath.name}")
        self._update_result_count()

    def _delete_selected_sample(self) -> None:
        sel = self.sample_listbox.curselection()
        if not sel:
            return
        fpath = self.filtered_files[sel[0]]
        if messagebox.askyesno("Delete Sample", f"Delete {fpath.name}"):
            fpath.unlink(missing_ok=True)
            self._refresh_sample_list()

    def _save_current_sample(
        self, silent: bool = False, override_results: list[tuple[str, str, str, str]] | None = None
    ) -> None:
        proto = PROTOCOL_BY_LABEL[self.proto_var.get()]
        uid = self.uid_var.get().strip() or "INSTRUMENT"
        sample_id = self.sample_var.get().strip() or "NOSAMPLE"
        results = override_results or parse_results_block(self.results_text.get("1.0", tk.END), self.non_num_var.get())
        if not results:
            if not silent:
                messagebox.showwarning("Nothing to Save", "Enter at least one valid test result first.")
            return

        safe_uid = re.sub(r"[^A-Za-z0-9._-]+", "_", uid).strip("_") or "INST"
        safe_sid = re.sub(r"[^A-Za-z0-9._-]+", "_", sample_id).strip("_") or "SAMPLE"
        fpath = SAMPLES_DIR / f"{safe_uid}_{safe_sid}.json"

        payload = {
            "protocol": proto,
            "protocol_name": PROTOCOLS[proto],
            "source_uid": uid,
            "sample_id": sample_id,
            "use_carets": self.carets_var.get(),
            "saved_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "results": [
                {"code": c, "value": v, "unit": u, **({"barcode": ov} if ov else {})}
                for c, v, u, ov in results
            ],
        }
        fpath.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._refresh_sample_list()
        self.log(f"[\u2713] Saved sample -> {fpath.name}")

    def _new_sample(self) -> None:
        self.sample_listbox.selection_clear(0, tk.END)
        self.sample_var.set("")
        self.results_text.delete("1.0", tk.END)
        self.log("[*] Ready for new sample entry.")
        self._update_result_count()

    def _generate_results(self) -> None:
        proto_label = self.proto_var.get()
        proto_id = PROTOCOL_BY_LABEL.get(proto_label, "1")
        panel = SAMPLE_PANELS.get(proto_id, SAMPLE_PANELS["1"])

        range_lookup: dict[str, tuple[float, float, int, str]] = {}
        for p_items in SAMPLE_PANELS.values():
            for c, lo, hi, dec, u in p_items:
                range_lookup[c.upper()] = (lo, hi, dec, u)

        existing_raw = self.results_text.get("1.0", tk.END).strip()
        existing_rows = [ln.strip() for ln in existing_raw.splitlines() if ln.strip()]

        has_blank_orders = any(
            len(ln.split("|")) >= 2 and ln.split("|")[1].strip() == ""
            for ln in existing_rows
        )

        lines: list[str] = []
        abnormal_count = 0

        if has_blank_orders:
            for ln in existing_rows:
                parts = [p.strip() for p in ln.split("|")]
                code = parts[0]
                unit = parts[2] if len(parts) > 2 else ""
                barcode_ov = parts[3] if len(parts) > 3 else ""

                lo, hi, dec, default_u = range_lookup.get(code.upper(), (1.0, 20.0, 1, unit or "sec"))
                if not unit:
                    unit = default_u

                if random.random() < 0.25:
                    abnormal_count += 1
                    val = (
                        max(0.1, lo * random.uniform(0.45, 0.85))
                        if random.choice(["low", "high"]) == "low"
                        else hi * random.uniform(1.15, 1.85)
                    )
                else:
                    val = random.uniform(lo, hi)

                formatted_val = f"{val:.{dec}f}"
                lines.append(
                    f"{code}|{formatted_val}|{unit}|{barcode_ov}"
                    if barcode_ov
                    else f"{code}|{formatted_val}|{unit}"
                )

            self.results_text.delete("1.0", tk.END)
            self.results_text.insert("1.0", "\n".join(lines) + "\n")
            self.log(f"[*] Generated fictional values for {len(lines)} host-ordered test(s) ({abnormal_count} abnormal).")
            self._update_result_count()
            return

        for code, low, high, decimals, unit in panel:
            if random.random() < 0.25:
                abnormal_count += 1
                if random.choice(["low", "high"]) == "low":
                    val = max(0.1, low * random.uniform(0.45, 0.85))
                else:
                    val = high * random.uniform(1.15, 1.85)
            else:
                val = random.uniform(low, high)

            formatted_val = f"{val:.{decimals}f}"
            lines.append(f"{code}|{formatted_val}|{unit}")

        self.results_text.delete("1.0", tk.END)
        self.results_text.insert("1.0", "\n".join(lines) + "\n")
        self.log(f"[*] Generated {len(lines)} results ({abnormal_count} abnormal) for {proto_label}.")
        self._update_result_count()
 
    def _copy_hercules(self) -> None:
        proto = PROTOCOL_BY_LABEL[self.proto_var.get()]
        uid = self.uid_var.get().strip() or "INSTRUMENT"
        sample_id = self.sample_var.get().strip()
        fault = self.fault_var.get().strip() or "None (Normal Clean Wire)"
        results = parse_results_block(self.results_text.get("1.0", tk.END), self.non_num_var.get())
        if not results:
            messagebox.showwarning("No Results", "Enter at least one result first.")
            return

        batches = build_payload(proto, uid, sample_id, results, self.carets_var.get(), fault=fault)
        lines: list[str] = []
        for barcode, batch_payload in batches:
            lines.append(f"// --- TUBE: {barcode} (Fault: {fault}) ---")
            if proto in ("1", "4", "5"):
                for f in batch_payload:
                    txt = f[1:-4].decode("ascii")
                    cs = f[-4:-2].decode("ascii")
                    lines.append(f"$02{escape_hercules_macros(txt).replace(chr(13), '$0D')}$03{cs}$0D$0A")
            elif proto == "2":
                txt = batch_payload[1:-2].decode("ascii")
                lines.append(f"$0B{escape_hercules_macros(txt).replace(chr(13), '$0D')}$1C$0D")
            else:
                txt = batch_payload[1:-1].decode("ascii")
                lines.append(f"$02{escape_hercules_macros(txt)}$03")

        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        self.log("[\u2713] Copied Hercules frames (HEX UNCHECKED) to clipboard.")

    # ---------------- TRANSMISSION WORKER ----------------

    def _set_conn_state(self, connected: bool, label: str | None = None) -> None:
        if self._closing:
            return
        self.is_connected = connected
        if connected:
            self.conn_status_var.set(label or "\u25cf Connected")
            self.conn_status_lbl.configure(foreground="#16a34a")
            self.connect_btn.configure(text="Disconnect", state=tk.NORMAL)
        else:
            self.conn_status_var.set(label or "\u25cf Disconnected")
            self.conn_status_lbl.configure(foreground="#dc2626")
            self.connect_btn.configure(text="Connect", state=tk.NORMAL)

    def _on_connect_toggle(self) -> None:
        if self.is_connected:
            self._disconnect_transport()
            return

        self._persist_settings()
        mode = self.transport_var.get()
        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get().strip() or "7060")
        except ValueError:
            messagebox.showerror("Invalid Port", "Port must be a valid integer.")
            return
        com_port = self.com_var.get().strip()
        baud = int(self.baud_var.get().strip() or "9600")

        self.connect_btn.configure(state=tk.DISABLED)
        self.conn_status_var.set("\u25cf Connecting...")
        self.conn_status_lbl.configure(foreground="#d97706")

        threading.Thread(
            target=self._connect_worker,
            args=(mode, host, port, com_port, baud),
            daemon=True,
        ).start()

    def _connect_worker(self, mode: str, host: str, port: int, com_port: str, baud: int) -> None:
        with self.io_lock:
            try:
                if mode == "TCP Client":
                    if self.tcp_session:
                        self.tcp_session.close()
                    sess = TcpClientSession(host, port)
                    sess.open(self.log)
                    self.tcp_session = sess
                    self.tcp_session_key = (host, port)
                    self.log(f"[\u2713] Connected (TCP Client) -> {host}:{port}")
                    self.after(0, lambda: self._set_conn_state(True, f"\u25cf Connected ({host}:{port})"))

                elif mode == "TCP Server":
                    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    srv.bind((host, port))
                    srv.listen(1)
                    srv.settimeout(30.0)
                    self.tcp_server_sock = srv
                    self.log(f"[*] TCP Server listening on {host}:{port} (waiting up to 30s for Chiron)...")
                    conn, addr = srv.accept()
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    conn.settimeout(15.0)
                    self.tcp_server_conn = conn
                    self.log(f"[\u2713] Driver connected from {addr[0]}:{addr[1]}")
                    self.after(0, lambda: self._set_conn_state(True, f"\u25cf Client {addr[0]}:{addr[1]}"))

                elif mode == "Serial COM":
                    if serial is None:
                        raise RuntimeError("pyserial not installed. Run: python -m pip install pyserial")
                    self.log(f"[*] Opening {com_port} @ {baud} baud...")
                    ser = serial.Serial(com_port, baudrate=baud, timeout=2.0, dsrdtr=False, rtscts=False)
                    time.sleep(0.25)
                    ser.reset_input_buffer()
                    ser.reset_output_buffer()
                    self.serial_session = ser
                    self.log(f"[\u2713] Connected (Serial) -> {com_port} @ {baud}")
                    self.after(0, lambda: self._set_conn_state(True, f"\u25cf Connected ({com_port})"))

            except Exception as exc:
                self.log(f"[!] Connect failed: {exc}")
                self._disconnect_transport(silent=True)
                self.after(0, lambda: self._set_conn_state(False))

    def _disconnect_transport(self, silent: bool = False) -> None:
        if self.tcp_session:
            self.tcp_session.close()
            self.tcp_session = None
            self.tcp_session_key = None
        if self.tcp_server_conn:
            try:
                self.tcp_server_conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.tcp_server_conn.close()
            except OSError:
                pass
            self.tcp_server_conn = None
        if self.tcp_server_sock:
            try:
                self.tcp_server_sock.close()
            except OSError:
                pass
            self.tcp_server_sock = None
        if self.serial_session:
            try:
                self.serial_session.close()
            except OSError:
                pass
            self.serial_session = None

        if not silent:
            self.log("[*] Disconnected transport session.")
        self.after(0, lambda: self._set_conn_state(False))

    def _on_query_clicked(self) -> None:
        proto = PROTOCOL_BY_LABEL[self.proto_var.get()]
        if proto not in ("1", "4", "5"):
            messagebox.showwarning(
                "Unsupported Protocol",
                "ASTM Host Query (Q record) is only supported for ASTM protocols (1, 4, 5).",
            )
            return

        uid = self.uid_var.get().strip() or ("CA-600" if proto == "5" else "INSTRUMENT")
        raw_input = self.sample_var.get().strip()
        if not raw_input:
            messagebox.showwarning(
                "Missing Barcode",
                "Enter a Default Barcode or Requisition # (e.g. 85308833 or 85308833-CIT1).",
            )
            return

        self._persist_settings()
        raw_tokens = [b.strip() for b in re.split(r"[,;\s]+", raw_input) if b.strip()]
        barcodes: list[str] = []
        for tok in raw_tokens:
            if "-" not in tok:
                for tube in COMMON_TUBES:
                    if tube != "(Default Barcode)":
                        barcodes.append(f"{tok}-{tube}")
            else:
                barcodes.append(tok)

        mode = self.transport_var.get()
        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get().strip() or "7060")
        except ValueError:
            messagebox.showerror("Invalid Port", "Port must be a valid integer.")
            return

        strict_ca600 = self.strict_ca600_var.get() and proto == "5"
        moxa_mode = self.moxa_var.get()
        fault = self.fault_var.get().strip() or "None (Normal Clean Wire)"

        self.query_btn.configure(state=tk.DISABLED)
        threading.Thread(
            target=self._query_worker,
            args=(mode, host, port, proto, uid, barcodes, strict_ca600, moxa_mode, fault),
            daemon=True,
        ).start()

    def _query_worker(
        self,
        mode: str,
        host: str,
        port: int,
        proto: str,
        uid: str,
        barcodes: list[str],
        strict_ca600: bool = True,
        moxa_mode: bool = False,
        fault: str = "None (Normal Clean Wire)",
    ) -> None:
        with self.io_lock:
            try:
                if mode != "TCP Client":
                    self.log("[!] Set Mode to 'TCP Client' when connecting to Chiron or Moxa Bridge Port.")
                    return

                if fault != "None (Normal Clean Wire)":
                    self.log(f"[WARN] Active Fault Injection: {fault}")

                if self.tcp_session_key != (host, port) and self.tcp_session is not None:
                    self.tcp_session.close()
                    self.tcp_session = None

                all_downloaded: list[tuple[str, str]] = []

                for idx_bc, bc in enumerate(barcodes, start=1):
                    if self._closing:
                        return
                    frames = build_query_frames(proto, uid, bc, fault=fault)
                    self.log(f"=== [{idx_bc}/{len(barcodes)}] Querying Chiron ({PROTOCOLS[proto]}) for {bc} ===")

                    enq_ok = False
                    for attempt in range(1, 6):
                        if self._closing:
                            return
                        if self.tcp_session is None or self.tcp_session.sock is None:
                            self.tcp_session = TcpClientSession(host, port)
                            self.tcp_session_key = (host, port)
                            self.tcp_session.open(self.log)
                            self.after(0, lambda: self._set_conn_state(True, f"\u25cf Connected ({host}:{port})"))

                        if self.tcp_session.sock:
                            self.tcp_session.sock.settimeout(2.0)

                        try:
                            send_with_optional_moxa(self.tcp_session.send, ENQ, moxa_mode)
                            resp = self.tcp_session.recv(1)
                        except OSError:
                            if self.tcp_session:
                                self.tcp_session.close()
                            resp = b""

                        if resp == ACK:
                            enq_ok = True
                            if self.tcp_session and self.tcp_session.sock:
                                self.tcp_session.sock.settimeout(15.0)
                            break

                        self.log(f"[*] No ACK to ENQ for {bc} [Attempt {attempt}/5], retrying...")
                        time.sleep(0.8)

                    if not enq_ok or self.tcp_session is None:
                        self.log(f"[!] Handshake failed for {bc} after 5 attempts, skipping.")
                        continue

                    send_fn = lambda d: send_with_optional_moxa(self.tcp_session.send, d, moxa_mode)
                    recv_fn = self.tcp_session.recv

                    for f_idx, frame in enumerate(frames, start=1):
                        if fault == "Wire: 16s Inter-Frame Timeout Stall" and f_idx == 2:
                            self.log("[WARN] [FAULT] Stalling 16.0s before Frame 2 to trigger driver timeout...")
                            time.sleep(16.0)

                        preview = frame[1:-4].decode("ascii", errors="replace").replace("\r", " ")
                        self.log(f"[TX] Frame {f_idx}/{len(frames)}: {preview}")
                        send_fn(frame)

                        if fault == "Wire: Mid-Transmission Socket Drop (Before EOT)" and f_idx == 2:
                            self.log("[WARN] [FAULT] Dropping TCP socket mid-transmission before EOT!")
                            self._disconnect_transport(silent=True)
                            return

                        r_byte = recv_fn(1)
                        if r_byte == NAK:
                            self.log(f"[!] Driver replied 0x15 (NAK) to Frame {f_idx}!")
                            send_fn(EOT)
                            break
                        if r_byte != ACK:
                            self.log(f"[!] Driver did not ACK frame {f_idx} for {bc} (got {r_byte!r}).")
                            break
                    send_fn(EOT)

                    incoming_records: list[str] = []
                    deadline = time.time() + (10.0 if len(barcodes) == 1 else 6.0)
                    got_enq = False
                    while time.time() < deadline and not self._closing:
                        b = recv_fn(1)
                        if b == ENQ:
                            if fault == "Wire: ENQ Line Collision (Send 0x05 on Host ENQ)":
                                self.log("[WARN] [FAULT] ENQ Line Collision! Sending 0x05 instead of 0x06 ACK...")
                                send_fn(ENQ)
                                time.sleep(0.3)
                                continue
                            got_enq = True
                            self.log(f"[RX] 0x05 (ENQ) from Chiron for {bc} -> Sending ACK")
                            send_fn(ACK)
                            break

                    if not got_enq:
                        self.log(f"[*] No response for {bc} (unidirectional driver or no outbound query reply).")
                        continue

                    buf = b""
                    expected_fn = 1
                    dl_deadline = time.time() + 8.0
                    while time.time() < dl_deadline and not self._closing:
                        chunk = recv_fn(1024)
                        if not chunk:
                            continue
                        buf += chunk
                        while b"\r\n" in buf:
                            line, buf = buf.split(b"\r\n", 1)
                            raw_frame = line + b"\r\n"
                            if line.startswith(b"\x02") and len(line) > 5:
                                if strict_ca600:
                                    ok, reason = validate_ca600_frame(raw_frame, expected_fn)
                                    if not ok:
                                        self.log(f"[!] [CA-600 REJECT -> NAK 0x15] {reason}")
                                        send_fn(NAK)
                                        continue

                                payload_txt = line[2:-3].decode("ascii", errors="replace")
                                if fault == "CA-600: Reject Host Order (NAK 0x15 on O frame)" and "O|" in payload_txt:
                                    self.log("[WARN] [FAULT] Simulating full CA-600 worklist buffer -> Sending NAK 0x15 on O frame!")
                                    send_fn(NAK)
                                    continue

                                expected_fn = (expected_fn + 1) % 8
                                for sub_rec in payload_txt.split("\r"):
                                    sub_rec = sub_rec.strip()
                                    if sub_rec:
                                        incoming_records.append(sub_rec)
                                        self.log(f"[RX] Record: {sub_rec}")
                                send_fn(ACK)
                        if EOT in buf:
                            self.log(f"[RX] 0x04 (EOT) - Host Order Download Complete for {bc}!")
                            break

                    current_o_barcode = bc
                    for rec in incoming_records:
                        if rec.startswith("O|"):
                            fields = rec.split("|")
                            spec_raw = (
                                fields[3].strip()
                                if len(fields) > 3 and fields[3].strip()
                                else (fields[2].strip() if len(fields) > 2 else "")
                            )
                            if spec_raw:
                                id_parts = [p.strip() for p in spec_raw.split("^")]
                                if len(id_parts) >= 3 and id_parts[2]:
                                    current_o_barcode = id_parts[2]
                                elif id_parts[0]:
                                    current_o_barcode = id_parts[0]
                            if len(fields) > 4 and fields[4].strip():
                                for item in fields[4].split("\\"):
                                    clean_item = item.lstrip("^").strip()
                                    code = clean_item.split("^")[0].strip()
                                    if code:
                                        all_downloaded.append((code, current_o_barcode))

                    if idx_bc < len(barcodes):
                        time.sleep(0.5)

                if all_downloaded:
                    summary = ", ".join(f"{c} ({b})" for c, b in all_downloaded)
                    self.log(f"[\u2713] Total downloaded: {len(all_downloaded)} test(s) -> {summary}")

                    unit_lookup: dict[str, str] = {}
                    for panel_items in SAMPLE_PANELS.values():
                        for c, _lo, _hi, _dec, u in panel_items:
                            unit_lookup[c.upper()] = u

                    rows = []
                    for code, b in all_downloaded:
                        unit = unit_lookup.get(
                            code.upper(), "sec" if code.upper() in ("040", "050", "PT", "APTT", "TT") else ""
                        )
                        rows.append(f"{code}||{unit}|{b}")

                    self.after(
                        0,
                        lambda r="\n".join(rows) + "\n": (
                            self.results_text.delete("1.0", tk.END),
                            self.results_text.insert("1.0", r),
                            self._update_result_count(),
                            self.log("[*] Results box populated! Enter values or click 'Generate Results', then 'PUSH SAMPLE'."),
                        ),
                    )
                else:
                    self.log("[WARN] Chiron returned no pending orders for any queried tube.")

            except Exception as exc:
                self.log(f"[!] Bidirectional Query Error: {exc}")
            finally:
                if not self._closing:
                    self.after(0, lambda: self.query_btn.configure(state=tk.NORMAL))

    def _on_push_clicked(self) -> None:
        proto = PROTOCOL_BY_LABEL[self.proto_var.get()]
        uid = self.uid_var.get().strip() or "INSTRUMENT"
        sample_id = self.sample_var.get().strip()
        fault = self.fault_var.get().strip() or "None (Normal Clean Wire)"
        raw_results = parse_results_block(self.results_text.get("1.0", tk.END), self.non_num_var.get())
        if not raw_results:
            messagebox.showwarning("No Results", "Enter at least one valid test result before pushing.")
            return

        self._persist_settings()

        if self.ask_tubes_var.get():
            dlg = TubeAssignmentDialog(self, sample_id, raw_results, self.tube_memory)
            self.wait_window(dlg)
            if dlg.confirmed_results is None:
                self.log("[*] Push cancelled in Tube Assignment dialog.")
                return
            results = dlg.confirmed_results
        else:
            results = [
                (c, v, u, ov or self.tube_memory.get(c.upper(), ""))
                for c, v, u, ov in raw_results
            ]

        self._save_current_sample(silent=True, override_results=results)

        groups = group_by_barcode(sample_id, results)
        self.log(
            "[*] Barcodes in batch: "
            + ", ".join(f"{bc} ({len(items)} tests)" for bc, items in groups)
        )

        key = f"{proto}:{uid}:{sample_id}"
        count = self.push_counter.get(key, 0) + 1
        self.push_counter[key] = count

        active_results = list(results)
        if self.dedup_var.get() and count > 1:
            nudged_barcodes: set[str] = set()
            for idx, (c, v, u, ov) in enumerate(active_results):
                bc = resolve_barcode(sample_id, ov)
                if bc in nudged_barcodes:
                    continue
                try:
                    num = float(v)
                    nudged = f"{num + (count - 1) * 0.001:.3f}".rstrip("0").rstrip(".")
                    active_results[idx] = (c, nudged, u, ov)
                    nudged_barcodes.add(bc)
                    self.log(f"[*] Dedup-Bypass ({bc} Push #{count}): {c} '{v}' -> '{nudged}'")
                except ValueError:
                    continue

        try:
            age_hrs = float(self.age_hours_var.get().strip() or "0")
        except ValueError:
            age_hrs = 0.0
        msg_ts = get_message_timestamp(age_hrs)

        batches = build_payload(proto, uid, sample_id, active_results, self.carets_var.get(), ts=msg_ts, fault=fault)

        mode = self.transport_var.get()
        host = self.host_var.get().strip()
        try:
            port = int(self.port_var.get().strip() or "7060")
        except ValueError:
            messagebox.showerror("Invalid Port", "Port must be a valid integer.")
            return
        com_port = self.com_var.get().strip()
        baud = int(self.baud_var.get().strip() or "9600")
        moxa_mode = self.moxa_var.get()

        self.push_btn.configure(state=tk.DISABLED)
        threading.Thread(
            target=self._transmit_worker,
            args=(mode, host, port, com_port, baud, proto, batches, moxa_mode, fault),
            daemon=True,
        ).start()

    def _transmit_worker(
        self,
        mode: str,
        host: str,
        port: int,
        com_port: str,
        baud: int,
        proto: str,
        batches,
        moxa_mode: bool = False,
        fault: str = "None (Normal Clean Wire)",
    ) -> None:
        with self.io_lock:
            try:
                if fault != "None (Normal Clean Wire)":
                    self.log(f"[WARN] Active Fault Injection: {fault}")

                if mode == "TCP Client":
                    if self.tcp_session_key != (host, port) or self.tcp_session is None or self.tcp_session.sock is None:
                        if self.tcp_session:
                            self.tcp_session.close()
                        self.tcp_session = TcpClientSession(host, port)
                        self.tcp_session_key = (host, port)
                        self.tcp_session.open(self.log)
                        self.after(0, lambda: self._set_conn_state(True, f"\u25cf Connected ({host}:{port})"))
                    self._run_protocol(
                        lambda d: send_with_optional_moxa(self.tcp_session.send, d, moxa_mode),
                        self.tcp_session.recv,
                        self.tcp_session.reconnect,
                        proto,
                        batches,
                        fault=fault,
                    )

                elif mode == "TCP Server":
                    if self.tcp_server_conn is None:
                        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        srv.bind((host, port))
                        srv.listen(1)
                        srv.settimeout(30.0)
                        self.tcp_server_sock = srv
                        self.log(f"[*] TCP Server listening on {host}:{port} (waiting up to 30s for Chiron)...")
                        conn, addr = srv.accept()
                        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        conn.settimeout(15.0)
                        self.tcp_server_conn = conn
                        self.log(f"[\u2713] Driver connected from {addr[0]}:{addr[1]}")
                        self.after(0, lambda: self._set_conn_state(True, f"\u25cf Client {addr[0]}:{addr[1]}"))

                    conn = self.tcp_server_conn
                    def _recv(sz=1):
                        try:
                            return conn.recv(sz)
                        except socket.timeout:
                            return b""
                    self._run_protocol(
                        lambda d: send_with_optional_moxa(conn.sendall, d, moxa_mode),
                        _recv,
                        None,
                        proto,
                        batches,
                        fault=fault,
                    )

                elif mode == "Serial COM":
                    if serial is None:
                        raise RuntimeError("pyserial not installed. Run: python -m pip install pyserial")
                    if self.serial_session is not None and self.serial_session.is_open:
                        ser = self.serial_session
                        def _send(d: bytes):
                            ser.write(d)
                            ser.flush()
                        self._run_protocol(_send, ser.read, None, proto, batches, fault=fault)
                    else:
                        self.log(f"[*] Opening {com_port} @ {baud} baud...")
                        ser = serial.Serial(com_port, baudrate=baud, timeout=2.0, dsrdtr=False, rtscts=False)
                        time.sleep(0.25)
                        ser.reset_input_buffer()
                        ser.reset_output_buffer()
                        try:
                            def _send(d: bytes):
                                ser.write(d)
                                ser.flush()
                            self._run_protocol(_send, ser.read, None, proto, batches, fault=fault)
                        finally:
                            ser.close()

            except Exception as exc:
                self.log(f"[!] Transmission Error: {exc}")
                self._disconnect_transport(silent=True)
            finally:
                if not self._closing:
                    self.after(0, lambda: self.push_btn.configure(state=tk.NORMAL))

    def _run_protocol(
        self,
        send_fn,
        recv_fn,
        reconnect_fn,
        proto: str,
        batches,
        fault: str = "None (Normal Clean Wire)",
    ) -> None:
        total_tubes = len(batches)
        for tube_idx, (barcode, payload) in enumerate(batches, start=1):
            self.log(f"=== Transmitting Tube {tube_idx}/{total_tubes}: {barcode} ===")

            if proto in ("1", "4", "5"):
                ok = False
                for attempt in range(1, 6):
                    if reconnect_fn and (self.tcp_session is None or getattr(self.tcp_session, "sock", None) is None):
                        if self.tcp_session is None:
                            self.tcp_session = TcpClientSession(
                                self.host_var.get().strip(), int(self.port_var.get().strip() or "7060")
                            )
                        reconnect_fn(self.log)
                    if self.tcp_session and self.tcp_session.sock:
                        self.tcp_session.sock.settimeout(2.0)
                    self.log(f"[TX] 0x05 (ENQ) [Attempt {attempt}/5]")
                    try:
                        send_fn(ENQ)
                        resp = recv_fn(1)
                    except OSError:
                        if self.tcp_session:
                            self.tcp_session.close()
                        resp = b""
                    if resp == ACK:
                        if self.tcp_session and self.tcp_session.sock:
                            self.tcp_session.sock.settimeout(15.0)
                        self.log("[RX] 0x06 (ACK) - Handshake OK!")
                        ok = True
                        break
                    self.log(f"[*] No ACK yet (got {resp!r}), retrying...")
                    time.sleep(0.8)

                if not ok:
                    self.log(f"[!] Handshake failed for {barcode} after 5 attempts.")
                    return

                for idx, frame in enumerate(payload, start=1):
                    if fault == "Wire: 16s Inter-Frame Timeout Stall" and idx == 3:
                        self.log("[WARN] [FAULT] Stalling 16.0s before Frame 3 to test driver inter-frame timeout...")
                        time.sleep(16.0)

                    preview = frame[1:-4].decode("ascii", errors="replace").replace("\r", " ")
                    self.log(f"[TX] Frame {idx}/{len(payload)}: {preview}")
                    send_fn(frame)

                    if fault == "Wire: Mid-Transmission Socket Drop (Before EOT)" and idx == 3:
                        self.log("[WARN] [FAULT] Dropping TCP socket mid-transmission before EOT!")
                        self._disconnect_transport(silent=True)
                        return

                    resp = recv_fn(1)
                    if resp == ACK:
                        self.log("[RX] 0x06 (ACK)")
                    elif resp == NAK:
                        self.log("[!] Driver returned 0x15 (NAK)! Aborting.")
                        send_fn(EOT)
                        return
                    else:
                        self.log(f"[!] Timeout or unexpected reply: {resp!r}")
                        return
                    time.sleep(0.05)

                self.log("[TX] 0x04 (EOT)")
                send_fn(EOT)
                self.log(f"[\u2713] Tube {barcode} transmitted cleanly!")

            elif proto == "2":
                self.log(f"[TX] Sending HL7 MLLP for {barcode} ({len(payload)} bytes)...")
                send_fn(payload)
                resp = recv_fn(1024)
                if not resp:
                    self.log(f"[!] Timeout waiting for HL7 MLLP ACK on {barcode}.")
                    return
                self.log(f"[RX] MLLP Reply: {resp!r}")
                if b"MSA|AE" in resp or b"MSA|AR" in resp or NAK in resp:
                    self.log(f"[!] LIS/Driver rejected HL7 message for {barcode}!")
                    return
                self.log(f"[\u2713] HL7 Message for {barcode} transmitted cleanly!")

            elif proto == "3":
                self.log(f"[TX] Sending Beckman AU frame for {barcode} ({len(payload)} bytes)...")
                send_fn(payload)
                resp = recv_fn(1)
                if not resp:
                    self.log(f"[!] Timeout waiting for Beckman AU ACK on {barcode}.")
                    return
                self.log(f"[RX] Reply: {resp!r}")
                if resp == NAK:
                    self.log(f"[!] Driver returned 0x15 (NAK) for Beckman AU {barcode}!")
                    return
                self.log(f"[\u2713] Beckman AU frame for {barcode} transmitted cleanly!")

            if tube_idx < total_tubes:
                self.log("[*] Waiting 2.0s before next tube...")
                time.sleep(2.0)

        self.log(f"[\u2713] All {total_tubes} tube batch(es) completed!")

    # ---------------- LOGGING & CHIRON WATCHER ----------------

    def log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_queue.put(f"[{ts}] {msg}")

    def _drain_log_queue(self) -> None:
        if self._closing:
            return
        while not self.log_queue.empty():
            line = self.log_queue.get_nowait()
            lower = line.lower()

            if "[!]" in lower or "[err]" in lower or "error" in lower or "exception" in lower or "failed" in lower or "nak" in lower:
                tag = "error"
            elif "upload of result" in lower or "[\u2713]" in lower:
                tag = "success"
            elif "[driver]" in lower:
                tag = "driver"
            elif "[warn]" in lower or "retrying" in lower:
                tag = "warn"
            else:
                tag = None

            self.log_box.configure(state=tk.NORMAL)
            if tag:
                self.log_box.insert(tk.END, line + "\n", tag)
            else:
                self.log_box.insert(tk.END, line + "\n")
            self.log_box.see(tk.END)
            self.log_box.configure(state=tk.DISABLED)
        self.after(100, self._drain_log_queue)

    def _start_chiron_log_watcher(self) -> None:
        threading.Thread(target=self._watch_chiron_log, daemon=True).start()

    def _get_latest_chiron_log(self, target_dir: str) -> str | None:
        files = glob.glob(os.path.join(target_dir, "**", "*console.log"), recursive=True)
        if not files:
            return None
        return max(files, key=os.path.getmtime)

    def _watch_chiron_log(self) -> None:
        active_dir = self.watched_dir
        current_path = self._get_latest_chiron_log(active_dir)
        f = None

        try:
            while not self._closing:
                if self.watched_dir != active_dir:
                    active_dir = self.watched_dir
                    if f:
                        f.close()
                        f = None
                    current_path = None

                if f is None:
                    current_path = self._get_latest_chiron_log(active_dir)
                    if current_path:
                        f = open(current_path, "r", encoding="utf-8", errors="replace")
                        f.seek(0, os.SEEK_END)
                        self.log(f"[*] Watching Chiron driver log: {current_path}")
                    else:
                        time.sleep(1.0)
                        continue

                line = f.readline()
                if not line:
                    newest = self._get_latest_chiron_log(active_dir)
                    if newest and newest != current_path:
                        f.close()
                        current_path = newest
                        f = open(current_path, "r", encoding="utf-8", errors="replace")
                        self.log(f"[*] Switched to new Chiron log: {current_path}")
                    time.sleep(0.2)
                    continue

                clean = line.strip()
                if not clean:
                    continue

                lower = clean.lower()
                if any(w in lower for w in ("error", "exception", "failed", "warning", "timeout", "nak", "rejected")):
                    self.log(f"[!] [DRIVER] {clean}")
                elif "upload of result" in lower and "complete" in lower:
                    self.log(f"[\u2713] [DRIVER] {clean}")
                elif any(w in lower for w in ("uploading translated", "submitted results", "payload was processed")):
                    self.log(f"[DRIVER] {clean}")
        except Exception as exc:
            if not self._closing:
                self.log(f"[!] Chiron log watcher stopped: {exc}")
        finally:
            if f:
                f.close()

    def _toggle_expand_log(self) -> None:
        self.log_expanded = not getattr(self, "log_expanded", False)
        if self.log_expanded:
            self.drv_frame.pack_forget()
            self.meta_frame.pack_forget()
            self.res_frame.pack_forget()
            self.trans_frame.pack_forget()
            self.expand_log_btn.configure(text="Restore View")
        else:
            self.log_frame.pack_forget()
            self.drv_frame.pack(fill=tk.X, pady=(0, 4))
            self.meta_frame.pack(fill=tk.X, pady=(0, 4))
            self.res_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 4))
            self.trans_frame.pack(fill=tk.X, pady=(0, 4))
            self.log_frame.pack(fill=tk.BOTH, expand=True)
            self.expand_log_btn.configure(text="Expand Log")

    def _clear_log(self) -> None:
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.delete("1.0", tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _copy_log(self) -> None:
        content = self.log_box.get("1.0", tk.END).strip()
        if content:
            self.clipboard_clear()
            self.clipboard_append(content)
            self.log("[\u2713] Live Wire Log copied to clipboard.")

    def _save_log_to_txt(self) -> None:
        log_content = self.log_box.get("1.0", tk.END).strip()
        if not log_content:
            messagebox.showinfo("Empty Log", "There is nothing in the Live Wire Log to save.")
            return

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        sample_tag = re.sub(r"[^A-Za-z0-9_-]+", "_", self.sample_var.get().strip()) or "session"
        default_name = f"wire_log_{sample_tag}_{ts}.txt"

        filepath = filedialog.asksaveasfilename(
            title="Save Live Wire Log",
            defaultextension=".txt",
            initialfile=default_name,
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if not filepath:
            return

        try:
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(log_content + "\n")
            self.log(f"[\u2713] Saved Live Wire Log -> {filepath}")
        except Exception as exc:
            messagebox.showerror("Save Failed", f"Could not save log file:\n{exc}")

    def _on_close(self) -> None:
        self._closing = True
        self._persist_settings()
        self._disconnect_transport(silent=True)
        self.destroy()


if __name__ == "__main__":
    app = LisSimulatorGUI()
    app.mainloop()
