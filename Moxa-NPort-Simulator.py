from datetime import datetime
import json
import os
from pathlib import Path
import queue
import random
import socket
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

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
CONFIG_FILE = BASE_DIR / "moxa_nport_config.json"

APP_VERSION = "1.0.0"

DEFAULT_CONFIG = {
    # Overview / Basic Settings
    "server_name": "NPort5110_Lab01",
    "model_name": "NPort 5110 (1-Port RS-232)",
    "ip_address": "127.0.0.1",
    "netmask": "255.255.255.0",
    "gateway": "127.0.0.1",
    # Serial Settings (Port 01)
    "port_alias": "CA-600_Port01",
    "baud_rate": "9600",
    "data_bits": "8",
    "stop_bits": "1",
    "parity": "None",
    "flow_control": "None",
    "fifo_enable": True,
    "interface": "RS-232 Only",
    # Operating Settings (Port 01)
    "op_mode": "TCP Server Mode",
    "tcp_alive_check_min": "10",
    "inactivity_time_ms": "0",
    "max_connection": "1",
    "ignore_jammed_ip": False,
    "allow_driver_control": False,
    # Data Packing
    "packing_length": "0",
    "delimiter_1_hex": "0d",
    "delimiter_1_enable": False,
    "delimiter_2_hex": "0a",
    "delimiter_2_enable": False,
    "delimiter_process": "Do Nothing",
    "force_transmit_ms": "10",
    # TCP Server Mode Settings
    "local_tcp_port": "50550",
    "command_port": "966",
    # TCP Client Mode Settings (Destination 1)
    "dest_host": "172.16.106.181",
    "dest_port": "7060",
    "connect_mode": "Startup (Always Connected)",
    # Analyzer Side Source (Serial COM OR TCP Bridge for Zero-Driver Sim Loopback)
    "analyzer_side_mode": "TCP Bridge Port (No Virtual COM Needed)",
    "serial_com_port": "COM11",
    "analyzer_listen_host": "127.0.0.1",
    "analyzer_listen_port": "50551",
    # Hardware Fault Simulation
    "hw_fault": "None (Normal Moxa Bridge)",
    "dark_mode": False,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_FILE.exists():
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:
        pass


def format_wire_preview(data: bytes) -> str:
    """Renders control characters cleanly alongside hex summary."""
    ctrl_map = {
        0x02: "<STX>",
        0x03: "<ETX>",
        0x04: "<EOT>",
        0x05: "<ENQ>",
        0x06: "<ACK>",
        0x0B: "<VT>",
        0x0D: "<CR>",
        0x0A: "<LF>",
        0x15: "<NAK>",
        0x17: "<ETB>",
        0x1C: "<FS>",
    }
    out = []
    for b in data:
        if b in ctrl_map:
            out.append(ctrl_map[b])
        elif 32 <= b <= 126:
            out.append(chr(b))
        else:
            out.append(f"\\x{b:02X}")
    return "".join(out)


# =====================================================================
# HOVER TOOLTIP
# =====================================================================

class ToolTip:
    def __init__(self, widget: tk.Widget, text: str, delay_ms: int = 400):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.tip_win: tk.Toplevel | None = None
        self.after_id: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e=None) -> None:
        self._cancel()
        self.after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self) -> None:
        if self.after_id:
            try:
                self.widget.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None

    def _show(self) -> None:
        if self.tip_win or not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + 14
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 5
        tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_attributes("-topmost", True)
        tw.configure(bg="#334155", padx=1, pady=1)
        lbl = tk.Label(
            tw,
            text=self.text,
            justify=tk.LEFT,
            wraplength=350,
            bg="#0f172a",
            fg="#f8fafc",
            font=("Segoe UI", 8),
            padx=8,
            pady=5,
        )
        lbl.pack()
        tw.update_idletasks()
        if x + tw.winfo_width() > tw.winfo_screenwidth() - 10:
            x = max(8, tw.winfo_screenwidth() - tw.winfo_width() - 10)
        if y + tw.winfo_height() > tw.winfo_screenheight() - 10:
            y = max(8, self.widget.winfo_rooty() - tw.winfo_height() - 5)
        tw.wm_geometry(f"+{x}+{y}")
        self.tip_win = tw

    def _hide(self, _e=None) -> None:
        self._cancel()
        if self.tip_win:
            try:
                self.tip_win.destroy()
            except Exception:
                pass
            self.tip_win = None


def tip(widget: tk.Widget, text: str) -> None:
    ToolTip(widget, text)


# =====================================================================
# MOXA NPORT DATA PACKING & SERIAL<->TCP BRIDGING ENGINE
# =====================================================================

class MoxaNPortEngine:
    """
    Simulates a Moxa NPort 5110/5150 Serial-to-Ethernet Device Server:
      - Side A (Analyzer / Serial Side): Physical/Virtual COM Port OR TCP Bridge Port (50551)
      - Side B (Host / Ethernet Side): TCP Server Mode (port 50550) OR TCP Client Mode (to Chiron IP:Port)
      - Authentic Moxa Data Packing: Packing Length, Delimiter 1 & 2, Delimiter Process, Force Transmit timer
      - Inactivity Time auto-disconnect & Max Connection enforcement
    """

    def __init__(self, log_fn, status_fn, stats_fn):
        self.log = log_fn
        self.on_status = status_fn
        self.on_stats = stats_fn

        self.running = False
        self.cfg: dict = dict(DEFAULT_CONFIG)

        # Side B (Host / Chiron TCP)
        self.host_srv_sock: socket.socket | None = None
        self.host_clients: list[tuple[socket.socket, tuple[str, int]]] = []
        self.host_lock = threading.Lock()
        self.last_host_activity = time.time()

        # Side A (Analyzer Serial OR TCP Bridge)
        self.serial_port = None
        self.analyzer_srv_sock: socket.socket | None = None
        self.analyzer_conn: socket.socket | None = None
        self.analyzer_lock = threading.Lock()

        # Moxa Data Packing Buffer (Analyzer -> Host)
        self.pack_buf = bytearray()
        self.pack_lock = threading.Lock()
        self.last_rx_byte_time = 0.0

        # Counters
        self.serial_rx_bytes = 0
        self.serial_tx_bytes = 0
        self.tcp_tx_packets = 0
        self.tcp_rx_packets = 0

    def start(self, cfg: dict) -> None:
        self.stop()
        self.cfg = dict(cfg)
        self.running = True
        self.serial_rx_bytes = 0
        self.serial_tx_bytes = 0
        self.tcp_tx_packets = 0
        self.tcp_rx_packets = 0
        self.pack_buf.clear()
        self._push_stats()

        # Start Side A (Analyzer Input)
        threading.Thread(target=self._run_analyzer_side, daemon=True).start()
        # Start Data Packing & Force-Transmit Flush Loop
        threading.Thread(target=self._run_packing_flusher, daemon=True).start()
        # Start Side B (Host / Chiron TCP)
        threading.Thread(target=self._run_host_side, daemon=True).start()
        # Start Inactivity / Alive Monitor
        threading.Thread(target=self._run_inactivity_watchdog, daemon=True).start()

    def stop(self) -> None:
        self.running = False
        with self.host_lock:
            for conn, _addr in self.host_clients:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
            self.host_clients.clear()
        if self.host_srv_sock:
            try:
                self.host_srv_sock.close()
            except OSError:
                pass
            self.host_srv_sock = None

        with self.analyzer_lock:
            if self.analyzer_conn:
                try:
                    self.analyzer_conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    self.analyzer_conn.close()
                except OSError:
                    pass
                self.analyzer_conn = None
        if self.analyzer_srv_sock:
            try:
                self.analyzer_srv_sock.close()
            except OSError:
                pass
            self.analyzer_srv_sock = None

        if self.serial_port:
            try:
                self.serial_port.close()
            except OSError:
                pass
            self.serial_port = None

        self.on_status("Stopped", "Disconnected", "Idle")

    def drop_host_connections(self, reason: str = "Simulated Moxa TCP drop / reboot") -> None:
        self.log(f"[WARN] [MOXA HW] {reason} — closing all Host TCP sockets...")
        with self.host_lock:
            for conn, addr in self.host_clients:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    conn.close()
                except OSError:
                    pass
                self.log(f"[*] Closed Host connection {addr[0]}:{addr[1]}")
            self.host_clients.clear()
        self._update_conn_summary()

    def _push_stats(self) -> None:
        self.on_stats(
            self.serial_rx_bytes,
            self.serial_tx_bytes,
            self.tcp_tx_packets,
            self.tcp_rx_packets,
        )

    def _update_conn_summary(self) -> None:
        with self.host_lock:
            n_host = len(self.host_clients)
            peer = f"{self.host_clients[0][1][0]}:{self.host_clients[0][1][1]}" if n_host else "Waiting..."
        a_mode = self.cfg.get("analyzer_side_mode", "")
        if "COM" in a_mode and "TCP" not in a_mode:
            a_state = f"{self.cfg.get('serial_com_port')} @ {self.cfg.get('baud_rate')}bps"
        else:
            with self.analyzer_lock:
                a_state = (
                    f"Analyzer Connected (:{self.cfg.get('analyzer_listen_port')})"
                    if self.analyzer_conn
                    else f"Listening :{self.cfg.get('analyzer_listen_port')}"
                )
        h_state = (
            f"{self.cfg.get('op_mode')} — {n_host} client(s) [{peer}]"
            if self.cfg.get("op_mode") == "TCP Server Mode"
            else f"TCP Client -> {self.cfg.get('dest_host')}:{self.cfg.get('dest_port')} ({'Connected' if n_host else 'Connecting'})"
        )
        self.on_status("Running" if self.running else "Stopped", h_state, a_state)

    # ---------------- SIDE A: ANALYZER INPUT (SERIAL OR TCP BRIDGE) ----------------

    def _run_analyzer_side(self) -> None:
        mode = self.cfg.get("analyzer_side_mode", "TCP Bridge Port (No Virtual COM Needed)")
        if mode == "Serial COM Port":
            self._run_analyzer_serial()
        else:
            self._run_analyzer_tcp_bridge()

    def _run_analyzer_serial(self) -> None:
        if serial is None:
            self.log("[!] pyserial is not installed (pip install pyserial). Switch Analyzer Side to 'TCP Bridge Port' or install pyserial.")
            return
        com = self.cfg.get("serial_com_port", "COM11").strip()
        baud = int(self.cfg.get("baud_rate", "9600"))
        databits = int(self.cfg.get("data_bits", "8"))
        stopbits_str = self.cfg.get("stop_bits", "1")
        stopbits = 1.5 if stopbits_str == "1.5" else int(stopbits_str)
        parity_map = {"None": "N", "Odd": "O", "Even": "E", "Mark": "M", "Space": "S"}
        parity = parity_map.get(self.cfg.get("parity", "None"), "N")
        flow = self.cfg.get("flow_control", "None")
        rtscts = flow == "RTS/CTS"
        xonxoff = flow == "XON/XOFF"

        try:
            ser = serial.Serial(
                com,
                baudrate=baud,
                bytesize=databits,
                stopbits=stopbits,
                parity=parity,
                rtscts=rtscts,
                xonxoff=xonxoff,
                timeout=0.05,
            )
            self.serial_port = ser
            self.log(f"[✓] [PORT 01 SERIAL] Opened {com} ({baud},{databits},{parity},{stopbits_str}, Flow={flow})")
            self._update_conn_summary()

            while self.running:
                data = ser.read(256)
                if data:
                    self._ingest_from_analyzer(data)
        except Exception as exc:
            if self.running:
                self.log(f"[!] [PORT 01 SERIAL] Error on {com}: {exc}")

    def _run_analyzer_tcp_bridge(self) -> None:
        host = self.cfg.get("analyzer_listen_host", "127.0.0.1").strip() or "127.0.0.1"
        port = int(self.cfg.get("analyzer_listen_port", "50551"))
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((host, port))
            srv.listen(1)
            srv.settimeout(1.0)
            self.analyzer_srv_sock = srv
            self.log(f"[✓] [ANALYZER BRIDGE] Listening on {host}:{port} (Point Chiron-LIS-Simulator here!)")
            self._update_conn_summary()

            while self.running:
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                conn.settimeout(0.2)
                with self.analyzer_lock:
                    if self.analyzer_conn:
                        try:
                            self.analyzer_conn.close()
                        except OSError:
                            pass
                    self.analyzer_conn = conn
                self.log(f"[✓] [ANALYZER BRIDGE] Analyzer Simulator connected from {addr[0]}:{addr[1]}")
                self._update_conn_summary()

                while self.running:
                    try:
                        data = conn.recv(1024)
                        if not data:
                            break
                        self._ingest_from_analyzer(data)
                    except socket.timeout:
                        continue
                    except OSError:
                        break

                with self.analyzer_lock:
                    if self.analyzer_conn is conn:
                        self.analyzer_conn = None
                try:
                    conn.close()
                except OSError:
                    pass
                self.log("[*] [ANALYZER BRIDGE] Analyzer Simulator disconnected.")
                self._update_conn_summary()
        except Exception as exc:
            if self.running:
                self.log(f"[!] [ANALYZER BRIDGE] Socket error: {exc}")

    def _ingest_from_analyzer(self, data: bytes) -> None:
        fault = self.cfg.get("hw_fault", "None (Normal Moxa Bridge)")
        if fault == "RS-232 Cable Unplugged (Drop Serial RX/TX)":
            self.log(f"[WARN] [FAULT: RS-232 UNPLUGGED] Dropped {len(data)} serial byte(s) from analyzer.")
            return

        baud = max(300, int(self.cfg.get("baud_rate", "9600")))
        byte_period = 10.0 / baud  # 1 start + 8 data + 1 stop = 10 bits/byte (~1.04 ms @ 9600)

        self.serial_rx_bytes += len(data)
        self._push_stats()
        self.log(f"[SER RX <- Analyzer] ({len(data)}B @ {baud}bps): {format_wire_preview(data)}")

        if fault == "Parity / Framing Error (Drop Random Byte)" and len(data) > 3:
            drop_idx = random.randint(1, len(data) - 2)
            dropped_b = data[drop_idx]
            data = data[:drop_idx] + data[drop_idx + 1 :]
            self.log(f"[WARN] [FAULT: PARITY/FRAMING] Dropped byte 0x{dropped_b:02X} at offset {drop_idx}!")

        # Feed byte-by-byte at authentic RS-232 baud rate so Force Transmit & Delimiter rules behave identically to Moxa hardware
        for b in data:
            if not self.running:
                return
            with self.pack_lock:
                self.pack_buf.append(b)
                self.last_rx_byte_time = time.time()
                self._check_packing_triggers_locked()
            time.sleep(byte_period)

    def _write_to_analyzer(self, data: bytes) -> None:
        fault = self.cfg.get("hw_fault", "None (Normal Moxa Bridge)")
        if fault == "RS-232 Cable Unplugged (Drop Serial RX/TX)":
            self.log(f"[WARN] [FAULT: RS-232 UNPLUGGED] Dropped {len(data)} byte(s) destined for analyzer.")
            return
        if fault == "RTS/CTS Flow Control Stall (Hold Host->Analyzer)":
            self.log(f"[WARN] [FAULT: RTS/CTS STALL] Analyzer CTS low — stalled {len(data)} byte(s) for 5s...")
            time.sleep(5.0)

        self.serial_tx_bytes += len(data)
        self._push_stats()
        self.log(f"[SER TX -> Analyzer] ({len(data)}B): {format_wire_preview(data)}")

        if self.serial_port and self.serial_port.is_open:
            try:
                self.serial_port.write(data)
                self.serial_port.flush()
            except Exception as exc:
                self.log(f"[!] Serial write failed: {exc}")

        with self.analyzer_lock:
            if self.analyzer_conn:
                try:
                    self.analyzer_conn.sendall(data)
                except OSError:
                    pass

    # ---------------- MOXA DATA PACKING ENGINE ----------------

    def _parse_hex_byte(self, hex_str: str) -> int | None:
        s = hex_str.strip().lower().removeprefix("0x")
        if not s:
            return None
        try:
            val = int(s, 16)
            return val if 0 <= val <= 255 else None
        except ValueError:
            return None

    def _check_packing_triggers_locked(self) -> None:
        """Evaluates Packing Length and Delimiter 1/2 rules while holding self.pack_lock."""
        if not self.pack_buf:
            return

        pack_len = max(0, int(self.cfg.get("packing_length", "0") or "0"))
        if pack_len > 0 and len(self.pack_buf) >= pack_len:
            chunk = bytes(self.pack_buf[:pack_len])
            del self.pack_buf[:pack_len]
            self._emit_tcp_packet(chunk, trigger=f"Packing Length ({pack_len}B)")
            return

        # Delimiter checks only apply when Packing Length == 0 (exact Moxa NPort firmware rule)
        if pack_len == 0:
            d1_on = bool(self.cfg.get("delimiter_1_enable", False))
            d2_on = bool(self.cfg.get("delimiter_2_enable", False))
            d1 = self._parse_hex_byte(self.cfg.get("delimiter_1_hex", "0d")) if d1_on else None
            d2 = self._parse_hex_byte(self.cfg.get("delimiter_2_hex", "0a")) if d2_on else None
            proc = self.cfg.get("delimiter_process", "Do Nothing")

            if d1 is not None and d2 is not None:
                seq = bytes([d1, d2])
                idx = self.pack_buf.find(seq)
                if idx != -1:
                    end_idx = idx + 2
                    chunk = bytes(self.pack_buf[:end_idx])
                    del self.pack_buf[:end_idx]
                    if proc == "Strip Delimiter":
                        chunk = chunk[:-2]
                    if chunk:
                        self._emit_tcp_packet(chunk, trigger=f"Delimiter 1+2 ({d1:02X} {d2:02X})")
            elif d1 is not None:
                idx = self.pack_buf.find(bytes([d1]))
                if idx != -1:
                    end_idx = idx + 1
                    chunk = bytes(self.pack_buf[:end_idx])
                    del self.pack_buf[:end_idx]
                    if proc == "Strip Delimiter":
                        chunk = chunk[:-1]
                    if chunk:
                        self._emit_tcp_packet(chunk, trigger=f"Delimiter 1 ({d1:02X})")

    def _run_packing_flusher(self) -> None:
        """Background timer enforcing Moxa's Force Transmit (0-65535 ms) idle flush."""
        while self.running:
            force_ms = max(0, int(self.cfg.get("force_transmit_ms", "10") or "0"))
            sleep_step = 0.002 if force_ms <= 20 else 0.005
            time.sleep(sleep_step)

            with self.pack_lock:
                if not self.pack_buf:
                    continue
                elapsed_ms = (time.time() - self.last_rx_byte_time) * 1000.0
                if force_ms == 0 or elapsed_ms >= force_ms:
                    chunk = bytes(self.pack_buf)
                    self.pack_buf.clear()
                    self._emit_tcp_packet(chunk, trigger=f"Force Transmit ({force_ms}ms)")

    def _emit_tcp_packet(self, payload: bytes, trigger: str) -> None:
        if not payload:
            return
        self.tcp_tx_packets += 1
        self.last_host_activity = time.time()
        self._push_stats()
        self.log(f"[ETH TX -> Host] [{trigger}] ({len(payload)}B): {format_wire_preview(payload)}")

        with self.host_lock:
            dead = []
            for conn, addr in self.host_clients:
                try:
                    conn.sendall(payload)
                except OSError:
                    dead.append((conn, addr))
            for item in dead:
                self.host_clients.remove(item)
                try:
                    item[0].close()
                except OSError:
                    pass
                self.log(f"[*] Host socket {item[1][0]}:{item[1][1]} closed.")
            if dead:
                self.after_ui_sync()

    def after_ui_sync(self) -> None:
        self._update_conn_summary()

    # ---------------- SIDE B: HOST / CHIRON TCP ----------------

    def _run_host_side(self) -> None:
        op_mode = self.cfg.get("op_mode", "TCP Server Mode")
        if op_mode == "TCP Server Mode":
            self._run_host_tcp_server()
        else:
            self._run_host_tcp_client()

    def _run_host_tcp_server(self) -> None:
        bind_ip = self.cfg.get("ip_address", "127.0.0.1").strip() or "0.0.0.0"
        port = int(self.cfg.get("local_tcp_port", "50550"))
        max_conn = max(1, min(4, int(self.cfg.get("max_connection", "1") or "1")))
        ignore_jammed = bool(self.cfg.get("ignore_jammed_ip", False))

        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((bind_ip, port))
            srv.listen(4)
            srv.settimeout(1.0)
            self.host_srv_sock = srv
            self.log(
                f"[✓] [TCP SERVER MODE] Listening on {bind_ip}:{port} (MaxConn={max_conn}, ForceTx={self.cfg.get('force_transmit_ms')}ms)"
            )
            self._update_conn_summary()

            while self.running:
                try:
                    conn, addr = srv.accept()
                except socket.timeout:
                    continue

                with self.host_lock:
                    if len(self.host_clients) >= max_conn:
                        if ignore_jammed:
                            old_conn, old_addr = self.host_clients.pop(0)
                            try:
                                old_conn.close()
                            except OSError:
                                pass
                            self.log(f"[*] [Ignore Jammed IP] Replaced stale connection {old_addr[0]}:{old_addr[1]}")
                        else:
                            self.log(f"[WARN] Rejected connection from {addr[0]}:{addr[1]} (Max connection={max_conn} reached)")
                            conn.close()
                            continue

                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    conn.settimeout(0.2)
                    self.host_clients.append((conn, addr))
                    self.last_host_activity = time.time()

                self.log(f"[✓] [ETH HOST] Chiron driver connected from {addr[0]}:{addr[1]}")
                self._update_conn_summary()
                threading.Thread(target=self._host_recv_loop, args=(conn, addr), daemon=True).start()

        except Exception as exc:
            if self.running:
                self.log(f"[!] [TCP SERVER MODE] Error on {bind_ip}:{port}: {exc}")

    def _run_host_tcp_client(self) -> None:
        dest_host = self.cfg.get("dest_host", "172.16.106.181").strip()
        dest_port = int(self.cfg.get("dest_port", "7060"))
        conn_mode = self.cfg.get("connect_mode", "Startup (Always Connected)")

        while self.running:
            with self.host_lock:
                already_connected = len(self.host_clients) > 0
            if already_connected:
                time.sleep(0.5)
                continue

            if conn_mode == "Any Character (On Serial Data)":
                with self.pack_lock:
                    has_data = len(self.pack_buf) > 0
                if not has_data:
                    time.sleep(0.1)
                    continue

            try:
                self.log(f"[*] [TCP CLIENT MODE] Connecting to Chiron host {dest_host}:{dest_port}...")
                sock = socket.create_connection((dest_host, dest_port), timeout=5.0)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(0.2)
                addr = (dest_host, dest_port)
                with self.host_lock:
                    self.host_clients.append((sock, addr))
                    self.last_host_activity = time.time()
                self.log(f"[✓] [TCP CLIENT MODE] Connected to {dest_host}:{dest_port}")
                self._update_conn_summary()
                self._host_recv_loop(sock, addr)
            except Exception as exc:
                if self.running:
                    self.log(f"[!] [TCP CLIENT MODE] Connect to {dest_host}:{dest_port} failed: {exc} (retrying in 2s)")
                    self._update_conn_summary()
                    time.sleep(2.0)

    def _host_recv_loop(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        while self.running:
            try:
                data = conn.recv(1024)
                if not data:
                    break
                self.tcp_rx_packets += 1
                self.last_host_activity = time.time()
                self._push_stats()
                self.log(f"[ETH RX <- Host {addr[0]}] ({len(data)}B): {format_wire_preview(data)}")
                self._write_to_analyzer(data)
            except socket.timeout:
                continue
            except OSError:
                break

        with self.host_lock:
            self.host_clients = [(c, a) for (c, a) in self.host_clients if c is not conn]
        try:
            conn.close()
        except OSError:
            pass
        self.log(f"[*] [ETH HOST] Disconnected from {addr[0]}:{addr[1]}")
        self._update_conn_summary()

    def _run_inactivity_watchdog(self) -> None:
        while self.running:
            time.sleep(0.5)
            inact_ms = max(0, int(self.cfg.get("inactivity_time_ms", "0") or "0"))
            if inact_ms <= 0:
                continue
            with self.host_lock:
                has_clients = len(self.host_clients) > 0
            if has_clients and (time.time() - self.last_host_activity) * 1000.0 >= inact_ms:
                self.drop_host_connections(f"Inactivity timer ({inact_ms} ms) expired")


# =====================================================================
# MOXA NPORT WEB CONSOLE & SIMULATOR GUI
# =====================================================================

class MoxaNPortSimulatorGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.title(f"Moxa NPort 5110/5150 Serial-to-Ethernet Hardware Simulator (v{APP_VERSION})")
        self.geometry("1160x780")
        self.minsize(980, 660)

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.engine = MoxaNPortEngine(self.log, self._on_engine_status, self._on_engine_stats)

        self._build_ui()
        self._apply_moxa_style()
        self.after(100, self._drain_logs)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_moxa_style(self) -> None:
        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        self.configure(bg="#e8eef3")
        style.configure("TFrame", background="#e8eef3")
        style.configure("MoxaBanner.TFrame", background="#006b3f")
        style.configure("MoxaBanner.TLabel", background="#006b3f", foreground="#ffffff")
        style.configure("MoxaSub.TLabel", background="#006b3f", foreground="#d1fae5")

        style.configure("TLabelframe", background="#f8fafc", bordercolor="#94a3b8", relief="groove")
        style.configure("TLabelframe.Label", background="#f8fafc", foreground="#005a32", font=("Segoe UI", 9, "bold"))
        style.configure("Inner.TFrame", background="#f8fafc")
        style.configure("Inner.TLabel", background="#f8fafc", foreground="#0f172a", font=("Segoe UI", 9))
        style.configure("InnerMuted.TLabel", background="#f8fafc", foreground="#475569", font=("Segoe UI", 8))
        style.configure("Inner.TCheckbutton", background="#f8fafc", foreground="#0f172a", font=("Segoe UI", 9))

        style.configure("TButton", padding=(8, 4), font=("Segoe UI", 9))
        style.configure("MoxaPrimary.TButton", background="#006b3f", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=(10, 4))
        style.map("MoxaPrimary.TButton", background=[("active", "#005230")], foreground=[("active", "#ffffff")])

    def _build_ui(self) -> None:
        # MOXA GREEN TOP WEB-CONSOLE BANNER
        banner = ttk.Frame(self, style="MoxaBanner.TFrame", padding=(14, 10))
        banner.pack(fill=tk.X)

        left_b = ttk.Frame(banner, style="MoxaBanner.TFrame")
        left_b.pack(side=tk.LEFT)
        ttk.Label(
            left_b,
            text="MOXA  NPort Serial-to-Ethernet Device Server Simulator",
            style="MoxaBanner.TLabel",
            font=("Segoe UI", 12, "bold"),
        ).pack(side=tk.LEFT)
        ttk.Label(
            left_b,
            text=f"   v{APP_VERSION}  •  Authentic Data Packing, Force Transmit & TCP/COM Bridge",
            style="MoxaSub.TLabel",
            font=("Segoe UI", 8),
        ).pack(side=tk.LEFT, pady=(3, 0))

        right_b = ttk.Frame(banner, style="MoxaBanner.TFrame")
        right_b.pack(side=tk.RIGHT)

        self.start_stop_btn = ttk.Button(
            right_b, text="▶ Start NPort Bridge", style="MoxaPrimary.TButton", command=self._toggle_bridge
        )
        self.start_stop_btn.pack(side=tk.LEFT, padx=(0, 6))
        tip(self.start_stop_btn, "Start or stop the Moxa NPort Serial<->Ethernet bridge with the settings below.")

        btn_save_cfg = ttk.Button(right_b, text="Save / Restart", command=self._save_and_restart)
        btn_save_cfg.pack(side=tk.LEFT, padx=(0, 6))
        tip(btn_save_cfg, "Save configuration (just like Moxa Web Console 'Submit -> Save/Restart') and restart the bridge.")

        btn_preset_good = ttk.Button(right_b, text="Preset: Clean Lab", command=self._apply_clean_preset)
        btn_preset_good.pack(side=tk.LEFT, padx=(0, 6))
        tip(btn_preset_good, "Load recommended lab settings: TCP Server 50550, 9600 8-N-1, Force Transmit = 10 ms.")

        btn_preset_bug = ttk.Button(right_b, text="Preset: Clinic 1ms Bug", command=self._apply_clinic_1ms_preset)
        btn_preset_bug.pack(side=tk.LEFT)
        tip(btn_preset_bug, "Load the exact clinic Moxa configuration (Force Transmit = 1 ms, Delimiters disabled) to stress-test packet fragmentation.")

        # STATUS & TRAFFIC COUNTER STRIP
        stat_strip = ttk.Frame(self, padding=(12, 6))
        stat_strip.pack(fill=tk.X)

        self.bridge_state_var = tk.StringVar(value="● Stopped")
        self.bridge_state_lbl = ttk.Label(
            stat_strip, textvariable=self.bridge_state_var, foreground="#dc2626", font=("Segoe UI", 9, "bold")
        )
        self.bridge_state_lbl.pack(side=tk.LEFT, padx=(0, 14))

        self.host_state_var = tk.StringVar(value="Host Side: Disconnected")
        ttk.Label(stat_strip, textvariable=self.host_state_var, font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 14))

        self.analyzer_state_var = tk.StringVar(value="Analyzer Side: Idle")
        ttk.Label(stat_strip, textvariable=self.analyzer_state_var, font=("Segoe UI", 9)).pack(side=tk.LEFT)

        self.counters_var = tk.StringVar(value="SER RX: 0B | SER TX: 0B | ETH PKT TX: 0 | ETH PKT RX: 0")
        ttk.Label(stat_strip, textvariable=self.counters_var, font=("Consolas", 9, "bold"), foreground="#005a32").pack(
            side=tk.RIGHT
        )

        # MAIN CONFIGURATION PANELS (2 COLUMNS)
        cols = ttk.Frame(self, padding=(10, 2, 10, 6))
        cols.pack(fill=tk.X)
        cols.columnconfigure(0, weight=1)
        cols.columnconfigure(1, weight=1)

        # ---------------- LEFT COLUMN: SERIAL & ANALYZER BRIDGE ----------------
        left_col = ttk.Frame(cols)
        left_col.grid(row=0, column=0, sticky="nsew", padx=(0, 6))

        # 1. Serial Settings (Port 01) — Mirrors Moxa Web Console 'Serial Settings'
        ser_frame = ttk.LabelFrame(left_col, text="1. Serial Settings — Port 01 (RS-232 Parameters)", padding=10)
        ser_frame.pack(fill=tk.X, pady=(0, 8))
        ser_frame.columnconfigure(1, weight=1)

        ttk.Label(ser_frame, text="Port alias:", style="Inner.TLabel").grid(row=0, column=0, sticky="w", pady=2)
        self.alias_var = tk.StringVar(value=self.cfg["port_alias"])
        ttk.Entry(ser_frame, textvariable=self.alias_var, width=22).grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=2)

        ttk.Label(ser_frame, text="Baud rate:", style="Inner.TLabel").grid(row=1, column=0, sticky="w", pady=2)
        self.baud_var = tk.StringVar(value=self.cfg["baud_rate"])
        cb_baud = ttk.Combobox(
            ser_frame,
            textvariable=self.baud_var,
            values=["1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"],
            state="readonly",
            width=14,
        )
        cb_baud.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=2)
        tip(cb_baud, "Controls the byte-pacing rate (1.04 ms/byte at 9600 bps) fed into Moxa's Data Packing engine.")

        ttk.Label(ser_frame, text="Data bits:", style="Inner.TLabel").grid(row=2, column=0, sticky="w", pady=2)
        self.databits_var = tk.StringVar(value=self.cfg["data_bits"])
        ttk.Combobox(ser_frame, textvariable=self.databits_var, values=["5", "6", "7", "8"], state="readonly", width=8).grid(
            row=2, column=1, sticky="w", padx=(8, 0), pady=2
        )

        ttk.Label(ser_frame, text="Stop bits:", style="Inner.TLabel").grid(row=3, column=0, sticky="w", pady=2)
        self.stopbits_var = tk.StringVar(value=self.cfg["stop_bits"])
        ttk.Combobox(ser_frame, textvariable=self.stopbits_var, values=["1", "1.5", "2"], state="readonly", width=8).grid(
            row=3, column=1, sticky="w", padx=(8, 0), pady=2
        )

        ttk.Label(ser_frame, text="Parity:", style="Inner.TLabel").grid(row=4, column=0, sticky="w", pady=2)
        self.parity_var = tk.StringVar(value=self.cfg["parity"])
        ttk.Combobox(
            ser_frame, textvariable=self.parity_var, values=["None", "Odd", "Even", "Mark", "Space"], state="readonly", width=12
        ).grid(row=4, column=1, sticky="w", padx=(8, 0), pady=2)

        ttk.Label(ser_frame, text="Flow control:", style="Inner.TLabel").grid(row=5, column=0, sticky="w", pady=2)
        self.flow_var = tk.StringVar(value=self.cfg["flow_control"])
        ttk.Combobox(
            ser_frame, textvariable=self.flow_var, values=["None", "RTS/CTS", "XON/XOFF"], state="readonly", width=12
        ).grid(row=5, column=1, sticky="w", padx=(8, 0), pady=2)

        ttk.Label(ser_frame, text="Interface:", style="Inner.TLabel").grid(row=6, column=0, sticky="w", pady=2)
        self.iface_var = tk.StringVar(value=self.cfg["interface"])
        ttk.Combobox(
            ser_frame,
            textvariable=self.iface_var,
            values=["RS-232 Only", "RS-422", "RS-485 2-wire", "RS-485 4-wire"],
            state="readonly",
            width=16,
        ).grid(row=6, column=1, sticky="w", padx=(8, 0), pady=2)

        # 2. Analyzer Side Connection & Hardware Faults
        ana_frame = ttk.LabelFrame(left_col, text="2. Analyzer Side Input & Hardware Faults", padding=10)
        ana_frame.pack(fill=tk.X)
        ana_frame.columnconfigure(1, weight=1)

        ttk.Label(ana_frame, text="Analyzer Link:", style="Inner.TLabel").grid(row=0, column=0, sticky="w", pady=2)
        self.ana_mode_var = tk.StringVar(value=self.cfg["analyzer_side_mode"])
        cb_ana = ttk.Combobox(
            ana_frame,
            textvariable=self.ana_mode_var,
            values=["TCP Bridge Port (No Virtual COM Needed)", "Serial COM Port"],
            state="readonly",
        )
        cb_ana.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=2)
        cb_ana.bind("<<ComboboxSelected>>", self._on_ana_mode_changed)
        tip(
            cb_ana,
            "TCP Bridge Port: Point Chiron-LIS-Simulator (TCP Client) to port 50551 without needing com0com virtual COM drivers. Serial COM Port: Bind a physical/virtual COM port.",
        )

        ttk.Label(ana_frame, text="Bridge Listen Port:", style="Inner.TLabel").grid(row=1, column=0, sticky="w", pady=2)
        self.ana_port_var = tk.StringVar(value=self.cfg["analyzer_listen_port"])
        self.ana_port_entry = ttk.Entry(ana_frame, textvariable=self.ana_port_var, width=10)
        self.ana_port_entry.grid(row=1, column=1, sticky="w", padx=(8, 0), pady=2)

        ttk.Label(ana_frame, text="Serial COM Port:", style="Inner.TLabel").grid(row=2, column=0, sticky="w", pady=2)
        com_vals = [p.device for p in list_ports.comports()] if list_ports else ["COM11", "COM10", "COM1", "COM3"]
        if not com_vals:
            com_vals = ["COM11", "COM10", "COM1", "COM3"]
        self.com_var = tk.StringVar(value=self.cfg["serial_com_port"])
        self.com_combo = ttk.Combobox(ana_frame, textvariable=self.com_var, values=com_vals, width=10)
        self.com_combo.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=2)

        ttk.Label(ana_frame, text="Hardware Fault:", style="Inner.TLabel").grid(row=3, column=0, sticky="w", pady=2)
        self.hw_fault_var = tk.StringVar(value=self.cfg["hw_fault"])
        cb_fault = ttk.Combobox(
            ana_frame,
            textvariable=self.hw_fault_var,
            values=[
                "None (Normal Moxa Bridge)",
                "RS-232 Cable Unplugged (Drop Serial RX/TX)",
                "Parity / Framing Error (Drop Random Byte)",
                "RTS/CTS Flow Control Stall (Hold Host->Analyzer)",
            ],
            state="readonly",
        )
        cb_fault.grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=2)
        cb_fault.bind("<<ComboboxSelected>>", lambda _e: self._sync_live_cfg())
        tip(cb_fault, "Inject physical RS-232 / Moxa NPort hardware faults on the fly while running.")

        btn_drop_tcp = ttk.Button(
            ana_frame, text="⚡ Drop Host TCP Socket Now (Simulate Moxa Reboot)", command=self._drop_host_now
        )
        btn_drop_tcp.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        tip(btn_drop_tcp, "Immediately close Chiron's TCP socket to test driver reconnection recovery.")

        # ---------------- RIGHT COLUMN: OPERATING SETTINGS & DATA PACKING ----------------
        right_col = ttk.Frame(cols)
        right_col.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # 3. Operating Settings — Mirrors Moxa Web Console 'Operating Settings'
        op_frame = ttk.LabelFrame(right_col, text="3. Operating Settings — Port 01 (Host / Chiron TCP)", padding=10)
        op_frame.pack(fill=tk.X, pady=(0, 8))
        op_frame.columnconfigure(1, weight=1)
        op_frame.columnconfigure(3, weight=1)

        ttk.Label(op_frame, text="Operation mode:", style="Inner.TLabel").grid(row=0, column=0, sticky="w", pady=2)
        self.op_mode_var = tk.StringVar(value=self.cfg["op_mode"])
        cb_op = ttk.Combobox(
            op_frame,
            textvariable=self.op_mode_var,
            values=["TCP Server Mode", "TCP Client Mode"],
            state="readonly",
            width=18,
        )
        cb_op.grid(row=0, column=1, columnspan=3, sticky="w", padx=(8, 0), pady=2)
        cb_op.bind("<<ComboboxSelected>>", self._on_op_mode_changed)
        tip(
            cb_op,
            "TCP Server Mode: Moxa listens on Local TCP Port (Chiron ServerMode=false). TCP Client Mode: Moxa connects out to Chiron IP:Port (Chiron ServerMode=true).",
        )

        ttk.Label(op_frame, text="Local TCP port:", style="Inner.TLabel").grid(row=1, column=0, sticky="w", pady=2)
        self.local_port_var = tk.StringVar(value=self.cfg["local_tcp_port"])
        self.local_port_entry = ttk.Entry(op_frame, textvariable=self.local_port_var, width=10)
        self.local_port_entry.grid(row=1, column=1, sticky="w", padx=(8, 8), pady=2)

        ttk.Label(op_frame, text="Max connection:", style="Inner.TLabel").grid(row=1, column=2, sticky="w", pady=2)
        self.max_conn_var = tk.StringVar(value=self.cfg["max_connection"])
        ttk.Combobox(op_frame, textvariable=self.max_conn_var, values=["1", "2", "3", "4"], state="readonly", width=5).grid(
            row=1, column=3, sticky="w", padx=(6, 0), pady=2
        )

        ttk.Label(op_frame, text="Inactivity time (ms):", style="Inner.TLabel").grid(row=2, column=0, sticky="w", pady=2)
        self.inact_var = tk.StringVar(value=self.cfg["inactivity_time_ms"])
        e_inact = ttk.Entry(op_frame, textvariable=self.inact_var, width=10)
        e_inact.grid(row=2, column=1, sticky="w", padx=(8, 8), pady=2)
        tip(e_inact, "0 = never disconnect idle sockets. >0 = auto-close TCP socket after N ms of silence.")

        self.ignore_jammed_var = tk.BooleanVar(value=bool(self.cfg["ignore_jammed_ip"]))
        ttk.Checkbutton(
            op_frame, text="Ignore jammed IP", variable=self.ignore_jammed_var, style="Inner.TCheckbutton"
        ).grid(row=2, column=2, columnspan=2, sticky="w", pady=2)

        ttk.Label(op_frame, text="Dest Chiron IP:", style="Inner.TLabel").grid(row=3, column=0, sticky="w", pady=2)
        self.dest_host_var = tk.StringVar(value=self.cfg["dest_host"])
        self.dest_host_entry = ttk.Entry(op_frame, textvariable=self.dest_host_var, width=16)
        self.dest_host_entry.grid(row=3, column=1, sticky="ew", padx=(8, 8), pady=2)

        ttk.Label(op_frame, text="Dest Port:", style="Inner.TLabel").grid(row=3, column=2, sticky="w", pady=2)
        self.dest_port_var = tk.StringVar(value=self.cfg["dest_port"])
        self.dest_port_entry = ttk.Entry(op_frame, textvariable=self.dest_port_var, width=8)
        self.dest_port_entry.grid(row=3, column=3, sticky="w", padx=(6, 0), pady=2)

        # 4. Data Packing — Mirrors Moxa Web Console 'Data Packing'
        pack_frame = ttk.LabelFrame(right_col, text="4. Data Packing (Frame Slicing & Force Transmit)", padding=10)
        pack_frame.pack(fill=tk.X)
        pack_frame.columnconfigure(1, weight=1)

        ttk.Label(pack_frame, text="Packing length (0-1024):", style="Inner.TLabel").grid(row=0, column=0, sticky="w", pady=2)
        self.pack_len_var = tk.StringVar(value=self.cfg["packing_length"])
        e_plen = ttk.Entry(pack_frame, textvariable=self.pack_len_var, width=10)
        e_plen.grid(row=0, column=1, sticky="w", padx=(8, 0), pady=2)
        tip(e_plen, "0 = pack by Delimiter / Force Transmit. >0 = flush TCP packet every N bytes.")

        d1_row = ttk.Frame(pack_frame, style="Inner.TFrame")
        d1_row.grid(row=1, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Label(d1_row, text="Delimiter 1 (Hex):", style="Inner.TLabel", width=21).pack(side=tk.LEFT)
        self.d1_hex_var = tk.StringVar(value=self.cfg["delimiter_1_hex"])
        ttk.Entry(d1_row, textvariable=self.d1_hex_var, width=5).pack(side=tk.LEFT, padx=(8, 6))
        self.d1_en_var = tk.BooleanVar(value=bool(self.cfg["delimiter_1_enable"]))
        ttk.Checkbutton(d1_row, text="Enable", variable=self.d1_en_var, style="Inner.TCheckbutton").pack(side=tk.LEFT)

        d2_row = ttk.Frame(pack_frame, style="Inner.TFrame")
        d2_row.grid(row=2, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Label(d2_row, text="Delimiter 2 (Hex):", style="Inner.TLabel", width=21).pack(side=tk.LEFT)
        self.d2_hex_var = tk.StringVar(value=self.cfg["delimiter_2_hex"])
        ttk.Entry(d2_row, textvariable=self.d2_hex_var, width=5).pack(side=tk.LEFT, padx=(8, 6))
        self.d2_en_var = tk.BooleanVar(value=bool(self.cfg["delimiter_2_enable"]))
        ttk.Checkbutton(d2_row, text="Enable", variable=self.d2_en_var, style="Inner.TCheckbutton").pack(side=tk.LEFT)

        ttk.Label(pack_frame, text="Delimiter process:", style="Inner.TLabel").grid(row=3, column=0, sticky="w", pady=2)
        self.del_proc_var = tk.StringVar(value=self.cfg["delimiter_process"])
        ttk.Combobox(
            pack_frame,
            textvariable=self.del_proc_var,
            values=["Do Nothing", "Delimiter + 1", "Delimiter + 2", "Strip Delimiter"],
            state="readonly",
            width=18,
        ).grid(row=3, column=1, sticky="w", padx=(8, 0), pady=2)

        ttk.Label(pack_frame, text="Force transmit (ms):", style="Inner.TLabel").grid(row=4, column=0, sticky="w", pady=2)
        self.force_tx_var = tk.StringVar(value=self.cfg["force_transmit_ms"])
        e_ftx = ttk.Entry(pack_frame, textvariable=self.force_tx_var, width=10)
        e_ftx.grid(row=4, column=1, sticky="w", padx=(8, 0), pady=2)
        tip(
            e_ftx,
            "Max ms to wait after last serial byte before flushing TCP packet. 1ms splits 9600-baud frames into 1-2B TCP fragments; 10-20ms keeps frames intact.",
        )

        self._on_ana_mode_changed()
        self._on_op_mode_changed()

        # 5. DUAL-SIDE LIVE WIRE MONITOR
        mon_frame = ttk.LabelFrame(self, text="5. Moxa NPort Live Serial <-> Ethernet Packet Monitor", padding=8)
        mon_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 8))

        self.log_box = scrolledtext.ScrolledText(
            mon_frame, height=11, font=("Consolas", 9), bg="#0f172a", fg="#e2e8f0", state=tk.DISABLED
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)
        self.log_box.tag_config("ser_rx", foreground="#38bdf8")
        self.log_box.tag_config("ser_tx", foreground="#a78bfa")
        self.log_box.tag_config("eth_tx", foreground="#4ade80")
        self.log_box.tag_config("eth_rx", foreground="#fbbf24")
        self.log_box.tag_config("warn", foreground="#facc15")
        self.log_box.tag_config("err", foreground="#f87171")

        mon_btns = ttk.Frame(mon_frame, style="Inner.TFrame")
        mon_btns.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(
            mon_btns,
            text="Workflow: Start Moxa Bridge -> Start Chiron Driver (pointing to Moxa) -> Point Chiron-LIS-Simulator to Analyzer Bridge Port (50551)",
            style="InnerMuted.TLabel",
        ).pack(side=tk.LEFT)
        ttk.Button(mon_btns, text="Clear Monitor", command=self._clear_log).pack(side=tk.RIGHT)
        ttk.Button(mon_btns, text="Copy Monitor", command=self._copy_log).pack(side=tk.RIGHT, padx=(0, 6))

    # ---------------- UI HANDLERS ----------------

    def _collect_cfg(self) -> dict:
        return {
            "server_name": "NPort5110_Lab01",
            "model_name": "NPort 5110 (1-Port RS-232)",
            "ip_address": "127.0.0.1" if self.op_mode_var.get() == "TCP Server Mode" else "0.0.0.0",
            "port_alias": self.alias_var.get().strip(),
            "baud_rate": self.baud_var.get(),
            "data_bits": self.databits_var.get(),
            "stop_bits": self.stopbits_var.get(),
            "parity": self.parity_var.get(),
            "flow_control": self.flow_var.get(),
            "interface": self.iface_var.get(),
            "op_mode": self.op_mode_var.get(),
            "inactivity_time_ms": self.inact_var.get().strip() or "0",
            "max_connection": self.max_conn_var.get(),
            "ignore_jammed_ip": self.ignore_jammed_var.get(),
            "packing_length": self.pack_len_var.get().strip() or "0",
            "delimiter_1_hex": self.d1_hex_var.get().strip() or "0d",
            "delimiter_1_enable": self.d1_en_var.get(),
            "delimiter_2_hex": self.d2_hex_var.get().strip() or "0a",
            "delimiter_2_enable": self.d2_en_var.get(),
            "delimiter_process": self.del_proc_var.get(),
            "force_transmit_ms": self.force_tx_var.get().strip() or "10",
            "local_tcp_port": self.local_port_var.get().strip() or "50550",
            "dest_host": self.dest_host_var.get().strip() or "172.16.106.181",
            "dest_port": self.dest_port_var.get().strip() or "7060",
            "analyzer_side_mode": self.ana_mode_var.get(),
            "serial_com_port": self.com_var.get().strip() or "COM11",
            "analyzer_listen_host": "127.0.0.1",
            "analyzer_listen_port": self.ana_port_var.get().strip() or "50551",
            "hw_fault": self.hw_fault_var.get(),
        }

    def _sync_live_cfg(self) -> None:
        self.cfg = self._collect_cfg()
        self.engine.cfg = dict(self.cfg)
        save_config(self.cfg)

    def _on_ana_mode_changed(self, _e=None) -> None:
        is_com = self.ana_mode_var.get() == "Serial COM Port"
        self.com_combo.configure(state=tk.NORMAL if is_com else tk.DISABLED)
        self.ana_port_entry.configure(state=tk.DISABLED if is_com else tk.NORMAL)

    def _on_op_mode_changed(self, _e=None) -> None:
        is_srv = self.op_mode_var.get() == "TCP Server Mode"
        self.local_port_entry.configure(state=tk.NORMAL if is_srv else tk.DISABLED)
        self.dest_host_entry.configure(state=tk.DISABLED if is_srv else tk.NORMAL)
        self.dest_port_entry.configure(state=tk.DISABLED if is_srv else tk.NORMAL)

    def _apply_clean_preset(self) -> None:
        self.op_mode_var.set("TCP Server Mode")
        self.local_port_var.set("50550")
        self.baud_var.set("9600")
        self.databits_var.set("8")
        self.stopbits_var.set("1")
        self.parity_var.set("None")
        self.flow_var.set("None")
        self.pack_len_var.set("0")
        self.d1_en_var.set(False)
        self.d2_en_var.set(False)
        self.force_tx_var.set("10")
        self.hw_fault_var.set("None (Normal Moxa Bridge)")
        self._on_op_mode_changed()
        self.log("[*] Loaded Clean Lab Moxa Preset (TCP Server :50550, 9600 8-N-1, Force Transmit = 10ms).")

    def _apply_clinic_1ms_preset(self) -> None:
        self.op_mode_var.set("TCP Server Mode")
        self.local_port_var.set("50550")
        self.baud_var.set("9600")
        self.databits_var.set("8")
        self.stopbits_var.set("1")
        self.parity_var.set("None")
        self.flow_var.set("None")
        self.pack_len_var.set("0")
        self.d1_en_var.set(False)
        self.d2_en_var.set(False)
        self.force_tx_var.set("1")
        self.hw_fault_var.set("None (Normal Moxa Bridge)")
        self._on_op_mode_changed()
        self.log("[WARN] Loaded Clinic 1ms Fragmentation Preset (Force Transmit = 1ms @ 9600bps -> 1-2B TCP slices!).")

    def _toggle_bridge(self) -> None:
        if self.engine.running:
            self.engine.stop()
            self.start_stop_btn.configure(text="▶ Start NPort Bridge")
        else:
            self._save_and_restart()

    def _save_and_restart(self) -> None:
        self.cfg = self._collect_cfg()
        save_config(self.cfg)
        self.engine.start(self.cfg)
        self.start_stop_btn.configure(text="■ Stop NPort Bridge")

    def _drop_host_now(self) -> None:
        if self.engine.running:
            self.engine.drop_host_connections("Manual Moxa Reboot / TCP Socket Drop triggered")

    def _on_engine_status(self, state: str, host_txt: str, ana_txt: str) -> None:
        self.after(
            0,
            lambda: (
                self.bridge_state_var.set(f"● {state}"),
                self.bridge_state_lbl.configure(foreground="#16a34a" if state == "Running" else "#dc2626"),
                self.host_state_var.set(f"Host Side: {host_txt}"),
                self.analyzer_state_var.set(f"Analyzer Side: {ana_txt}"),
            ),
        )

    def _on_engine_stats(self, ser_rx: int, ser_tx: int, eth_tx: int, eth_rx: int) -> None:
        self.after(
            0,
            lambda: self.counters_var.set(
                f"SER RX: {ser_rx}B | SER TX: {ser_tx}B | ETH PKT TX: {eth_tx} | ETH PKT RX: {eth_rx}"
            ),
        )

    def log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self.log_queue.put(f"[{ts}] {msg}")

    def _drain_logs(self) -> None:
        while not self.log_queue.empty():
            line = self.log_queue.get_nowait()
            tag = None
            if "[!]" in line:
                tag = "err"
            elif "[WARN]" in line:
                tag = "warn"
            elif "[SER RX" in line:
                tag = "ser_rx"
            elif "[SER TX" in line:
                tag = "ser_tx"
            elif "[ETH TX" in line:
                tag = "eth_tx"
            elif "[ETH RX" in line:
                tag = "eth_rx"

            self.log_box.configure(state=tk.NORMAL)
            if tag:
                self.log_box.insert(tk.END, line + "\n", tag)
            else:
                self.log_box.insert(tk.END, line + "\n")
            self.log_box.see(tk.END)
            self.log_box.configure(state=tk.DISABLED)
        self.after(80, self._drain_logs)

    def _clear_log(self) -> None:
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.delete("1.0", tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _copy_log(self) -> None:
        txt = self.log_box.get("1.0", tk.END).strip()
        if txt:
            self.clipboard_clear()
            self.clipboard_append(txt)

    def _on_close(self) -> None:
        self.engine.stop()
        self.destroy()


if __name__ == "__main__":
    app = MoxaNPortSimulatorGUI()
    app.mainloop()
