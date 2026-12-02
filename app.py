# -*- coding: utf-8 -*-
"""
DeepSeek Harness 状态监测器 —— 桌面 GUI

运行：python app.py    （Windows 可双击 启动.bat）
"""
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk, scrolledtext

import core

APP_TITLE = "DeepSeek Harness 状态监测器"
FONT = ("Microsoft YaHei UI", 10) if sys.platform.startswith("win") else ("Noto Sans CJK SC", 10)
FONT_BOLD = (FONT[0], 11, "bold")
FONT_TITLE = (FONT[0], 17, "bold")
FONT_STATUS = (FONT[0], 26, "bold")


class SettingsDialog(tk.Toplevel):
    FIELDS = [
        ("bark_url", "Bark 推送地址 / Key", "形如 https://api.day.app/你的Key，或只填 Key"),
        ("bark_group", "Bark 分组名", "手机上按分组归档，例如 DeepSeek"),
        ("bark_sound", "提示音", "minuet / birdsong / alarm 等，留空用默认"),
        ("plugin_state_path", "DSH 插件状态文件（推荐）", "留空 = ~/.dsh/dsh-status-bark/state.json，装了插件就自动读"),
        ("process_match", "进程匹配方式", "all = 全部关键词都要命中；any = 命中一个即可"),
        ("process_exclude", "排除关键词", "避免误判自己，例如 DeepSeekHarnessMonitor"),
        ("log_path", "日志文件路径", "DeepSeek Harness 的输出日志，可留空"),
        ("log_error_keywords", "故障关键字", "日志出现这些词即判定故障"),
        ("log_finish_keywords", "完成关键字", "日志出现这些词即判定运行结束"),
        ("launch_command", "启动命令（可选）", "如 python -m harness run ... ；由本软件负责拉起并监控退出码"),
        ("launch_cwd", "启动工作目录（可选）", "留空使用本软件目录"),
        ("poll_interval", "轮询间隔（秒）", "默认 3 秒"),
    ]

    def __init__(self, master, cfg, on_save):
        super().__init__(master)
        self.cfg = dict(cfg)
        self.on_save = on_save
        self.title("设置")
        self.geometry("720x760")
        self.transient(master)
        self.grab_set()

        head = tk.Label(self, text="监测设置", font=FONT_TITLE)
        head.pack(anchor="w", padx=18, pady=(14, 2))
        tk.Label(self, text="修改后点击「保存并应用」，正在运行的监控会自动重启",
                 fg="#5F6368", font=(FONT[0], 9)).pack(anchor="w", padx=18, pady=(0, 8))

        wrap = tk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=16)
        canvas = tk.Canvas(wrap, highlightthickness=0)
        bar = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        # 开关区
        flags = tk.LabelFrame(inner, text=" 启用哪些探测方式 ", font=FONT_BOLD, padx=10, pady=8)
        flags.pack(fill="x", pady=8)
        self.vars = {}
        for key, label in [("use_plugin", "① DSH 插件状态文件（最准，推荐）"),
                           ("use_process", "② 按进程 / 命令行关键词"),
                           ("use_log", "③ 按日志文件关键字"),
                           ("use_launch", "④ 由本软件启动命令并看退出码")]:
            v = tk.BooleanVar(value=core.is_truthy(self.cfg.get(key)))
            self.vars[key] = v
            tk.Checkbutton(flags, text=label, variable=v, font=FONT).pack(anchor="w")
        tk.Label(flags, text="可多选；装了 dsh-status-bark 插件就只开①，其余是没装插件时的退路",
                 fg="#5F6368", font=(FONT[0], 9)).pack(anchor="w", pady=(4, 0))

        self.entries = {}
        for key, label, hint in self.FIELDS:
            box = tk.Frame(inner)
            box.pack(fill="x", pady=6)
            tk.Label(box, text=label, font=FONT_BOLD).pack(anchor="w")
            e = tk.Entry(box, font=FONT)
            e.insert(0, str(self.cfg.get(key, "")))
            e.pack(fill="x", pady=(2, 1))
            tk.Label(box, text=hint, fg="#80868B", font=(FONT[0], 9)).pack(anchor="w")
            self.entries[key] = e

        notify_box = tk.LabelFrame(inner, text=" 推送 ", font=FONT_BOLD, padx=10, pady=8)
        notify_box.pack(fill="x", pady=8)
        self.notify_var = tk.BooleanVar(value=core.is_truthy(self.cfg.get("notify_enabled", True)))
        tk.Checkbutton(notify_box, text="开启手机推送（Bark）", variable=self.notify_var,
                       font=FONT).pack(anchor="w")
        self.idle_var = tk.BooleanVar(value=core.is_truthy(self.cfg.get("notify_idle", False)))
        tk.Checkbutton(notify_box, text="同时推送「待命 / 未运行」（一般不需要）",
                       variable=self.idle_var, font=FONT).pack(anchor="w")
        self.dup_var = tk.BooleanVar(value=core.is_truthy(self.cfg.get("gui_push_when_plugin", False)))
        tk.Checkbutton(notify_box, text="插件模式下本窗口也推送（会和插件重复，一般关掉）",
                       variable=self.dup_var, font=FONT).pack(anchor="w")
        row = tk.Frame(notify_box)
        row.pack(fill="x", pady=(6, 0))
        tk.Label(row, text="同状态冷却（秒）", font=FONT).pack(side="left")
        self.repeat = tk.Entry(row, width=8, font=FONT)
        self.repeat.insert(0, str(self.cfg.get("notify_repeat_seconds", 90)))
        self.repeat.pack(side="left", padx=8)

        btns = tk.Frame(self)
        btns.pack(fill="x", padx=16, pady=10)
        tk.Button(btns, text="保存并应用", font=FONT_BOLD, bg="#1A73E8", fg="white",
                  relief="flat", padx=16, pady=6, command=self.save).pack(side="right")
        tk.Button(btns, text="取消", font=FONT, relief="flat", padx=14, pady=6,
                  command=self.destroy).pack(side="right", padx=8)

    def save(self):
        for key, e in self.entries.items():
            self.cfg[key] = e.get().strip()
        for key, v in self.vars.items():
            self.cfg[key] = bool(v.get())
        self.cfg["notify_enabled"] = bool(self.notify_var.get())
        self.cfg["notify_idle"] = bool(self.idle_var.get())
        self.cfg["gui_push_when_plugin"] = bool(self.dup_var.get())
        for key in ("poll_interval", "notify_repeat_seconds", "log_stale_seconds"):
            try:
                self.cfg[key] = max(1, int(float(self.cfg.get(key) or 3)))
            except (TypeError, ValueError):
                self.cfg[key] = 3
        try:
            self.cfg["notify_repeat_seconds"] = max(0, int(float(self.repeat.get() or 0)))
        except ValueError:
            self.cfg["notify_repeat_seconds"] = 90
        core.save_config(self.cfg)
        self.on_save(self.cfg)
        self.destroy()


class App:
    def __init__(self, root):
        self.root = root
        self.cfg = core.load_config()
        self.monitor = None
        self.q = queue.Queue()

        root.title(APP_TITLE)
        root.geometry("860x680")
        root.minsize(720, 560)
        root.configure(bg="#F6F8FB")
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._build_ui()
        self._drain()
        if core.is_truthy(self.cfg.get("auto_start")):
            self.root.after(600, self.start)
        self.log("监测器已就绪。点击「开始监控」后，状态变化会自动推送到手机。")
        self._print_config_summary()

    # ---------------- UI ----------------
    def _build_ui(self):
        # 顶部
        head = tk.Frame(self.root, bg="#F6F8FB")
        head.pack(fill="x", padx=24, pady=(18, 6))
        tk.Label(head, text="DeepSeek Harness 状态监测器", font=FONT_TITLE,
                 bg="#F6F8FB", fg="#202124").pack(anchor="w")
        tk.Label(head, text="运行中 · 运行结束 · 运行故障 ｜ 状态变化自动推送到手机",
                 font=(FONT[0], 10), bg="#F6F8FB", fg="#5F6368").pack(anchor="w")

        # 状态卡
        card = tk.Frame(self.root, bg="white", highlightbackground="#E3E7EE",
                        highlightthickness=1)
        card.pack(fill="x", padx=24, pady=10)
        left = tk.Frame(card, bg="white")
        left.pack(side="left", padx=22, pady=18)
        self.canvas = tk.Canvas(left, width=86, height=86, bg="white", highlightthickness=0)
        self.canvas.pack()
        self.dot = self.canvas.create_oval(13, 13, 73, 73, fill=core.STATUS_COLOR["idle"], outline="")
        self.ring = self.canvas.create_oval(6, 6, 80, 80, outline="", width=3)
        self.glow = False

        right = tk.Frame(card, bg="white")
        right.pack(side="left", fill="both", expand=True, pady=16)
        self.status_label = tk.Label(right, text="待命 / 未运行", font=FONT_STATUS,
                                     bg="white", fg=core.STATUS_COLOR["idle"])
        self.status_label.pack(anchor="w")
        self.elapsed_label = tk.Label(right, text="—", font=(FONT[0], 11), bg="white", fg="#5F6368")
        self.elapsed_label.pack(anchor="w", pady=(2, 4))
        self.detail_label = tk.Label(right, text="等待开始", font=(FONT[0], 9), bg="white",
                                     fg="#80868B", wraplength=520, justify="left")
        self.detail_label.pack(anchor="w")

        # 按钮
        bar = tk.Frame(self.root, bg="#F6F8FB")
        bar.pack(fill="x", padx=24)
        self.btn_start = self._btn(bar, "▶  开始监控", "#1A73E8", "white", self.start)
        self.btn_stop = self._btn(bar, "■  停止", "#E8EAED", "#3C4043", self.stop)
        self.btn_stop.configure(state="disabled")
        self._btn(bar, "⚡  立即检测", "#E8EAED", "#3C4043", self.check_once)
        self._btn(bar, "🔔  测试通知", "#E8EAED", "#3C4043", self.test_notify)
        self._btn(bar, "⚙  设置", "#E8EAED", "#3C4043", self.open_settings)

        # 日志
        logbox = tk.Frame(self.root, bg="#F6F8FB")
        logbox.pack(fill="both", expand=True, padx=24, pady=(14, 8))
        tk.Label(logbox, text="运行日志", font=FONT_BOLD, bg="#F6F8FB", fg="#3C4043").pack(anchor="w")
        self.text = scrolledtext.ScrolledText(logbox, font=(FONT[0], 9), bg="#0F1720", fg="#D7DEE8",
                                              insertbackground="#D7DEE8", relief="flat", wrap="word")
        self.text.pack(fill="both", expand=True, pady=(4, 0))
        self.text.tag_config("info", foreground="#D7DEE8")
        self.text.tag_config("ok", foreground="#5DD39E")
        self.text.tag_config("warn", foreground="#FFC857")
        self.text.tag_config("err", foreground="#FF7B72")
        self.text.tag_config("status", foreground="#7EC8FF")
        self.text.configure(state="disabled")

        # 底部
        self.foot = tk.Label(self.root, text="", font=(FONT[0], 9), bg="#F6F8FB", fg="#80868B",
                             anchor="w")
        self.foot.pack(fill="x", padx=24, pady=(0, 10))

    def _btn(self, parent, text, bg, fg, cmd):
        b = tk.Button(parent, text=text, font=(FONT[0], 10), bg=bg, fg=fg, relief="flat",
                      padx=14, pady=7, cursor="hand2", activebackground=bg, command=cmd)
        b.pack(side="left", padx=(0, 8))
        return b

    # ---------------- 日志 ----------------
    def log(self, msg, tag="info"):
        ts = time.strftime("%H:%M:%S")
        self.text.configure(state="normal")
        self.text.insert("end", "[%s] %s\n" % (ts, msg), tag)
        self.text.see("end")
        self.text.configure(state="disabled")

    def _print_config_summary(self):
        c = self.cfg
        modes = []
        if core.is_truthy(c.get("use_plugin", True)):
            probe = core.PluginProbe(c.get("plugin_state_path") or "",
                                     c.get("plugin_fresh_seconds") or 900)
            snap = probe.read()
            if snap:
                modes.append("插件状态(%s，%s)" % (core.STATUS_TEXT.get(snap.get("status"), "?"),
                                               "%.0f 秒前" % max(0, __import__("time").time() - (snap.get("updatedAt") or 0) / 1000)))
            else:
                modes.append("插件状态(未找到 %s)" % probe.path)
        if core.is_truthy(c.get("use_process")):
            modes.append("进程探测(%s)" % c.get("process_keywords"))
        if core.is_truthy(c.get("use_log")):
            modes.append("日志探测(%s)" % (c.get("log_path") or "自动取启动输出"))
        if core.is_truthy(c.get("use_launch")) and c.get("launch_command"):
            modes.append("命令启动")
        self.log("探测方式：" + ("、".join(modes) if modes else "未启用任何方式，请打开设置"))
        if c.get("bark_url"):
            self.log("手机推送：已配置 Bark（分组 %s）" % (c.get("bark_group") or "DeepSeek"), "ok")
        else:
            self.log("手机推送：未配置 Bark 地址，打开「设置」填写 https://api.day.app/你的Key", "warn")
        self.foot.configure(text="轮询间隔 %s 秒 ｜ 同状态冷却 %s 秒 ｜ 配置文件 config.json"
                             % (c.get("poll_interval"), c.get("notify_repeat_seconds")))

    # ---------------- 监控控制 ----------------
    def start(self):
        if self.monitor and self.monitor.is_alive():
            return
        self.cfg = core.load_config()
        self.monitor = core.HarnessMonitor(self.cfg, self._on_status, self._on_log)
        self.monitor.start()
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.log("监控已启动", "status")

    def stop(self):
        if self.monitor:
            self.monitor.stop()
            self.log("监控已停止", "warn")
        self.monitor = None
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self._set_lamp("idle", "监控已停止", "—")

    def check_once(self):
        if self.monitor and self.monitor.is_alive():
            self.log("监控正在运行，已按 %s 秒间隔实时检测" % self.cfg.get("poll_interval"))
            return
        self.log("执行一次检测…")

        def work():
            try:
                m = core.HarnessMonitor(self.cfg, lambda *a: None, self._on_log)
                m.launch_proc = None
                if core.is_truthy(self.cfg.get("use_log")) and self.cfg.get("log_path"):
                    m._log_watcher.start_at_end = False
                    m._log_watcher.start()
                status, reason = m.evaluate()
                self._on_status(status, reason, "—")
                self.log("检测结果：%s ｜ %s" % (core.STATUS_TEXT[status], reason), "status")
            except Exception as e:
                self.log("检测失败：%s" % e, "err")

        threading.Thread(target=work, daemon=True).start()

    def test_notify(self):
        self.cfg = core.load_config()
        if not self.cfg.get("bark_url"):
            messagebox.showwarning("未配置推送", "请先在「设置」里填写 Bark 地址，例如\nhttps://api.day.app/你的Key")
            return
        self.log("发送测试通知…")

        def work():
            try:
                core.bark_send(self.cfg, "DeepSeek Harness · 测试通知",
                               "如果你在手机上看到这条消息，说明推送配置成功。")
                self.q.put(("log", "✅ 测试通知已发送，请查看手机 Bark", "ok"))
            except Exception as e:
                self.q.put(("log", "❌ 测试通知失败：%s" % e, "err"))

        threading.Thread(target=work, daemon=True).start()

    def open_settings(self):
        SettingsDialog(self.root, self.cfg, self._apply_settings)

    def _apply_settings(self, cfg):
        self.cfg = cfg
        was_running = bool(self.monitor and self.monitor.is_alive())
        if was_running:
            self.monitor.stop()
            self.monitor = None
        self.log("设置已保存", "ok")
        self._print_config_summary()
        if was_running:
            self.root.after(600, self.start)

    # ---------------- 线程回传 ----------------
    def _on_status(self, status, reason, elapsed):
        self.q.put(("status", status, reason, elapsed))

    def _on_log(self, msg, tag="info"):
        self.q.put(("log", msg, tag))

    def _drain(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "status":
                    self._set_lamp(item[1], item[2], item[3])
                else:
                    _, msg, tag = item
                    self.log(msg, tag)
        except queue.Empty:
            pass
        self.root.after(150, self._drain)

    def _set_lamp(self, status, reason, elapsed):
        color = core.STATUS_COLOR.get(status, "#9E9E9E")
        self.canvas.itemconfigure(self.dot, fill=color)
        self.canvas.itemconfigure(self.ring, outline=color if status == "running" else "")
        self.status_label.configure(text=core.STATUS_TEXT.get(status, status), fg=color)
        self.elapsed_label.configure(text=elapsed or "—")
        self.detail_label.configure(text=(reason or "")[:220])

    def on_close(self):
        if self.monitor:
            self.monitor.stop()
        self.root.destroy()


def main():
    if not os.path.exists(core.CONFIG_FILE):
        core.save_config(dict(core.DEFAULT_CONFIG))
    root = tk.Tk()
    try:
        style = ttk.Style()
        style.theme_use("clam")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

