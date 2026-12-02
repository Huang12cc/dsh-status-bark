# dsh-status-bark

DeepSeek Harness 状态监测插件：**运行中 / 等待处理 / 运行结束 / 运行故障**，状态一变就用 [Bark](https://bark.day.app) 推到 iPhone；同时把状态写进 `state.json`，桌面窗口可以直接读。

不扫进程、不猜日志——判定全部来自 DSH 自己的会话事件。

## 一、它订阅了什么

| DSH 事件 | 判定 | 推送 |
|---|---|---|
| `turn/start` | 运行中 | ▶️ 开始运行 |
| `turn/end` 且 `reason.kind = completed` | 运行结束 | ✅ 完成 + 用时 + 最后一段回复 |
| `turn/end` 且 `reason.kind = error / max-tokens / blocked` | 运行故障 | ⚠️ 带原始错误信息 |
| `approval/asked` | 等待处理（等你授权） | ⏳ 要你确认哪个工具 |
| `user-questions/request` | 等待处理（等你回答） | ⏳ 问题内容 |
| `turn/end` 其它原因（中断等） | 待命 | 不推送 |

另外：`session.header.origin === "subagent"` 的子会话默认不推送（可在配置里打开），避免一个任务炸出十几条通知。

## 二、安装

前提：Node 18+，DSH 建议 0.2.2-rc.3 或更新（事件名与 cc-notify-hooks 同源，见根目录 README 的说明）。

**第 1 步 · 准备配置**

```bash
cd dsh-status-bark
cp config.example.json config.json      # Windows: copy config.example.json config.json
node test-push.mjs                      # 填好 Key 后先测一条
```

配置文件在 `${DSH_HOME:-~/.dsh}/dsh-status-bark/config.json`。

**第 2 步 · 装进 DSH**

```bash
dsh plugin --profile web add /绝对路径/dsh-status-bark
```

桌面版用桌面版自带的 `dsh` 命令，profile 换成 `desktop`（普通 npm CLI 管不了 desktop profile）。装完重启 DSH；开了 HMR 的话会自动热加载。

**第 3 步 · 验证**

在 DSH 里随便跑一轮对话，然后看：

```bash
cat ~/.dsh/dsh-status-bark/state.json   # status 应该跟着变
tail ~/.dsh/dsh-status-bark/events.log  # 状态流水
```

手机应该同时收到推送。

## 三、配置项

```json
{
  "bark": {
    "key": "你的Key，或整段 https://api.day.app/xxx",
    "server": "https://api.day.app",
    "group": "DeepSeek Harness",
    "sound": "minuet",
    "level": "timeSensitive"
  },
  "notify": { "running": true, "waiting": true, "finished": true, "fault": true },
  "cooldownMs": 5000,
  "includeLastMessage": true,
  "notifySubagent": false,
  "timeoutMs": 8000
}
```

- `bark.key` 支持只填 Key，也支持整段粘贴 `https://api.day.app/xxx`（会自动拆出 server 和 key）。
- `notify.*` 控制哪几种状态推手机。只想在结束时知道，就关掉 `running` 和 `waiting`。
- `cooldownMs` 同一会话同一状态的最小推送间隔，防抖。
- `includeLastMessage` 结束时把最后一段回复（前 160 字）带进推送。
- `notifySubagent` 是否也推子会话。默认关，建议保持。
- `timeoutMs` 单次推送超时；失败会重试 2 次（1.2s、2.4s 退避）。

改完保存即在下次事件生效（插件会检测文件 mtime 热加载），不用重装。

## 四、状态文件

`~/.dsh/dsh-status-bark/state.json`：

```json
{
  "plugin": "dsh-status-bark",
  "status": "fault",
  "statusText": "运行故障",
  "detail": "my-app 故障：HTTP 429 rate limited",
  "project": "my-app",
  "cwd": "/home/me/projects/my-app",
  "sessionId": "sess-abc123",
  "turn": 3,
  "durationMs": 134000,
  "updatedAt": 1764576000000,
  "counters": { "running": 2, "waiting": 1, "finished": 0, "fault": 1 },
  "history": [ { "ts": 1764576000000, "status": "fault", "project": "my-app", "detail": "...", "durationMs": 134000 } ]
}
```

`history` 保留最近 100 条。桌面窗口就靠这个文件显示状态灯和历史。

## 五、自定义配置位置

在对应 profile 的 `cordis.patch.yml` 里指定：

```yaml
- id: dsh-status-bark
  config:
    configFile: /absolute/path/config.json
```

## 六、卸载

```bash
dsh plugin --profile web remove dsh-status-bark
```

配置和 `state.json` 留在 `~/.dsh/dsh-status-bark/`，不想要就整个目录删掉。

## 七、出问题先看这三处

1. `events.log` 最后几行——有没有「推送失败 / 推送异常」。
2. `state.json` 的 `updatedAt` 有没有在动——不动说明事件没进来（版本不匹配或插件没挂上）。
3. 手动 `node test-push.mjs`——单独验证 Bark Key。

插件里所有异常都被 try/catch 吃掉并写日志，不会因为推送失败影响你的 agent 任务。
