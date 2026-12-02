# -*- coding: utf-8 -*-
"""
DeepSeek Harness 工作状态监测 —— 核心逻辑（无界面，可独立测试）

四种内部状态：
    idle      待命 / 未运行（启动初期，不推送）
    running   运行中
    finished  运行结束
    fault     运行故障
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

if getattr(sys, "frozen", False):          # PyInstaller 打包后，配置放在 exe 同级目录
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
LOG_DIR = os.path.join(BASE_DIR, "logs")

STATUS_TEXT = {
    "idle": "待命 / 未运行",
    "running": "运行中",
    "waiting": "等待处理",
    "finished": "运行结束",
    "fault": "运行故障",
}
STATUS_COLOR = {
    "idle": "#9E9E9E",
    "running": "#1A73E8",
    "waiting": "#F29900",
    "finished": "#188038",
    "fault": "#D93025",
}

DEFAULT_CONFIG = {
    "bark_url": "",
    "bark_group": "DeepSeek",
    "bark_sound": "minuet",
    "notify_enabled": True,
    "notify_idle": False,           # 是否推送"待命"状态（一般不需要）
    "notify_repeat_seconds": 90,    # 同一状态重复推送的最小间隔
    "poll_interval": 3,             # 轮询间隔（秒）

    "use_plugin": True,              # 优先读 DSH 插件写的 state.json（最准）
    "plugin_state_path": "",         # 留空 = ~/.dsh/dsh-status-bark/state.json
    "plugin_fresh_seconds": 900,     # 超过这个时间没更新视为插件没在跑
    "gui_push_when_plugin": False,   # 插件模式下 GUI 是否也推送（默认不推，防重复）

    "use_process": True,
    "process_keywords": "deepseek,harness",
    "process_match": "all",          # all=全部命中才算，any=任一命中
    "process_exclude": "DeepSeekHarnessMonitor,monitor_gui,app.py",

    "use_log": True,
    "log_path": "",
    "log_start_at_end": True,        # 启动监控时从日志末尾开始读，不扫历史
    "log_stale_seconds": 180,        # 仅日志模式下，日志多久没更新视为不活跃
    "log_error_keywords": "[ERROR],ERROR,Error:,Traceback (most recent call last),Exception,FATAL,failed,fatal",
    "log_finish_keywords": "[DONE],task completed,Task completed,任务完成,全部完成,All done,finished successfully,Total time,exit code 0",

    "use_launch": False,
    "launch_command": "",
    "launch_cwd": "",
}


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------
def load_config(path=CONFIG_FILE):
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception as e:
            print("读取配置失败，使用默认配置:", e)
    return cfg


def save_config(cfg, path=CONFIG_FILE):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def is_truthy(v):
    return bool(v) and str(v).strip() not in ("0", "false", "False", "")


# --------------------------------------------------------------------------
# 进程探测（三种实现：psutil / wmic / ps）
# --------------------------------------------------------------------------
def _iter_processes():
    """产出 (pid, name, cmdline)"""
    try:
        import psutil
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            info = p.info
            yield (
                info.get("pid") or 0,
                info.get("name") or "",
                " ".join(info.get("cmdline") or []),
            )
        return
    except ImportError:
        pass

    if sys.platform.startswith("win"):
        cmds = [
            ["wmic", "process", "get", "ProcessId,Name,CommandLine", "/format:list"],
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process | ForEach-Object { $_.Name + '|' + $_.ProcessId + '|' + $_.CommandLine }"],
        ]
        for cmd in cmds:
            try:
                out = subprocess.run(cmd, capture_output=True, text=True,
                                     timeout=15, errors="replace").stdout
            except Exception:
                continue
            if not out.strip():
                continue
            if cmd[0] == "wmic":
                pid, name = 0, ""
                for line in out.splitlines():
                    line = line.strip()
                    if line.startswith("CommandLine="):
                        yield pid, name, line[12:]
                    elif line.startswith("Name="):
                        name = line[5:]
                    elif line.startswith("ProcessId="):
                        try:
                            pid = int(line[10:])
                        except ValueError:
                            pid = 0
            else:
                for line in out.splitlines():
                    parts = line.split("|")
                    if len(parts) >= 3:
                        try:
                            pid = int(parts[1])
                        except ValueError:
                            pid = 0
                        yield pid, parts[0], parts[2]
            return
    else:
        try:
            out = subprocess.run(["ps", "-eo", "pid=,comm=,args="], capture_output=True,
                                 text=True, timeout=15, errors="replace").stdout
        except Exception:
            return
        for line in out.splitlines():
            parts = line.strip().split(None, 2)
            if len(parts) == 3:
                try:
                    yield int(parts[0]), parts[1], parts[2]
                except ValueError:
                    continue


def _split(text):
    return [x.strip().lower() for x in str(text or "").replace("，", ",").split(",") if x.strip()]


class ProcessProbe:
    def __init__(self, keywords, match="all", excludes=""):
        self.keywords = _split(keywords)
        self.match = (match or "all").lower()
        self.excludes = _split(excludes)
        self.self_pid = os.getpid()
        self._skip_pids = self._own_chain()

    def _own_chain(self):
        """把自己和所有父进程排除掉（启动本软件的 cmd/资源管理器可能带路径关键词）"""
        pids = {self.self_pid}
        try:
            import psutil
            p = psutil.Process(self.self_pid)
            for anc in p.parents():
                pids.add(anc.pid)
        except Exception:
            pass
        return pids

    def hit(self):
        """返回 (alive, detail)。detail 为命中的进程描述。"""
        if not self.keywords:
            return None, "未配置进程关键词"
        found = []
        for pid, name, cmd in _iter_processes():
            if pid in self._skip_pids:
                continue
            blob = (name + " " + cmd).lower()
            if any(x and x in blob for x in self.excludes):
                continue
            marks = [k in blob for k in self.keywords]
            ok = all(marks) if self.match == "all" else any(marks)
            if ok:
                found.append("PID %s  %s" % (pid, (cmd or name)[:70]))
        if found:
            return True, "；".join(found[:3])
        return False, "未发现匹配进程"


# --------------------------------------------------------------------------
# 日志增量跟踪
# --------------------------------------------------------------------------
class LogWatcher:
    def __init__(self, path, error_keys, finish_keys, start_at_end=True):
        self.path = path
        self.error_keys = _split(error_keys)
        self.finish_keys = _split(finish_keys)
        self.pos = 0
        self.start_at_end = start_at_end
        self.last_mtime = 0.0
        self.ready = False
        self.last_line = ""

    def start(self):
        self.ready = False
        self.pos = 0
        if not self.path or not os.path.exists(self.path):
            return False
        try:
            size = os.path.getsize(self.path)
            self.pos = size if self.start_at_end else 0
            self.last_mtime = os.path.getmtime(self.path)
            self.ready = True
            return True
        except OSError:
            return False

    def poll(self):
        """返回 [(kind, line), ...]，kind ∈ fault/finish/info"""
        events = []
        if not self.path or not os.path.exists(self.path):
            return events
        try:
            size = os.path.getsize(self.path)
            if size < self.pos:          # 日志被轮转/清空
                self.pos = 0
            if size == self.pos:
                return events
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read(min(size - self.pos, 2 * 1024 * 1024))
                self.pos = f.tell()
            self.last_mtime = time.time()
        except OSError:
            return events

        text = chunk.decode("utf-8", "replace")
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            self.last_line = line
            low = line.lower()
            if any(k in low for k in self.error_keys if k):
                events.append(("fault", line[:200]))
            elif any(k in low for k in self.finish_keys if k):
                events.append(("finish", line[:200]))
        return events


# --------------------------------------------------------------------------
# DSH 插件状态读取（最精确的判定来源）
# --------------------------------------------------------------------------
def default_plugin_state_path():
    home = os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    return os.path.join(home, "dsh-status-bark", "state.json")


class PluginProbe:
    """读取 dsh-status-bark 插件写出的 state.json。"""

    def __init__(self, path="", fresh_seconds=900):
        self.path = path or default_plugin_state_path()
        self.fresh_seconds = float(fresh_seconds or 900)
        self.last_error = ""

    def read(self):
        if not self.path or not os.path.exists(self.path):
            self.last_error = "状态文件不存在：" + str(self.path)
            return None
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                snap = json.load(f) or {}
        except Exception as e:
            self.last_error = "状态文件读取失败：%s" % e
            return None
        self.last_error = ""
        return snap


# --------------------------------------------------------------------------
# Bark 推送
# --------------------------------------------------------------------------
def bark_send(cfg, title, body, level="timeSensitive", timeout=12):
    base = str(cfg.get("bark_url") or "").strip().rstrip("/")
    if not base:
        raise RuntimeError("未配置 Bark 地址（https://api.day.app/你的Key）")
    if not base.lower().startswith("http"):
        base = "https://api.day.app/" + base
    if "?" in base:
        base = base.split("?")[0]

    url = "%s/%s/%s" % (base, urllib.parse.quote(title), urllib.parse.quote(body))
    query = urllib.parse.urlencode({
        "group": cfg.get("bark_group") or "DeepSeek",
        "sound": cfg.get("bark_sound") or "minuet",
        "level": level,
        "isArchive": 1,
    })
    url = url + "?" + query
    req = urllib.request.Request(url, headers={"User-Agent": "DSH-Monitor/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except Exception:
        return raw
    if str(data.get("code")) != "200":
        raise RuntimeError("Bark 返回异常: %s" % raw[:200])
    return raw


class Notifier:
    """带重试与防轰炸的推送器"""

    def __init__(self, cfg, emit=print):
        self.cfg = cfg
        self.emit = emit
        self._last_sent = {}      # status -> timestamp

    def should_send(self, status):
        if not is_truthy(self.cfg.get("notify_enabled", True)):
            return False
        if status == "idle" and not is_truthy(self.cfg.get("notify_idle", False)):
            return False
        gap = int(self.cfg.get("notify_repeat_seconds") or 90)
        last = self._last_sent.get(status, 0)
        return (time.time() - last) >= gap

    def send(self, status, body, blocking=False):
        if not self.should_send(status):
            self.emit("通知被跳过（开关关闭或冷却中）：%s" % STATUS_TEXT.get(status, status))
            return
        self._last_sent[status] = time.time()
        title = "DeepSeek Harness · %s" % STATUS_TEXT.get(status, status)
        if blocking:
            self._do_send(title, body)
        else:
            threading.Thread(target=self._do_send, args=(title, body), daemon=True).start()

    def _do_send(self, title, body):
        for i in range(3):
            try:
                bark_send(self.cfg, title, body)
                self.emit("✅ 已推送到手机：%s" % title)
                return
            except Exception as e:
                self.emit("⚠️ 推送失败(%d/3)：%s" % (i + 1, e))
                time.sleep(2 + i * 2)
        self.emit("❌ 三次推送均失败，请检查 Bark Key 与网络")


# --------------------------------------------------------------------------
# 监测主体
# --------------------------------------------------------------------------
class HarnessMonitor(threading.Thread):
    def __init__(self, cfg, emit_status, emit_log):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.emit_status = emit_status
        self.emit_log = emit_log

        self.status = "idle"
        self.detail = "等待开始"
        self.ever_running = False
        self.started_at = None
        self.running_since = None
        self.finished_elapsed = None
        self.last_error_line = ""
        self.fault_latched = False
        self.finished_latched = False
        self._prev_alive = None
        self.stop_event = threading.Event()
        self.notifier = Notifier(cfg, emit_log)
        self.launch_proc = None
        self.launch_log = ""
        self._process_probe = None
        self._log_watcher = None
        self._plugin_probe = None
        self.plugin_info = {}
        self.plugin_active = False
        self.plugin_stale = False
        self._build_probes()

    # ---- 初始化探针 ----
    def _build_probes(self):
        cfg = self.cfg
        if is_truthy(cfg.get("use_process", True)):
            self._process_probe = ProcessProbe(
                cfg.get("process_keywords"), cfg.get("process_match", "all"),
                cfg.get("process_exclude", ""))
        else:
            self._process_probe = None

        if is_truthy(cfg.get("use_log", True)):
            self._log_watcher = LogWatcher(
                str(cfg.get("log_path") or "").strip(),
                cfg.get("log_error_keywords"), cfg.get("log_finish_keywords"),
                is_truthy(cfg.get("log_start_at_end", True)))
        else:
            self._log_watcher = None

        if is_truthy(cfg.get("use_plugin", True)):
            self._plugin_probe = PluginProbe(
                str(cfg.get("plugin_state_path") or "").strip(),
                cfg.get("plugin_fresh_seconds") or 900)
        else:
            self._plugin_probe = None

    # ---- 启动被监测的命令 ----
    def _start_launch(self):
        cmd = str(self.cfg.get("launch_command") or "").strip()
        if not (is_truthy(self.cfg.get("use_launch")) and cmd):
            return
        os.makedirs(LOG_DIR, exist_ok=True)
        self.launch_log = os.path.join(LOG_DIR, "harness_%s.log" % time.strftime("%Y%m%d_%H%M%S"))
        self.emit_log("启动命令：%s（输出写入 %s）" % (cmd, self.launch_log))
        f = open(self.launch_log, "ab", buffering=0)
        creation = 0
        if sys.platform.startswith("win"):
            creation = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            self.launch_proc = subprocess.Popen(
                cmd, shell=True, cwd=(self.cfg.get("launch_cwd") or None),
                stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=creation)
        except Exception as e:
            self.emit_log("❌ 启动命令失败：%s" % e)
            self._set_status("fault", "启动命令失败：%s" % e)
            return
        # 未单独配置日志时，自动使用被监控进程的输出作为日志
        if self._log_watcher and not str(self.cfg.get("log_path") or "").strip():
            self._log_watcher.path = self.launch_log
            self._log_watcher.start_at_end = False
            self._log_watcher.start()

    # ---- 单次判定 ----
    def evaluate(self):
        cfg = self.cfg
        status = "idle"
        reason = ""

        # 0) DSH 插件状态（事件驱动，最准）
        if self._plugin_probe:
            snap = self._plugin_probe.read()
            if snap:
                self.plugin_info = snap
                st = str(snap.get("status") or "idle")
                updated = float(snap.get("updatedAt") or 0) / 1000.0
                age = time.time() - updated if updated else 1e9
                fresh = age <= self._plugin_probe.fresh_seconds
                terminal = st in ("finished", "fault")
                self.plugin_stale = not fresh and st in ("running", "waiting")
                # 新鲜的状态直接用；已结束的状态 12 小时内仍作为“上一轮结果”展示
                if fresh or (terminal and age <= 12 * 3600):
                    self.plugin_active = True
                    if st not in STATUS_TEXT:
                        st = "idle"
                    parts = []
                    project = str(snap.get("project") or "")
                    detail_text = str(snap.get("detail") or "")
                    if project and project not in detail_text:
                        parts.append(project)
                    if detail_text:
                        parts.append(detail_text)
                    if not fresh:
                        parts.append("（%d 分钟前的结果）" % int(age // 60))
                    return st, "｜".join(parts)[:300] or "插件状态正常"
                self.plugin_active = False
                self.plugin_stale = True
            else:
                self.plugin_active = False
                self.plugin_info = {}

        # 1) 日志事件
        fault_hit = finish_hit = False
        if self._log_watcher:
            for kind, line in self._log_watcher.poll():
                if kind == "fault":
                    fault_hit = True
                    self.last_error_line = line
                    self.emit_log("日志命中故障关键字：%s" % line)
                elif kind == "finish":
                    finish_hit = True
                    self.emit_log("日志命中完成关键字：%s" % line)

        # 2) 进程存活
        alive = None
        alive_detail = ""
        if self.launch_proc is not None:
            rc = self.launch_proc.poll()
            if rc is None:
                alive, alive_detail = True, "已启动进程 PID %s 存活" % self.launch_proc.pid
            else:
                alive, alive_detail = False, "已启动进程退出，退出码 %s" % rc
                if rc != 0:
                    fault_hit = True
                    self.last_error_line = self.last_error_line or ("退出码 %s" % rc)

        if self._process_probe is not None:
            p_alive, p_detail = self._process_probe.hit()
            if p_alive is True:
                alive = True
                alive_detail = p_detail
            elif p_alive is False and alive is None:
                alive = False
                alive_detail = p_detail

        # 3) 仅日志模式：用日志活跃度推断
        if alive is None and self._log_watcher and self._log_watcher.ready:
            stale = float(cfg.get("log_stale_seconds") or 180)
            if time.time() - self._log_watcher.last_mtime <= stale:
                alive, alive_detail = True, "日志 %ds 内有更新" % int(stale)

        # 故障 / 完成锁存：已有结论就保持，直到出现相反的结论或新一轮任务启动
        if fault_hit:
            self.fault_latched = True
            self.finished_latched = False
        if finish_hit:
            self.finished_latched = True
            self.fault_latched = False
        if self._prev_alive is False and alive is True:
            # 进程刚被重新拉起 = 新一轮任务，清除上一轮结论
            self.fault_latched = False
            self.finished_latched = False
            self.last_error_line = ""
        self._prev_alive = alive

        # 4) 合成状态（故障 > 结束 > 运行中 > 待命）
        if self.fault_latched:
            status = "fault"
            reason = self.last_error_line or alive_detail
        elif self.finished_latched:
            status = "finished"
            reason = "日志出现完成标志" + ("｜" + alive_detail if alive_detail else "")
        elif alive is True:
            status = "running"
            reason = alive_detail
        elif alive is False:
            if self.ever_running:
                status = "finished"
                reason = alive_detail + ("｜" + self.last_error_line if self.last_error_line else "")
            else:
                status = "idle"
                reason = alive_detail
        else:
            status = self.status if self.status != "idle" else "idle"
            reason = "无可用探测源（请检查设置）"
        return status, reason

    def _set_status(self, status, reason):
        old = self.status
        self.detail = reason
        if status == "running" and old != "running":
            self.running_since = time.time()
        if status in ("finished", "fault") and self.running_since:
            self.finished_elapsed = time.time() - self.running_since
        if status in ("running", "fault"):
            self.ever_running = self.ever_running or status == "running"
        self.status = status
        self.emit_status(status, reason, self.elapsed_text())
        if status != old:
            self.emit_log("【状态变化】%s → %s｜%s" % (STATUS_TEXT.get(old), STATUS_TEXT.get(status), reason))
            self._notify(status, reason)

    def _notify(self, status, reason):
        if self.plugin_active and not is_truthy(self.cfg.get("gui_push_when_plugin", False)):
            self.emit_log("插件已负责推送，GUI 不重复发送（需要双保险可在设置里打开）")
            return
        dur = self.elapsed_text()
        body = "%s｜%s｜%s\n%s" % (
            socket.gethostname(), time.strftime("%H:%M:%S"), dur, reason[:300])
        if status == "fault":
            body = "⚠️ " + body
        self.notifier.send(status, body)

    def elapsed_text(self):
        info = self.plugin_info or {}
        if self.plugin_active and info:
            ms = info.get("durationMs") or 0
            if ms and self.status in ("finished", "fault"):
                s = int(ms / 1000)
                return "上轮用时 %02d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)
            updated = float(info.get("updatedAt") or 0) / 1000.0
            if self.status == "running" and updated:
                s = int(max(0, time.time() - updated))
                return "最近活动 %02d:%02d" % (s // 60, s % 60)
            if self.status == "waiting":
                return "等待你操作"
        if self.status == "running" and self.running_since:
            s = int(time.time() - self.running_since)
        elif self.finished_elapsed is not None and self.status in ("finished", "fault"):
            s = int(self.finished_elapsed)
        else:
            return "—"
        return "已运行 %02d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)

    # ---- 主循环 ----
    def run(self):
        self.started_at = time.time()
        self.ever_running = False
        self.finished_elapsed = None
        self.last_error_line = ""
        self.fault_latched = False
        self.finished_latched = False
        self._prev_alive = None
        if self._log_watcher and self._log_watcher.path:
            ok = self._log_watcher.start()
            self.emit_log("日志监控：%s%s" % (self._log_watcher.path,
                                          "" if ok else "（文件暂不存在，将持续重试）"))
        self._start_launch()
        self._set_status("idle", "监控已启动，等待 Harness 运行")
        while not self.stop_event.is_set():
            try:
                status, reason = self.evaluate()
                if status != self.status:
                    self._set_status(status, reason)
                else:
                    self.detail = reason
                    self.emit_status(status, reason, self.elapsed_text())
            except Exception as e:
                self.emit_log("监测异常：%s" % e)
            self.stop_event.wait(max(1.0, float(self.cfg.get("poll_interval") or 3)))

    def stop(self):
        self.stop_event.set()
