# DeepSeek Harness 状态监测器

盯 DeepSeek Harness 的运行状态，**状态一变就推到 iPhone（Bark）**。

![界面预览](界面预览.png)

*桌面窗口：大色块状态灯 + 插件事件流水 + 四条推送通道的实测记录。*

两个部件，可以只用其中一个：

| 部件 | 位置 | 作用 | 精确度 |
|---|---|---|---|
| **① DSH 插件** | `dsh-status-bark/` | 订阅 DSH 会话事件，判定状态、推送手机、写 `state.json` | 最高（事件驱动） |
| **② 桌面窗口** | `app.py` | 状态灯 + 历史日志，优先读插件状态；没插件时退回进程/日志模式 | 取决于数据源 |

四个状态：**运行中 / 等待处理 / 运行结束 / 运行故障**（外加启动初期的「待命」）。

---

## 一、最快路径（推荐）

1. iPhone 装 **Bark**，复制首页那串 `https://api.day.app/你的Key`
2. 装插件：
   ```bash
   cd dsh-status-bark
   cp config.example.json config.json     # Windows: copy config.example.json config.json
   # 编辑 ~/.dsh/dsh-status-bark/config.json，把 bark.key 换成你的 Key
   node test-push.mjs                     # 手机收到 = 通了
   dsh plugin --profile desktop add /本目录绝对路径/dsh-status-bark
   ```
   > `--profile` 的取值以你实际用的为准：桌面端一般叫 `desktop`，也可以用 `dsh plugin list` 看现有 profile 名。
3. 重启 DSH，随便聊一轮，手机就会收到「运行中」和「运行结束」
4. 想看状态灯就双击 `启动.bat`，窗口会自动读插件的 `state.json`

---

## 二、为什么改成插件（和上一版的区别）

上一版是“扫进程 + 猜日志关键字”，能用但有三处硬伤：分不清“在等你授权”和“正在跑”、拿不到准确错误原因、日志格式一变就失效。

现在状态直接来自 DSH 的会话事件：

| 事件 | 状态 |
|---|---|
| `turn/start` | 运行中 |
| `turn/end` + `reason.kind=completed` | 运行结束 |
| `turn/end` + `reason.kind=error / max-tokens / blocked` | 运行故障（带原始报错） |
| `approval/asked`、`user-questions/request` | 等待处理 |

推送、状态文件、历史都从这四类事件派生，0 轮询。判定依据来自社区插件 cc-notify-hooks 的 DSH 适配源码（`ctx.on("session/event", ...)`），见下方参考。

---

## 三、桌面窗口

双击 `启动.bat`（首次自动装 `psutil`）。

首次运行前先生成配置文件，否则窗口会提示「未配置 Bark 地址」：

```bat
copy config.example.json config.json
```

然后打开窗口 → 设置 → 把 `bark_url` 填成 `https://api.day.app/你的Key`（只填 Key 也行）。`config.json` 已被 `.gitignore` 忽略，不会进仓库。

- 状态卡：大色块状态灯 + 当前项目 + 细节（谁在等你、错在哪）
- 日志区：状态变化与推送结果流水
- 按钮：开始监控 / 停止 / 立即检测 / 测试通知 / 设置

设置里四种探测方式按优先级排列：

1. **DSH 插件状态文件**（默认开）—— 读 `~/.dsh/dsh-status-bark/state.json`，超过 15 分钟无更新视为插件没跑，自动往下退
2. **进程 / 命令行关键词** —— 兜底，默认 `deepseek,harness`
3. **日志文件关键字** —— 兜底，能抓 `Traceback`、`[ERROR]`
4. **由本软件启动命令** —— 兜底，看退出码

> 插件模式下窗口默认**不再重复推送**（插件已经推了）。想双保险就在设置里勾“插件模式下本窗口也推送”。

---

## 四、打包成 exe（可选）

双击 `打包exe.bat`，产物在 `dist\DeepSeekHarnessMonitor.exe`。
**`config.json` 要和 exe 放同一目录**，否则用默认配置。

---

## 五、文件说明

| 文件 | 作用 |
|---|---|
| `dsh-status-bark/index.js` | 插件主体：事件订阅、状态机、Bark 推送、state.json |
| `dsh-status-bark/package.json` | 插件清单（`dsh.bundle.patch` 指向 cordis.patch.yml） |
| `dsh-status-bark/cordis.patch.yml` | 把插件挂进 DSH 的 patch |
| `dsh-status-bark/config.example.json` | 配置模板 |
| `dsh-status-bark/test-push.mjs` | 不启动 DSH 单独测 Bark |
| `app.py` / `core.py` | 桌面窗口 / 监测核心（插件探测、进程探测、日志跟踪、状态机、Bark） |
| `config.json` | 窗口配置 |
| `启动.bat` / `打包exe.bat` | 一键启动 / 打包 |

---

## 六、常见问题

**手机收不到**
1. `node dsh-status-bark/test-push.mjs` 先确认 Key；
2. 看 `~/.dsh/dsh-status-bark/events.log` 有没有「推送失败」；
3. iPhone 通知权限 / 专注模式。

**状态一直是「待命」，state.json 不动**
插件没挂上或版本不匹配：确认 `dsh plugin list --profile desktop`（profile 名以你实际用的为准，桌面端一般是 `desktop`）里有 `dsh-status-bark`，重启 DSH；`events.log` 里应有一行「插件已加载」。

**推送太多**
把 `notify.running` 关掉，只留 `finished` 和 `fault`；或把 `cooldownMs` 调大。

**子会话狂推**
保持 `notifySubagent: false`（默认）。

**公司网络拦了 api.day.app**
自建 bark-server 后改 `bark.server`，或换 ntfy 渠道（只改 `dsh-status-bark/index.js` 里的 `sendBark()` 一个函数）。

---

## 七、安全

- Bark Key 等于「往你手机推消息的钥匙」，别提交到公开仓库；本仓库的 `config.json` 里也没有真 Key。
- 仓库里已带 `.gitignore`，默认忽略 `config.json`、`*.log`、`state.json`、`__pycache__/`。如果你自己 fork 后要改默认配置，请改 `config.example.json`，不要改 `config.json`。
- 万一 Key 已经被推到 GitHub（历史提交里也算）：在 iPhone 的 Bark App 里「重置 Key」，旧 Key 立即作废；Bark 的 Key 无法追回，重置是最快的止损。
- 插件只往外发 HTTP 请求，不监听端口、不上传代码内容；推送里最多带最后一段回复的前 160 字（可关）。
- 装第三方插件等于让它用你的权限跑代码；这个插件的全部逻辑就在 `index.js` 一个文件里，200 多行，可以直接读。

---

## 参考

- DSH 事件用法来源：`MarioZZJ/cc-notify-hooks` 的 `plugins/cc-notify-hooks/dsh-plugin/index.js`（MIT）
- 插件清单与安装方式：DSH 官方插件文档 / `awesome-dsh-plugin` 项目说明
- Bark 接口：`https://api.day.app/:key/:title/:body?group=&sound=&level=`
