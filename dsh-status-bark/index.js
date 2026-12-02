/**
 * dsh-status-bark —— DeepSeek Harness 状态监测与手机推送插件
 *
 * 状态判定全部来自 DSH 会话事件，不轮询进程、不猜日志：
 *   turn/start                        → 运行中
 *   turn/end  reason.kind=completed   → 运行结束
 *   turn/end  reason.kind=error
 *             | max-tokens | blocked  → 运行故障
 *   approval/asked                    → 等待中（等你授权）
 *   user-questions/request            → 等待中（等你回答）
 *
 * 每次状态变化：
 *   1) 通过 Bark 推送到 iPhone
 *   2) 写 state.json（给桌面 GUI 读）
 *   3) 追加一行到 events.log
 */
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

export const name = 'dsh-status-bark'
export const inject = ['workingDirectory']

const VERSION = '1.0.0'
const DSH_HOME = process.env.DSH_HOME || path.join(os.homedir(), '.dsh')
const HOME_DIR = path.join(DSH_HOME, 'dsh-status-bark')

const DEFAULT_CONFIG = {
  bark: {
    key: '',
    server: 'https://api.day.app',
    group: 'DeepSeek Harness',
    sound: 'minuet',
    level: 'timeSensitive',
    icon: '',
  },
  notify: {
    running: true,
    waiting: true,
    finished: true,
    fault: true,
  },
  cooldownMs: 5000,
  includeLastMessage: true,
  notifySubagent: false,
  statePath: '',
  logPath: '',
  timeoutMs: 8000,
}

const STATUS_TEXT = {
  idle: '待命 / 未运行',
  running: '运行中',
  waiting: '等待处理',
  finished: '运行结束',
  fault: '运行故障',
}
const STATUS_ICON = { running: '▶️', waiting: '⏳', finished: '✅', fault: '⚠️', idle: '·' }

// ---------------------------------------------------------------- 配置
function deepMerge(base, extra) {
  const out = Array.isArray(base) ? [...base] : { ...base }
  for (const [k, v] of Object.entries(extra || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v) && base && typeof base[k] === 'object') {
      out[k] = deepMerge(base[k], v)
    } else if (v !== undefined) {
      out[k] = v
    }
  }
  return out
}

function configPath(config = {}) {
  return config.configFile || config.configPath ||
    process.env.DSH_STATUS_BARK_CONFIG ||
    path.join(HOME_DIR, 'config.json')
}

export function loadConfig(config = {}) {
  const file = configPath(config)
  let raw = {}
  try {
    raw = JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch (err) {
    if (err.code !== 'ENOENT') log(config, `配置读取失败：${err.message}`)
  }
  const merged = deepMerge(DEFAULT_CONFIG, raw || {})
  if (config.bark) merged.bark = deepMerge(merged.bark, config.bark)
  if (config.notify) merged.notify = deepMerge(merged.notify, config.notify)
  // 允许只填 key，也允许整段粘贴 https://api.day.app/xxx
  const k = String(merged.bark.key || '').trim()
  if (/^https?:\/\//i.test(k)) {
    try {
      const u = new URL(k)
      merged.bark.server = `${u.protocol}//${u.host}`
      merged.bark.key = u.pathname.replace(/^\/+|\/+$/g, '')
    } catch { /* 保持原样，推送时会报错 */ }
  }
  return { config: merged, file }
}

// ---------------------------------------------------------------- 文件
function ensureDir(dir) {
  try { fs.mkdirSync(dir, { recursive: true }) } catch { /* ignore */ }
}

function writeJsonAtomic(file, value) {
  ensureDir(path.dirname(file))
  const tmp = `${file}.${process.pid}.tmp`
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2), 'utf8')
  fs.renameSync(tmp, file)
}

function log(config, line) {
  const file = config?.logPath || path.join(HOME_DIR, 'events.log')
  try {
    ensureDir(path.dirname(file))
    let size = 0
    try { size = fs.statSync(file).size } catch { /* 新文件 */ }
    if (size > 1024 * 1024) fs.writeFileSync(file, '', 'utf8')
    fs.appendFileSync(file, `[${new Date().toISOString()}] ${line}\n`, 'utf8')
  } catch { /* 日志失败不影响主流程 */ }
}

// ---------------------------------------------------------------- Bark
function barkUrl(bark) {
  const server = String(bark.server || 'https://api.day.app').replace(/\/+$/, '')
  const key = String(bark.key || '').trim().replace(/^\/+/, '')
  if (!key) throw new Error('未配置 Bark Key')
  /** @type {URLSearchParams} */
  const q = new URLSearchParams()
  if (bark.group) q.set('group', bark.group)
  if (bark.sound) q.set('sound', bark.sound)
  if (bark.level) q.set('level', bark.level)
  if (bark.icon) q.set('icon', bark.icon)
  q.set('isArchive', '1')
  return `${server}/${key}/${encodeURIComponent(bark.title || 'DSH')}/${encodeURIComponent(bark.body || '')}?${q}`
}

/**
 * 发送一条 Bark 推送。失败会重试 2 次（共 3 次）。
 * @returns {Promise<{ok:boolean, attempts:number, detail:string}>}
 */
export async function sendBark(bark, title, body, options = {}) {
  const timeoutMs = options.timeoutMs || 8000
  const attemptsMax = options.attempts || 3
  let detail = ''
  for (let attempt = 1; attempt <= attemptsMax; attempt++) {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeoutMs)
    try {
      const url = barkUrl({ ...bark, title, body })
      const res = await fetch(url, { signal: controller.signal, headers: { 'User-Agent': `dsh-status-bark/${VERSION}` } })
      clearTimeout(timer)
      const text = await res.text()
      if (!res.ok) throw new Error(`HTTP ${res.status}: ${text.slice(0, 120)}`)
      let json = null
      try { json = JSON.parse(text) } catch { /* 兼容自建服务返回纯文本 */ }
      if (json && String(json.code) !== '200') throw new Error(`Bark code=${json.code} ${json.message || ''}`)
      return { ok: true, attempts: attempt, detail: 'ok' }
    } catch (err) {
      clearTimeout(timer)
      detail = err.name === 'AbortError' ? `超时 ${timeoutMs}ms` : err.message
      if (attempt < attemptsMax) await new Promise(r => setTimeout(r, 1200 * attempt))
    }
  }
  return { ok: false, attempts: attemptsMax, detail }
}

// ---------------------------------------------------------------- 工具
function clock(ts = Date.now()) {
  const d = new Date(ts)
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}

function humanDuration(ms) {
  if (!Number.isFinite(ms) || ms < 0) return '—'
  const s = Math.floor(ms / 1000)
  if (s < 60) return `${s} 秒`
  if (s < 3600) return `${Math.floor(s / 60)} 分 ${s % 60} 秒`
  return `${Math.floor(s / 3600)} 小时 ${Math.floor((s % 3600) / 60)} 分`
}

function projectOf(session, ctx) {
  let cwd = ''
  try { cwd = ctx?.workingDirectory?.get?.(session) || '' } catch { /* ignore */ }
  cwd = cwd || session?.header?.cwd || ''
  return { cwd, project: cwd ? path.basename(cwd) : '未知项目' }
}

function lastText(content) {
  if (!Array.isArray(content)) return ''
  const text = content
    .filter(b => b && b.type === 'text' && typeof b.text === 'string')
    .map(b => b.text)
    .join('')
    .trim()
  return text.replace(/\s+/g, ' ').slice(0, 160)
}

// ---------------------------------------------------------------- 插件主体
export function apply(ctx, config = {}) {
  const { config: cfgInit, file: cfgFile } = loadConfig(config)
  const statePath = cfgInit.statePath || path.join(HOME_DIR, 'state.json')
  const turns = new Map()        // sessionId -> { startedAt, turn, lastText }
  const approvals = new Map()    // sessionId -> Set(callId)
  const lastPush = new Map()     // `${sessionId}|${status}` -> ts
  let cfg = cfgInit
  let cfgMtime = 0
  let status = 'idle'
  let detail = '插件已加载，等待第一轮任务'
  let disposed = false
  let counters = { running: 0, waiting: 0, finished: 0, fault: 0 }
  const history = []

  try { cfgMtime = fs.statSync(cfgFile).mtimeMs } catch { /* 无配置文件 */ }

  function refreshConfig() {
    try {
      const m = fs.statSync(cfgFile).mtimeMs
      if (m !== cfgMtime) {
        cfg = loadConfig(config).config
        cfgMtime = m
        log(cfg, '配置已热更新')
      }
    } catch { /* 忽略 */ }
  }

  function snapshot(patch = {}) {
    return {
      plugin: 'dsh-status-bark',
      version: VERSION,
      updatedAt: Date.now(),
      status,
      statusText: STATUS_TEXT[status] || status,
      detail,
      counters: { ...counters },
      history: history.slice(-100),
      ...patch,
    }
  }

  function persist(patch) {
    try {
      writeJsonAtomic(statePath, snapshot(patch))
    } catch (err) {
      log(cfg, `state.json 写入失败：${err.message}`)
    }
  }

  function push(statusKey, payload, meta) {
    if (!cfg.notify?.[statusKey]) {
      log(cfg, `推送跳过（${statusKey} 已关闭）`)
      return
    }
    const now = Date.now()
    const dkey = `${meta.sessionId}|${statusKey}`
    if (now - (lastPush.get(dkey) || 0) < (cfg.cooldownMs || 0)) return
    lastPush.set(dkey, now)

    const title = `${STATUS_ICON[statusKey] || ''} DSH · ${STATUS_TEXT[statusKey]}`
    const lines = [
      `${meta.project}${meta.turn ? ` ｜ 第 ${meta.turn} 轮` : ''}`,
      meta.durationMs ? `用时 ${humanDuration(meta.durationMs)}` : '',
      payload,
    ].filter(Boolean)
    const body = lines.join('\n').slice(0, 900)

    void sendBark(cfg.bark, title, body, { timeoutMs: cfg.timeoutMs })
      .then(r => {
        if (r.ok) log(cfg, `推送成功 ${statusKey} ${meta.sessionId.slice(0, 8)}`)
        else log(cfg, `推送失败 ${statusKey}：${r.detail}`)
      })
      .catch(err => log(cfg, `推送异常：${err.message}`))
  }

  function setStatus(next, message, extra = {}) {
    const changed = next !== status
    status = next
    detail = String(message).replace(/\s+/g, ' ').trim().slice(0, 400)
    if (changed && counters[next] !== undefined) counters[next] += 1
    if (changed) {
      history.push({
        ts: Date.now(),
        status: next,
        statusText: STATUS_TEXT[next],
        project: extra.project || '',
        sessionId: extra.sessionId || '',
        detail: message,
        durationMs: extra.durationMs || 0,
      })
    }
    persist({
      project: extra.project || '',
      cwd: extra.cwd || '',
      sessionId: extra.sessionId || '',
      turn: extra.turn || 0,
      durationMs: extra.durationMs || 0,
    })
    if (changed) log(cfg, `状态 → ${STATUS_TEXT[next]} ｜ ${message}`)
    return changed
  }

  // 会话事件
  ctx.on('session/event', (session, event) => {
    if (disposed || !session?.header?.id) return
    if (!cfg.notifySubagent && session.header.origin === 'subagent') return
    try {
      refreshConfig()
      const sid = session.header.id
      const { cwd, project } = projectOf(session, ctx)
      const data = event?.data || {}

      if (event.type === 'assistant/message') {
        const text = lastText(data.message?.content)
        if (text) {
          const rec = turns.get(sid) || { startedAt: Date.now(), turn: 0, lastText: '' }
          rec.lastText = text
          turns.set(sid, rec)
        }
        return
      }

      if (event.type === 'turn/start') {
        const rec = { startedAt: Date.now(), turn: Number(data.turn) || 0, lastText: '' }
        turns.set(sid, rec)
        approvals.delete(sid)
        const changed = setStatus('running', `${project} 开始执行${rec.turn ? `第 ${rec.turn} 轮` : ''}`, {
          project, cwd, sessionId: sid, turn: rec.turn,
        })
        if (changed) {
          push('running', `${clock()} 开始运行`, { project, sessionId: sid, turn: rec.turn })
        }
        return
      }

      if (event.type === 'turn/end') {
        const rec = turns.get(sid) || { startedAt: Date.now(), turn: Number(data.turn) || 0, lastText: '' }
        const durationMs = Date.now() - rec.startedAt
        const reason = data.reason?.kind || 'unknown'
        approvals.delete(sid)

        if (reason === 'completed') {
          const tail = cfg.includeLastMessage && rec.lastText ? rec.lastText : ''
          const changed = setStatus('finished', `${clock()} 正常结束，用时 ${humanDuration(durationMs)}`, {
            project, cwd, sessionId: sid, turn: rec.turn, durationMs,
          })
          if (changed) {
            push('finished', `${clock()} 完成，用时 ${humanDuration(durationMs)}${tail ? `\n${tail}` : ''}`, {
              project, sessionId: sid, turn: rec.turn, durationMs,
            })
          }
        } else if (reason === 'error' || reason === 'max-tokens' || reason === 'blocked') {
          const why = data.reason?.error?.message ||
            (reason === 'max-tokens' ? '达到输出 token 上限' : reason === 'blocked' ? '被拦截' : '未正常完成')
          const changed = setStatus('fault', `${clock()} 故障：${String(why).slice(0, 300)}`, {
            project, cwd, sessionId: sid, turn: rec.turn, durationMs,
          })
          if (changed) {
            push('fault', `${clock()} 出错：${String(why).slice(0, 300)}`, {
              project, sessionId: sid, turn: rec.turn, durationMs,
            })
          }
        } else {
          // interrupted / aborted 等：只更新状态，不推送
          setStatus('idle', `${clock()} 本轮已中断（${reason}）`, { project, cwd, sessionId: sid })
        }
        turns.delete(sid)
      }
    } catch (err) {
      log(cfg, `事件处理异常：${err.stack || err.message}`)
    }
  }, { prepend: true })

  // 等待授权
  ctx.on('approval/asked', (session, payload) => {
    if (disposed || !session?.header?.id) return
    if (!cfg.notifySubagent && session.header.origin === 'subagent') return
    try {
      refreshConfig()
      const sid = session.header.id
      const { cwd, project } = projectOf(session, ctx)
      const id = payload?.id || payload?.callId
      const set = approvals.get(sid) || new Set()
      if (id) set.add(id)
      approvals.set(sid, set)
      const tool = payload?.toolName ? `工具 ${payload.toolName}` : '操作'
      const why = payload?.reason ? `：${String(payload.reason).slice(0, 160)}` : ''
      const changed = setStatus('waiting', `${clock()} 等待你授权${tool}${why}`, {
        project, cwd, sessionId: sid, turn: turns.get(sid)?.turn || 0,
      })
      if (changed) {
        push('waiting', `${clock()} 需要你确认${tool}${why}`, { project, sessionId: sid })
      }
    } catch (err) {
      log(cfg, `授权事件异常：${err.message}`)
    }
  })

  // 等待回答（提问卡片）
  ctx.on('user-questions/request', async (request, next) => {
    if (disposed) return next()
    try {
      refreshConfig()
      const session = request?.agent?.session
      const sid = session?.header?.id
      if (sid && (cfg.notifySubagent || session.header.origin !== 'subagent') && request?.questions?.length) {
        const { cwd, project } = projectOf(session, ctx)
        const first = request.questions[0]
        const q = String(first?.question || first?.title || first?.header || '').slice(0, 160)
        const changed = setStatus('waiting', `${clock()} 等待你回答${q ? `：${q}` : ''}`, {
          project, cwd, sessionId: sid, turn: turns.get(sid)?.turn || 0,
        })
        if (changed) push('waiting', `${clock()} 有问题等你回答${q ? `：${q}` : ''}`, { project, sessionId: sid })
      }
    } catch (err) {
      log(cfg, `提问事件异常：${err.message}`)
    }
    return next()
  }, { prepend: true })

  ctx.on('agent/disposed', ({ agent }) => {
    const sid = agent?.session?.header?.id
    if (sid) {
      turns.delete(sid)
      approvals.delete(sid)
    }
  })

  // 收尾：把最终状态落盘，标记插件已卸载
  ctx.effect(() => () => {
    disposed = true
    try {
      persist({ disposedAt: Date.now() })
    } catch { /* ignore */ }
    log(cfg, '插件已卸载')
  }, 'dsh-status-bark: flush state')

  persist({ startedAt: Date.now() })
  log(cfg, `插件已加载 v${VERSION}，配置 ${cfgFile}，状态文件 ${statePath}`)

  return {
    get status() { return status },
    get config() { return cfg },
  }
}
