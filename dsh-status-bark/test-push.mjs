#!/usr/bin/env node
/**
 * 不启动 DSH 也能验证 Bark 配置：
 *   node test-push.mjs
 * 会读同一份 config.json，发一条测试推送。
 */
import { loadConfig, sendBark } from './index.js'

const { config, file } = loadConfig()
console.log(`配置文件：${file}`)
console.log(`Bark 服务器：${config.bark.server}`)
console.log(`Bark Key：${config.bark.key ? config.bark.key.slice(0, 6) + '…' : '（未填）'}`)

if (!config.bark.key) {
  console.error('\n❌ 还没有填 Bark Key。把 config.example.json 复制成 config.json，填好再试：')
  console.error(`   cp config.example.json "${file}"`)
  process.exit(1)
}

const r = await sendBark(
  config.bark,
  '✅ DSH · 测试通知',
  `dsh-status-bark 测试推送\n时间 ${new Date().toLocaleString('zh-CN')}\n收到这条就说明配置通了。`,
  { timeoutMs: config.timeoutMs },
)

if (r.ok) {
  console.log(`\n✅ 推送成功（第 ${r.attempts} 次尝试）`)
} else {
  console.error(`\n❌ 推送失败：${r.detail}`)
  console.error('检查项：Key 是否正确、手机是否联网、Bark 是否给了通知权限。')
  process.exit(1)
}
