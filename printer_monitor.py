"""
Bambu Lab Printer Monitor
Handles communication with Bambu Lab 3D printer over local network
"""

import copy
import json
import logging
from typing import Dict, Any, Optional, List
from datetime import datetime
import socket
import ipaddress
from concurrent.futures import ThreadPoolExecutor
import ssl
import threading
import uuid
import time

from paho.mqtt import client as mqtt_client

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class BambuPrinterMonitor:
    """Monitor and control Bambu Lab printer"""
    
    def __init__(self, host: str, access_code: str, serial: str = ''):
        """
        Initialize printer monitor
        
        Args:
            host: Printer IP address or hostname
            access_code: Printer access code
            serial: Printer serial number (optional)
        """
        self.host = host
        self.access_code = access_code
        self.serial = serial
        self.last_status = {}
        self.last_print = {}
        self.connection_status = False
        self.last_error = ""
        self.mqtt_port = 8883
        self.mqtt_client: Optional[mqtt_client.Client] = None
        self._status_lock = threading.Lock()
        self._connected_event = threading.Event()
        self._message_event = threading.Event()
        self._sequence_id = 0
        self._last_connect_attempt = 0.0
        self._reconnect_interval_sec = 8.0

    def _request_topic(self) -> str:
        return f"device/{self.serial}/request" if self.serial else ""

    def _report_topic(self) -> str:
        return f"device/{self.serial}/report" if self.serial else "device/+/report"

    def _next_sequence_id(self) -> str:
        self._sequence_id += 1
        return str(self._sequence_id)

    def _normalize_state(self, state: str) -> str:
        state_map = {
            "IDLE": "idle",
            "RUNNING": "printing",
            "PAUSE": "paused",
            "FAILED": "error",
            "FINISH": "idle",
            "PREPARE": "printing",
            "SLICING": "printing",
            "OFFLINE": "offline",
        }
        return state_map.get((state or "").upper(), (state or "unknown").lower())

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            self.connection_status = True
            self.last_error = ""
            client.subscribe(self._report_topic(), qos=0)
            self._connected_event.set()
            logger.info("MQTT connected: subscribed to %s", self._report_topic())
            return

        self.connection_status = False
        self.last_error = f"MQTT 连接失败，返回码: {reason_code}"
        logger.error(self.last_error)

    def _on_disconnect(self, client, userdata, reason_code, properties=None):
        self.connection_status = False
        if reason_code != 0:
            self.last_error = f"MQTT 已断开，返回码: {reason_code}"
            logger.warning(self.last_error)

    def _on_message(self, client, userdata, msg):
        try:
            payload = json.loads(msg.payload.decode("utf-8", errors="ignore"))
        except Exception:
            return

        topic_parts = msg.topic.split("/")
        if len(topic_parts) >= 3 and topic_parts[0] == "device":
            discovered_serial = topic_parts[1]
            if discovered_serial and not self.serial:
                self.serial = discovered_serial

        with self._status_lock:
            self.last_status = payload
            if isinstance(payload.get("print"), dict):
                self.last_print = payload.get("print", {})

        self._message_event.set()

    def _create_client(self) -> mqtt_client.Client:
        client_id = f"bambu-monitor-{uuid.uuid4().hex[:8]}"
        client = mqtt_client.Client(client_id=client_id, protocol=mqtt_client.MQTTv311)
        client.username_pw_set("bblp", self.access_code)
        client.tls_set(cert_reqs=ssl.CERT_NONE)
        client.tls_insecure_set(True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        return client

    def _is_port_open(self, port: int, timeout: float = 1.2) -> bool:
        """Check whether a TCP port is open on printer host."""
        try:
            with socket.create_connection((self.host, port), timeout=timeout):
                return True
        except Exception:
            return False

    def _can_retry_connect_now(self) -> bool:
        now = time.time()
        if now - self._last_connect_attempt >= self._reconnect_interval_sec:
            self._last_connect_attempt = now
            return True
        return False

    def _probe_mqtt_port_with_retry(self, retries: int = 3, timeout: float = 2.0) -> bool:
        for _ in range(retries):
            if self._is_port_open(self.mqtt_port, timeout=timeout):
                return True
            time.sleep(0.35)
        return False
        
    def disconnect(self):
        """Disconnect MQTT client cleanly."""
        if self.mqtt_client:
            try:
                self.mqtt_client.loop_stop()
                self.mqtt_client.disconnect()
            except Exception:
                pass
        self.connection_status = False
    
    def _publish(self, payload: Dict[str, Any], qos: int = 0) -> bool:
        if not self.mqtt_client or not self.connection_status:
            self.last_error = "MQTT 未连接"
            return False

        request_topic = self._request_topic()
        if not request_topic:
            self.last_error = "未设置打印机序列号，无法发送控制命令。"
            return False

        try:
            result = self.mqtt_client.publish(request_topic, json.dumps(payload), qos=qos)
            if result.rc != mqtt_client.MQTT_ERR_SUCCESS:
                self.last_error = f"MQTT 发布失败，错误码: {result.rc}"
                return False
            return True
        except Exception as e:
            self.last_error = f"MQTT 发布异常: {e}"
            return False

    def _request_pushall(self) -> bool:
        payload = {
            "pushing": {
                "sequence_id": self._next_sequence_id(),
                "command": "pushall",
            }
        }
        return self._publish(payload)

    def full_command_catalog(self) -> Dict[str, Dict[str, Any]]:
        """Full MQTT command catalog validated against public protocol references.

        Source basis:
        - OpenBambuAPI mqtt.md
        - greghesp/ha-bambulab pybambu/commands.py

        These templates are for white-box correctness checking and preview building.
        Runtime availability still depends on model/firmware.
        """
        return {
            # Status and query (high-confidence)
            "status.pushall": {
                "title": "完整状态快照",
                "module": "pushing",
                "command": "pushall",
                "risk": "low",
                "params": {"version": 1, "push_target": 1},
                "required_fields": {"version": int, "push_target": int},
            },
            "status.get_version": {
                "title": "版本信息",
                "module": "info",
                "command": "get_version",
                "risk": "low",
                "params": {},
                "required_fields": {},
            },
            "status.get_accessories": {
                "title": "附件信息",
                "module": "system",
                "command": "get_accessories",
                "risk": "low",
                "params": {"accessory_type": "none"},
                "required_fields": {"accessory_type": str},
            },
            "status.get_access_code": {
                "title": "读取访问码",
                "module": "system",
                "command": "get_access_code",
                "risk": "low",
                "params": {},
                "required_fields": {},
            },

            # Print control (high risk)
            "control.print_pause": {
                "title": "暂停打印",
                "module": "print",
                "command": "pause",
                "risk": "high",
                "params": {"param": ""},
                "required_fields": {"param": str},
            },
            "control.print_resume": {
                "title": "继续打印",
                "module": "print",
                "command": "resume",
                "risk": "high",
                "params": {"param": ""},
                "required_fields": {"param": str},
            },
            "control.print_stop": {
                "title": "停止打印",
                "module": "print",
                "command": "stop",
                "risk": "high",
                "params": {"param": ""},
                "required_fields": {"param": str},
            },
            "control.print_skip_objects": {
                "title": "跳过对象",
                "module": "print",
                "command": "skip_objects",
                "risk": "high",
                "params": {
                    "obj_list": [206],
                },
                "required_fields": {"obj_list": list},
            },
            "control.print_speed": {
                "title": "调整速度档位",
                "module": "print",
                "command": "print_speed",
                "risk": "medium",
                "params": {
                    "param": "2",
                },
                "required_fields": {"param": str},
            },

            # Generic print/file commands
            "control.nozzle_temp": {
                "title": "喷嘴温度",
                "module": "print",
                "command": "gcode_line",
                "risk": "medium",
                "params": {
                    "param": "M104 S200",
                },
                "required_fields": {"param": str},
            },
            "control.bed_temp": {
                "title": "热床温度",
                "module": "print",
                "command": "gcode_line",
                "risk": "medium",
                "params": {
                    "param": "M140 S60",
                },
                "required_fields": {"param": str},
            },
            "control.gcode_line": {
                "title": "发送 GCode",
                "module": "print",
                "command": "gcode_line",
                "risk": "medium",
                "params": {
                    "param": "M420",
                },
                "required_fields": {"param": str},
            },
            "control.gcode_file": {
                "title": "执行 GCode 文件",
                "module": "print",
                "command": "gcode_file",
                "risk": "high",
                "params": {
                    "param": "filename.gcode",
                },
                "required_fields": {"param": str},
            },
            "control.project_file": {
                "title": "打印项目文件",
                "module": "print",
                "command": "project_file",
                "risk": "high",
                "params": {
                    "param": "Metadata/plate_1.gcode",
                    "project_id": "0",
                    "profile_id": "0",
                    "task_id": "0",
                    "subtask_id": "0",
                    "subtask_name": "",
                    "url": "ftp:///cache/example.3mf",
                    "timelapse": True,
                    "bed_type": "auto",
                },
                "required_fields": {
                    "param": str,
                    "project_id": str,
                    "profile_id": str,
                    "task_id": str,
                    "subtask_id": str,
                    "subtask_name": str,
                    "url": str,
                },
            },
            "control.calibration": {
                "title": "校准",
                "module": "print",
                "command": "calibration",
                "risk": "high",
                "params": {"option": 0},
                "required_fields": {"option": int},
            },
            "control.unload_filament": {
                "title": "退料",
                "module": "print",
                "command": "unload_filament",
                "risk": "high",
                "params": {},
                "required_fields": {},
            },
            "control.print_option": {
                "title": "打印选项",
                "module": "print",
                "command": "print_option",
                "risk": "medium",
                "params": {"sound_enable": True},
                "required_fields": {"sound_enable": bool},
            },

            # Device and peripherals
            "control.light_on": {
                "title": "开灯",
                "module": "system",
                "command": "ledctrl",
                "risk": "low",
                "params": {
                    "led_node": "chamber_light",
                    "led_mode": "on",
                    "led_on_time": 500,
                    "led_off_time": 500,
                    "loop_times": 0,
                    "interval_time": 0,
                },
                "required_fields": {
                    "led_node": str,
                    "led_mode": str,
                    "led_on_time": int,
                    "led_off_time": int,
                    "loop_times": int,
                    "interval_time": int,
                },
            },
            "control.light_off": {
                "title": "关灯",
                "module": "system",
                "command": "ledctrl",
                "risk": "low",
                "params": {
                    "led_node": "chamber_light",
                    "led_mode": "off",
                    "led_on_time": 500,
                    "led_off_time": 500,
                    "loop_times": 0,
                    "interval_time": 0,
                },
                "required_fields": {
                    "led_node": str,
                    "led_mode": str,
                    "led_on_time": int,
                    "led_off_time": int,
                    "loop_times": int,
                    "interval_time": int,
                },
            },
            "control.camera_record_enable": {
                "title": "开启录像",
                "module": "camera",
                "command": "ipcam_record_set",
                "risk": "low",
                "params": {"control": "enable"},
                "required_fields": {"control": str},
            },
            "control.camera_record_disable": {
                "title": "停止录像",
                "module": "camera",
                "command": "ipcam_record_set",
                "risk": "low",
                "params": {"control": "disable"},
                "required_fields": {"control": str},
            },
            "control.camera_timelapse_enable": {
                "title": "开启延时摄影",
                "module": "camera",
                "command": "ipcam_timelapse",
                "risk": "low",
                "params": {"control": "enable"},
                "required_fields": {"control": str},
            },
            "control.camera_timelapse_disable": {
                "title": "关闭延时摄影",
                "module": "camera",
                "command": "ipcam_timelapse",
                "risk": "low",
                "params": {"control": "disable"},
                "required_fields": {"control": str},
            },
            "control.ams_change_filament": {
                "title": "AMS 换料",
                "module": "print",
                "command": "ams_change_filament",
                "risk": "high",
                "params": {
                    "target": 0,
                    "curr_temp": 0,
                    "tar_temp": 0,
                },
                "required_fields": {"target": int, "curr_temp": int, "tar_temp": int},
            },
            "control.ams_get_rfid": {
                "title": "AMS 读取 RFID",
                "module": "print",
                "command": "ams_get_rfid",
                "risk": "medium",
                "params": {
                    "ams_id": 0,
                    "slot_id": 0,
                },
                "required_fields": {"ams_id": int, "slot_id": int},
            },
            "control.ams_user_setting": {
                "title": "AMS 用户设置",
                "module": "print",
                "command": "ams_user_setting",
                "risk": "medium",
                "params": {
                    "ams_id": 0,
                    "startup_read_option": True,
                    "tray_read_option": True,
                },
                "required_fields": {"ams_id": int, "startup_read_option": bool, "tray_read_option": bool},
            },
            "control.ams_filament_setting": {
                "title": "AMS 丝材参数",
                "module": "print",
                "command": "ams_filament_setting",
                "risk": "medium",
                "params": {
                    "ams_id": 0,
                    "tray_id": 0,
                    "tray_info_idx": "GFA00",
                    "tray_color": "FFFFFFFF",
                    "nozzle_temp_min": 190,
                    "nozzle_temp_max": 240,
                    "tray_type": "PLA",
                },
                "required_fields": {
                    "ams_id": int,
                    "tray_id": int,
                    "tray_info_idx": str,
                    "tray_color": str,
                    "nozzle_temp_min": int,
                    "nozzle_temp_max": int,
                    "tray_type": str,
                },
            },
            "control.ams_control": {
                "title": "AMS 控制",
                "module": "print",
                "command": "ams_control",
                "risk": "medium",
                "params": {"param": "resume"},
                "required_fields": {"param": str},
            },
            "control.set_accessories_nozzle": {
                "title": "设置喷嘴信息",
                "module": "system",
                "command": "set_accessories",
                "risk": "high",
                "params": {
                    "accessory_type": "nozzle",
                    "nozzle_diameter": 0.4,
                    "nozzle_type": "stainless_steel",
                },
                "required_fields": {
                    "accessory_type": str,
                    "nozzle_diameter": float,
                    "nozzle_type": str,
                },
            },
            "status.upgrade_get_history": {
                "title": "固件历史",
                "module": "upgrade",
                "command": "get_history",
                "risk": "low",
                "params": {},
                "required_fields": {},
            },
        }

    def build_command_payload(self, command_id: str, *, sequence_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Build payload by command id without sending it."""
        command = self.full_command_catalog().get(command_id)
        if not command:
            return None

        seq = sequence_id if sequence_id is not None else self._next_sequence_id()
        payload = {
            command["module"]: {
                "sequence_id": seq,
                "command": command["command"],
            }
        }
        payload[command["module"]].update(copy.deepcopy(command.get("params", {})))
        return payload

    def validate_payload_syntax(self, payload: Dict[str, Any]) -> List[str]:
        """Validate MQTT payload syntax locally (white-box, no network)."""
        errors: List[str] = []
        if not isinstance(payload, dict):
            return ["payload 必须是对象"]
        if len(payload.keys()) != 1:
            return ["payload 顶层必须且只能包含一个模块对象"]

        module = next(iter(payload.keys()))
        body = payload[module]
        allowed_modules = {"print", "system", "info", "pushing", "camera", "ams", "xcam", "upgrade"}
        if module not in allowed_modules:
            errors.append(f"未知模块: {module}")
        if not isinstance(body, dict):
            errors.append("模块体必须是对象")
            return errors

        if "sequence_id" not in body:
            errors.append("缺少 sequence_id")
        else:
            seq = body.get("sequence_id")
            if not isinstance(seq, (str, int)):
                errors.append("sequence_id 必须是字符串或数字")

        if "command" not in body:
            errors.append("缺少 command")
        else:
            cmd = body.get("command")
            if not isinstance(cmd, str) or not cmd.strip():
                errors.append("command 必须是非空字符串")

        return errors

    def validate_full_command_catalog(self) -> Dict[str, Any]:
        """Validate every command template locally without publishing."""
        catalog = self.full_command_catalog()
        report: List[Dict[str, Any]] = []
        valid_count = 0

        for command_id in sorted(catalog.keys()):
            payload = self.build_command_payload(command_id, sequence_id="syntax-check")
            if payload is None:
                report.append({
                    "id": command_id,
                    "ok": False,
                    "errors": ["命令模板缺失"],
                })
                continue

            errors = self.validate_payload_syntax(payload)
            cmd_def = catalog.get(command_id, {})
            module = next(iter(payload.keys()))
            body = payload[module]

            expected_module = cmd_def.get("module")
            expected_command = cmd_def.get("command")
            if expected_module and module != expected_module:
                errors.append(f"模块不匹配: expected={expected_module}, got={module}")
            if expected_command and body.get("command") != expected_command:
                errors.append(
                    f"command 不匹配: expected={expected_command}, got={body.get('command')}"
                )

            required_fields = cmd_def.get("required_fields", {})
            for key, value_type in required_fields.items():
                if key not in body:
                    errors.append(f"缺少必填字段: {key}")
                    continue
                value = body.get(key)
                if value_type is float:
                    if not isinstance(value, (float, int)):
                        errors.append(f"字段类型错误: {key} 需要 float")
                elif not isinstance(value, value_type):
                    errors.append(f"字段类型错误: {key} 需要 {value_type.__name__}")

            ok = len(errors) == 0
            if ok:
                valid_count += 1
            report.append({
                "id": command_id,
                "ok": ok,
                "errors": errors,
                "payload": payload,
            })

        return {
            "total": len(catalog),
            "valid": valid_count,
            "invalid": len(catalog) - valid_count,
            "results": report,
        }

    def status_command_catalog(self) -> Dict[str, Dict[str, str]]:
        """Return safe, status-oriented command catalog for UI."""
        return {
            "pushall": {
                "title": "请求完整状态快照",
                "description": "请求设备立即推送完整状态（推荐）",
                "risk": "low",
            },
            "get_version": {
                "title": "读取固件版本信息",
                "description": "请求设备返回固件和版本信息",
                "risk": "low",
            },
            "get_accessories": {
                "title": "读取附件与外设信息",
                "description": "请求设备返回附件/外设状态（如 AMS）",
                "risk": "low",
            },
            "get_access_code": {
                "title": "读取访问码",
                "description": "请求设备返回 LAN 访问码",
                "risk": "low",
            },
            "upgrade_get_history": {
                "title": "读取固件历史",
                "description": "请求设备返回可用固件历史信息",
                "risk": "low",
            },
        }

    def build_status_command_payload(self, command_id: str) -> Optional[Dict[str, Any]]:
        """Build status command payload by command id."""
        status_map = {
            "pushall": "status.pushall",
            "get_version": "status.get_version",
            "get_accessories": "status.get_accessories",
            "get_access_code": "status.get_access_code",
            "upgrade_get_history": "status.upgrade_get_history",
        }
        full_id = status_map.get(command_id)
        if not full_id:
            return None
        return self.build_command_payload(full_id)

    def send_status_command(self, command_id: str) -> Dict[str, Any]:
        """Send status-oriented command and return execution result."""
        if not self.connection_status and not self.test_connection():
            return {
                "success": False,
                "error": self.last_error or "MQTT 未连接",
            }

        payload = self.build_status_command_payload(command_id)
        if not payload:
            return {
                "success": False,
                "error": f"未知命令: {command_id}",
            }

        success = self._publish(payload)
        return {
            "success": success,
            "payload": payload,
            "error": "" if success else (self.last_error or "命令发送失败"),
        }

    def build_control_command_payload(self, action: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Build control payload for preview and execution."""
        control_map = {
            "pause": "control.print_pause",
            "resume": "control.print_resume",
            "cancel": "control.print_stop",
        }
        full_id = control_map.get(action)
        payload = self.build_command_payload(full_id) if full_id else None
        if payload is None:
            payload = {
                "print": {
                    "sequence_id": self._next_sequence_id(),
                    "command": action,
                }
            }
        if params:
            payload["print"].update(params)
        return payload

    def test_connection(self) -> bool:
        """Test MQTT connection to printer"""
        if not self._probe_mqtt_port_with_retry(retries=3, timeout=2.0):
            self.connection_status = False
            self.last_error = (
                f"{self.host}:{self.mqtt_port} 端口不可达，"
                "请确认打印机在线、与电脑同网段、且已开启LAN模式。"
            )
            return False

        self.disconnect()
        self._connected_event.clear()
        self._message_event.clear()

        try:
            self.mqtt_client = self._create_client()
            self.mqtt_client.connect(self.host, self.mqtt_port, keepalive=30)
            self.mqtt_client.loop_start()

            if not self._connected_event.wait(timeout=4):
                self.connection_status = False
                self.last_error = "MQTT 连接超时，请确认访问码和 LAN 模式是否开启。"
                return False

            # If serial is known, request immediate full status snapshot.
            if self.serial:
                self._request_pushall()

            return self.connection_status
        except Exception as e:
            logger.error(f"Connection test failed: {e}")
            self.connection_status = False
            self.last_error = f"MQTT 连接失败: {e}"
            return False
    
    def get_status(self) -> Optional[Dict[str, Any]]:
        """Get latest status snapshot from MQTT cache."""
        if not self.connection_status:
            if not self._can_retry_connect_now():
                return None
            if not self.test_connection():
                return None

        if self.serial:
            self._request_pushall()

        with self._status_lock:
            if self.last_status:
                return dict(self.last_status)
            return None
    
    def get_print_job(self) -> Optional[Dict[str, Any]]:
        """Get latest print job details from MQTT cache."""
        with self._status_lock:
            if self.last_print:
                return dict(self.last_print)
            return None
    
    def control_printer(self, action: str, params: Optional[Dict[str, Any]] = None) -> bool:
        """Send control command to printer via MQTT."""
        if not self.connection_status and not self.test_connection():
            return False

        payload = self.build_control_command_payload(action, params)
        # Pause/resume/stop are safety-critical in practice; prefer QoS=1.
        qos = 1 if action in {"pause", "resume", "cancel", "stop"} else 0
        return self._publish(payload, qos=qos)
    
    def pause_print(self) -> bool:
        """Pause current print"""
        return self.control_printer('pause')
    
    def resume_print(self) -> bool:
        """Resume paused print"""
        return self.control_printer('resume')
    
    def cancel_print(self) -> bool:
        """Cancel current print"""
        return self.control_printer('cancel')
    
    def get_formatted_status(self) -> Dict[str, Any]:
        """Get human-readable printer status"""
        status = self.get_status() or {}
        print_info = status.get("print", {}) if isinstance(status.get("print", {}), dict) else {}
        system_info = status.get("system", {}) if isinstance(status.get("system", {}), dict) else {}

        if not status and self.serial:
            # Some devices need an explicit status push after connect.
            self._request_pushall()

        if not status:
            return {'error': self.last_error or 'Unable to get printer status'}

        raw_progress = print_info.get("mc_percent", 0)
        progress = 0.0
        try:
            raw_progress = float(raw_progress)
            progress = raw_progress / 100.0 if raw_progress > 1 else raw_progress
        except Exception:
            progress = 0.0

        remaining_minutes = print_info.get("mc_remaining_time")
        remaining_seconds = None
        if remaining_minutes is not None:
            try:
                remaining_seconds = int(float(remaining_minutes) * 60)
            except Exception:
                remaining_seconds = None

        job = {
            "progress": progress,
            "file": print_info.get("subtask_name") or print_info.get("project_id") or "",
            "time_remaining": remaining_seconds,
        }
        
        return {
            'connected': self.connection_status,
            'timestamp': datetime.now().isoformat(),
            'device': {
                'serial': self.serial or system_info.get('sn', 'N/A'),
                'model': system_info.get('model') or status.get('model', 'N/A'),
                'firmware': system_info.get('fw_ver') or status.get('firmware', 'N/A'),
            },
            'status': self._normalize_state(print_info.get('gcode_state', status.get('status', 'unknown'))),
            'print_job': job if print_info else None,
            'metrics': {
                'bed_temp': print_info.get('bed_temper'),
                'bed_temp_target': print_info.get('bed_target_temper'),
                'nozzle_temp': print_info.get('nozzle_temper'),
                'nozzle_temp_target': print_info.get('nozzle_target_temper'),
                'chamber_temp': print_info.get('chamber_temper'),
                'layer_num': print_info.get('layer_num'),
                'total_layers': print_info.get('total_layer_num'),
                'speed_level': print_info.get('spd_lvl'),
                'wifi_signal': status.get('wifi_signal'),
            },
            'raw': status,
        }

    @staticmethod
    def _resolve_local_network() -> tuple:
        """Resolve local host IP and infer /24 subnet for quick LAN scan."""
        local_ip = ""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(("8.8.8.8", 80))
                local_ip = sock.getsockname()[0]
        except Exception:
            try:
                local_ip = socket.gethostbyname(socket.gethostname())
            except Exception:
                local_ip = "127.0.0.1"

        network = ipaddress.ip_network(f"{local_ip}/24", strict=False)
        return local_ip, network

    @classmethod
    def scan_local_printers(cls, timeout: float = 0.35, max_workers: int = 64) -> Dict[str, Any]:
        """Scan local /24 subnet and return likely Bambu printer candidates.

        MQTT-only scan: do not probe printer HTTP API.
        """
        local_ip, network = cls._resolve_local_network()
        hosts = [str(ip) for ip in network.hosts() if str(ip) != local_ip]
        found = []

        def probe_host(ip: str) -> Optional[Dict[str, Any]]:
            def is_open(port: int) -> bool:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                        sock.settimeout(timeout)
                        return sock.connect_ex((ip, port)) == 0
                except Exception:
                    return False

            mqtt_open = is_open(8883)
            if not mqtt_open:
                return None

            candidate = {
                "ip": ip,
                "model": "Bambu Printer (MQTT)",
                "serial": "",
                "requires_access_code": True,
                "mqtt_port_open": mqtt_open,
                "http_port_open": False,
            }

            return candidate

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            for result in executor.map(probe_host, hosts):
                if result:
                    found.append(result)

        found.sort(key=lambda item: item["ip"])
        return {
            "local_ip": local_ip,
            "subnet": str(network),
            "scanned_hosts": len(hosts),
            "printers": found,
        }
