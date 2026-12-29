import sys
import os
import importlib.util
import math
import time
import weakref
import numpy as np
import threading
import json
import re
import weakref
import traceback
import inspect
import ctypes
import sdl3 as SDL
from sdl3 import *
from typing import Dict, Any, Optional

from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QStackedWidget,
    QLabel,
    QPushButton,
    QGroupBox,
    QScrollArea,
    QBoxLayout,
    QSpinBox,
    QDoubleSpinBox,
    QLineEdit,
    QTabWidget,
    QCheckBox,
    QComboBox
)

from PySide6.QtCore import Qt, QPointF, QTimer, Signal, Slot, QObject, QEvent, QSize, QPoint, QRect
from PySide6.QtGui import QIcon, QPainter, QColor, QPen, QFont, QFontMetrics, QPolygonF, QMovie, QPixmap, QKeySequence, QPalette, QImageReader

from scipy.spatial.transform import Rotation as R

import globals as gl
import steamvr as svr

#import playspace as ps

#settings cordinater

settings_lock = threading.Lock()
req_q = None
res_q = None

def get_settings():
    with settings_lock:
        req_q.put(("GET", ()))
        return res_q.get()

def update_setting(key, new_value):
    with settings_lock:
        req_q.put(("UPD", (key, new_value)))
        return res_q.get()

def update_nested(dict_name, new_data):
    with settings_lock:
        req_q.put(("UPDN", (dict_name, new_data)))
        return res_q.get()
    
def get_path():
    appdata_path = os.getenv('APPDATA')
    folder_name = 'glassvr'
    settings_dir = os.path.join(appdata_path, folder_name)
    file_path = os.path.join(settings_dir, 'settings.json')
    
    try:
        os.makedirs(settings_dir, exist_ok=True)
    except OSError as e:
        pass
        
    return file_path

#slop

def _get_base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

_cache = None #{title: module}
lock = threading.Lock()

def discover_modes(force_reload=False):
    global _cache

    lock.acquire()
    if _cache is not None and not force_reload:
        lock.release()
        return _cache
    print("making _cache")
    base_dir = _get_base_dir()
    plugins_dir = os.path.join(base_dir, "plugins")
    discovered = {}

    for plugin_folder in gl.get_plugin_folders(plugins_dir):
        module_path = os.path.join(plugin_folder, "module.py")
        if not os.path.isfile(module_path):
            continue

        folder_name = os.path.basename(plugin_folder)
        rel_path = os.path.relpath(plugin_folder, plugins_dir)
        import_key = rel_path.replace(os.sep, ".").replace(" ", "_")

        spec = importlib.util.spec_from_file_location(f"plugins.{import_key}.module", module_path)
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module

            gl.add_plugin_libs(plugin_folder)
            print(f"_cache: {folder_name}")
            try:
                spec.loader.exec_module(module)
            except Exception as e:
                gl.log_plugin_error(folder_name, e, "mode_registry 46")
                sys.modules.pop(spec.name, None)
                continue

            mode_title = getattr(module, "title", folder_name)
            discovered[mode_title] = module

    _cache = discovered
    lock.release()
    print("_cache made")
    return _cache

_GENERIC_FIXED = {
    "controller": ("cr", "cl"),
    "controllers": ("cr", "cl"),
}

_TRACKER_PATTERN = re.compile(r"^(?:\d+tracker|tracker\d+)$")

def device_matches(device, allowed_devices):
    if device in allowed_devices:
        return True

    for generic, specifics in _GENERIC_FIXED.items():
        if generic in allowed_devices and device in specifics:
            return True

    if _TRACKER_PATTERN.match(device) and ("tracker" in allowed_devices or "trackers" in allowed_devices):
        return True

    return False

#input system

USER32 = getattr(ctypes, 'windll', None).user32 if hasattr(ctypes, 'windll') else None

def is_key_pressed_globally(vk_code: int) -> bool:
    if USER32:
        return bool(USER32.GetAsyncKeyState(vk_code) & 0x8000)
    return False

def get_vk_code(bind_str: str) -> Optional[int]:
    if bind_str.startswith("Mouse_"):
        mouse_map = {
            "Mouse_Left": 0x01, "Mouse_Right": 0x02, "Mouse_Middle": 0x04,
            "Mouse_M4": 0x05, "Mouse_M5": 0x06, "Mouse_Back": 0x05, "Mouse_Forward": 0x06,
        }
        return mouse_map.get(bind_str)

    if bind_str.startswith("Key_"):
        name = bind_str[4:]

        if len(name) == 1:
            res = ctypes.windll.user32.VkKeyScanA(ctypes.c_char(name.encode()))
            if res != -1 and (res & 0xFF) != 0xFF:
                return res & 0xFF

        if name.startswith("F") and name[1:].isdigit():
            fnum = int(name[1:])
            if 1 <= fnum <= 24:
                return 0x6F + fnum

        numpad = {
            "Numpad0": 0x60, "Numpad1": 0x61, "Numpad2": 0x62, "Numpad3": 0x63,
            "Numpad4": 0x64, "Numpad5": 0x65, "Numpad6": 0x66, "Numpad7": 0x67,
            "Numpad8": 0x68, "Numpad9": 0x69, "NumpadMultiply": 0x6A,
            "NumpadAdd": 0x6B, "NumpadSubtract": 0x6D, "NumpadDecimal": 0x6E,
            "NumpadDivide": 0x6F, "NumpadEnter": 0x0D,
        }
        if name in numpad:
            return numpad[name]

        if not hasattr(get_vk_code, "_vk_name_map"):
            vk_name_map = {}
            buf = ctypes.create_string_buffer(64)
            for vk in range(1, 256):
                scan = ctypes.windll.user32.MapVirtualKeyA(vk, 0)
                if scan == 0:
                    continue
                lparam = scan << 16
                if vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
                          0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x2C, 0x13):
                    lparam |= (1 << 24)
                res = ctypes.windll.user32.GetKeyNameTextA(lparam, buf, 64)
                if res > 0:
                    key_name = buf.value.decode(errors="ignore").strip()
                    vk_name_map[key_name.upper()] = vk
                    vk_name_map[key_name.upper().replace(" ", "")] = vk
                    vk_name_map[key_name.upper().replace(" ", "_")] = vk
            get_vk_code._vk_name_map = vk_name_map

        upper = name.upper()
        vk_map = get_vk_code._vk_name_map
        if upper in vk_map:
            return vk_map[upper]

        fallback = {
            "SPACE": 0x20, "RETURN": 0x0D, "ENTER": 0x0D, "ESCAPE": 0x1B,
            "ESC": 0x1B, "TAB": 0x09, "BACKSPACE": 0x08, "DELETE": 0x2E,
            "INSERT": 0x2D, "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21,
            "PAGEDOWN": 0x22, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
            "DOWN": 0x28, "SHIFT": 0x10, "CONTROL": 0x11, "CTRL": 0x11,
            "ALT": 0x12, "LSHIFT": 0xA0, "RSHIFT": 0xA1, "LCONTROL": 0xA2,
            "RCONTROL": 0xA3, "LCTRL": 0xA2, "RCTRL": 0xA3, "LALT": 0xA4,
            "RALT": 0xA5, "LWIN": 0x5B, "RWIN": 0x5C, "CAPSLOCK": 0x14,
            "NUMLOCK": 0x90, "SCROLLLOCK": 0x91, "PRINTSCREEN": 0x2C,
            "PAUSE": 0x13, "MENU": 0x5D, "APPS": 0x5D,
            "MINUS": 0xBD, "EQUAL": 0xBB, "BRACKETLEFT": 0xDB,
            "BRACKETRIGHT": 0xDD, "BACKSLASH": 0xDC, "SEMICOLON": 0xBA,
            "APOSTROPHE": 0xDE, "COMMA": 0xBC, "PERIOD": 0xBE,
            "SLASH": 0xBF, "GRAVE": 0xC0,
        }
        return fallback.get(upper)

    return None

_last_mouse_pos    = None
mouse_captured     = False
_capture_lock_pos  = None
_capture_thread    = None
_capture_stop_flag = None
_accum_lock        = threading.Lock()
_accum_dx          = 0.0
_accum_dy          = 0.0

_CAPTURE_POLL_HZ = 250

_MONITOR_DEFAULTTONEAREST = 2


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]

if hasattr(ctypes, 'windll'):
    ctypes.windll.user32.MonitorFromPoint.restype = ctypes.c_void_p
    ctypes.windll.user32.MonitorFromPoint.argtypes = [_POINT, ctypes.c_ulong]
    ctypes.windll.user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]


def _get_cursor_pos():
    pt = _POINT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return None
    return (pt.x, pt.y)


def _get_monitor_center(point):
    if point is not None:
        hmonitor = ctypes.windll.user32.MonitorFromPoint(
            _POINT(point[0], point[1]), _MONITOR_DEFAULTTONEAREST
        )
        if hmonitor:
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if ctypes.windll.user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                r = info.rcMonitor
                return ((r.left + r.right) // 2, (r.top + r.bottom) // 2)

    screen_w = ctypes.windll.user32.GetSystemMetrics(0)
    screen_h = ctypes.windll.user32.GetSystemMetrics(1)
    return (screen_w // 2, screen_h // 2)


def _capture_loop(lock_pos, stop_flag):
    global _accum_dx, _accum_dy

    last_pos = lock_pos
    interval = 1.0 / _CAPTURE_POLL_HZ

    while not stop_flag.is_set():
        pos = _get_cursor_pos()
        if pos is not None and pos != lock_pos:
            dx = float(pos[0] - last_pos[0])
            dy = float(pos[1] - last_pos[1])
            with _accum_lock:
                _accum_dx += dx
                _accum_dy += dy
            ctypes.windll.user32.SetCursorPos(*lock_pos)
        last_pos = lock_pos
        time.sleep(interval)


def set_mouse_capture(enabled):
    global mouse_captured, _capture_lock_pos, _last_mouse_pos
    global _capture_thread, _capture_stop_flag, _accum_dx, _accum_dy

    enabled = bool(enabled)
    if enabled == mouse_captured:
        return

    mouse_captured = enabled

    if enabled:
        click_pos = _get_cursor_pos()
        center = _get_monitor_center(click_pos)

        ctypes.windll.user32.SetCursorPos(*center)
        _capture_lock_pos = center
        _last_mouse_pos   = center
        with _accum_lock:
            _accum_dx = 0.0
            _accum_dy = 0.0

        ctypes.windll.user32.ShowCursor(False)

        _capture_stop_flag = threading.Event()
        _capture_thread = threading.Thread(
            target=_capture_loop, args=(center, _capture_stop_flag), daemon=True
        )
        _capture_thread.start()
    else:
        if _capture_stop_flag is not None:
            _capture_stop_flag.set()
        if _capture_thread is not None:
            _capture_thread.join(timeout=1.0)
        _capture_thread = None
        _capture_stop_flag = None

        ctypes.windll.user32.ShowCursor(True)
        _capture_lock_pos = None


def get_mouse_delta():
    global _last_mouse_pos, _accum_dx, _accum_dy

    if mouse_captured:
        with _accum_lock:
            dx, dy = _accum_dx, _accum_dy
            _accum_dx = 0.0
            _accum_dy = 0.0
        return dx, dy

    current_pos = _get_cursor_pos()
    if current_pos is None:
        return 0.0, 0.0

    if _last_mouse_pos is None:
        _last_mouse_pos = current_pos
        return 0.0, 0.0

    dx = float(current_pos[0] - _last_mouse_pos[0])
    dy = float(current_pos[1] - _last_mouse_pos[1])
    _last_mouse_pos = current_pos

    return dx, dy

current_binding_btn = None

class _Signals(QObject):
    controller_connected = Signal()
    binding_captured     = Signal(str)

    def __init__(self):
        super().__init__()
        self.binding_captured.connect(self._on_binding_captured)

    def _on_binding_captured(self, input_name):
        if current_binding_btn is not None:
            current_binding_btn.finish_binding(input_name)


signals = _Signals()

class ControllerManager:
    CALIBRATION_SAMPLES = 200
    DEFAULT_THRESHOLD = 0.02
    DEADZONE = 0.1

    IDLE_TIMEOUT = 10.0
    IDLE_MOVEMENT_ABORT_MULTIPLIER = 3.0
    STICK_ACTIVITY_EPSILON = 1e-4

    SETTINGS_CACHE_TTL = 0.1

    def __init__(self):
        self.controllers_dict: Dict[str, Dict[str, Any]] = {}
        self.controllers_lock = threading.Lock()
        self.sdl_id_map: Dict[int, str] = {}

        self.running = False
        self._event_thread = None
        self._poller_thread = None

        self._settings_cache = None
        self._settings_cache_ts = 0.0

    def get_default_state(self, device_type="unknown", handle=None, unique_id="") -> Dict[str, Any]:
        return {
            "id": unique_id,
            "type": device_type,
            "handle": handle,
            "joystick_handle": None,
            "gamepad_handle": None,
            "active": True,
            "gyro_quat": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0},
            "last_good_quat": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0},
            "last_ts": 0,
            "last_activity_ts": time.time(),
            "gyro_bias": {
                "wx": 0.0, "wy": 0.0, "wz": 0.0,
                "ax": 0.0, "ay": 0.0, "az": 0.0,
                "tx": self.DEFAULT_THRESHOLD, "ty": self.DEFAULT_THRESHOLD, "tz": self.DEFAULT_THRESHOLD,
                "samples": 0,
                "loaded": False,
                "calibrating": False
            }
        }

    def get_controller(self, c_id):
        with self.controllers_lock:
            return self.controllers_dict.get(c_id, self.get_default_state())

    def get_gyro(self, c_id):
        with self.controllers_lock:
            ctrl = self.controllers_dict.get(c_id)
            if ctrl is None:
                return {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0}
            return ctrl["gyro_quat"].copy()

    def get_all_controllers(self):
        with self.controllers_lock:
            return list(self.controllers_dict.values())

    def reset_gyro(self, target_id=None):
        target_quat = {"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0}
        with self.controllers_lock:
            for c_id, ctrl in self.controllers_dict.items():
                if target_id is None or c_id == target_id:
                    if "gyro_quat" in ctrl:
                        ctrl["gyro_quat"] = target_quat.copy()
                        ctrl["last_good_quat"] = target_quat.copy()

    def get_deadzone(self, c_id, ctrl=None, axis="x"):
        """Per-axis, per-controller deadzone ('x' or 'y'), looked up the same
        way as gyro config (hardware unique id first, falling back to c_id),
        with a global 'default deadzone x'/'default deadzone y' setting as
        fallback, then the class constant."""
        if ctrl is None:
            with self.controllers_lock:
                ctrl = self.controllers_dict.get(c_id, {})

        unique_id = ctrl.get("id", c_id)
        settings_dict = _get_cached_settings()
        c_conf = settings_dict.get(unique_id, settings_dict.get(c_id, {}))

        default_dz = settings_dict.get(f"default deadzone {axis}", self.DEADZONE)
        return float(c_conf.get(f"deadzone_{axis}", default_dz))

    @staticmethod
    def apply_deadzone(value: float, deadzone: float) -> float:
        deadzone = max(0.0, min(0.95, deadzone))
        if abs(value) < deadzone:
            return 0.0
        sign = 1.0 if value > 0 else -1.0
        return sign * (abs(value) - deadzone) / (1.0 - deadzone)

    def start_calibration(self, target_id=None):
        with self.controllers_lock:
            for c_id, ctrl in self.controllers_dict.items():
                if target_id is None or c_id == target_id:
                    if "gyro_bias" in ctrl:
                        ctrl["gyro_bias"] = {
                            "wx": 0.0, "wy": 0.0, "wz": 0.0,
                            "ax": 0.0, "ay": 0.0, "az": 0.0,
                            "tx": self.DEFAULT_THRESHOLD, "ty": self.DEFAULT_THRESHOLD, "tz": self.DEFAULT_THRESHOLD,
                            "samples": 0,
                            "loaded": False,
                            "calibrating": True,
                        }

    def _discard_calibration(self, c_id: str, target: dict, c_conf: dict):
        bias = target["gyro_bias"]
        saved = c_conf.get("calibration")

        bias["calibrating"] = False
        bias["samples"] = 0
        bias["wx"] = saved.get("wx", 0.0) if saved else 0.0
        bias["wy"] = saved.get("wy", 0.0) if saved else 0.0
        bias["wz"] = saved.get("wz", 0.0) if saved else 0.0
        bias["loaded"] = True

    def _maybe_start_idle_calibration(self, c_id: str, ctrl: dict, now: float):
        bias = ctrl.get("gyro_bias")
        if not bias or bias.get("calibrating"):
            return

        if not ctrl.get("gamepad_handle"):
            return

        last_activity = ctrl.get("last_activity_ts", now)
        if now - last_activity >= self.IDLE_TIMEOUT:
            self.start_calibration(c_id)

    def start(self):
        if self.running:
            return

        SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_WII", b"1")
        SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_COMBINE_JOY_CONS", b"0")
        SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_PS4", b"1")
        SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_PS5", b"1")
        SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_PS4_RUMBLE", b"1")
        SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_XBOX_ELITE", b"1")
        SDL_SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")

        SDL_Init(SDL_INIT_JOYSTICK | SDL_INIT_GAMEPAD)

        self.running = True
        self._event_thread = threading.Thread(target=self._run_sdl_event_loop, daemon=True, name="SDL_Event_Thread")
        self._poller_thread = threading.Thread(target=self._run_hardware_poller, daemon=True, name="SDL_Hardware_Poller")

        self._event_thread.start()
        self._poller_thread.start()

    def stop(self):
        self.running = False
        if self._event_thread and self._event_thread.is_alive():
            self._event_thread.join(timeout=1.0)
        if self._poller_thread and self._poller_thread.is_alive():
            self._poller_thread.join(timeout=1.0)

    def process_sdl_gyro(self, c_id: str, raw_data: list, timestamp_ns: int):
        with self.controllers_lock:
            target = self.controllers_dict.get(c_id)
            if not target:
                return

        unique_id = target.get("id", c_id)
        settings_dict = _get_cached_settings()

        c_conf = settings_dict.get(unique_id, settings_dict.get(c_id, {}))

        idx_x = int(c_conf.get("index_x", 0))
        idx_y = int(c_conf.get("index_y", 1))
        idx_z = int(c_conf.get("index_z", 2))
        sens = float(c_conf.get("sensitivity", 1.0))

        rx = raw_data[idx_x] * (-1.0 if c_conf.get("invert_x") else 1.0)
        ry = raw_data[idx_y] * (-1.0 if c_conf.get("invert_y") else 1.0)
        rz = raw_data[idx_z] * (-1.0 if c_conf.get("invert_z") else 1.0)

        bias = target["gyro_bias"]

        if not bias.get("loaded") and not bias.get("calibrating"):
            saved = c_conf.get("calibration")
            if saved:
                bias["wx"] = saved.get("wx", 0.0)
                bias["wy"] = saved.get("wy", 0.0)
                bias["wz"] = saved.get("wz", 0.0)
            bias["loaded"] = True

        if bias.get("calibrating"):
            n = bias["samples"]

            if n > 0:
                dev_x = rx - bias["wx"]
                dev_y = ry - bias["wy"]
                dev_z = rz - bias["wz"]
                abort_tx = bias["tx"] * self.IDLE_MOVEMENT_ABORT_MULTIPLIER
                abort_ty = bias["ty"] * self.IDLE_MOVEMENT_ABORT_MULTIPLIER
                abort_tz = bias["tz"] * self.IDLE_MOVEMENT_ABORT_MULTIPLIER
                if abs(dev_x) > abort_tx or abs(dev_y) > abort_ty or abs(dev_z) > abort_tz:
                    self._discard_calibration(c_id, target, c_conf)
                    target["last_activity_ts"] = time.time()
                    return

            bias["wx"] = (bias["wx"] * n + rx) / (n + 1)
            bias["wy"] = (bias["wy"] * n + ry) / (n + 1)
            bias["wz"] = (bias["wz"] * n + rz) / (n + 1)
            bias["samples"] += 1

            if bias["samples"] >= self.CALIBRATION_SAMPLES:
                bias["calibrating"] = False
                bias["loaded"] = True
                update_nested(c_id, {
                    "calibration": {"wx": bias["wx"], "wy": bias["wy"], "wz": bias["wz"]}
                })
                target["last_activity_ts"] = time.time()
            return

        dev_x = rx - bias["wx"]
        dev_y = ry - bias["wy"]
        dev_z = rz - bias["wz"]

        if abs(dev_x) > bias["tx"] or abs(dev_y) > bias["ty"] or abs(dev_z) > bias["tz"]:
            target["last_activity_ts"] = time.time()

        vx = dev_x * sens
        vy = dev_y * sens
        vz = dev_z * sens

        if target.get("last_ts", 0) == 0:
            target["last_ts"] = timestamp_ns
            return

        dt = (timestamp_ns - target["last_ts"]) / 1_000_000_000.0
        target["last_ts"] = timestamp_ns

        q = target["gyro_quat"]
        qw, qx, qy, qz = q["w"], q["x"], q["y"], q["z"]

        new_qw = qw + 0.5 * (-qx*vx - qy*vy - qz*vz) * dt
        new_qx = qx + 0.5 * ( qw*vx + qy*vz - qz*vy) * dt
        new_qy = qy + 0.5 * ( qw*vy - qx*vz + qz*vx) * dt
        new_qz = qz + 0.5 * ( qw*vz + qx*vy - qy*vx) * dt

        mag = math.sqrt(new_qw**2 + new_qx**2 + new_qy**2 + new_qz**2)
        if mag > 0:
            target["gyro_quat"] = {
                "w": new_qw / mag,
                "x": new_qx / mag,
                "y": new_qy / mag,
                "z": new_qz / mag,
            }

    def _run_sdl_event_loop(self):
        while self.running:
            event = SDL.SDL_Event()
            while SDL.SDL_PollEvent(ctypes.byref(event)):

                # Controller Connection
                if event.type == SDL_EVENT_JOYSTICK_ADDED:
                    device_index = event.jdevice.which
                    joy_handle = SDL.SDL_OpenJoystick(device_index)

                    if joy_handle:
                        instance_id = SDL.SDL_GetJoystickID(joy_handle)
                        name = SDL.SDL_GetJoystickName(joy_handle).decode("utf-8", "replace")
                        guid = SDL.SDL_GetJoystickGUID(joy_handle)
                        guid_str = "".join([f"{guid.data[i]:02x}" for i in range(16)])
                        serial = SDL.SDL_GetJoystickSerial(joy_handle)
                        unique_id = serial.decode("utf-8") if serial else guid_str

                        gamepad_handle = SDL.SDL_OpenGamepad(device_index)
                        gamepad_instance_id = None
                        if gamepad_handle:
                            SDL.SDL_SetGamepadSensorEnabled(gamepad_handle, SDL.SDL_SENSOR_GYRO, True)
                            SDL.SDL_SetGamepadSensorEnabled(gamepad_handle, SDL.SDL_SENSOR_ACCEL, True)
                            gamepad_instance_id = SDL.SDL_GetGamepadID(gamepad_handle)

                        with self.controllers_lock:
                            if unique_id in self.controllers_dict:
                                self.controllers_dict[unique_id]["joystick_handle"] = joy_handle
                                self.controllers_dict[unique_id]["gamepad_handle"] = gamepad_handle
                                self.controllers_dict[unique_id]["active"] = True
                                self.controllers_dict[unique_id]["last_ts"] = 0
                            else:
                                state = self.get_default_state(name, joy_handle, unique_id)
                                state["joystick_handle"] = joy_handle
                                state["gamepad_handle"] = gamepad_handle
                                self.controllers_dict[unique_id] = state

                        self.sdl_id_map[instance_id] = unique_id
                        if gamepad_instance_id is not None:
                            self.sdl_id_map[gamepad_instance_id] = unique_id

                        signals.controller_connected.emit()

                # Gyro Sensor Updates
                elif event.type == SDL_EVENT_GAMEPAD_SENSOR_UPDATE:
                    c_id = self.sdl_id_map.get(event.gsensor.which)
                    if c_id and event.gsensor.sensor == SDL.SDL_SENSOR_GYRO:
                        self.process_sdl_gyro(c_id, list(event.gsensor.data), event.gsensor.sensor_timestamp)

                # Controller Disconnection
                elif event.type == SDL_EVENT_JOYSTICK_REMOVED:
                    instance_id = event.jdevice.which
                    c_id = self.sdl_id_map.get(instance_id)
                    if c_id:
                        with self.controllers_lock:
                            ctrl = self.controllers_dict.get(c_id, {})
                            if ctrl.get("gamepad_handle"):
                                SDL.SDL_CloseGamepad(ctrl["gamepad_handle"])
                            ctrl["joystick_handle"] = None
                            ctrl["gamepad_handle"] = None
                            ctrl["active"] = False

                        keys_to_remove = [k for k, v in self.sdl_id_map.items() if v == c_id]
                        for k in keys_to_remove:
                            del self.sdl_id_map[k]

                # Button Motion
                elif event.type in [SDL_EVENT_JOYSTICK_BUTTON_DOWN, SDL_EVENT_JOYSTICK_BUTTON_UP]:
                    c_id = self.sdl_id_map.get(event.jbutton.which)
                    if c_id:
                        key = f"btn_{event.jbutton.button}"
                        is_down = bool(event.jbutton.down)
                        with self.controllers_lock:
                            ctrl = self.controllers_dict.setdefault(c_id, {})
                            old_state = ctrl.copy()
                            ctrl[key] = is_down
                            if is_down:
                                ctrl["last_activity_ts"] = time.time()
                        self.detect_input_change(c_id, {key: is_down}, old_state)

                # Axis Motion
                elif event.type == SDL_EVENT_JOYSTICK_AXIS_MOTION:
                    c_id = self.sdl_id_map.get(event.jaxis.which)
                    if c_id:
                        key = f"axis_{event.jaxis.axis}"
                        raw_val = event.jaxis.value / 32767.0
                        # SDL's raw joystick axis order is conventionally
                        # X, Y, X2, Y2, ... - even indices are X-like, odd are Y-like.
                        axis_kind = "y" if (event.jaxis.axis % 2) else "x"
                        with self.controllers_lock:
                            ctrl = self.controllers_dict.setdefault(c_id, {})
                            old_val = ctrl.get(key, 0.0)
                            deadzone = self.get_deadzone(c_id, ctrl, axis=axis_kind)
                            val = self.apply_deadzone(raw_val, deadzone)
                            ctrl[key] = val
                            if abs(val) > self.STICK_ACTIVITY_EPSILON:
                                ctrl["last_activity_ts"] = time.time()
                        self.detect_input_change(c_id, {key: val}, {key: old_val})

                # Hat Motion
                elif event.type == SDL_EVENT_JOYSTICK_HAT_MOTION:
                    c_id = self.sdl_id_map.get(event.jhat.which)
                    if c_id:
                        key = f"hat_{event.jhat.hat}"
                        val = event.jhat.value
                        with self.controllers_lock:
                            ctrl = self.controllers_dict.setdefault(c_id, {})
                            old_val = ctrl.get(key, 0)
                            ctrl[key] = val
                            if val != 0:
                                ctrl["last_activity_ts"] = time.time()
                        self.detect_input_change(c_id, {key: val}, {key: old_val})

            time.sleep(0.001)

    def _run_hardware_poller(self):
        while self.running:
            try:
                with self.controllers_lock:
                    items = list(self.controllers_dict.items())

                now = time.time()

                for c_id, ctrl in items:
                    gamepad = ctrl.get("gamepad_handle")
                    if gamepad:
                        deadzone_x = self.get_deadzone(c_id, ctrl, axis="x")
                        deadzone_y = self.get_deadzone(c_id, ctrl, axis="y")
                        new_data = self._poll_gamepad(gamepad, deadzone_x, deadzone_y)

                        moved = any(v is True for v in new_data.values()) or any(
                            isinstance(v, float) and abs(v) > self.STICK_ACTIVITY_EPSILON
                            for v in new_data.values()
                        )

                        self.detect_input_change(c_id, new_data, ctrl)
                        with self.controllers_lock:
                            ctrl.update(new_data)
                            if moved:
                                ctrl["last_activity_ts"] = now

                        self._maybe_start_idle_calibration(c_id, ctrl, now)
            except Exception:
                pass
            time.sleep(0.001)

    def _poll_gamepad(self, gamepad_handle, deadzone_x: Optional[float] = None,
                       deadzone_y: Optional[float] = None) -> Dict[str, float]:
        if deadzone_x is None:
            deadzone_x = self.DEADZONE
        if deadzone_y is None:
            deadzone_y = self.DEADZONE

        def axis(a, deadzone):
            v = SDL.SDL_GetGamepadAxis(gamepad_handle, a) / 32767.0
            return self.apply_deadzone(v, deadzone)

        def btn(b):
            return bool(SDL.SDL_GetGamepadButton(gamepad_handle, b))

        return {
            "a": btn(SDL.SDL_GAMEPAD_BUTTON_SOUTH),
            "b": btn(SDL.SDL_GAMEPAD_BUTTON_EAST),
            "x": btn(SDL.SDL_GAMEPAD_BUTTON_WEST),
            "y": btn(SDL.SDL_GAMEPAD_BUTTON_NORTH),
            "back": btn(SDL.SDL_GAMEPAD_BUTTON_BACK),
            "start": btn(SDL.SDL_GAMEPAD_BUTTON_START),
            "guide": btn(SDL.SDL_GAMEPAD_BUTTON_GUIDE),
            "dpup": btn(SDL.SDL_GAMEPAD_BUTTON_DPAD_UP),
            "dpdown": btn(SDL.SDL_GAMEPAD_BUTTON_DPAD_DOWN),
            "dpleft": btn(SDL.SDL_GAMEPAD_BUTTON_DPAD_LEFT),
            "dpright": btn(SDL.SDL_GAMEPAD_BUTTON_DPAD_RIGHT),
            "leftshoulder": btn(SDL.SDL_GAMEPAD_BUTTON_LEFT_SHOULDER),
            "rightshoulder": btn(SDL.SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER),
            "leftstick": btn(SDL.SDL_GAMEPAD_BUTTON_LEFT_STICK),
            "rightstick": btn(SDL.SDL_GAMEPAD_BUTTON_RIGHT_STICK),
            "leftx": axis(SDL.SDL_GAMEPAD_AXIS_LEFTX, deadzone_x),
            "lefty": axis(SDL.SDL_GAMEPAD_AXIS_LEFTY, deadzone_y),
            "rightx": axis(SDL.SDL_GAMEPAD_AXIS_RIGHTX, deadzone_x),
            "righty": axis(SDL.SDL_GAMEPAD_AXIS_RIGHTY, deadzone_y),
            "lefttrigger": axis(SDL.SDL_GAMEPAD_AXIS_LEFT_TRIGGER, deadzone_x),
            "righttrigger": axis(SDL.SDL_GAMEPAD_AXIS_RIGHT_TRIGGER, deadzone_x),
        }

    def detect_input_change(self, c_id: str, new_data: dict, old_state: dict):
        if current_binding_btn is None:
            return

        for key, value in new_data.items():
            if key.startswith("btn_") and value is True:
                signals.binding_captured.emit(f"SDL_{c_id}_{key}")
                return
            if key.startswith("hat_") and value != 0:
                signals.binding_captured.emit(f"SDL_{c_id}_{key}_{value}")
                return
            if key.startswith("axis_") and abs(value) > 0.7:
                direction = "1.0" if value > 0 else "-1.0"
                signals.binding_captured.emit(f"SDL_{c_id}_{key}_{direction}")
                return

    def _eval_raw(self, bind_data: Any) -> Optional[float]:
        """Value of a binding, or None if nothing has been received for it yet
        (unbound, controller not connected, or the controller hasn't reported that
        button/axis/hat since it connected). None is not the same as 0.0: it is what
        lets an inverted binding stay at 0 instead of flipping to 1 on boot."""
        if isinstance(bind_data, dict):
            buttons = bind_data.get("buttons", [])
            invert = bind_data.get("invert", False)

            received = [v for v in (self._eval_raw(b) for b in buttons) if v is not None]
            if not received:
                return None

            max_val = max(received)
            return 1.0 - max_val if invert else max_val

        if not bind_data or bind_data == "[Unbound]":
            return None

        if bind_data.startswith("Key_") or bind_data.startswith("Mouse_"):
            vk = get_vk_code(bind_data)
            return 1.0 if (vk and is_key_pressed_globally(vk)) else 0.0

        parts = bind_data.split("_", 2)
        if parts[0] == "SDL" and len(parts) == 3:
            try:
                c_id = parts[1]
                remainder = parts[2]

                with self.controllers_lock:
                    c_dict = self.controllers_dict.get(c_id)

                if c_dict is None:
                    return None

                if "axis" in remainder:
                    r = remainder.split("_")
                    key_name = "_".join(r[:-1])
                    target_dir = float(r[-1])
                    if key_name not in c_dict:
                        return None
                    current = float(c_dict[key_name])
                    return max(0.0, current * target_dir)

                if "hat" in remainder:
                    r = remainder.split("_")
                    key_name = "_".join(r[:-1])
                    target_bit = int(r[-1])
                    if key_name not in c_dict:
                        return None
                    current = int(c_dict[key_name])
                    return 1.0 if (current & target_bit) else 0.0

                if remainder not in c_dict:
                    return None
                val = c_dict[remainder]
                return 1.0 if (val is True or val > 0.5) else 0.0
            except Exception:
                return None

        return None

    def eval_binding(self, bind_data: Any) -> float:
        val = self._eval_raw(bind_data)
        return 0.0 if val is None else val

input_manager = ControllerManager()
input_manager.start()

def eval_binding(bind_data):
    return input_manager.eval_binding(bind_data)

def get_controller(c_id):
    return input_manager.get_controller(c_id)

def get_gyro(c_id):
    return input_manager.get_gyro(c_id)

def get_all_controllers():
    return input_manager.get_all_controllers()

def get_deadzone_x(c_id):
    return input_manager.get_deadzone(c_id, axis="x")

def get_deadzone_y(c_id):
    return input_manager.get_deadzone(c_id, axis="y")

def reset_gyro(target_id=None):
    return input_manager.reset_gyro(target_id)

def start_calibration(target_id=None):
    return input_manager.start_calibration(target_id)

#main window

app = None

window = None

main_vbox = None

nav_bar_container = None
nav_bar_layout = None

middle_container = None
middle_hbox = None

pages_widget = None
renderer = None

tracker = None

loaded_plugin_modules = []

def apply_runtime_visibility():
    global renderer
    global tracker

    if renderer is None or tracker is None:
        return

    settings = _get_cached_settings()

    enable_visualizer = settings.get("enable visualizer", True)
    separate_window = settings.get("visualizer separate window", False)

    renderer.setVisible(enable_visualizer and not separate_window)

    tracker.setVisible(settings.get("enable tracker display", True))

def get_base_dir():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(
            os.path.abspath(__file__)
        )

    if base not in sys.path:
        sys.path.insert(0, base)

    return base

def generate_tabs():
    global pages_widget
    global nav_bar_layout
    global loaded_plugin_modules

    base_dir = get_base_dir()
    plugins_dir = os.path.join(base_dir,"plugins",)

    loaded_modules = []

    for plugin_folder in gl.get_plugin_folders(
        plugins_dir
    ):
        page_path = os.path.join(plugin_folder,"page.py",)

        if not os.path.isfile(page_path):
            continue

        folder_name = os.path.basename(plugin_folder)

        rel_path = os.path.relpath(plugin_folder,plugins_dir,)

        import_key = (
            rel_path
            .replace(os.sep, ".")
            .replace(" ", "_")
        )

        spec = importlib.util.spec_from_file_location(
            f"plugins.{import_key}.page",
            page_path,
        )

        if spec is None or spec.loader is None:
            continue

        module = importlib.util.module_from_spec(spec)

        sys.modules[spec.name] = module

        #lets the plugin use packages shipped in its own libs folder
        gl.add_plugin_libs(plugin_folder)
        print(f"loading: {folder_name}")
        try:
            spec.loader.exec_module(module)
        except Exception as e:
            #one broken plugin should not take the whole app down
            gl.log_plugin_error(folder_name, e, "main 138")
            sys.modules.pop(spec.name, None)
            continue

        if hasattr(module, "page") or hasattr(
            module,
            "tab",
        ):
            priority = getattr(module,"priority",0,)

            loaded_modules.append((priority,folder_name,module,plugin_folder,))

    loaded_modules.sort(
        key=lambda x: (x[0], x[1])
    )

    loaded_plugin_modules = [module for (_priority, _folder_name, module, _plugin_folder) in loaded_modules]

    for (
        priority,
        folder_name,
        module,
        plugin_folder,
    ) in loaded_modules:

        if hasattr(
            module,
            "set_runtime_visibility_callback",
        ):
            module.set_runtime_visibility_callback(apply_runtime_visibility)

        page_widget = (
            module.page()
            if hasattr(module, "page")
            else module.tab()
        )

        title = getattr(module,"title",folder_name.upper())

        page_index = pages_widget.addWidget(page_widget)

        btn_data = {
            "text": title,
            "group": "widget",
            "func": (
                lambda idx=page_index:
                pages_widget.setCurrentIndex(idx)
            ),
        }

        for ext in ("png", "jpg", "jpeg", "gif"):
            icon_path = os.path.join(plugin_folder, f"icon.{ext}")
            if os.path.isfile(icon_path):
                btn_data["icon"] = icon_path
                break

        btn_widget = button(btn_data)

        nav_bar_layout.addWidget(btn_widget)

    nav_bar_layout.addStretch()

def build_ui():
    global window
    global main_vbox
    global nav_bar_container
    global nav_bar_layout
    global middle_container
    global middle_hbox
    global pages_widget
    global renderer
    global tracker

    window = QWidget()
    window.setObjectName(MAIN_WINDOW_OBJECT_NAME)
    window.setWindowTitle("GlassVR")
    window.resize(1550,950,)

    main_vbox = QVBoxLayout(window)
    main_vbox.setContentsMargins(10,10,10,10,)
    main_vbox.setSpacing(10)

    nav_bar_container = QWidget()

    nav_bar_layout = QHBoxLayout(nav_bar_container)
    nav_bar_layout.setContentsMargins(0,0,0,0,)
    nav_bar_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

    middle_container = QWidget()

    middle_hbox = QHBoxLayout(middle_container)
    middle_hbox.setContentsMargins(0,0,0,0,)
    middle_hbox.setSpacing(10)

    pages_widget = QStackedWidget()

    renderer = Renderer3D()

    middle_hbox.addWidget(pages_widget,stretch=3,)
    middle_hbox.addWidget(renderer,stretch=1,)

    tracker = TrackerDisplay()
    tracker.setMinimumHeight(165)

    main_vbox.addWidget(nav_bar_container)
    main_vbox.addWidget(middle_container,stretch=1,)
    main_vbox.addWidget(tracker)

def create_window(shutdown, req, res):
    global app
    global req_q
    global res_q

    app = QApplication(sys.argv)
    req_q = req
    res_q = res

    settings = _get_cached_settings()
    themes = discover_themes()

    saved_theme = settings.get("theme","default",)

    theme = themes.get(saved_theme)

    if theme is not None:
        apply_theme(theme)

    icon_path = os.path.join(get_base_dir(), "assets", ";Prism.ico")
    if os.path.isfile(icon_path):
        app.setWindowIcon(QIcon(icon_path))

    build_ui()
    generate_tabs()
    apply_runtime_visibility()

    original_close_event = window.closeEvent

    def _handle_main_window_close(event):
        event.ignore()
        shutdown.set()
        window.setEnabled(False)
        print("window closing")
        renderer_thread = None
        if renderer.worker is not None:
            renderer_thread = renderer.worker
            renderer.die = True
        tracker_thread = None
        if tracker.poller is not None:
            tracker_thread = tracker.poller
            tracker.die = True
        for module in loaded_plugin_modules:
            if hasattr(module, "on_app_closing"):
                try:
                    module.on_app_closing()
                except Exception:
                    pass
        print("Modules closed")
        window.hide()
        if renderer_thread is not None:
            print("joining renderer")
            renderer_thread.join()
        if tracker_thread is not None:
            print("joining tracker")
            tracker_thread.join()
        print("window closed")
        for thread in threading.enumerate():
            print(f"{thread.name}, is daemon: {thread.daemon}, id: {thread.ident}")
        event.accept()
        original_close_event(event)

    window.closeEvent = _handle_main_window_close
    
    window.show()
    sys.exit(app.exec())

#themes!

MAIN_WINDOW_OBJECT_NAME = "main_window"

_bg_movie = None
_bg_filter = None

_visualizer_listeners = []
_current_visualizer_theme = {}

_theme_listeners = []
_current_theme = {}

def register_theme_listener(callback):
    if callback not in _theme_listeners:
        _theme_listeners.append(callback)

def unregister_theme_listener(callback):
    if callback in _theme_listeners:
        _theme_listeners.remove(callback)

def get_current_theme():
    return dict(_current_theme)

def find_theme_file(theme_data, basename, exts=("png", "jpg", "jpeg", "gif", "webp", "bmp")):
    folder = (theme_data or {}).get("_theme_folder")
    if not folder:
        return None
    for ext in exts:
        candidate = os.path.join(folder, f"{basename}.{ext}")
        if os.path.isfile(candidate):
            return candidate
    return None

def register_visualizer_listener(callback):
    if callback not in _visualizer_listeners:
        _visualizer_listeners.append(callback)

def unregister_visualizer_listener(callback):
    if callback in _visualizer_listeners:
        _visualizer_listeners.remove(callback)

def get_visualizer_theme():
    return dict(_current_visualizer_theme)

def _resolve_background_transform_mode(theme_data):
    filtering = str(theme_data.get("background filtering", "linear")).strip().lower()
    if filtering in ("near", "nearest"):
        return Qt.TransformationMode.FastTransformation
    return Qt.TransformationMode.SmoothTransformation

class BackgroundResizeFilter(QObject):

    def __init__(self, bg_label, movie=None, static_pixmap=None,
                 transform_mode=Qt.TransformationMode.SmoothTransformation, parent=None):
        super().__init__(parent)
        self.bg_label = bg_label
        self.movie = movie
        self.static_pixmap = static_pixmap
        self.transform_mode = transform_mode

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.bg_label.setGeometry(0, 0, obj.width(), obj.height())
            self.update_frame()
        return super().eventFilter(obj, event)

    def update_frame(self):
        if not self.bg_label:
            return

        source_pixmap = None
        if self.movie and not self.movie.currentPixmap().isNull():
            source_pixmap = self.movie.currentPixmap()
        elif self.static_pixmap and not self.static_pixmap.isNull():
            source_pixmap = self.static_pixmap

        if source_pixmap is None:
            return

        scaled = source_pixmap.scaled(
            self.bg_label.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            self.transform_mode
        )
        self.bg_label.setPixmap(scaled)

def _get_base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))

def discover_themes():
    base_dir = _get_base_dir()
    plugins_dir = os.path.join(base_dir, "plugins")
    discovered = {}

    for plugin_folder in gl.get_plugin_folders(plugins_dir):
        json_path = os.path.join(plugin_folder, "theme.json")
        if not os.path.isfile(json_path):
            continue

        folder_name = os.path.basename(plugin_folder)
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                theme_data = json.load(f)

            theme_data["_theme_folder"] = plugin_folder
            theme_title = theme_data.get("title", folder_name)
            discovered[theme_title] = theme_data
        except Exception as e:
            print(f"Failed to load theme from {json_path}: {e}")

    return discovered

def apply_theme(theme_data):
    global _bg_movie, _bg_filter, _current_visualizer_theme, _current_theme

    if not theme_data or not isinstance(theme_data, dict):
        return

    app = QApplication.instance()
    if app is None:
        return

    qss_rules = []

    qss_rules.append("""
        QScrollArea, QScrollArea > QWidget > QWidget {
            background: transparent;
            border: none;
        }
    """)

    if _bg_movie is not None:
        _bg_movie.stop()
        _bg_movie = None

    main_window = None
    for w in app.topLevelWidgets():
        if w.objectName() == MAIN_WINDOW_OBJECT_NAME:
            main_window = w
            break

    if _bg_filter is not None and main_window is not None:
        main_window.removeEventFilter(_bg_filter)
        _bg_filter = None

    bg_label = main_window.findChild(QLabel, "_theme_bg_label") if main_window else None

    theme_folder = theme_data.get("_theme_folder")
    bg_gif_path = os.path.join(theme_folder, "background.gif") if theme_folder else None

    static_bg_path = None
    if theme_folder:
        for ext in ["png", "jpg", "jpeg"]:
            candidate = os.path.join(theme_folder, f"background.{ext}")
            if os.path.isfile(candidate):
                static_bg_path = candidate
                break

    transform_mode = _resolve_background_transform_mode(theme_data)

    if bg_gif_path and os.path.isfile(bg_gif_path) and main_window:
        if not bg_label:
            bg_label = QLabel(main_window)
            bg_label.setObjectName("_theme_bg_label")
            bg_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            bg_label.lower()

        bg_label.setGeometry(0, 0, main_window.width(), main_window.height())
        bg_label.show()

        movie = QMovie(bg_gif_path)
        _bg_movie = movie

        bg_filter = BackgroundResizeFilter(bg_label, movie=movie, transform_mode=transform_mode, parent=main_window)
        _bg_filter = bg_filter
        main_window.installEventFilter(bg_filter)

        def handle_bg_frame_changed(frame_num):
            bg_filter.update_frame()

        movie.frameChanged.connect(handle_bg_frame_changed)
        movie.start()
    elif static_bg_path and os.path.isfile(static_bg_path) and main_window:
        if not bg_label:
            bg_label = QLabel(main_window)
            bg_label.setObjectName("_theme_bg_label")
            bg_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            bg_label.lower()

        bg_label.setGeometry(0, 0, main_window.width(), main_window.height())
        bg_label.show()

        static_pixmap = QPixmap(static_bg_path)

        bg_filter = BackgroundResizeFilter(bg_label, static_pixmap=static_pixmap, transform_mode=transform_mode, parent=main_window)
        _bg_filter = bg_filter
        main_window.installEventFilter(bg_filter)
        bg_filter.update_frame()
    else:
        if bg_label:
            bg_label.hide()

    groups = theme_data.get("groups", {})
    for group_key, raw_qss in groups.items():
        if not isinstance(raw_qss, str) or not raw_qss.strip():
            continue

        qss_str = raw_qss.strip()

        if ":" in group_key:
            group_base, pseudo_name = group_key.split(":", 1)
            pseudo_str = f":{pseudo_name}"
        else:
            group_base = group_key
            pseudo_str = ""

        group_name = group_base

        # tooltip: styles ONLY the tooltip box itself. no forced transparent
        # background/border, so the theme's background-color and border apply.
        # the text inside uses the "label" group (see elements.HoverTooltip).
        if group_name == "tooltip":
            if not pseudo_str:
                qss_rules.append(f"""
                    QLabel[group="tooltip"] {{
                        {qss_str}
                    }}
                """)
            continue

        if pseudo_str:
            qss_rules.append(f"""
                QPushButton[group="{group_name}"]{pseudo_str},
                QComboBox[group="{group_name}"]{pseudo_str},
                QCheckBox[group="{group_name}"]{pseudo_str},
                QLineEdit[group="{group_name}"]{pseudo_str},
                QSpinBox[group="{group_name}"]{pseudo_str},
                QDoubleSpinBox[group="{group_name}"]{pseudo_str} {{
                    {qss_str}
                }}
            """)
        else:
            qss_rules.append(f"""
                QGroupBox[group="{group_name}"] {{
                    {qss_str}
                }}
                QGroupBox[group="{group_name}"]::title {{
                    subcontrol-origin: margin;
                    subcontrol-position: top left;
                    padding: 0 3px;
                    background: transparent;
                }}
                QPushButton[group="{group_name}"],
                QComboBox[group="{group_name}"],
                QCheckBox[group="{group_name}"],
                QLineEdit[group="{group_name}"],
                QSpinBox[group="{group_name}"],
                QDoubleSpinBox[group="{group_name}"] {{
                    {qss_str}
                }}
                QLabel[group="{group_name}"] {{
                    {qss_str}
                    background: transparent;
                    border: none;
                }}
                QTabBar::tab[group="{group_name}"] {{
                    {qss_str}
                }}
            """)

    block_props = _parse_qss_props(groups.get("block", ""))
    title_color = None
    bm = _BORDER_RE.match(block_props.get("border", ""))
    if bm and bm.group(2).lower() != "none":
        title_color = bm.group(3)
    title_color = title_color or block_props.get("color")
    if title_color:
        qss_rules.append(f"""
            QGroupBox[group="block"]::title {{
                color: {title_color};
            }}
        """)

    app.setStyleSheet("\n".join(qss_rules))

    _current_visualizer_theme = theme_data.get("visualizer", {}) or {}
    for callback in list(_visualizer_listeners):
        try:
            callback(_current_visualizer_theme)
        except Exception as e:
            print(f"Visualizer theme listener failed: {e}")

    _current_theme = theme_data
    for callback in list(_theme_listeners):
        try:
            callback(theme_data)
        except Exception as e:
            print(f"Theme listener failed: {e}")

RAINBOW_BG_TINT = 0.45
RAINBOW_BORDER_TINT = 0.60

_block_widgets = weakref.WeakKeyDictionary()

_RGBA_RE = re.compile(
    r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+%?)\s*)?\)", re.I
)
_BORDER_RE = re.compile(r"^\s*(\d+(?:\.\d+)?px)\s+(\w+)\s+(.+?)\s*$")

def _parse_qss_props(qss):
    props = {}
    for chunk in (qss or "").split(";"):
        if ":" not in chunk:
            continue
        key, value = chunk.split(":", 1)
        props[key.strip().lower()] = value.strip()
    return props

def _parse_color(text, fallback=None):
    if not text:
        return fallback
    m = _RGBA_RE.match(text.strip())
    if m:
        r, g, b = (int(float(m.group(i))) for i in (1, 2, 3))
        a_raw = m.group(4)
        if a_raw is None:
            alpha = 1.0
        elif a_raw.endswith("%"):
            alpha = float(a_raw[:-1]) / 100.0
        else:
            alpha = float(a_raw)
            if alpha > 1.0:
                alpha /= 255.0
        return QColor(r, g, b), max(0.0, min(1.0, alpha))
    c = QColor(text.strip())
    if c.isValid():
        return QColor(c.red(), c.green(), c.blue()), c.alphaF()
    return fallback

def _mix(a, b, t):
    """t=0 -> a, t=1 -> b"""
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )

def _rgba(color, alpha):
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.3f})"

def rainbow_blocks_enabled():
    return bool(_current_theme.get("rainbow blocks", False))

def _rainbow_block_qss(index):
    props = _parse_qss_props((_current_theme.get("groups") or {}).get("block", ""))

    hue = (index * 36) % 360
    rainbow_bg = QColor.fromHsv(hue, 40, 50)
    rainbow_border = QColor.fromHsv(hue, 120, 180)

    theme_bg, bg_alpha = _parse_color(props.get("background-color"), (QColor(0, 0, 0), 0.8))
    border_width, border_style, theme_border = "1px", "solid", QColor(255, 255, 255)

    bm = _BORDER_RE.match(props.get("border", ""))
    if bm and bm.group(2).lower() != "none":
        parsed = _parse_color(bm.group(3))
        if parsed:
            border_width, border_style, theme_border = bm.group(1), bm.group(2), parsed[0]

    bg = _mix(theme_bg, rainbow_bg, RAINBOW_BG_TINT)
    border = _mix(theme_border, rainbow_border, RAINBOW_BORDER_TINT)

    return f"""
        QGroupBox[rainbowblock="true"] {{
            background-color: {_rgba(bg, bg_alpha)};
            border: {border_width} {border_style} {border.name()};
        }}
        QGroupBox[rainbowblock="true"]::title {{
            color: {border.name()};
        }}
    """

def _apply_block_style(widget, index):
    try:
        rainbow = rainbow_blocks_enabled()
        widget.setProperty("group", "block")
        widget.setProperty("rainbowblock", "true" if rainbow else "false")
        widget.setStyleSheet(_rainbow_block_qss(index) if rainbow else "")
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
    except RuntimeError:
        _block_widgets.pop(widget, None)

def style_block(widget, index=0):
    _block_widgets[widget] = index
    _apply_block_style(widget, index)
    return widget

def _restyle_all_blocks(_theme_data=None):
    for widget, index in list(_block_widgets.items()):
        _apply_block_style(widget, index)

register_theme_listener(_restyle_all_blocks)

# start of visualizer

#kinda sloppy

#creates a 3d visualizer for steamvr devices

#use this to add
#import visualizer as Renderer3D
#renderer = Renderer3D()
#layout.addWidget(renderer)

_CUBE_VERTS = [
    (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
    (-1, -1, 1),  (1, -1, 1),  (1, 1, 1),  (-1, 1, 1),
]

_CUBE_FACES = [
    (0, 1, 2, 3),  # Back
    (4, 5, 6, 7),  # Front
    (0, 1, 5, 4),  # Bottom
    (2, 3, 7, 6),  # Top
    (0, 3, 7, 4),  # Left
    (1, 2, 6, 5),  # Right
]

_DEFAULT_VISUALIZER_COLORS = {
    "hmd": "#00e5ff",
    "left": "#ff3366",
    "right": "#33ff66",
    "base station": "#ffaa00",
    "trackers": "#aa55ff",
    "background": "#1e1e1e",
    "grid": "#ffffff",
}

_ROLE_THEME_KEY = {
    "HMD": "hmd",
    "LeftHand": "left",
    "RightHand": "right",
    "BaseStation": "base station",
}

def _resolve_theme_color(theme_dict, key):
    fallback_hex = _DEFAULT_VISUALIZER_COLORS[key]
    value = (theme_dict or {}).get(key)
    if isinstance(value, str) and value.strip():
        color = QColor(value)
        if color.isValid():
            return color
    return QColor(fallback_hex)

_visualizer_colors = {key: QColor(hexval) for key, hexval in _DEFAULT_VISUALIZER_COLORS.items()}

_active_renderers = weakref.WeakSet()


def _apply_visualizer_theme(theme_dict):
    global _visualizer_colors
    _visualizer_colors = {
        key: _resolve_theme_color(theme_dict, key) for key in _DEFAULT_VISUALIZER_COLORS
    }
    for renderer in list(_active_renderers):
        renderer._on_visualizer_theme_changed()


def role_color(role):
    key = _ROLE_THEME_KEY.get(role, "trackers")
    return QColor(_visualizer_colors[key])


def background_color():
    return QColor(_visualizer_colors["background"])


def grid_color():
    return QColor(_visualizer_colors["grid"])

_apply_visualizer_theme(get_visualizer_theme())
register_visualizer_listener(_apply_visualizer_theme)


def _values_equal(a, b):
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return np.array_equal(a, b)
    return a == b


def _trackers_equal(a, b):
    if a is b:
        return True
    if a is None or b is None:
        return False
    if a.keys() != b.keys():
        return False
    for serial, dev_a in a.items():
        dev_b = b[serial]
        if dev_a.keys() != dev_b.keys():
            return False
        for field, val_a in dev_a.items():
            if not _values_equal(val_a, dev_b[field]):
                return False
    return True

_SETTINGS_TTL = 0.1  # seconds
_settings_cache = {"value": None, "time": 0.0}
cache_lock = threading.Lock()

def _get_cached_settings():
    now = time.monotonic()
    if _settings_cache["value"] is None or (now - _settings_cache["time"]) > _SETTINGS_TTL:
        cache_lock.acquire()
        now = time.monotonic()
        if _settings_cache["value"] is None or (now - _settings_cache["time"]) > _SETTINGS_TTL:
            _settings_cache["value"] = get_settings()
            _settings_cache["time"] = now
        cache_lock.release()
    return _settings_cache["value"]

class TrackerWorker():

    def __init__(self, manager):
        self.manager = manager
        self.run = lambda: manager().run
        self.die = lambda: manager().die
        self.cubes = lambda: manager().cubes_by_serial
        self._last_trackers = None

    def _poll_trackers(self, interval_ms=16):
        while True:
            if self.die():
                self.manager().worker = None
                break

            if self.run():
                current_settings = _get_cached_settings()
                if not current_settings.get("enable visualizer", True):
                    time.sleep(interval_ms / 1000)
                    continue

                trackers = svr.get_trackers_dict()
                if trackers and not _trackers_equal(trackers, self._last_trackers):
                    self._last_trackers = trackers
                    self.sync_devices(trackers)
            time.sleep(interval_ms / 1000)

    def sync_devices(self, trackers_dict):
        active_serials = set(trackers_dict.keys())
        current_serials = set(self.cubes())

        for serial in current_serials - active_serials:
            del self.cubes()[serial]

        for serial, data in trackers_dict.items():
            if serial not in self.cubes():
                role = data.get("role", "Unknown")
                size = 0.25 if role == "HMD" else 0.15
                self.cubes()[serial] = Cube(serial, role=role, size=size)

            self.cubes()[serial].update_from_tracker(data)

class Cube:
    def __init__(self, serial, role="Unknown", size=0.2):
        self.serial = serial
        self.role = role
        self.size = size
        self.pos = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        self.rot_mat = np.eye(3, dtype=np.float64)
        self.color = role_color(role)

    def update_from_tracker(self, tracker_data):
        if not tracker_data:
            return

        self.role = tracker_data.get("role", self.role)
        self.color = role_color(self.role)

        if "pos x" in tracker_data and "pos y" in tracker_data and "pos z" in tracker_data:
            self.pos = np.array([
                tracker_data["pos x"],
                tracker_data["pos y"],
                tracker_data["pos z"]
            ], dtype=np.float64)

        if "rotation matrix" in tracker_data:
            self.rot_mat = np.array(tracker_data["rotation matrix"], dtype=np.float64)

class Renderer3D(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.cubes_by_serial = {}

        self.cam_dist = 4.0
        self.cam_yaw = 0.0
        self.cam_pitch = 0.2
        self.pan_offset = np.array([0.0, 0.0, 0.0], dtype=np.float64)
        self.fov_scale = 300.0

        self.last_mouse_pos = None
        self.setMinimumHeight(400)

        self._label_font = QFont("Sans-Serif", 9, QFont.Weight.Bold)
        self._label_metrics = QFontMetrics(self._label_font)

        self._minor_grid_pens = {}
        self._major_grid_pens = {}
        self._axis_pen_z = QPen(QColor(60, 60, 255, 220))
        self._axis_pen_z.setWidthF(2.0)
        self._axis_pen_x = QPen(QColor(255, 60, 60, 220))
        self._axis_pen_x.setWidthF(2.0)

        self.worker = None
        self.run = False
        self.die = False
        self._start_worker()

        _active_renderers.add(self)

    def _on_visualizer_theme_changed(self):
        for cube in self.cubes_by_serial.values():
            cube.color = role_color(cube.role)

        self._minor_grid_pens.clear()
        self._major_grid_pens.clear()

        self.update()

    def _start_worker(self):
        if self.worker is None:
            self.die = False
            worker = TrackerWorker(lambda: self)
            self.worker = threading.Thread(target=worker._poll_trackers, name="GlassVR TrackerWorker", daemon=True)
            self.worker.start()

    def _stop_worker(self):
        if self.worker is not None:
            self.die = True

    def hideEvent(self, event):
        self.run = False
        super().hideEvent(event)

    def showEvent(self, event):
        self.run = True
        super().showEvent(event)

    def closeEvent(self, event):
        self._stop_worker()
        super().closeEvent(event)

    def _get_attach_setting(self):
        return _get_cached_settings().get("attach cam", False)

    def _get_hmd_cube(self):
        for cube in self.cubes_by_serial.values():
            if cube.role == "HMD":
                return cube
        return None

    def mousePressEvent(self, event):
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self.last_mouse_pos = event.position()

    def mouseMoveEvent(self, event):
        if self.last_mouse_pos is None:
            return

        current_pos = event.position()
        delta = current_pos - self.last_mouse_pos
        dx, dy = delta.x(), delta.y()

        buttons = event.buttons()

        if self._get_attach_setting():
            self.last_mouse_pos = current_pos
            return

        if buttons & Qt.MouseButton.LeftButton:
            self.cam_yaw -= dx * 0.005
            self.cam_pitch += dy * 0.005
            self.cam_pitch = max(-math.pi / 2.2, min(math.pi / 2.2, self.cam_pitch))
            self.update()

        elif buttons & (Qt.MouseButton.MiddleButton | Qt.MouseButton.RightButton):
            pan_speed = self.cam_dist / self.fov_scale
            R_view = self._get_view_matrix()
            cam_right = R_view[0, :]
            cam_up = R_view[1, :]

            self.pan_offset += (cam_right * dx + cam_up * dy) * pan_speed
            self.update()

        self.last_mouse_pos = current_pos

    def mouseReleaseEvent(self, event):
        self.last_mouse_pos = None

    def wheelEvent(self, event):
        if not self._get_attach_setting():
            delta = event.angleDelta().y()
            if delta > 0:
                self.cam_dist = max(0.1, self.cam_dist * 0.9)
            else:
                self.cam_dist = min(100.0, self.cam_dist * 1.1)
            self.update()

    def _get_view_matrix(self):
        cy, sy = math.cos(self.cam_yaw), math.sin(self.cam_yaw)
        cp, sp = math.cos(self.cam_pitch), math.sin(self.cam_pitch)

        R_yaw = np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]])
        R_pitch = np.array([[1, 0, 0], [0, cp, sp], [0, -sp, cp]])

        return R_pitch @ R_yaw

    def _get_first_person_view(self, hmd_cube):
        R_y_180 = np.array([
            [-1.0,  0.0,  0.0],
            [ 0.0,  1.0,  0.0],
            [ 0.0,  0.0, -1.0]
        ], dtype=np.float64)

        R_view = R_y_180 @ hmd_cube.rot_mat.T
        pan_offset = hmd_cube.pos.copy()
        cam_dist = 0.0
        return R_view, pan_offset, cam_dist

    def _get_third_person_view(self):
        R_view = self._get_view_matrix()
        pan_offset = self.pan_offset
        cam_dist = self.cam_dist
        return R_view, pan_offset, cam_dist

    def _project_point(self, p_cam, screen_w, screen_h, cam_dist):
        z = p_cam[2] + cam_dist
        factor = self.fov_scale / z
        sx = -p_cam[0] * factor + screen_w / 2.0
        sy = -p_cam[1] * factor + screen_h / 2.0
        return QPointF(sx, sy)

    def _draw_clipped_line(self, painter, p1_cam, p2_cam, w, h, pen, cam_dist, near_plane=0.1):
        z1 = p1_cam[2] + cam_dist
        z2 = p2_cam[2] + cam_dist

        if z1 < near_plane and z2 < near_plane:
            return

        if z1 < near_plane:
            t = (near_plane - z1) / (z2 - z1)
            p1_cam = p1_cam + t * (p2_cam - p1_cam)

        if z2 < near_plane:
            t = (near_plane - z2) / (z1 - z2)
            p2_cam = p2_cam + t * (p1_cam - p2_cam)

        painter.setPen(pen)
        pt1 = self._project_point(p1_cam, w, h, cam_dist)
        pt2 = self._project_point(p2_cam, w, h, cam_dist)
        painter.drawLine(pt1, pt2)

    def _draw_clipped_face(self, painter, pts_cam, w, h, fill_color, border_pen, cam_dist, near_plane=0.1):
        clipped_pts = []
        n = len(pts_cam)
        for i in range(n):
            p1 = pts_cam[i]
            p2 = pts_cam[(i + 1) % n]
            z1 = p1[2] + cam_dist
            z2 = p2[2] + cam_dist

            if z1 >= near_plane:
                clipped_pts.append(p1)

            if (z1 >= near_plane and z2 < near_plane) or (z1 < near_plane and z2 >= near_plane):
                t = (near_plane - z1) / (z2 - z1)
                p_intersect = p1 + t * (p2 - p1)
                clipped_pts.append(p_intersect)

        if len(clipped_pts) < 3:
            return

        polygon = QPolygonF()
        for p in clipped_pts:
            polygon.append(self._project_point(p, w, h, cam_dist))

        painter.setPen(border_pen)
        painter.setBrush(fill_color)
        painter.drawPolygon(polygon)

    def _draw_label_3d(self, painter, text, world_pos, R_view, w, h, color, cam_dist, pan_offset, near_plane=0.1):
        cam_p = R_view @ (world_pos - pan_offset)
        z = cam_p[2] + cam_dist

        if z < near_plane:
            return

        pt = self._project_point(cam_p, w, h, cam_dist)

        painter.setFont(self._label_font)
        metrics = self._label_metrics

        text_w = metrics.horizontalAdvance(text)
        text_h = metrics.height()

        padding_x, padding_y = 6, 2
        rect_w = text_w + padding_x * 2
        rect_h = text_h + padding_y * 2

        rx = pt.x() - rect_w / 2.0
        ry = pt.y() - rect_h / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 20, 20, 180))
        painter.drawRoundedRect(int(rx), int(ry), int(rect_w), int(rect_h), 4.0, 4.0)

        painter.setPen(color)
        painter.drawText(int(rx + padding_x), int(ry + rect_h - padding_y - 2), text)

    def _get_grid_pen(self, pool, alpha, base_color):
        pen = pool.get(alpha)
        if pen is None:
            color = QColor(base_color)
            color.setAlpha(alpha)
            pen = QPen(color)
            pen.setWidthF(1.0)
            pool[alpha] = pen
        return pen

    def _draw_grid(self, painter, R_view, w, h, cam_dist, pan_offset):
        extent = max(10.0, cam_dist * 3.5)

        for step, base_alpha, pool in [(1.0, 25, self._minor_grid_pens), (10.0, 60, self._major_grid_pens)]:
            center_x = math.floor(pan_offset[0] / step) * step
            center_z = math.floor(pan_offset[2] / step) * step
            half_count = int(extent / step)

            for i in range(-half_count, half_count + 1):
                x = center_x + i * step
                if abs(x) < 1e-5:
                    continue

                p1_world = np.array([x, 0.0, center_z - extent]) - pan_offset
                p2_world = np.array([x, 0.0, center_z + extent]) - pan_offset

                dist_factor = 1.0 - min(1.0, abs(x - pan_offset[0]) / extent)
                alpha = int(base_alpha * (dist_factor ** 1.5))
                if alpha <= 2:
                    continue

                pen = self._get_grid_pen(pool, alpha, grid_color())
                self._draw_clipped_line(painter, R_view @ p1_world, R_view @ p2_world, w, h, pen, cam_dist)

            for i in range(-half_count, half_count + 1):
                z = center_z + i * step
                if abs(z) < 1e-5:
                    continue

                p1_world = np.array([center_x - extent, 0.0, z]) - pan_offset
                p2_world = np.array([center_x + extent, 0.0, z]) - pan_offset

                dist_factor = 1.0 - min(1.0, abs(z - pan_offset[2]) / extent)
                alpha = int(base_alpha * (dist_factor ** 1.5))
                if alpha <= 2:
                    continue

                pen = self._get_grid_pen(pool, alpha, grid_color())
                self._draw_clipped_line(painter, R_view @ p1_world, R_view @ p2_world, w, h, pen, cam_dist)

        axis_len = extent * 1.5

        p1_z_axis = np.array([0.0, 0.0, pan_offset[2] - axis_len]) - pan_offset
        p2_z_axis = np.array([0.0, 0.0, pan_offset[2] + axis_len]) - pan_offset
        self._draw_clipped_line(painter, R_view @ p1_z_axis, R_view @ p2_z_axis, w, h, self._axis_pen_z, cam_dist)

        p1_x_axis = np.array([pan_offset[0] - axis_len, 0.0, 0.0]) - pan_offset
        p2_x_axis = np.array([pan_offset[0] + axis_len, 0.0, 0.0]) - pan_offset
        self._draw_clipped_line(painter, R_view @ p1_x_axis, R_view @ p2_x_axis, w, h, self._axis_pen_x, cam_dist)

    def paintEvent(self, event):
        settings = _get_cached_settings()
        if not settings.get("enable_visualizer", True):
            painter = QPainter(self)
            painter.fillRect(self.rect(), background_color())
            painter.end()
            return

        attach_cam = settings.get("attach cam", False)
        hmd_cube = self._get_hmd_cube()

        if attach_cam and hmd_cube is not None:
            R_view, pan_offset, cam_dist = self._get_first_person_view(hmd_cube)
        else:
            R_view, pan_offset, cam_dist = self._get_third_person_view()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, background_color())

        self._draw_grid(painter, R_view, w, h, cam_dist, pan_offset)

        unit_verts = np.array(_CUBE_VERTS, dtype=np.float64)
        render_faces = []

        for cube in self.cubes_by_serial.values():
            if attach_cam and cube.role == "HMD":
                continue

            rel_pos = cube.pos - pan_offset
            cam_verts = (unit_verts * cube.size) @ cube.rot_mat.T @ R_view.T + (rel_pos @ R_view.T)

            fill_color = QColor(cube.color)
            fill_color.setAlpha(180)

            border_pen = QPen(cube.color.lighter(130))
            border_pen.setWidthF(1.5)

            for face_indices in _CUBE_FACES:
                face_pts = [cam_verts[i] for i in face_indices]
                avg_z = sum((p[2] + cam_dist) for p in face_pts) / 4.0
                render_faces.append((avg_z, face_pts, fill_color, border_pen))

            label_world_pos = cube.pos + np.array([0.0, cube.size + 0.08, 0.0], dtype=np.float64)
            self._draw_label_3d(painter, cube.serial, label_world_pos, R_view, w, h, cube.color, cam_dist, pan_offset)

        render_faces.sort(key=lambda item: item[0], reverse=True)

        for _, face_pts, fill_color, border_pen in render_faces:
            self._draw_clipped_face(painter, face_pts, w, h, fill_color, border_pen, cam_dist)

        painter.end()

#start of trackers

#creates a visual scroll for connected steamvr devices

class TrackerPoller(QObject):
    devices_updated = Signal(dict)

    def __init__(self, manager):
        super().__init__()
        self.manager = manager
        self.run = lambda: manager().run
        self.die = lambda: manager().die

    def _poll(self, interval_ms=16):
        while True:
            if self.die():
                self.manager().poller = None
                break

            if self.run():
                current_settings = _get_cached_settings()

                if not current_settings.get("enable tracker display", True):
                    time.sleep(interval_ms / 1000)
                    continue

                data = svr.get_trackers_dict()

                if data is not None:
                    self.devices_updated.emit(data)
            time.sleep(interval_ms / 1000)

class TrackerDisplay(QScrollArea):
    def __init__(self, parent=None, poll_interval_ms=16):
        super().__init__(parent)

        self.setWidgetResizable(True)
        self.setMaximumHeight(200)

        self.container_widget = QWidget()
        self.detected_layout = QHBoxLayout(self.container_widget)
        self.detected_layout.setContentsMargins(4, 4, 4, 4)
        self.detected_layout.setSpacing(8)
        self.setWidget(self.container_widget)

        self.device_widgets = {}
        self.poll_interval_ms = poll_interval_ms

        self.poller = None
        self.run = False
        self.die = False
        self._start_poller()

    def _start_poller(self):
        if self.poller is None:
            self.die = False
            poller = TrackerPoller(lambda: self)
            self.poller = threading.Thread(target=poller._poll, name="GlassVR TrackerPoller", daemon=True)
            poller.devices_updated.connect(self.update_found_devices)
            self.poller.start()

    def _stop_poller(self):
        if self.poller is not None:
            self.die = True


    def hideEvent(self, event):
        self.run = False
        super().hideEvent(event)

    def showEvent(self, event):
        self.run = True
        super().showEvent(event)

    def closeEvent(self, event):
        self._stop_poller()
        super().closeEvent(event)

    @Slot(dict)
    def update_found_devices(self, data_dict):
        active_serials = set(data_dict.keys())
        current_serials = set(self.device_widgets.keys())

        for serial in current_serials - active_serials:
            widget_dict = self.device_widgets.pop(serial)
            widget_dict['group'].deleteLater()

        for count, (serial, data) in enumerate(data_dict.items()):
            if serial in self.device_widgets:
                w = self.device_widgets[serial]
                conn = data.get('connected')
                valid = data.get('pose_valid')

                if not conn:
                    w['status'].setText("DISCONNECTED")
                    w['status'].setStyleSheet("color: red; font-weight: bold;")
                elif not valid:
                    w['status'].setText("SEARCHING...")
                    w['status'].setStyleSheet("color: yellow; font-weight: bold;")
                else:
                    w['status'].setText("TRACKING")
                    w['status'].setStyleSheet("color: green; font-weight: bold;")

                if "pos x" in data:
                    px, py, pz = data['pos x'], data['pos y'], data['pos z']
                    w['pos'].setText(f"(X:{px:+.4f}  Y:{py:+.4f}  Z:{pz:+.4f})")

                if "rotation matrix" in data:
                    m = data['rotation matrix']
                    yaw, pitch, roll = R.from_matrix(m).as_euler('yxz', degrees=True)
                    w['rot'].setText(f"(Yaw:{yaw:+.1f}°  Pitch:{pitch:+.1f}°  Roll:{roll:+.1f}°)")
                continue

            role = data.get('role', 'Unknown')
            model = data.get('model', 'Device')

            group = QGroupBox(f"[{count}]  {role}  |  {model}")
            style_block(group, count)

            group_layout = QVBoxLayout(group)
            group_layout.setSpacing(0)
            group_layout.setContentsMargins(8, 8, 8, 8)

            conn = data.get('connected')
            valid = data.get('pose_valid')
            if not conn:
                status_text, status_color = "DISCONNECTED", "red"
            elif not valid:
                status_text, status_color = "SEARCHING...", "yellow"
            else:
                status_text, status_color = "TRACKING", "green"

            status_label = QLabel(status_text)
            status_label.setProperty("group", "block_label")
            status_label.setStyleSheet(f"color: {status_color}; font-weight: bold;")
            group_layout.addWidget(status_label)

            pos_label = QLabel("(X: —  Y: —  Z: —)")
            rot_label = QLabel("(Yaw: —  Pitch: —  Roll: —)")
            pos_label.setProperty("group", "block_label")
            rot_label.setProperty("group", "block_label")

            if "pos x" in data:
                px, py, pz = data['pos x'], data['pos y'], data['pos z']
                pos_label.setText(f"(X:{px:+.4f}  Y:{py:+.4f}  Z:{pz:+.4f})")

            if "rotation matrix" in data:
                yaw, pitch, roll = R.from_matrix(data['rotation matrix']).as_euler('yxz', degrees=True)
                rot_label.setText(f"(Yaw:{yaw:+.1f}°  Pitch:{pitch:+.1f}°  Roll:{roll:+.1f}°)")

            serial_btn = QPushButton(f"Serial: {serial}")
            serial_btn.setToolTip("Click to copy serial to clipboard")
            serial_btn.setProperty("group", "widget")
            serial_btn.setStyleSheet("text-align: left;")

            def on_copy(_, s=serial, btn=serial_btn):
                QApplication.clipboard().setText(s)
                btn.setText("Copied to clipboard!")
                QTimer.singleShot(500, lambda s=s: btn.setText(f"Serial: {s}"))

            serial_btn.clicked.connect(on_copy)

            pos_header = QLabel("Position:")
            pos_header.setProperty("group", "block_label")
            pos_header.setStyleSheet("margin-top: 4px;")
            group_layout.addWidget(pos_header)
            group_layout.addWidget(pos_label)

            rot_header = QLabel("Rotation:")
            rot_header.setProperty("group", "block_label")
            rot_header.setStyleSheet("margin-top: 4px;")
            group_layout.addWidget(rot_header)
            group_layout.addWidget(rot_label)

            group_layout.addWidget(serial_btn)

            self.detected_layout.addWidget(group)

            self.device_widgets[serial] = {
                'group': group,
                'status': status_label,
                'pos': pos_label,
                'rot': rot_label,
            }

# elements

#custom ui elements compatible with themes and other staff,
#avoid creating primative PyQt6 elements if possible for consistency, or rewrite the whole front end idc

#elements expect "data" arg like this

#usage:
#l = el.labe({"text":"hellow! ;P"})
#layout.AddWidget(l)

#plz see example plugin

def _app_root():
    if getattr(sys, "frozen", False):
        # PyInstaller: _MEIPASS (onefile temp dir, or _internal in onedir)
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))

APP_ROOT = _app_root()
EXE_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else APP_ROOT

IMAGE_EXT_PRIORITY = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "tiff", "tif", "ico"]

_supported_exts_cache = None
_missing_warned = set()

def _supported_image_exts():
    global _supported_exts_cache
    if _supported_exts_cache is None:
        _supported_exts_cache = {bytes(f).decode().lower() for f in QImageReader.supportedImageFormats()}
        _supported_exts_cache.update(IMAGE_EXT_PRIORITY)
    return _supported_exts_cache

def _ext_of(path):
    return os.path.splitext(path)[1].lower().lstrip(".")

def _find_by_stem(base):
    folder, stem = os.path.split(base)
    try:
        names = os.listdir(folder or ".")
    except OSError:
        return None

    exts = _supported_image_exts()
    best = None
    for n in names:
        s, e = os.path.splitext(n)
        e = e.lower().lstrip(".")
        if not stem or s.lower() != stem.lower() or e not in exts:
            continue
        full = os.path.join(folder, n)
        if not os.path.isfile(full):
            continue
        rank = IMAGE_EXT_PRIORITY.index(e) if e in IMAGE_EXT_PRIORITY else len(IMAGE_EXT_PRIORITY)
        key = (rank, n.lower())
        if best is None or key < best[0]:
            best = (key, full)
    return best[1] if best else None

def resolve_asset_path(path):
    if not path or not isinstance(path, str):
        return None
    path = path.strip()
    if not path:
        return None

    if os.path.isabs(path):
        bases = [path]
    else:
        bases = [
            os.path.join(APP_ROOT, path),
            os.path.join(EXE_DIR, path),  # assets folder next to the exe
            os.path.abspath(path),
        ]

    for base in bases:
        if os.path.isfile(base):
            return base
        if _ext_of(base) not in _supported_image_exts():
            found = _find_by_stem(base)
            if found:
                return found
    return None

def parse_filtering(value):
    v = str(value or "").strip().lower()
    if v in ("near", "nearest", "nearest neighbor", "nearest-neighbor", "nearest_neighbor", "neighbor", "point", "pixel"):
        return "nearest"
    return "linear"

def parse_tooltip_data(spec):
    if not spec:
        return "", [], "v"

    # String format: "tooltip": "text"
    if isinstance(spec, str):
        return spec, [], "v"

    # Dict format: "tooltip": {"text": "hi!", "image": "path", "box": "v"}
    if isinstance(spec, dict):
        text = spec.get("text")
        text_str = "" if text is None else str(text)

        box = spec.get("box", spec.get("tooltip box", "v"))

        img_spec = spec.get("image", spec.get("images", spec.get("path", spec.get("tooltip image"))))
        images = parse_tooltip_images(img_spec, {"filtering": spec.get("filtering")})

        return text_str, images, box

    # List format: "tooltip": ["text", {"image": "path"}] or [{}, {}]
    if isinstance(spec, (list, tuple)):
        combined_text = []
        combined_images = []
        box = "v"

        for item in spec:
            t, imgs, b = parse_tooltip_data(item)
            if t:
                combined_text.append(t)
            combined_images.extend(imgs)
            if b == "h":
                box = "h"

        return "\n".join(combined_text), combined_images, box

    return str(spec), [], "v"

def parse_tooltip_images(value, defaults=None):
    defaults = defaults or {}

    if not value:
        return []

    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            out.extend(parse_tooltip_images(v, defaults))
        return out

    if isinstance(value, dict):
        path = value.get("path") or value.get("file") or value.get("image") or value.get("source") or ""
        text = value.get("text")
        text = "" if text is None else str(text)

        by = value.get("by") or value.get("author") or value.get("credit") or ""
        by = "" if by is None else str(by)

        size = value.get("size")
        if not size and "width" in value and "height" in value:
            size = (value.get("width"), value.get("height"))

        filtering = parse_filtering(value.get("filtering", defaults.get("filtering")))

        nested_images = value.get("images")
        if nested_images:
            return parse_tooltip_images(nested_images, {"filtering": filtering})

        if not path and not text and not by:
            return []
        return [{"path": path, "text": text, "by": by, "size": size, "filtering": filtering}]

    if isinstance(value, str):
        if not value.strip():
            return []
        return [{"path": value, "text": "", "by": "", "size": None, "filtering": parse_filtering(defaults.get("filtering"))}]

    return []

class HoverTooltip(QLabel):
    #"v" (default)          "h"
    #[main text]            [main text] [text ][text ]
    #[text ]                            [image][image]
    #[image]                            [by   ][by   ]
    #[by   ]
    MAX_WIDTH = 320
    IMAGE_SCALE = 2.0
    IMAGE_MAX_WIDTH = 560
    IMAGE_MAX_HEIGHT = 480

    def __init__(self, tooltip_spec, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setProperty("group", "tooltip")

        self._inner_style = "background: transparent; border: none; padding: 0px; margin: 0px;"
        self._align = Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft

        self._layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(6)

        self._text_label = QLabel()
        self._text_label.setProperty("group", "label")
        self._text_label.setWordWrap(True)
        self._text_label.setStyleSheet(self._inner_style)
        self._text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._layout.addWidget(self._text_label, 0, self._align)

        self._cells = []
        self._movies = []
        self._tooltip_spec = None
        self._box = "v"

        self.set_spec(tooltip_spec)
        self.hide()

    def text(self):
        return self._text_label.text()

    def setText(self, text):
        self.set_spec(text)

    def set_spec(self, tooltip_spec):
        self._tooltip_spec = tooltip_spec
        text, images, box = parse_tooltip_data(tooltip_spec)

        self._text_label.setText(text)
        self._text_label.setVisible(bool(text))

        self._box = "h" if str(box).strip().lower().startswith("h") else "v"
        if self._box == "h":
            self._layout.setDirection(QBoxLayout.Direction.LeftToRight)
        else:
            self._layout.setDirection(QBoxLayout.Direction.TopToBottom)

        self._rebuild_images(images)

    def _rebuild_images(self, entries):
        for movie in self._movies:
            movie.stop()
        self._movies = []

        for cell, _size, _caption, _by in self._cells:
            self._layout.removeWidget(cell)
            cell.setParent(None)
            cell.deleteLater()
        self._cells = []

        for entry in entries:
            made = self._make_cell(entry)
            if made is None:
                continue
            self._layout.addWidget(made[0], 0, self._align)
            self._cells.append(made)

    def _display_size(self, native, target_size=None):
        if target_size and isinstance(target_size, (list, tuple)) and len(target_size) == 2:
            limit = QSize(target_size[0], target_size[1])
            size = native.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio)
        else:
            size = QSize(round(native.width() * self.IMAGE_SCALE), round(native.height() * self.IMAGE_SCALE))
            limit = QSize(self.IMAGE_MAX_WIDTH, self.IMAGE_MAX_HEIGHT)
            if size.width() > limit.width() or size.height() > limit.height():
                size = size.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio)
        return QSize(max(size.width(), 1), max(size.height(), 1))

    def _make_image_label(self, resolved, target_size=None, filtering="linear"):
        nearest = (filtering == "nearest")
        reader = QImageReader(resolved)
        reader.setAutoTransform(True)
        native = reader.size()

        movie = None
        if reader.supportsAnimation():
            candidate = QMovie(resolved)
            if candidate.isValid() and candidate.frameCount() != 1:
                movie = candidate

        pixmap = None
        if not (native.isValid() and native.width() > 0 and native.height() > 0):
            if movie is not None:
                movie.jumpToFrame(0)
                native = movie.currentPixmap().size()
            else:
                pixmap = QPixmap(resolved)
                native = pixmap.size()
        if native.width() <= 0 or native.height() <= 0:
            return None, None

        size = self._display_size(native, target_size=target_size)

        label = QLabel()
        label.setStyleSheet(self._inner_style)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        label.setAlignment(self._align)
        label.setFixedSize(size)

        if movie is not None and not nearest:
            movie.setParent(label)
            movie.setScaledSize(size)
            label.setMovie(movie)
            self._movies.append(movie)
        elif movie is not None:
            movie.setParent(label)
            frame_cache = {}

            def show_frame(frame_number, movie=movie, label=label, size=size, cache=frame_cache):
                frame = cache.get(frame_number)
                if frame is None:
                    frame = movie.currentPixmap().scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
                    cache[frame_number] = frame
                label.setPixmap(frame)

            movie.frameChanged.connect(show_frame)
            movie.jumpToFrame(0)
            show_frame(0)
            self._movies.append(movie)
        else:
            if pixmap is None:
                pixmap = QPixmap(resolved)
            if pixmap.isNull():
                return None, None
            mode = Qt.TransformationMode.FastTransformation if nearest else Qt.TransformationMode.SmoothTransformation
            label.setPixmap(pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, mode))

        return label, size

    def _make_cell(self, entry):
        path = entry.get("path") or ""
        caption = entry.get("text") or ""
        by_text = entry.get("by") or ""
        size_spec = entry.get("size")

        resolved = resolve_asset_path(path) if path else None
        if path and resolved is None and path not in _missing_warned:
            _missing_warned.add(path)
            print(f"[elements] tooltip image not found: {path}")

        image_label, size = (None, None)
        if resolved is not None:
            image_label, size = self._make_image_label(resolved, target_size=size_spec, filtering=entry.get("filtering", "linear"))

        if image_label is None and not caption and not by_text:
            return None

        cell = QWidget()
        cell.setStyleSheet(self._inner_style)
        cell.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        cell_layout = QVBoxLayout(cell)
        cell_layout.setContentsMargins(0, 0, 0, 0)
        cell_layout.setSpacing(4)

        caption_label = None
        if caption:
            caption_label = QLabel(caption)
            caption_label.setProperty("group", "label")
            caption_label.setWordWrap(True)
            caption_label.setStyleSheet(self._inner_style)
            caption_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            cell_layout.addWidget(caption_label, 0, self._align)

        if image_label is not None:
            cell_layout.addWidget(image_label, 0, self._align)

        by_label = None
        if by_text:
            by_label = QLabel(f"{by_text}" if not by_text.lower().startswith("by") else by_text)
            by_label.setProperty("group", "label")
            by_label.setWordWrap(True)
            by_label.setStyleSheet(self._inner_style)
            by_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            cell_layout.addWidget(by_label, 0, self._align)

        return cell, size, caption_label, by_label

    def _natural_width(self, label):
        label.ensurePolished()
        fm = label.fontMetrics()
        plain = label.text()
        if label.textFormat() != Qt.TextFormat.PlainText:
            plain = re.sub(r"<[^>]*>", "", plain.replace("<br>", "\n").replace("<br/>", "\n"))
        return max((fm.horizontalAdvance(line) for line in plain.split("\n")), default=0) + 2

    def _fit_width(self):
        self.ensurePolished()
        margins = self.contentsMargins()
        max_text = max(60, self.MAX_WIDTH - margins.left() - margins.right())

        widest_cell = 0
        for _cell, size, caption, by in self._cells:
            image_w = size.width() if size is not None else 0
            caption_w = min(self._natural_width(caption), max_text) if caption is not None else 0
            by_w = min(self._natural_width(by), max_text) if by is not None else 0

            cell_w = max(image_w, caption_w, by_w, 1)
            if caption is not None:
                caption.setFixedWidth(cell_w)
            if by is not None:
                by.setFixedWidth(cell_w)

            widest_cell = max(widest_cell, cell_w)

        if self._text_label.isVisibleTo(self):
            text_w = min(self._natural_width(self._text_label), max_text)
            if self._box == "v":
                text_w = max(text_w, widest_cell)
            self._text_label.setFixedWidth(max(text_w, 1))

    def show_for_widget(self, widget):
        for movie in self._movies:
            movie.start()

        self._fit_width()
        self._layout.activate()
        self.adjustSize()
        tip_size = self.size()

        widget_top_left = widget.mapToGlobal(QPoint(0, 0))
        widget_rect_global = QRect(widget_top_left, widget.size())

        screen = widget.screen() if hasattr(widget, "screen") else None
        if screen is not None:
            screen_geo = screen.availableGeometry()
        else:
            screen_geo = QApplication.primaryScreen().availableGeometry()

        gap = 6

        below_y = widget_rect_global.bottom() + gap
        above_y = widget_rect_global.top() - tip_size.height() - gap

        if below_y + tip_size.height() <= screen_geo.bottom():
            y = below_y
        elif above_y >= screen_geo.top():
            y = above_y
        else:
            y = below_y if (screen_geo.bottom() - below_y) >= (above_y - screen_geo.top()) else above_y

        x = widget_rect_global.left()
        if x + tip_size.width() > screen_geo.right():
            x = screen_geo.right() - tip_size.width()
        if x < screen_geo.left():
            x = screen_geo.left()

        self.move(x, y)
        self.show()
        self.raise_()

    def hideEvent(self, event):
        for movie in self._movies:
            movie.stop()
        super().hideEvent(event)

def attach_tooltip(widget, tooltip_spec):
    existing_tip = getattr(widget, "_hover_tip", None)
    if existing_tip is not None:
        existing_tip.set_spec(tooltip_spec)
        return

    tip = HoverTooltip(tooltip_spec, parent=widget)
    widget._hover_tip = tip

    widget.destroyed.connect(tip.close)

    original_enter = widget.enterEvent
    original_leave = widget.leaveEvent

    def enterEvent(event):
        tip.show_for_widget(widget)
        if original_enter:
            original_enter(event)

    def leaveEvent(event):
        tip.hide()
        if original_leave:
            original_leave(event)

    widget.enterEvent = enterEvent
    widget.leaveEvent = leaveEvent

def has_tooltip(data):
    return "tooltip" in data or "tooltip image" in data or "tooltip box" in data

def without_tooltip(data):
    return {k: v for k, v in data.items() if k not in ("tooltip", "tooltip image", "tooltip box")}

def attach_data_tooltip(data, *widgets):
    if not isinstance(data, dict) or not has_tooltip(data):
        return

    spec = data.get("tooltip")
    if spec is None:
        spec = {
            "image": data.get("tooltip image"),
            "box": data.get("tooltip box", "v")
        }

    for w in widgets:
        w.setToolTip("")
        attach_tooltip(w, spec)


def clear_layout(layout):
    if layout is not None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
            else:
                clear_layout(item.layout())


def reorder_group(data=None):
    if data is None:
        return

    widget = data.get("widget")
    order = data.get("order", [])
    last = data.get("last")

    if widget is None:
        return

    layout = widget.layout()
    if layout is None:
        return

    full_order = list(order)
    if last is not None:
        full_order.append(last)

    for w in full_order:
        layout.removeWidget(w)
        layout.addWidget(w)


def group(data=None):
    if data is None:
        data = {"text": "Group", "arr": [], "box": "v", "group": "group", "alignment" : Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignHCenter}

    cg = data.get("group", "group")
    title_text = data.get("text", data.get("name", ""))
    box_type = data.get("box", "v")
    items = data.get("arr", [])
    alignment_data = data.get("alignment", None)

    group_widget = QGroupBox(title_text)

    if box_type == "h":
        layout = QHBoxLayout(group_widget)
    else:
        layout = QVBoxLayout(group_widget)

    type_map = {
        "label": label,
        "button": button,
        "checkbox": checkbox,
        "spinbox": spinbox,
        "doublespinbox": doublespinbox,
        "image": image,
        "combobox": combobox,
        "lineedit": lineedit,
        "multitype": multitype,
        "hook": hook,
    }

    for item in items:
        if isinstance(item, QWidget):
            if alignment_data != None:
                layout.addWidget(item, alignment = alignment_data)
            else:
                layout.addWidget(item)
        elif isinstance(item, dict):
            if "group" not in item:
                item["group"] = "widget"
            item_type = item.get("type", "").lower()
            if item_type in type_map:
                if alignment_data != None:
                    layout.addWidget(type_map[item_type](item), alignment = alignment_data)
                else:
                    layout.addWidget(type_map[item_type](item))

    attach_data_tooltip(data, group_widget)

    group_widget.setProperty("group", cg)
    return group_widget

def scroll(data=None):
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")
    scroll_area = QScrollArea()
    scroll_area.setWidgetResizable(data.get("resizable", True))

    if "widget" in data:
        scroll_area.setWidget(data["widget"])

    scroll_area.setProperty("group", cg)
    return scroll_area


def tab(data=None):
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")
    tabs_widget = QTabWidget()
    if data.get("movable", True):
        tabs_widget.setMovable(True)

    tabs_widget.setProperty("group", cg)
    return tabs_widget

def image(data=None):
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)
    group_layout.setContentsMargins(0, 0, 0, 0)

    img_label = QLabel()
    img_label.setAlignment(data.get("alignment", Qt.AlignmentFlag.AlignCenter))
    img_label.setProperty("group", cg)

    path = data.get("path") or data.get("file") or data.get("image") or data.get("source") or ""
    size = data.get("size")
    width = data.get("width")
    height = data.get("height")

    target_w, target_h = None, None
    if size and isinstance(size, (list, tuple)) and len(size) == 2:
        target_w, target_h = size[0], size[1]
    elif width is not None and height is not None:
        target_w, target_h = width, height

    aspect_mode = data.get("aspect_ratio", Qt.AspectRatioMode.KeepAspectRatio)

    filter_type = data.get("filtering", "linear")
    if filter_type == "nearest" or filter_type == "near":
        transform_mode = Qt.TransformationMode.FastTransformation
    else:
        transform_mode = data.get("transform_mode", Qt.TransformationMode.SmoothTransformation)

    resolved_path = resolve_asset_path(path) if path else None

    if resolved_path and os.path.isfile(resolved_path):
        if resolved_path.lower().endswith(".gif"):
            movie = QMovie(resolved_path)
            movie.setParent(img_label)
            img_label.movie_ref = movie
            if target_w and target_h:
                def handle_frame_changed(frame_number):
                    try:
                        current_pixmap = movie.currentPixmap()
                        if not current_pixmap.isNull():
                            img_label.setPixmap(current_pixmap.scaled(target_w, target_h, aspect_mode, transform_mode))
                    except RuntimeError:
                        movie.stop()
                movie.frameChanged.connect(handle_frame_changed)
            else:
                img_label.setMovie(movie)
            movie.start()
        else:
            pixmap = QPixmap(resolved_path)
            if target_w and target_h and not pixmap.isNull():
                pixmap = pixmap.scaled(target_w, target_h, aspect_mode, transform_mode)
            img_label.setPixmap(pixmap)

    if path and not resolved_path:
        print(f"[image] not found: {path} | tried: {APP_ROOT}, {EXE_DIR}")

    attach_data_tooltip(data, img_label)

    group_layout.addWidget(img_label)
    return group_widget

def button(data=None):
    if data is None:
        data = {"text": "button", "group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)
    group_layout.setContentsMargins(0, 0, 0, 0)

    btn = QPushButton(data.get("text", ""))
    btn.setProperty("group", cg)

    btn.setCursor(Qt.CursorShape.PointingHandCursor)

    filter_type = data.get("filtering", "linear")
    transform_mode = (
        Qt.TransformationMode.FastTransformation
        if filter_type == "nearest"
        else Qt.TransformationMode.SmoothTransformation
    )

    icon_size = None
    if "icon_size" in data and data["icon_size"]:
        size = data["icon_size"]
        if isinstance(size, (tuple, list)) and len(size) == 2:
            icon_size = QSize(size[0], size[1])
        elif isinstance(size, QSize):
            icon_size = size
        btn.setIconSize(icon_size)

    if "icon" in data and data["icon"]:
        icon_val = data["icon"]
        resolved_icon = resolve_asset_path(icon_val) if isinstance(icon_val, str) else None
        
        if resolved_icon and os.path.isfile(resolved_icon):
            if resolved_icon.lower().endswith(".gif"):
                movie = QMovie(resolved_icon)
                btn.movie_ref = movie
                
                def update_icon(frame_number):
                    current_pixmap = movie.currentPixmap()
                    if not current_pixmap.isNull():
                        if icon_size:
                            scaled = current_pixmap.scaled(
                                icon_size,
                                Qt.AspectRatioMode.KeepAspectRatio,
                                transform_mode
                            )
                            btn.setIcon(QIcon(scaled))
                        else:
                            btn.setIcon(QIcon(current_pixmap))

                movie.frameChanged.connect(update_icon)
                movie.start()
            else:
                pixmap = QPixmap(resolved_icon)
                if icon_size and not pixmap.isNull():
                    pixmap = pixmap.scaled(
                        icon_size,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        transform_mode
                    )
                btn.setIcon(QIcon(pixmap))
        elif isinstance(icon_val, QIcon):
            btn.setIcon(icon_val)

    if "func" in data and callable(data["func"]):
        btn.clicked.connect(lambda checked=False: data["func"]())

    btn.setEnabled(data.get("enabled", True))

    attach_data_tooltip(data, btn)

    group_layout.addWidget(btn)
    return group_widget

VK_ESCAPE = 0x1B

def capture_button(data=None):
    if data is None:
        data = {"text": "Capture Mouse", "group": "widget"}

    cg = data.get("group", "widget")
    base_text = data.get("text", "Capture Mouse")
    captured_text = data.get("captured_text", "Press ESC to release")

    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)
    group_layout.setContentsMargins(0, 0, 0, 0)

    btn = QPushButton(base_text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setProperty("group", cg)
    btn.setEnabled(data.get("enabled", True))

    state = {"captured": False, "esc_was_down": False}

    esc_timer = QTimer(btn)
    esc_timer.setInterval(30)

    def poll_escape():
        down = is_key_pressed_globally(VK_ESCAPE)
        if down and not state["esc_was_down"]:
            exit_capture()
        state["esc_was_down"] = down

    esc_timer.timeout.connect(poll_escape)

    def enter_capture():
        if state["captured"]:
            return
        state["captured"] = True
        set_mouse_capture(True)
        btn.setText(captured_text)
        state["esc_was_down"] = is_key_pressed_globally(VK_ESCAPE)
        esc_timer.start()
        if "func" in data and callable(data["func"]):
            data["func"](True)

    def exit_capture():
        if not state["captured"]:
            return
        state["captured"] = False
        esc_timer.stop()
        set_mouse_capture(False)
        btn.setText(base_text)
        if "func" in data and callable(data["func"]):
            data["func"](False)

    def on_clicked():
        if not state["captured"]:
            enter_capture()

    btn.clicked.connect(on_clicked)

    btn.destroyed.connect(lambda: exit_capture() if state["captured"] else None)

    attach_data_tooltip(data, btn)

    group_layout.addWidget(btn)
    return group_widget

def label(data=None):
    #custom labe:
    #text/alignment/tooltip

    if data is None:
        data = {"text": "label", "group": "label"}

    #"group" is for themes and visuals, for consistency avoid changing, only if doing something special
    cg = data.get("group", "label")
    group_widget = QWidget()
    group_layout = QHBoxLayout(group_widget)

    lbl = QLabel(data.get("text", ""))
    lbl.setAlignment(data.get("alignment", Qt.AlignmentFlag.AlignCenter))
    lbl.setProperty("group", cg)

    lbl.setOpenExternalLinks(True)
    lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)

    palette = lbl.palette()
    palette.setColor(QPalette.ColorRole.WindowText, QColor("black"))
    lbl.setPalette(palette)

    attach_data_tooltip(data, lbl)

    group_layout.addWidget(lbl)
    return group_widget

def spinbox(data=None):
    #custom spinbox:
    #text/default/min/max/steps/enabled/func: lambda value: /tooltip

    if data is None:
        data = {"text": "spinbox", "min": 0, "max": 100, "default": 0, "group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    label_data = {**without_tooltip(data), "group": "label"}
    lbl = label(label_data)
    group_layout.addWidget(lbl)

    sb = QSpinBox()
    sb.setRange(data.get("min", 0), data.get("max", 100))
    sb.setValue(data.get("default", data.get("value", 0)))
    sb.setSingleStep(data.get("steps", data.get("step", 1)))
    sb.setEnabled(data.get("enabled", True))
    sb.setProperty("group", cg)

    if "func" in data and callable(data["func"]):
        callback = data["func"]
        sig = inspect.signature(callback)
        params = sig.parameters

        if len(params) == 0:
            sb.valueChanged.connect(lambda val: callback())
        else:
            sb.valueChanged.connect(lambda val: callback(val))

    attach_data_tooltip(data, group_widget)

    group_layout.addWidget(sb)
    return group_widget


def doublespinbox(data=None):
    #custom doublespinbox same as spinbox for supports floats:
    #text/default/min/max/steps/enabled/decimals/func: lambda value: /tooltip
    if data is None:
        data = {"text": "doublespinbox", "min": 0.0, "max": 100.0, "default": 0.0, "group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    label_data = {**without_tooltip(data), "group": "label"}
    lbl = label(label_data)
    group_layout.addWidget(lbl)

    sb = QDoubleSpinBox()
    sb.setRange(data.get("min", 0.0), data.get("max", 100.0))
    sb.setValue(data.get("default", data.get("value", 0.0)))
    sb.setSingleStep(data.get("steps", data.get("step", 1.0)))
    sb.setDecimals(data.get("decimals", 3))
    sb.setEnabled(data.get("enabled", True))
    sb.setProperty("group", cg)

    if "func" in data and callable(data["func"]):
        callback = data["func"]
        sig = inspect.signature(callback)
        params = sig.parameters

        if len(params) == 0:
            sb.valueChanged.connect(lambda val: callback())
        else:
            sb.valueChanged.connect(lambda val: callback(val))

    attach_data_tooltip(data, group_widget)

    group_layout.addWidget(sb)
    return group_widget

def checkbox(data=None):
    #custom checkbox:
    #text/enabled/default/func: lambda value: /tooltip
    if data is None:
        data = {"text": "checkbox", "group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    label_data = {**without_tooltip(data), "group": "label"}
    lbl = label(label_data)
    group_layout.addWidget(lbl)

    cb = QCheckBox()
    cb.setChecked(data.get("default", data.get("checked", False)))
    cb.setEnabled(data.get("enabled", True))
    cb.setProperty("group", cg)

    if "func" in data and callable(data["func"]):
        callback = data["func"]
        sig = inspect.signature(callback)
        params = sig.parameters

        if len(params) == 0:
            cb.toggled.connect(lambda state: callback())
        else:
            cb.toggled.connect(lambda state: callback(state))

    attach_data_tooltip(data, group_widget)

    group_layout.addWidget(cb)
    return group_widget

def lineedit(data=None):
    #custom lineedit:
    #text/enabled/default/placeholder/func: lambda value: /tooltip
    if data is None:
        data = {"text": "lineedit", "default": "", "group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    label_data = {**without_tooltip(data), "group": "label"}
    lbl = label(label_data)
    group_layout.addWidget(lbl)

    le = QLineEdit()
    le.setText(data.get("default", ""))
    le.setEnabled(data.get("enabled", True))
    le.setProperty("group", cg)

    if "placeholder" in data:
        le.setPlaceholderText(data["placeholder"])

    if "func" in data and callable(data["func"]):
        callback = data["func"]
        
        sig = inspect.signature(callback)
        params = sig.parameters
        
        if len(params) == 0:
            le.textChanged.connect(lambda value: callback())
        else:
            le.textChanged.connect(lambda value: callback(value))

    attach_data_tooltip(data, group_widget)

    group_layout.addWidget(le)
    return group_widget


def combobox(data=None):
    if data is None:
        data = {"text": "combobox", "group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    label_data = {**without_tooltip(data), "group": "label"}
    lbl = label(label_data)
    group_layout.addWidget(lbl)

    combo = QComboBox()
    combo.addItems(data.get("items", []))
    combo.setCurrentText(data.get("default", ""))
    combo.setProperty("group", cg)

    #runs on selected
    if "index change" in data:
        combo.currentIndexChanged.connect(lambda: data["index change"]())

    #runs when opened
    if "pre show" in data:
        def wrapped_popup():
            data["pre show"](combo)
            QComboBox.showPopup(combo)
        combo.showPopup = wrapped_popup

    attach_data_tooltip(data, group_widget)

    group_layout.addWidget(combo)
    return group_widget

def modes(device="hmd", data=None):
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")

    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    stack_widget = QWidget()
    stack_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    stack_layout = QVBoxLayout(stack_widget)
    stack_layout.setContentsMargins(0, 0, 0, 0)

    both_container = QWidget()
    both_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    both_layout = QVBoxLayout(both_container)
    both_layout.setContentsMargins(0, 0, 0, 0)

    active_module_by_slot = {"pos": None, "rot": None}

    def refresh_both():
        clear_layout(both_layout)

        seen_ids = set()
        for module in active_module_by_slot.values():
            if module is None or not hasattr(module, "both_mode"):
                continue
            if id(module) in seen_ids:
                continue
            seen_ids.add(id(module))
            both_layout.addWidget(group({
                "text": getattr(module, "title", module.__name__),
                "box": "v",
                "arr": [module.both_mode()]
            }))

    def on_pos_module_change(module):
        active_module_by_slot["pos"] = module
        refresh_both()

    def on_rot_module_change(module):
        active_module_by_slot["rot"] = module
        refresh_both()

    stack_layout.addWidget(modes_sub(device, "pos", data, on_module_change=on_pos_module_change))
    stack_layout.addWidget(modes_sub(device, "rot", data, on_module_change=on_rot_module_change))

    group_layout.addWidget(stack_widget)
    group_layout.addWidget(both_container)

    return group_widget


def modes_sub(device, type_name, data=None, on_module_change=None):
    print(f"modes_sub: {device} : {type_name} : {data} : {on_module_change}")
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    settings = _get_cached_settings()
    all_modules_by_title = discover_modes()

    modules_by_title = {
        title: module
        for title, module in all_modules_by_title.items()
        if device_matches(device, getattr(module, f"{type_name}_devices", []))
    }
    mode_titles = list(modules_by_title.keys())

    current_value = settings.get(f"{device}{type_name} mode", "")
    if not current_value or current_value not in modules_by_title:
        if "copy" in modules_by_title:
            current_value = "copy"
            update_setting(f"{device}{type_name} mode", "copy")
        elif mode_titles:
            current_value = mode_titles[0]
            update_setting(f"{device}{type_name} mode", current_value)

    content_area = QWidget()
    content_layout = QVBoxLayout(content_area)

    def refresh_content(selected_title):
        print(f"modes_sub_refresh : {selected_title}")
        clear_layout(content_layout)
        module = modules_by_title.get(selected_title)

        if callable(on_module_change):
            on_module_change(module)

        if module is None:
            return

        module.device = device
        module.mode = type_name

        widget = None
        if type_name == "pos" and hasattr(module, "pos_mode"):
            widget = module.pos_mode()
        elif type_name == "rot" and hasattr(module, "rot_mode"):
            widget = module.rot_mode()

        if widget is not None:
            content_layout.addWidget(group({
                "text": selected_title,
                "box": "v",
                "arr": [widget]
            }))

    def on_index_change():
        selected = combo.findChildren(QComboBox)[0].currentText()
        update_setting(f"{device}{type_name} mode", selected)
        refresh_content(selected)

    combo = combobox({
        "text": f"{device} {'position' if type_name == 'pos' else 'rotation'} module",
        "default": current_value,
        "items": mode_titles,
        "index change": on_index_change,
        "group": cg,
    })

    group_layout.addWidget(combo)
    group_layout.addWidget(content_area)

    refresh_content(current_value)
    return group_widget

def theme_selector(data=None):
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")
    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)

    settings = _get_cached_settings()
    themes_by_title = discover_themes()
    theme_titles = list(themes_by_title.keys())

    current_value = settings.get("theme", "default")
    if current_value not in themes_by_title and theme_titles:
        current_value = theme_titles[0]

    def on_index_change():
        selected = combo.findChildren(QComboBox)[0].currentText()
        update_setting("theme", selected)
        apply_theme(themes_by_title.get(selected))

    combo = combobox({
        "text": "theme",
        "default": current_value,
        "items": theme_titles,
        "index change": on_index_change,
        "group": cg,
    })

    group_layout.addWidget(combo)

    apply_theme(themes_by_title.get(current_value))
    return group_widget


def theme_info(data=None):
    if data is None:
        data = {}

    cg = data.get("group", "group")
    icon_size = data.get("icon_size", (128, 128))
    spacing = data.get("spacing", 16)

    def make_label():
        lbl = QLabel()
        lbl.setWordWrap(True)
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        lbl.setProperty("group", "label")
        return lbl

    title_lbl = make_label()
    author_lbl = make_label()
    desc_lbl = make_label()

    text_widget = QWidget()
    text_layout = QVBoxLayout(text_widget)
    text_layout.setContentsMargins(0, 0, 0, 0)
    text_layout.setSpacing(spacing)
    text_layout.addStretch(1)
    text_layout.addWidget(title_lbl)
    text_layout.addWidget(author_lbl)
    text_layout.addWidget(desc_lbl)
    text_layout.addStretch(1)

    icon_holder = QWidget()
    icon_layout = QHBoxLayout(icon_holder)
    icon_layout.setContentsMargins(0, 0, 0, 0)

    def update(theme_data):
        if not theme_data:
            return

        title_lbl.setText(f"TITLE:\n{theme_data.get('title', 'untitled')}")
        author_lbl.setText(f"AUTHOR:\n{theme_data.get('author', 'unknown')}")
        desc_lbl.setText(f"DESCRIPTION:\n{theme_data.get('description', ';P')}")

        clear_layout(icon_layout)

        icon_path = find_theme_file(theme_data, "icon")
        if icon_path:
            filtering = str(theme_data.get("icon filtering", theme_data.get("background filtering", "linear"))).strip().lower()
            icon_layout.addWidget(image({
                "path": icon_path,
                "size": icon_size,
                "filtering": "nearest" if filtering in ("near", "nearest") else "linear",
                "group": "label",
            }))

    info_box = group({
        "text": data.get("text", "info"),
        "box": "h",
        "group": cg,
        "arr": [text_widget, icon_holder],
    })

    register_theme_listener(update)
    info_box.destroyed.connect(lambda *_: unregister_theme_listener(update))

    current = get_current_theme()
    if current:
        update(current)

    return info_box


def multitype(data=None):
    if data is None:
        data = {"arr": [], "box": "h", "group": "widget"}

    cg = data.get("group", "widget")
    box_type = data.get("box", "h")
    items = data.get("arr", [])

    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    if box_type == "h":
        group_layout = QHBoxLayout(group_widget)
    else:
        group_layout = QVBoxLayout(group_widget)

    group_layout.setContentsMargins(0, 0, 0, 0)

    type_map = {
        "label": label,
        "button": button,
        "checkbox": checkbox,
        "spinbox": spinbox,
        "doublespinbox": doublespinbox,
        "image": image,
        "combobox": combobox,
        "lineedit": lineedit,
        "hook": hook,
    }

    for item in items:
        if isinstance(item, QWidget):
            group_layout.addWidget(item)
        elif isinstance(item, dict):
            item_type = item.get("type", "").lower()
            if item_type in type_map:
                if "group" not in item:
                    item["group"] = cg
                group_layout.addWidget(type_map[item_type](item))

    attach_data_tooltip(data, group_widget)

    group_widget.setProperty("group", cg)
    return group_widget

_hook_block_counter = 0

# order matches the driver (PacketSkeletal / skeletaloverride.cpp), keys are "<finger> curl override" / "<finger> splay override"
FINGER_NAMES = ["thumb", "index", "middle", "ring", "pinky"]
SKELETAL_SOURCES = ["pass", "cl", "cr"]

INPUT_CONTROLS = [
    ("trigger",  ["click", "touch", "value"],                  "trigger"),
    ("grip",     ["click", "touch", "value", "force"],         "grip"),
    ("joystick", ["click", "touch", "x", "y"],                 "joystick"),
    ("trackpad", ["click", "touch", "x", "y", "force"],        "trackpad"),
    ("a",        ["click", "touch"],                           "a  (Touch: A / X)"),
    ("b",        ["click", "touch"],                           "b  (Touch: B / Y)"),
    ("y_up",     ["click", "touch"],                           "y_up  (Frame: dpad up / Y)"),
    ("a_down",   ["click", "touch"],                           "a_down  (Frame: dpad down / A)"),
    ("x_left",   ["click", "touch"],                           "x_left  (Frame: dpad left / X)"),
    ("b_right",  ["click", "touch"],                           "b_right  (Frame: dpad right / B)"),
    ("select",   ["click", "touch"],                           "select  (menu / view)"),
    ("bumper",   ["click", "touch"],                           "bumper"),
    ("system",   ["click", "touch"],                           "system"),
]

def input_override_key(control, channel):
    return f"input {control} {channel} override"

def input_override_keys():
    return [input_override_key(c, ch) for c, channels, _ in INPUT_CONTROLS for ch in channels]


def hook(data=None):
    if data is None:
        data = {"entry": {}, "group": "widget"}

    cg = data.get("group", "widget")
    entry = data.get("entry", {})
    on_change = data.get("on_change")
    on_delete = data.get("on_delete")

    NONE_LABEL = "pass"

    row_widget = QWidget()
    row_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    row_layout = QHBoxLayout(row_widget)

    def _notify_change():
        if callable(on_change):
            on_change()

    def _live_serials():
        return list(svr.get_trackers_dict())

    def _serial_items_preserving(saved):
        live = _live_serials()
        if saved and saved not in live:
            return [saved] + live
        return live

    serial_widget = combobox({
        "text": "serial",
        "default": entry.get("serial", ""),
        "items": _serial_items_preserving(entry.get("serial", "")),
        "group": cg,
        "index change": lambda: (
            entry.update({"serial": serial_widget.findChild(QComboBox).currentText()}),
            _notify_change(),
        ),
        "pre show": lambda cb: (
            saved := entry.get("serial", ""),
            val := cb.currentText(),
            cb.clear(),
            cb.addItems(_serial_items_preserving(saved)),
            cb.setCurrentText(val),
            None
        )[-1],
    })
    row_layout.addWidget(serial_widget)

    disable_widget = checkbox({
        "text": "disable",
        "default": bool(entry.get("disable", False)),
        "group": cg,
        "func": lambda: (
            entry.update({"disable": disable_widget.findChild(QCheckBox).isChecked()}),
            _notify_change(),
        ),
    })
    row_layout.addWidget(disable_widget)

    model_visible_widget = checkbox({
        "text": "model visible",
        "default": bool(entry.get("model visible", True)),
        "group": cg,
        "func": lambda: (
            entry.update({"model visible": model_visible_widget.findChild(QCheckBox).isChecked()}),
            _notify_change(),
        ),
    })
    row_layout.addWidget(model_visible_widget)

    def _override_items_preserving(saved_display):
        live = _live_serials()
        if saved_display != NONE_LABEL and saved_display not in live:
            return [NONE_LABEL, saved_display] + live
        return [NONE_LABEL] + live

    def _override_saved_display():
        raw = entry.get("override tracking serial", "")
        return raw if raw else NONE_LABEL

    override_serial_widget = combobox({
        "text": "override tracking serial",
        "default": _override_saved_display(),
        "items": _override_items_preserving(_override_saved_display()),
        "group": cg,
        "index change": lambda: (
            entry.update({
                "override tracking serial": (
                    "" if override_serial_widget.findChild(QComboBox).currentText() == NONE_LABEL
                    else override_serial_widget.findChild(QComboBox).currentText()
                )
            }),
            _notify_change(),
        ),
        "pre show": lambda cb: (
            saved := _override_saved_display(),
            val := cb.currentText(),
            cb.clear(),
            cb.addItems(_override_items_preserving(saved)),
            cb.setCurrentText(val),
            None
        )[-1],
    })
    row_layout.addWidget(override_serial_widget)

    role_widget = combobox({
        "text": "override role",
        "items": ["pass", "left", "right", "optout"],
        "default": entry.get("override role", "pass") or "pass",
        "group": cg,
        "tooltip": "'pass' leaves the device's controller role hint alone. "
                   "'left'/'right' assigns that hand; 'optout' keeps the "
                   "device tracking without claiming either hand -- handy "
                   "when you have more than two controllers active.",
        "index change": lambda: (
            entry.update({"override role": role_widget.findChild(QComboBox).currentText()}),
            _notify_change(),
        ),
    })
    row_layout.addWidget(role_widget)

    delete_widget = button({
        "text": "delete",
        "group": cg,
        "func": lambda: on_delete() if callable(on_delete) else None,
    })
    row_layout.addWidget(delete_widget)

    row_widget.setProperty("group", cg)
    row_widget._entry = entry

    def _override_checkbox(text, key, tooltip):
        w = checkbox({
            "text": text,
            "default": bool(entry.get(key, False)),
            "group": cg,
            "tooltip": tooltip,
            "func": lambda: (
                entry.update({key: w.findChild(QCheckBox).isChecked()}),
                _notify_change(),
            ),
        })
        return w

    def _source_combobox(key, text, tooltip, rows):
        def _sync_rows():
            enabled = bool(entry.get(key, ""))
            for r in rows:
                r.setEnabled(enabled)

        def _saved():
            raw = entry.get(key, "")
            return raw if raw in SKELETAL_SOURCES else NONE_LABEL

        w = combobox({
            "text": text,
            "items": SKELETAL_SOURCES,
            "default": _saved(),
            "group": cg,
            "tooltip": tooltip,
            "index change": lambda: (
                entry.update({
                    key: "" if w.findChild(QComboBox).currentText() == NONE_LABEL
                    else w.findChild(QComboBox).currentText()
                }),
                _sync_rows(),
                _notify_change(),
            ),
        })
        _sync_rows()
        return w

    finger_rows = []
    for finger in FINGER_NAMES:
        finger_rows.append(multitype({
            "box": "h",
            "group": cg,
            "arr": [
                label({"text": finger}),
                _override_checkbox("curl", f"{finger} curl override",
                                   f"take {finger} curl from the source hand, "
                                   "a half that is not ticked stays neutral on a ticked finger"),
                _override_checkbox("splay", f"{finger} splay override",
                                   f"take {finger} splay from the source hand, "
                                   "a half that is not ticked stays neutral on a ticked finger"),
            ],
        }))

    skeletal_source_widget = _source_combobox(
        "skeletal override", "skeletal override",
        "'pass' leaves the device's hand skeleton alone. 'cl'/'cr' use the skeletal data sent for the "
        "left/right GlassVR controller (same pipe/UDP as the controller itself, that controller does NOT "
        "have to be enabled). Only the fingers ticked below are replaced, everything else keeps coming "
        "from the device's own driver.",
        finger_rows)

    skeletal_group = group({
        "text": "skeletal overrides",
        "box": "v",
        "arr": [skeletal_source_widget] + finger_rows,
    })

    ring_pinky_grip_checkbox = checkbox({
        "text": "ring and pinky affect grip",
        "default": bool(entry.get("ring and pinky affect grip", False)),
        "group": cg,
        "tooltip": "If enabled, the grip value will be the maximum of the device's own grip, ring curl, and pinky curl, "
                   "measured from the final hand skeleton SteamVR receives (after skeletal overrides). "
                   "Grip touch activates if a finger curl > 0.05, grip click if > 0.95. Never lowers the original grip. "
                   "Works without an input override source.",
        "func": lambda: (
            entry.update({"ring and pinky affect grip": ring_pinky_grip_checkbox.findChild(QCheckBox).isChecked()}),
            _notify_change(),
        ),
    })

    input_rows = []
    for control, channels, text in INPUT_CONTROLS:
        input_rows.append(multitype({
            "box": "h",
            "group": cg,
            "arr": [label({"text": text})] + [
                _override_checkbox(ch, input_override_key(control, ch),
                                   f"take {control} {ch} from the source hand. only applied when the device "
                                   "really has this input and the source controller type has an equal one")
                for ch in channels
            ],
        }))

    input_source_widget = _source_combobox(
        "input override", "input override",
        "'pass' leaves the device's inputs alone. 'cl'/'cr' use the input data sent for the left/right "
        "GlassVR controller (its controller does NOT have to be enabled), in the format of the global "
        "controller type. The controllers do not have to match: a channel is only replaced when both the "
        "device and the source have it (index a -> touch a, or x on a left touch; vive trackpad -> index "
        "trackpad). Nothing is ever added to the device, anything without a match is left alone.",
        input_rows)

    input_group = group({
        "text": "input overrides",
        "box": "v",
        "arr": [input_source_widget] + input_rows,
    })

    row_g = group({
        "text": " ",
        "box": "v",
        "group": "block",
        "arr": [
            row_widget,
            skeletal_group,
            ring_pinky_grip_checkbox,
            input_group,
        ]
    })
    
    global _hook_block_counter
    block_index = data.get("index")
    if block_index is None:
        block_index = _hook_block_counter
        _hook_block_counter += 1
    style_block(row_g, block_index)

    return row_g

offsets_ui_dict = {}

def offsets(device):
    settings = _get_cached_settings()

    world = multitype({"box": "h", "arr": [
        {
            "type": "doublespinbox", "text": "X",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset world x", 0.0),
            "func": lambda: update_setting(f"{device} offset world x", world.findChildren(QDoubleSpinBox)[0].value())
        },
        {
            "type": "doublespinbox", "text": "Y",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset world y", 0.0),
            "func": lambda: update_setting(f"{device} offset world y", world.findChildren(QDoubleSpinBox)[1].value())
        },
        {
            "type": "doublespinbox", "text": "Z",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset world z", 0.0),
            "func": lambda: update_setting(f"{device} offset world z", world.findChildren(QDoubleSpinBox)[2].value())
        },
        {
            "type": "doublespinbox", "text": "Yaw",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset world yaw", 0.0),
            "func": lambda: update_setting(f"{device} offset world yaw", world.findChildren(QDoubleSpinBox)[3].value())
        },
        {
            "type": "doublespinbox", "text": "Pitch",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset world pitch", 0.0),
            "func": lambda: update_setting(f"{device} offset world pitch", world.findChildren(QDoubleSpinBox)[4].value())
        },
        {
            "type": "doublespinbox", "text": "Roll",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset world roll", 0.0),
            "func": lambda: update_setting(f"{device} offset world roll", world.findChildren(QDoubleSpinBox)[5].value())
        }
    ]})

    world_keys = ["x", "y", "z", "yaw", "pitch", "roll"]
    for sb, k in zip(world.findChildren(QDoubleSpinBox), world_keys):
        sb._setting_key = f"{device} offset world {k}"

    local = multitype({"box": "h", "arr": [
        {
            "type": "doublespinbox", "text": "X",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset local x", 0.0),
            "func": lambda: update_setting(f"{device} offset local x", local.findChildren(QDoubleSpinBox)[0].value())
        },
        {
            "type": "doublespinbox", "text": "Y",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset local y", 0.0),
            "func": lambda: update_setting(f"{device} offset local y", local.findChildren(QDoubleSpinBox)[1].value())
        },
        {
            "type": "doublespinbox", "text": "Z",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset local z", 0.0),
            "func": lambda: update_setting(f"{device} offset local z", local.findChildren(QDoubleSpinBox)[2].value())
        },
        {
            "type": "doublespinbox", "text": "Yaw",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset local yaw", 0.0),
            "func": lambda: update_setting(f"{device} offset local yaw", local.findChildren(QDoubleSpinBox)[3].value())
        },
        {
            "type": "doublespinbox", "text": "Pitch",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset local pitch", 0.0),
            "func": lambda: update_setting(f"{device} offset local pitch", local.findChildren(QDoubleSpinBox)[4].value())
        },
        {
            "type": "doublespinbox", "text": "Roll",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} offset local roll", 0.0),
            "func": lambda: update_setting(f"{device} offset local roll", local.findChildren(QDoubleSpinBox)[5].value())
        }
    ]})

    for sb, k in zip(local.findChildren(QDoubleSpinBox), world_keys):
        sb._setting_key = f"{device} offset local {k}"

    reset_method = combobox({
        "text": "Reset Source",
        "default": settings.get(f"{device} playspace reset method", "Headset"),
        "items": ["Headset", "Fixed Position"],
        "index change": lambda: update_setting(
            f"{device} playspace reset method",
            reset_method.findChildren(QComboBox)[0].currentText()
        )
    })
    reset_method.findChildren(QComboBox)[0]._setting_key = f"{device} playspace reset method"

    playspace = multitype({"box": "h", "arr": [
        {
            "type": "doublespinbox", "text": "X",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} playspace x", 0.0),
            "func": lambda: update_setting(f"{device} playspace x", playspace.findChildren(QDoubleSpinBox)[0].value())
        },
        {
            "type": "doublespinbox", "text": "Y",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} playspace y", 0.0),
            "func": lambda: update_setting(f"{device} playspace y", playspace.findChildren(QDoubleSpinBox)[1].value())
        },
        {
            "type": "doublespinbox", "text": "Z",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} playspace z", 0.0),
            "func": lambda: update_setting(f"{device} playspace z", playspace.findChildren(QDoubleSpinBox)[2].value())
        },
        {
            "type": "doublespinbox", "text": "Yaw",
            "min": -999999999, "max": 999999999, "steps": 0.01,
            "default": settings.get(f"{device} playspace yaw", 0.0),
            "func": lambda: update_setting(f"{device} playspace yaw", playspace.findChildren(QDoubleSpinBox)[3].value())
        }
    ]})

    ps_keys = ["x", "y", "z", "yaw"]
    for sb, k in zip(playspace.findChildren(QDoubleSpinBox), ps_keys):
        sb._setting_key = f"{device} playspace {k}"

    playspace_widget = QWidget()
    playspace_layout = QHBoxLayout(playspace_widget)
    playspace_layout.setContentsMargins(0, 0, 0, 0)

    playspace_layout.addWidget(
        bindable({
            "prefix": device,
            "mapping": "reset playspace",
#            "func": lambda: ps.reset_playspace(device)
        })
    )

    playspace_layout.addWidget(reset_method)
    playspace_layout.addWidget(playspace)

    match device:
        case "hmd":
            group_name = "Offsets"
            hover = "Reset Method should be set to 'Fixed Position' here, increment y and click reset until your floor level feels correct"
        case "cr":
            group_name = "Offsets(Right)"
            hover = "Reset Method should be set to 'Headset' here, to reset move your controller(target) above or below your headset so that its x and z are aligned with your headset(source) change y to adjust how high or low the reset point (avoid changing x z)"
        case "cl":
            group_name = "Offsets(Left)"
            hover = "Reset Method should be set to 'Headset' here, to reset move your controller(target) above or below your headset so that its x and z are aligned with your headset(source) change y to adjust how high or low the reset point (avoid changing x z)"
        case _:
            group_name = "Offsets"
            hover = "Reset Method should be set to 'Headset' here, to reset move your tracker(target) above or below your headset so that its x and z are aligned with your headset(source) change y to adjust how high or low the reset point (avoid changing x z)"

    world_group = group({
        "text": "World",
        "box": "h",
        "arr": [world],
        "tooltip": "this moves a device world position and rotation"
    })

    local_group = group({
        "text": "Local",
        "box": "h",
        "arr": [local],
        "tooltip": "imagin that your source position or rotation is the parent and your emulated device is the child connected to them, if the parent changes its rotation the child will change both its position and rotation"
    })

    playspace_group = group({
        "text": "Play Space",
        "box": "h",
        "arr": [playspace_widget],
        "tooltip": hover
    })

    final_widget = group({
        "text": group_name,
        "box": "v",
        "arr": [world_group, local_group, playspace_group]
    })

    offsets_ui_dict[device] = {
        "world": world_group,
        "local": local_group,
        "playspace": playspace_group
    }

    return final_widget

_SDL_BIND_TAIL = re.compile(r"(btn_\d+|hat_\d+_\d+|axis_\d+_-?\d+(?:\.\d+)?)$")

def bind_display_text(bind):
    if isinstance(bind, str) and bind.startswith("SDL_"):
        m = _SDL_BIND_TAIL.search(bind)
        if m:
            return m.group(1)
        parts = bind.split("_", 2)
        if len(parts) == 3:
            return parts[2]
    return bind

class SingleBindButton(QPushButton):
    def __init__(self, mapping_name, current_bind, callback, parent=None):
        super().__init__("", parent)
        self.mapping_name = mapping_name
        self.current_bind = current_bind
        self.callback = callback
        self.is_binding = False

        self.refresh_display()
        self.clicked.connect(self.start_binding)

    def refresh_display(self):
        self.setText(f"{self.mapping_name}: {bind_display_text(self.current_bind)}")
        full = self.current_bind if isinstance(self.current_bind, str) and self.current_bind.startswith("SDL_") else ""
        self.setToolTip(full)

    def start_binding(self):
        global current_binding_btn

        if current_binding_btn and current_binding_btn != self:
            current_binding_btn.cancel_binding()

        current_binding_btn = self
        self.is_binding = True
        self.setText("Press something (ESC to unbind)")
        self.setFocus()

    def cancel_binding(self):
        self.is_binding = False
        self.refresh_display()

    def finish_binding(self, input_name):
        global current_binding_btn
        self.is_binding = False
        current_binding_btn = None
        self.current_bind = input_name
        self.refresh_display()

        self.callback()

    def keyPressEvent(self, event):
        if self.is_binding:
            if event.key() == Qt.Key.Key_Escape:
                self.finish_binding("[Unbound]")
            else:
                key_name = QKeySequence(event.key()).toString()
                self.finish_binding(f"Key_{key_name}")
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self.is_binding:
            btn_map = {
                Qt.MouseButton.LeftButton: "Left",
                Qt.MouseButton.RightButton: "Right",
                Qt.MouseButton.MiddleButton: "Middle",
                Qt.MouseButton.XButton1: "M4",
                Qt.MouseButton.XButton2: "M5",
                Qt.MouseButton.BackButton: "Back",
                Qt.MouseButton.ForwardButton: "Forward",
                Qt.MouseButton.TaskButton: "Task"
            }

            button_id = event.button()
            button_name = btn_map.get(button_id, f"Extra_{button_id.value}")
            self.finish_binding(f"Mouse_{button_name}")
        else:
            super().mousePressEvent(event)

    def wheelEvent(self, event):
        if self.is_binding:
            delta = event.angleDelta().y()
            if delta > 0:
                self.finish_binding("Mouse_WheelUp")
            elif delta < 0:
                self.finish_binding("Mouse_WheelDown")
            event.accept()
        else:
            super().wheelEvent(event)

def bindable(data=None):
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")
    prefix = data.get("prefix", "")
    mapping_name = data.get("mapping", "")
    trigger_func = data.get("func")
    setting_key = f"{prefix}_{mapping_name}"

    group_widget = QWidget()
    main_layout = QHBoxLayout(group_widget)

    checkbox = QCheckBox("Invert")
    checkbox.setProperty("group", cg)

    buttons_layout = QHBoxLayout()
    main_layout.addLayout(buttons_layout)
    main_layout.addWidget(checkbox)

    button_widgets = []
    
    state = {"was_active": False}

    def sync_state():
        bind_data = _get_cached_settings().get(setting_key, {})
        state["was_active"] = eval_binding(bind_data) > 0.5

    poll_timer = QTimer(group_widget)
    poll_timer.setInterval(16)

    def check_binding_state():
        if not callable(trigger_func):
            return

        current_settings = _get_cached_settings()
        bind_data = current_settings.get(setting_key, {})

        val = eval_binding(bind_data)
        is_active = val > 0.5

        if is_active and not state["was_active"]:
            trigger_func()

        state["was_active"] = is_active

    poll_timer.timeout.connect(check_binding_state)
    poll_timer.start()

    def render_buttons(binds):
        while button_widgets:
            btn = button_widgets.pop()
            buttons_layout.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()

        display_list = binds + ["[Unbound]"]

        for bind_value in display_list:
            btn = SingleBindButton(mapping_name, bind_value, on_button_changed)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("group", cg)

            btn.style().unpolish(btn)
            btn.style().polish(btn)

            buttons_layout.addWidget(btn)
            button_widgets.append(btn)
            btn.show()

    def save_settings():
        active_binds = [btn.current_bind for btn in button_widgets if btn.current_bind != "[Unbound]"]
        new_data = {
            "buttons": active_binds,
            "invert": checkbox.isChecked()
        }

        update_nested(setting_key, new_data)
        sync_state()
        render_buttons(active_binds)

    def on_button_changed():
        QTimer.singleShot(10, save_settings)

    def load_settings():
        current_settings = _get_cached_settings()
        bind_data = current_settings.get(setting_key, {})

        if not isinstance(bind_data, dict):
            bind_data = {}

        is_inverted = bind_data.get("invert", False)
        checkbox.blockSignals(True)
        checkbox.setChecked(is_inverted)
        checkbox.blockSignals(False)

        saved_buttons = bind_data.get("buttons", [])
        active_binds = [b for b in saved_buttons if b != "[Unbound]"]

        render_buttons(active_binds)
        sync_state()

    checkbox.stateChanged.connect(save_settings)

    load_settings()

    group_widget.setProperty("group", cg)

    return group_widget

def binding_group(mapping, prefix):
    group_widget = QWidget()
    group_layout = QVBoxLayout(group_widget)

    for n in mapping:
        group_layout.addWidget(bindable({"prefix": prefix, "mapping": n}))

    return group_widget

def comm_sub(device, type_name, data=None, on_module_change=None):
    print(f"comm_sub: {device} : {type_name} : {data} : {on_module_change}")
    if data is None:
        data = {"group": "widget"}

    cg = data.get("group", "widget")

    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QHBoxLayout(group_widget)
    group_layout.setContentsMargins(0, 0, 0, 0)

    settings = _get_cached_settings()
    all_modules_by_title = discover_modes()

    modules_by_title = {
        title: module
        for title, module in all_modules_by_title.items()
        if device_matches(device, getattr(module, f"{type_name}_devices", []))
    }
    mode_titles = list(modules_by_title.keys())

    current_value = settings.get(f"{device}{type_name} mode", "app (named pipe)")
    if current_value not in mode_titles:
        current_value = mode_titles[0]

    content_area = QWidget()
    content_layout = QVBoxLayout(content_area)
    content_layout.setContentsMargins(0, 0, 0, 0)

    def refresh_content(selected_title):
        print(f"comm_sub_refresh : {selected_title}")
        clear_layout(content_layout)
        module = modules_by_title.get(selected_title)

        if module is not None:
            module.device = device
            module.mode = type_name

        if callable(on_module_change):
            on_module_change(module)

        if module is None:
            return

        hook_name = f"{type_name}_mode"
        if hasattr(module, hook_name):
            content_layout.addWidget(getattr(module, hook_name)())

    def on_index_change():
        combo_box = combo.findChild(QComboBox)
        if combo_box:
            selected = combo_box.currentText()
            update_setting(f"{device}{type_name} mode", selected)
            refresh_content(selected)

    combo = combobox({
        "text": f"{device} {type_name}",
        "default": current_value,
        "items": mode_titles,
        "index change": on_index_change,
        "group": cg,
    })

    group_layout.addWidget(combo)
    group_layout.addWidget(content_area)

    refresh_content(current_value)
    return group_widget

def comm(device, data=None):
    if data is None:
        data = {"group": "widget"}

    group_widget = QWidget()
    group_widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    group_layout = QVBoxLayout(group_widget)
    group_layout.setContentsMargins(0, 0, 0, 0)

    both_container = QWidget()
    both_container.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    both_layout = QVBoxLayout(both_container)
    both_layout.setContentsMargins(0, 0, 0, 0)

    active_module_by_slot = {"input": None, "skeletal": None}

    def refresh_both():
        clear_layout(both_layout)

        seen_ids = set()
        for module in active_module_by_slot.values():
            if module is None or not hasattr(module, "both_mode"):
                continue
            if id(module) in seen_ids:
                continue
            seen_ids.add(id(module))
            both_layout.addWidget(module.both_mode())

    def slot_listener(slot):
        def on_change(module):
            active_module_by_slot[slot] = module
            refresh_both()
        return on_change

    group_layout.addWidget(comm_sub(device, "input", data, on_module_change=slot_listener("input")))
    group_layout.addWidget(comm_sub(device, "skeletal", data, on_module_change=slot_listener("skeletal")))
    group_layout.addWidget(both_container)

    return group_widget

def update_all(root_widget=None):
    if root_widget is None:
        top_widgets = QApplication.topLevelWidgets()
        for w in top_widgets:
            update_all(w)
        return

    settings = _get_cached_settings()

    for child in root_widget.findChildren(QWidget):
        key = getattr(child, "_setting_key", None)
        if not key:
            continue

        if isinstance(child, QDoubleSpinBox):
            child.blockSignals(True)
            child.setValue(float(settings.get(key, child.value())))
            child.blockSignals(False)
        elif isinstance(child, QSpinBox):
            child.blockSignals(True)
            child.setValue(int(settings.get(key, child.value())))
            child.blockSignals(False)
        elif isinstance(child, QCheckBox):
            child.blockSignals(True)
            child.setChecked(bool(settings.get(key, child.isChecked())))
            child.blockSignals(False)
        elif isinstance(child, QLineEdit):
            child.blockSignals(True)
            child.setText(str(settings.get(key, child.text())))
            child.blockSignals(False)
        elif isinstance(child, QComboBox):
            child.blockSignals(True)
            child.setCurrentText(str(settings.get(key, child.currentText())))
            child.blockSignals(False)