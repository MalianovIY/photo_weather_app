#!/usr/bin/env python3
"""
Local Xiaomi miIO / MIoT background poller and controller (UDP port 54321).

- Zero cloud dependency at runtime: communicates directly on local Wi-Fi LAN.
- Polls all configured devices in parallel every 180s (3 minutes) in a background thread.
- Writes token-free status snapshot atomically to cache/xiaomi_status.json for the Rust GUI.
- Exposes instant read + live control actions for the HTTPS web dashboard.
- Automatically re-discovers device LAN IPs via UDP 54321 Hello broadcast/sweep if DHCP changes an IP.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

# Allow importing system python3-cryptography when running inside an isolated venv on Debian/Raspbian
for _sys_dist in ("/usr/lib/python3/dist-packages", "/usr/local/lib/python3.9/dist-packages"):
    if os.path.isdir(_sys_dist) and _sys_dist not in sys.path:
        sys.path.append(_sys_dist)

_AES_BACKEND = None
try:
    from cryptography.hazmat.backends import default_backend as _crypto_backend
    from cryptography.hazmat.primitives.ciphers import Cipher as _Cipher, algorithms as _alg, modes as _modes

    _AES_BACKEND = "cryptography"
except ImportError:
    try:
        from Crypto.Cipher import AES as _PyCryptoAES  # type: ignore

        _AES_BACKEND = "pycryptodome"
    except ImportError:
        from Cryptodome.Cipher import AES as _PyCryptoAES  # type: ignore

        _AES_BACKEND = "pycryptodome"


HELLO_PACKET = bytes.fromhex("21310020ffffffffffffffffffffffffffffffffffffffffffffffffffffffff")
DEFAULT_POLL_INTERVAL_SEC = int(os.environ.get("APP_XIAOMI_POLL_INTERVAL", "180"))

ROBOROCK_STATES_RU = {
    1: "Запуск",
    2: "Сон",
    3: "Ожидание",
    5: "Убирает",
    6: "Возвращается на базу",
    7: "Ручное управление",
    8: "Заряжается",
    9: "Ошибка зарядки",
    10: "Пауза",
    11: "Локальная уборка",
    12: "Ошибка",
    13: "Выключение",
    14: "Обновление ПО",
    15: "Стыковка с базой",
    16: "Движется к точке",
    17: "Зональная уборка",
    18: "Уборка комнат",
    100: "Заряжен (100%)",
}

ROBOROCK_STATES_EN = {
    1: "Starting",
    2: "Charger disconnected",
    3: "Idle",
    5: "Cleaning",
    6: "Returning",
    7: "Manual",
    8: "Charging",
    9: "Charging error",
    10: "Paused",
    11: "Spot cleaning",
    12: "Error",
    15: "Docking",
    16: "Going to target",
    17: "Zone cleaning",
    18: "Room cleaning",
    100: "Full",
}


def _aes128_cbc_encrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    pad_len = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad_len]) * pad_len
    if _AES_BACKEND == "cryptography":
        enc = _Cipher(_alg.AES(key), _modes.CBC(iv), backend=_crypto_backend()).encryptor()
        return enc.update(padded) + enc.finalize()
    cipher = _PyCryptoAES.new(key, _PyCryptoAES.MODE_CBC, iv)
    return cipher.encrypt(padded)


def _aes128_cbc_decrypt(key: bytes, iv: bytes, ciphertext: bytes) -> bytes:
    if _AES_BACKEND == "cryptography":
        dec = _Cipher(_alg.AES(key), _modes.CBC(iv), backend=_crypto_backend()).decryptor()
        padded = dec.update(ciphertext) + dec.finalize()
    else:
        cipher = _PyCryptoAES.new(key, _PyCryptoAES.MODE_CBC, iv)
        padded = cipher.decrypt(ciphertext)
    if not padded:
        return b""
    pad_len = padded[-1]
    if 1 <= pad_len <= 16:
        padded = padded[:-pad_len]
    return padded


class MiioUDPClient:
    """Lightweight self-contained Xiaomi miIO UDP 54321 client."""

    _msg_counter = int(time.time()) & 0x7FFF
    _counter_lock = threading.Lock()

    def __init__(self, ip: str, token_hex: str, timeout: float = 2.5):
        self.ip = ip
        self.token = bytes.fromhex(token_hex.strip())
        if len(self.token) != 16:
            raise ValueError("miIO token must be 32 hex chars (16 bytes)")
        self.key = hashlib.md5(self.token).digest()
        self.iv = hashlib.md5(self.key + self.token).digest()
        self.timeout = timeout

    @classmethod
    def _next_id(cls) -> int:
        with cls._counter_lock:
            cls._msg_counter = (cls._msg_counter % 30000) + 1
            return cls._msg_counter

    def send(self, method: str, params: Any = None, retries: int = 2) -> Any:
        if params is None:
            params = []
        last_err: Exception | None = None
        for _ in range(max(1, retries)):
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(self.timeout)
            try:
                sock.sendto(HELLO_PACKET, (self.ip, 54321))
                hello, _ = sock.recvfrom(1024)
                if len(hello) < 32 or hello[:2] != b"\x21\x31":
                    raise RuntimeError("Invalid miIO hello response")
                _, did, stamp = struct.unpack(">III", hello[4:16])

                req_id = self._next_id()
                payload_obj = {"id": req_id, "method": method, "params": params}
                raw_json = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8") + b"\x00"
                ciphertext = _aes128_cbc_encrypt(self.key, self.iv, raw_json)

                header = struct.pack(">HHIII", 0x2131, 32 + len(ciphertext), 0, did, stamp + 1)
                checksum = hashlib.md5(header + self.token + ciphertext).digest()
                sock.sendto(header + checksum + ciphertext, (self.ip, 54321))

                resp_pkt, _ = sock.recvfrom(8192)
                if len(resp_pkt) <= 32 or resp_pkt[:2] != b"\x21\x31":
                    raise RuntimeError("Empty or invalid miIO payload response")

                plain = _aes128_cbc_decrypt(self.key, self.iv, resp_pkt[32:]).rstrip(b"\x00")
                parsed = json.loads(plain.decode("utf-8", errors="replace"))
                if "error" in parsed and parsed["error"]:
                    raise RuntimeError(f"miIO RPC error: {parsed['error']}")
                return parsed.get("result")
            except Exception as exc:
                last_err = exc
                time.sleep(0.15)
            finally:
                sock.close()
        raise RuntimeError(f"{self.ip} ({method}): {last_err}")


def discover_lan_did_to_ip(timeout: float = 1.4) -> dict[str, str]:
    """Scan local /24 subnet on UDP 54321 to map device DID -> current LAN IP."""
    found: dict[str, str] = {}
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        local_ip = probe.getsockname()[0]
        probe.close()
    except Exception:
        return found

    prefix = ".".join(local_ip.split(".")[:3])
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.05)
    try:
        try:
            sock.sendto(HELLO_PACKET, (f"{prefix}.255", 54321))
        except Exception:
            pass
        for host in range(1, 255):
            ip = f"{prefix}.{host}"
            if ip != local_ip:
                try:
                    sock.sendto(HELLO_PACKET, (ip, 54321))
                except Exception:
                    pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, (ip, _) = sock.recvfrom(1024)
                if len(data) >= 32 and data[:2] == b"\x21\x31":
                    _, did, _ = struct.unpack(">III", data[4:16])
                    found[str(did)] = ip
            except socket.timeout:
                continue
    finally:
        sock.close()
    return found


def _poll_purifier_4_pro(client: MiioUDPClient) -> dict[str, Any]:
    props = [
        {"did": "on", "siid": 2, "piid": 1},
        {"did": "mode", "siid": 2, "piid": 4},
        {"did": "fan_level", "siid": 2, "piid": 5},
        {"did": "anion", "siid": 2, "piid": 6},
        {"did": "humidity", "siid": 3, "piid": 1},
        {"did": "pm25", "siid": 3, "piid": 4},
        {"did": "temperature", "siid": 3, "piid": 7},
        {"did": "pm10", "siid": 3, "piid": 8},
        {"did": "filter_pct", "siid": 4, "piid": 1},
        {"did": "filter_days_left", "siid": 4, "piid": 4},
        {"did": "rpm", "siid": 9, "piid": 1},
    ]
    res = client.send("get_properties", props)
    vals = {r["did"]: r.get("value") for r in (res or []) if r.get("code") == 0}
    mode_map = {0: "Авто", 1: "Ночной", 2: "Ручной", 3: "Уровни"}
    mode_code = int(vals.get("mode", 0) or 0)
    return {
        "kind": "purifier",
        "power": bool(vals.get("on")),
        "mode_code": mode_code,
        "mode_label": mode_map.get(mode_code, f"Режим {mode_code}"),
        "fan_level": vals.get("fan_level"),
        "anion": bool(vals.get("anion")),
        "temperature_c": round(float(vals["temperature"]), 1) if vals.get("temperature") is not None else None,
        "humidity_pct": int(vals["humidity"]) if vals.get("humidity") is not None else None,
        "pm25": vals.get("pm25"),
        "pm10": vals.get("pm10"),
        "filter_pct": vals.get("filter_pct"),
        "filter_days_left": vals.get("filter_days_left"),
        "rpm": vals.get("rpm"),
    }


def _poll_humidifier_2(client: MiioUDPClient) -> dict[str, Any]:
    # Query in small safe batches matching Deerma jsq2w MIoT firmware limits
    batch1 = [
        {"did": "on", "siid": 2, "piid": 1},
        {"did": "fault", "siid": 2, "piid": 2},
        {"did": "fan_level", "siid": 2, "piid": 5},
        {"did": "target_humidity", "siid": 2, "piid": 6},
        {"did": "mode", "siid": 2, "piid": 8},
    ]
    batch2 = [
        {"did": "humidity", "siid": 3, "piid": 1},
        {"did": "temperature", "siid": 3, "piid": 7},
        {"did": "water_shortage", "siid": 7, "piid": 2},
    ]
    vals: dict[str, Any] = {}
    for b in (batch1, batch2):
        res = client.send("get_properties", b)
        for r in (res or []):
            if r.get("code") == 0:
                vals[r["did"]] = r.get("value")

    fan_lvl = int(vals.get("fan_level", 1) or 1)
    level_map = {1: "Уровень 1", 2: "Уровень 2", 3: "Уровень 3", 4: "Авто (по влажности)"}
    fault = int(vals.get("fault", 0) or 0)
    water_shortage = bool(vals.get("water_shortage")) or (fault == 1)
    return {
        "kind": "humidifier",
        "power": bool(vals.get("on")),
        "fault": fault,
        "fan_level": fan_lvl,
        "mode_label": level_map.get(fan_lvl, f"Уровень {fan_lvl}"),
        "target_humidity_pct": vals.get("target_humidity"),
        "humidity_pct": int(vals["humidity"]) if vals.get("humidity") is not None else None,
        "temperature_c": round(float(vals["temperature"]), 1) if vals.get("temperature") is not None else None,
        "water_shortage": water_shortage,
    }


def _poll_roborock_s5(client: MiioUDPClient) -> dict[str, Any]:
    st_list = client.send("get_status") or [{}]
    st = st_list[0] if isinstance(st_list, list) and st_list else {}
    cons_list = client.send("get_consumable") or [{}]
    cons = cons_list[0] if isinstance(cons_list, list) and cons_list else {}
    summary = client.send("get_clean_summary") or []

    state_code = int(st.get("state", 0) or 0)
    fan_power = int(st.get("fan_power", 102) or 102)
    fan_map = {101: "Тихий", 102: "Баланс", 103: "Турбо", 104: "Макс", 105: "Влажная"}

    filter_used_h = float(cons.get("filter_work_time", 0)) / 3600.0
    main_used_h = float(cons.get("main_brush_work_time", 0)) / 3600.0
    side_used_h = float(cons.get("side_brush_work_time", 0)) / 3600.0
    sensor_used_h = float(cons.get("sensor_dirty_time", 0)) / 3600.0

    total_time_h = round(float(summary[0]) / 3600.0, 1) if len(summary) >= 1 else None
    total_area_m2 = round(float(summary[1]) / 1_000_000.0, 0) if len(summary) >= 2 else None
    total_cleans = int(summary[2]) if len(summary) >= 3 else None

    return {
        "kind": "vacuum",
        "power": bool(st.get("in_cleaning")),
        "state_code": state_code,
        "state_ru": ROBOROCK_STATES_RU.get(state_code, f"Код {state_code}"),
        "state_en": ROBOROCK_STATES_EN.get(state_code, f"State {state_code}"),
        "battery_pct": st.get("battery"),
        "fan_power": fan_power,
        "fan_label": fan_map.get(fan_power, f"{fan_power}%"),
        "error_code": int(st.get("error_code", 0) or 0),
        "last_area_m2": round(float(st.get("clean_area", 0)) / 1_000_000.0, 1),
        "last_time_min": round(float(st.get("clean_time", 0)) / 60.0, 0),
        "total_cleans": total_cleans,
        "total_area_m2": total_area_m2,
        "total_time_h": total_time_h,
        "filter_left_h": round(max(0.0, 150.0 - filter_used_h), 0),
        "main_brush_left_h": round(max(0.0, 300.0 - main_used_h), 0),
        "side_brush_left_h": round(max(0.0, 200.0 - side_used_h), 0),
        "sensor_left_h": round(max(0.0, 30.0 - sensor_used_h), 0),
    }


def _poll_yeelight(client: MiioUDPClient) -> dict[str, Any]:
    props = ["power", "bright", "ct", "rgb", "color_mode", "nl_br"]
    res = client.send("get_prop", props) or []
    mapped = dict(zip(props, res))
    rgb_int = int(mapped["rgb"]) if str(mapped.get("rgb", "")).isdigit() else 0xFFFFFF
    nl_br = int(mapped["nl_br"]) if str(mapped.get("nl_br", "")).isdigit() else 0
    color_mode = int(mapped["color_mode"]) if str(mapped.get("color_mode", "")).isdigit() else 2
    return {
        "kind": "light",
        "power": mapped.get("power") == "on",
        "brightness_pct": int(mapped["bright"]) if str(mapped.get("bright", "")).isdigit() else 0,
        "ct_kelvin": int(mapped["ct"]) if str(mapped.get("ct", "")).isdigit() else 4000,
        "rgb_int": rgb_int,
        "rgb_hex": f"#{rgb_int:06x}",
        "color_mode": color_mode,
        "color_mode_label": "Ночник" if nl_br > 0 else ("RGB цвет" if color_mode == 1 else "Белый (К)"),
        "night_light_pct": nl_br,
    }


class SmartHomeManager:
    def __init__(self, app_root: Path, poll_interval_sec: int = DEFAULT_POLL_INTERVAL_SEC):
        self.app_root = app_root
        self.poll_interval_sec = max(30, poll_interval_sec)
        self.config_path = self._resolve_config_path()
        self.cache_path = self.app_root / "cache" / "xiaomi_status.json"
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.Lock()
        self._poll_lock = threading.Lock()
        self._devices_cfg: list[dict[str, Any]] = self._load_config()
        self._snapshot: dict[str, Any] = self._load_existing_cache() or {
            "updated_at": 0,
            "poll_interval_sec": self.poll_interval_sec,
            "configured": bool(self._devices_cfg),
            "devices": [],
            "summary": {},
        }
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _resolve_config_path(self) -> Path:
        env_p = os.environ.get("APP_XIAOMI_DEVICES_FILE", "").strip()
        candidates = [
            Path(env_p) if env_p else None,
            self.app_root / "xiaomi_devices.json",
            self.app_root / "secrets" / "xiaomi_devices.json",
        ]
        for c in candidates:
            if c and c.is_file():
                return c
        return self.app_root / "xiaomi_devices.json"

    def _load_config(self) -> list[dict[str, Any]]:
        if not self.config_path.is_file():
            return []
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            seen = set()
            clean = []
            for d in raw:
                did = str(d.get("did", "")).strip()
                tok = str(d.get("token", "")).strip()
                ip = str(d.get("lan_ip") or d.get("ip") or "").strip()
                if did and len(tok) == 32 and ip and did not in seen:
                    seen.add(did)
                    clean.append(
                        {
                            "did": did,
                            "name": d.get("name", did),
                            "model": d.get("model", ""),
                            "ip": ip,
                            "mac": d.get("mac", ""),
                            "token": tok,
                        }
                    )
            return clean
        except Exception as exc:
            sys.stderr.write(f"[xiaomi_home] Failed to load {self.config_path}: {exc}\n")
            return []

    def _load_existing_cache(self) -> dict[str, Any] | None:
        if not self.cache_path.is_file():
            return None
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def start_background_poller(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="xiaomi-poller", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_all()
            except Exception as exc:
                sys.stderr.write(f"[xiaomi_home] Poll cycle error: {exc}\n")
            self._wake_event.wait(timeout=self.poll_interval_sec)
            self._wake_event.clear()

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._snapshot))

    def _poll_one(self, dev_cfg: dict[str, Any], rediscovered: dict[str, str] | None = None) -> dict[str, Any]:
        did = dev_cfg["did"]
        model = dev_cfg["model"]
        ip = (rediscovered or {}).get(did) or dev_cfg["ip"]
        client = MiioUDPClient(ip=ip, token_hex=dev_cfg["token"], timeout=2.5)

        base = {
            "did": did,
            "name": dev_cfg["name"],
            "model": model,
            "ip": ip,
            "online": False,
            "error": None,
            "metrics": {},
        }
        try:
            if model == "zhimi.airp.vb4":
                metrics = _poll_purifier_4_pro(client)
            elif model == "deerma.humidifier.jsq2w":
                metrics = _poll_humidifier_2(client)
            elif model == "roborock.vacuum.s5":
                metrics = _poll_roborock_s5(client)
            elif model in ("yeelink.light.color5", "yeelink.light.bslamp2"):
                metrics = _poll_yeelight(client)
            else:
                info = client.send("miIO.info")
                metrics = {"kind": "generic", "info": info}
            dev_cfg["ip"] = ip
            base["online"] = True
            base["metrics"] = metrics
        except Exception as exc:
            base["error"] = str(exc)
        return base

    def poll_all(self) -> dict[str, Any]:
        with self._poll_lock:
            return self._poll_all_locked()

    def _poll_all_locked(self) -> dict[str, Any]:
        if not self._devices_cfg:
            self._devices_cfg = self._load_config()
        if not self._devices_cfg:
            return self.get_snapshot()

        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(self._poll_one, self._devices_cfg))

        # If any device failed at its cached IP, run a quick LAN DID discovery sweep once and retry offline ones
        offline_indices = [i for i, r in enumerate(results) if not r["online"]]
        if offline_indices:
            lan_map = discover_lan_did_to_ip(timeout=1.2)
            for idx in offline_indices:
                cfg = self._devices_cfg[idx]
                new_ip = lan_map.get(cfg["did"])
                if new_ip and new_ip != cfg["ip"]:
                    results[idx] = self._poll_one(cfg, lan_map)

        summary = self._build_summary(results)
        now_ts = int(time.time())
        snap = {
            "updated_at": now_ts,
            "poll_interval_sec": self.poll_interval_sec,
            "configured": True,
            "devices": results,
            "summary": summary,
        }

        with self._lock:
            self._snapshot = snap
            try:
                tmp = self.cache_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
                os.chmod(tmp, 0o644)
                tmp.replace(self.cache_path)
            except Exception as exc:
                sys.stderr.write(f"[xiaomi_home] Failed writing cache {self.cache_path}: {exc}\n")

        return snap

    @staticmethod
    def _build_summary(devices: list[dict[str, Any]]) -> dict[str, Any]:
        purifier = next((d["metrics"] for d in devices if d["online"] and d["model"] == "zhimi.airp.vb4"), {})
        humid = next((d["metrics"] for d in devices if d["online"] and d["model"] == "deerma.humidifier.jsq2w"), {})
        vacuum = next((d["metrics"] for d in devices if d["online"] and d["model"] == "roborock.vacuum.s5"), {})
        lights = [d["metrics"] for d in devices if d["online"] and d.get("metrics", {}).get("kind") == "light"]
        any_light_on = any(bool(l.get("power")) for l in lights) if lights else None

        room_temp = purifier.get("temperature_c")
        if room_temp is None:
            room_temp = humid.get("temperature_c")

        room_hum = purifier.get("humidity_pct")
        if room_hum is None:
            room_hum = humid.get("humidity_pct")

        return {
            "updated_at": int(time.time()),
            "room_temp_c": room_temp,
            "room_humidity_pct": room_hum,
            "humidifier_humidity_pct": humid.get("humidity_pct"),
            "humidifier_temp_c": humid.get("temperature_c"),
            "humidifier_on": humid.get("power"),
            "water_shortage": bool(humid.get("water_shortage")),
            "purifier_on": purifier.get("power"),
            "pm25": purifier.get("pm25"),
            "pm10": purifier.get("pm10"),
            "filter_pct": purifier.get("filter_pct"),
            "vacuum_state_en": vacuum.get("state_en"),
            "vacuum_state_ru": vacuum.get("state_ru"),
            "vacuum_battery_pct": vacuum.get("battery_pct"),
            "any_light_on": any_light_on,
        }

    def execute_action(self, did: str, action: str, value: Any = None) -> dict[str, Any]:
        cfg = next((d for d in self._devices_cfg if d["did"] == str(did)), None)
        if not cfg:
            raise ValueError(f"Unknown device DID: {did}")

        client = MiioUDPClient(ip=cfg["ip"], token_hex=cfg["token"], timeout=3.0)
        model = cfg["model"]

        if model == "zhimi.airp.vb4":
            if action == "set_power":
                client.send("set_properties", [{"did": "on", "siid": 2, "piid": 1, "value": bool(value)}])
            elif action == "set_mode":
                client.send("set_properties", [{"did": "mode", "siid": 2, "piid": 4, "value": int(value)}])
            elif action == "set_anion":
                client.send("set_properties", [{"did": "anion", "siid": 2, "piid": 6, "value": bool(value)}])
            else:
                raise ValueError(f"Unsupported purifier action: {action}")

        elif model == "deerma.humidifier.jsq2w":
            if action == "set_power":
                client.send("set_properties", [{"did": "on", "siid": 2, "piid": 1, "value": bool(value)}])
            elif action == "set_fan_level":
                lvl = max(1, min(4, int(value)))
                client.send("set_properties", [{"did": "fan_level", "siid": 2, "piid": 5, "value": lvl}])
            elif action == "set_target_humidity":
                hum = max(40, min(70, int(value)))
                client.send("set_properties", [{"did": "target_humidity", "siid": 2, "piid": 6, "value": hum}])
            else:
                raise ValueError(f"Unsupported humidifier action: {action}")

        elif model == "roborock.vacuum.s5":
            if action == "vacuum_start":
                client.send("app_start")
            elif action == "vacuum_pause":
                client.send("app_pause")
            elif action == "vacuum_home":
                client.send("app_charge")
            elif action == "vacuum_find":
                client.send("find_me")
            elif action == "set_fan_power":
                client.send("set_custom_mode", [int(value)])
            else:
                raise ValueError(f"Unsupported vacuum action: {action}")

        elif model in ("yeelink.light.color5", "yeelink.light.bslamp2"):
            if action == "set_power":
                client.send("set_power", ["on" if bool(value) else "off", "smooth", 300])
            elif action == "set_bright":
                br = max(1, min(100, int(value)))
                if not self._is_device_on(did):
                    client.send("set_power", ["on", "smooth", 200])
                client.send("set_bright", [br, "smooth", 300])
            elif action == "set_ct":
                ct = max(1700, min(6500, int(value)))
                if not self._is_device_on(did):
                    client.send("set_power", ["on", "smooth", 200])
                client.send("set_ct_abx", [ct, "smooth", 300])
            elif action == "set_rgb":
                hex_str = str(value).lstrip("#")
                rgb_int = max(1, min(0xFFFFFF, int(hex_str, 16)))
                if not self._is_device_on(did):
                    client.send("set_power", ["on", "smooth", 200])
                client.send("set_rgb", [rgb_int, "smooth", 300])
            else:
                raise ValueError(f"Unsupported light action: {action}")
        else:
            raise ValueError(f"Unsupported device model: {model}")

        time.sleep(0.25)
        return self.poll_all()

    def _is_device_on(self, did: str) -> bool:
        with self._lock:
            for d in self._snapshot.get("devices", []):
                if d.get("did") == str(did):
                    return bool(d.get("metrics", {}).get("power"))
        return False


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent.parent
    mgr = SmartHomeManager(app_root=root)
    snap = mgr.poll_all()
    print(json.dumps(snap, ensure_ascii=False, indent=2))
