<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { selectEvents, summarize } from '../utils/collaboration.js'

const props = defineProps({
  events: { type: Array, default: () => [] },
  replay: Boolean,
  truncated: Boolean,
})
const task = ref('')
const tasks = computed(() => [...new Set(props.events.flatMap(e => [e.parent_task_id, e.task_id]).filter(Boolean))])
const filtered = computed(() => selectEvents(props.events, task.value))
const position = ref(null)
const playing = ref(false)
const count = computed(() => filtered.value.length)
const cursor = computed(() => position.value ?? count.value)
const visible = computed(() => filtered.value.slice(0, cursor.value))
const stats = computed(() => summarize(visible.value))
let timer
function seek(index) {
  clearInterval(timer)
  playing.value = false
  position.value = index == null ? null : Math.max(0, Math.min(count.value, index))
}
function play() {
  if (playing.value) return seek(cursor.value)
  if (cursor.value === count.value) position.value = 0
  playing.value = true
  timer = setInterval(() => {
    if (cursor.value + 1 >= count.value) seek(null)
    else position.value = cursor.value + 1
  }, 750)
}
watch(task, () => seek(null))
watch(() => props.events[0]?.run_id, () => {
  task.value = ''
  seek(null)
})
onUnmounted(() => clearInterval(timer))
const kinds = { ask: '补查', revision: '修订', delegate: '委派', send: '通知', decision: '协作决策' }
const phases = {
  requested: '发起', received: '接收', reply: '已回复', delivered: '已送达',
  timeout: '超时', failed: '失败', blocked: '已拦截', cancelled: '已取消',
}
const reasons = {
  conflict: '消息 ID 冲突', cycle: '循环调用', depth: '超出层数',
  blocked: '权限或内容限制', approval: '需要审批', budget: '预算限制',
}
function time(ms) {
  return new Date(ms).toLocaleTimeString('zh-CN', { hour12: false })
}
</script>

<template>
  <section v-if="events.length" class="rounded-lg border border-sky-400/20 p-3 space-y-3 text-xs text-gray-300">
    <div class="flex items-center justify-between gap-2 flex-wrap">
      <h4 class="font-medium text-sky-200">{{ replay ? '协作回放' : '协作时间线' }}</h4>
      <select v-model="task" aria-label="筛选协作任务"
        class="bg-surface-900 border border-gray-700 rounded px-2 py-1 min-w-0 max-w-full sm:max-w-[60%]">
        <option value="">全部任务</option>
        <option v-for="id in tasks" :key="id" :value="id">{{ id }}</option>
      </select>
    </div>
    <p v-if="truncated" class="text-amber-300">历史记录已截断，统计仅覆盖保留的事件。</p>
    <div v-if="replay" class="controls flex items-center gap-2 flex-wrap">
      <button type="button" @click="play">{{ playing ? '暂停' : '播放' }}</button>
      <button type="button" :disabled="!cursor" @click="seek(cursor - 1)">上一步</button>
      <input type="range" class="min-w-16 w-24 flex-1 accent-sky-400" :value="cursor"
        min="0" :max="count" aria-label="协作回放进度" @input="seek(Number($event.target.value))" />
      <button type="button" :disabled="cursor >= count" @click="seek(cursor + 1)">下一步</button>
      <button type="button" @click="seek(null)">末尾</button>
      <output class="tabular-nums">{{ cursor }} / {{ count }}</output>
    </div>
    <dl class="grid grid-cols-2 sm:grid-cols-3 gap-2 text-[11px] tabular-nums">
      <div><dt>消息 / 请求</dt><dd>{{ stats.messages }} / {{ stats.requests }}</dd></div>
      <div><dt>协作轮次</dt><dd>{{ stats.rounds }}</dd></div>
      <div><dt>累计请求耗时</dt><dd>{{ stats.duration }} ms</dd></div>
      <div><dt>决策 Token</dt><dd>{{ stats.tokens ?? '—' }}
        <span v-if="stats.measured < stats.rounds">（{{ stats.measured }}/{{ stats.rounds }} 轮有记录）</span>
      </dd></div>
      <div><dt>请求成功率</dt><dd>{{ stats.successRate }}
        <span v-if="stats.completed">（{{ stats.successes }}/{{ stats.completed }}）</span>
      </dd></div>
      <div><dt>拦截</dt><dd :class="{ 'text-amber-300': stats.blocked }">{{ stats.blocked }}</dd></div>
    </dl>
    <ul v-if="stats.routes.length" class="space-y-1.5" aria-label="协作拓扑">
      <li v-for="edge in stats.routes" :key="edge.key" class="flex items-center gap-2 text-[11px]">
        <span class="node">{{ edge.from }}</span>
        <span class="flex-1 text-center text-gray-400 border-b border-gray-600">
          {{ edge.requests }} 次 →
          <span v-if="edge.pending" class="text-sky-300">{{ edge.pending }} 进行中</span>
          <span v-if="edge.errors" class="text-amber-300">{{ edge.errors }} 未成功</span>
        </span>
        <span class="node">{{ edge.to }}</span>
      </li>
    </ul>
    <div class="max-h-64 overflow-auto divide-y divide-gray-700/60" aria-label="协作事件，最新在前">
      <details v-for="e in [...visible].reverse()" :key="e.event_id" class="py-1.5 break-all">
        <summary class="cursor-pointer leading-5">
          <span class="text-gray-400 tabular-nums">{{ time(e.timestamp_ms) }}</span>
          {{ e.sender }} <span v-if="e.receiver">→ {{ e.receiver }}</span>
          {{ kinds[e.kind] }}
          <span v-if="e.phase === 'round'">第 {{ e.round }} 轮 · {{ e.tokens ?? '—' }} Token</span>
          <span v-else :class="['reply','delivered'].includes(e.phase) ? 'text-emerald-300' :
            ['requested','received'].includes(e.phase) ? 'text-sky-300' : 'text-amber-300'">
            {{ phases[e.phase] }} {{ reasons[e.reason] }}
          </span>
          <span v-if="e.duration_ms != null" class="text-gray-400">{{ e.duration_ms }} ms</span>
        </summary>
        <div class="mt-1 pl-3 text-[11px] text-gray-400 font-mono select-text">
          <div>运行 {{ e.run_id }}</div>
          <div>任务 <span v-if="e.parent_task_id">{{ e.parent_task_id }} → </span>{{ e.task_id }}</div>
          <div v-if="e.span_id">执行链 {{ e.span_id }}</div>
          <div v-if="e.message_id">消息 {{ e.message_id }}</div>
          <div v-if="e.reply_id">回复 {{ e.reply_id }}</div>
        </div>
      </details>
    </div>
  </section>
</template>

<style scoped>
.controls button { padding: 3px 6px; border-radius: 4px; background: rgb(148 163 184 / 12%); }
.controls button:disabled { opacity: 0.4; }
.controls button:enabled:hover { color: #bae6fd; }
dt { color: #9ca3af; }
dd { color: #e5e7eb; font-weight: 500; }
.node { max-width: 36%; overflow-wrap: anywhere; border-radius: 4px; padding: 3px 6px;
  background: rgb(56 189 248 / 10%); color: #bae6fd; }
</style>
