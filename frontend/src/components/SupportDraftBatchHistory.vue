<script setup>
import { computed, ref, watch } from 'vue'
import SupportReplayResult from './SupportReplayResult.vue'

const props = defineProps({
  draftId: { type: String, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  formatTime: { type: Function, required: true },
  products: { type: Object, required: true },
  channels: { type: Object, required: true },
  canAttach: Boolean,
  attachedRunId: { type: Number, default: null },
  busy: Boolean,
})
const emit = defineEmits(['download-report', 'attach-run', 'restore-selection'])

const basePath = `/rules/drafts/${props.draftId}/quality/scenarios/batch/runs`
const runs = ref(null)
const nextBefore = ref(null)
const opened = ref(null)
const extraMatches = ref([])
const nextMatchBefore = ref(null)
const searchedMatches = ref(false)
const noPrevious = ref(false)
const otherRunId = ref('')
const comparison = ref(null)
const turnFilter = ref('all')
const keyword = ref('')
const searchTerm = computed(() => keyword.value.trim().toLowerCase())
function matchesText(text) {
  return typeof text === 'string' && text.toLowerCase().includes(searchTerm.value)
}
function matchesCitation(citation) {
  return Boolean(searchTerm.value && citation && [
    citation.rule_id, citation.excerpt, citation.snapshot_id, citation.chunk_id,
  ].some(matchesText))
}
const productFilter = ref('')
const channelFilter = ref('')
const hasFilters = computed(() => Boolean(
  searchTerm.value || turnFilter.value !== 'all' || productFilter.value || channelFilter.value
))
const visibleChanges = computed(() => {
  const changes = comparison.value?.changes || []
  if (!hasFilters.value) return changes
  const matching = changes.filter(entry =>
    (!productFilter.value || entry.product === productFilter.value) &&
    (!channelFilter.value || entry.channel === channelFilter.value))
  return matching.map(entry => ({
    ...entry,
    turns: entry.turns.filter(turn => {
      if (searchTerm.value && ![entry.scenario.name, turn.query, turn.previous.text, turn.current.text].some(matchesText)
        && !matchesCitation(turn.previous.citation) && !matchesCitation(turn.current.citation)) return false
      if (turnFilter.value === 'all') return true
      if (turnFilter.value === 'citation') return turn.change === 'citation'
      if (turnFilter.value === 'new') return turn.new_handoff
      return turn.left_handoff
    }),
  })).filter(entry => entry.turns.length)
})
const visibleTurnCount = computed(() => visibleChanges.value.reduce((sum, entry) => sum + entry.turns.length, 0))
const openedSummary = computed(() => runs.value?.find(run => run.id === opened.value?.id))
const comparableRuns = computed(() => {
  if (!opened.value) return []
  const scenarioIds = new Set(opened.value.report.results.map(entry => entry.scenario.id))
  const local = runs.value.filter(run => run.id !== opened.value.id &&
    run.scenarios.length === scenarioIds.size && run.scenarios.every(scenario => scenarioIds.has(scenario.id)))
  const byId = new Map([...local, ...extraMatches.value].map(run => [run.id, run]))
  return [...byId.values()].sort((a, b) => b.id - a.id)
})

watch(opened, () => {
  extraMatches.value = []
  nextMatchBefore.value = null
  searchedMatches.value = false
  noPrevious.value = false
  otherRunId.value = ''
  comparison.value = null
})
watch(otherRunId, () => { comparison.value = null })
function clearFilters() {
  turnFilter.value = 'all'
  keyword.value = ''
  productFilter.value = ''
  channelFilter.value = ''
}
watch(comparison, clearFilters)

async function loadHistory(before = null) {
  await props.perform(async () => {
    const path = before ? `${basePath}?before=${before}` : basePath
    const page = await props.request(path)
    runs.value = before ? [...runs.value, ...page.runs] : page.runs
    nextBefore.value = page.next_before
    if (!before) opened.value = null
  })
}

async function openRun(runId) {
  await props.perform(async () => {
    opened.value = await props.request(`${basePath}/${runId}`)
  })
}

async function loadMatches() {
  await props.perform(async () => {
    const search = new URLSearchParams({ matching_run_id: opened.value.id })
    if (nextMatchBefore.value) search.set('before', nextMatchBefore.value)
    const page = await props.request(`${basePath}?${search}`)
    extraMatches.value.push(...page.runs)
    nextMatchBefore.value = page.next_before
    searchedMatches.value = true
  })
}

async function fetchComparison() {
  const search = new URLSearchParams({ with_run_id: otherRunId.value })
  comparison.value = await props.request(`${basePath}/${opened.value.id}/compare?${search}`)
}

async function comparePrevious() {
  await props.perform(async () => {
    const id = opened.value.id
    const search = new URLSearchParams({ matching_run_id: id, before: id, limit: 1 })
    const { runs: [previous] } = await props.request(`${basePath}?${search}`)
    if (!previous) {
      noPrevious.value = true
      return
    }
    if (!comparableRuns.value.some(run => run.id === previous.id)) extraMatches.value.push(previous)
    otherRunId.value = previous.id
    await fetchComparison()
  })
}

async function downloadComparison(filtered = false) {
  const { before_run_id: before, after_run_id: after } = comparison.value
  await props.perform(async () => {
    const path = `${basePath}/${before}/compare/report?with_run_id=${after}`
    const selection = filtered ? {
      turns: visibleChanges.value.flatMap(entry =>
        entry.turns.map(turn => ({ scenario_id: entry.scenario.id, turn: turn.turn }))),
    } : undefined
    const content = await props.request(path, filtered ? 'post' : 'get', selection)
    emit('download-report', content, `customer-comparison-${before}-${after}${filtered ? '-filtered' : ''}.md`)
  })
}

async function downloadRun() {
  await props.perform(async () => {
    const runId = opened.value.id
    const content = await props.request(`${basePath}/${runId}/report`)
    emit('download-report', content, `customer-scenarios-run-${runId}.md`)
  })
}
</script>

<template>
  <section class="history" aria-label="历史批量复测">
    <button type="button" :disabled="busy" @click="loadHistory()">
      {{ runs ? '刷新历史复测' : '查看历史复测' }}
    </button>
    <template v-if="runs">
      <p v-if="!runs.length" role="status">暂无已保存的批量复测。</p>
      <ul v-else>
        <li v-for="run in runs" :key="run.id">
          <button type="button" :disabled="busy" :aria-pressed="opened?.id === run.id" @click="openRun(run.id)">
            复测记录 #{{ run.id }} · {{ formatTime(run.saved_at) }} · {{ run.scenarios.length }} 个场景
          </button>
          <small>{{ run.changed_scenarios }} 个场景有变化 · 新增转人工 {{ run.new_handoffs }} 轮</small>
        </li>
      </ul>
      <button v-if="nextBefore" type="button" :disabled="busy" @click="loadHistory(nextBefore)">加载更早记录</button>
    </template>
    <section v-if="opened" :key="opened.id" class="report" aria-label="已保存复测详情">
      <h4>复测记录 #{{ opened.id }}</h4>
      <p>{{ opened.report.changed_turns }} 轮有变化 · 新增转人工 {{ opened.report.new_handoffs }} 轮</p>
      <button type="button" :disabled="busy" @click="downloadRun">下载已保存复测报告</button>
      <template v-if="canAttach">
        <button type="button" :disabled="busy"
          @click="emit('restore-selection', opened.report.results.map(entry => entry.scenario.id))">恢复该批场景的勾选</button>
        <button v-if="openedSummary?.publication_eligible" type="button"
          :disabled="busy || attachedRunId === opened.id" @click="emit('attach-run', openedSummary)">
          {{ attachedRunId === opened.id ? '已选为发布附件' : '作为发布附件' }}
        </button>
        <p v-else class="muted">草稿或规则目录已有更新，重新复测并保存后可绑定。</p>
      </template>
      <div class="compare-controls">
        <small v-if="noPrevious" role="status">没有更早的同组记录。</small>
        <button v-else type="button" :disabled="busy" @click="comparePrevious">与上一次同组记录对照</button>
        <button v-if="!searchedMatches || nextMatchBefore" type="button" :disabled="busy" @click="loadMatches">
          {{ searchedMatches ? '加载更早同组记录' : '跨页查找同组记录' }}
        </button>
        <small role="status">
          {{ searchedMatches && !nextMatchBefore ? '全部历史中有' : '已加载' }} {{ comparableRuns.length }} 条同组记录
        </small>
      </div>
      <div v-if="comparableRuns.length" class="compare-controls">
        <label>对照记录
          <select v-model="otherRunId" :disabled="busy">
            <option value="">选择相同场景的记录</option>
            <option v-for="run in comparableRuns" :key="run.id" :value="run.id">
              #{{ run.id }} · {{ formatTime(run.saved_at) }}
            </option>
          </select>
        </label>
        <button type="button" :disabled="busy || !otherRunId" @click="perform(fetchComparison)">对照草稿答复</button>
      </div>
      <section v-if="comparison" class="differences" aria-label="历史复测差异">
        <h4>记录 #{{ comparison.before_run_id }} 至 #{{ comparison.after_run_id }}</h4>
        <button type="button" :disabled="busy" @click="downloadComparison()">下载全部差异报告</button>
        <p role="status">对照 {{ comparison.scenario_count }} 个场景，{{ comparison.changed_turns }} 轮有变化 ·
          新增转人工 {{ comparison.new_handoffs }} 轮 · 取消转人工 {{ comparison.left_handoffs }} 轮 ·
          仅引用变化 {{ comparison.citation_only }} 轮</p>
        <p v-if="!comparison.changes.length">草稿答复与引用无变化。</p>
        <div v-else class="compare-controls">
          <label>筛选变化轮次
            <select v-model="turnFilter">
              <option value="all">全部变化</option>
              <option value="new">新增转人工</option>
              <option value="left">取消转人工</option>
              <option value="citation">仅引用变化</option>
            </select>
          </label>
          <label>对照商品
            <select v-model="productFilter">
              <option value="">全部商品</option>
              <option v-for="(name, id) in products" :key="id" :value="id">{{ name }}</option>
            </select>
          </label>
          <label>对照渠道
            <select v-model="channelFilter">
              <option value="">全部渠道</option>
              <option v-for="(name, id) in channels" :key="id" :value="id">{{ name }}</option>
            </select>
          </label>
          <label>搜索差异
            <input v-model="keyword" type="search" placeholder="场景、提问、答复或引用" />
          </label>
          <button v-if="hasFilters" type="button" @click="clearFilters">清除差异筛选</button>
        </div>
        <p v-if="visibleChanges.length" role="status">当前显示 {{ visibleChanges.length }} 个场景，{{ visibleTurnCount }} 轮变化</p>
        <button v-if="hasFilters && visibleTurnCount" type="button" :disabled="busy" @click="downloadComparison(true)">
          下载当前筛选结果
        </button>
        <button v-if="canAttach && visibleChanges.length" type="button" :disabled="busy"
          @click="emit('restore-selection', visibleChanges.map(entry => entry.scenario.id))">
          仅勾选当前差异场景
        </button>
        <p v-if="comparison.changes.length && !visibleChanges.length" role="status">没有匹配的变化轮次。</p>
        <details v-for="entry in visibleChanges" :key="entry.scenario.id" open>
          <summary>{{ entry.scenario.name }} · {{ entry.evaluation_date }}</summary>
          <p class="muted">顾客 {{ entry.buyer.toUpperCase() }} · {{ products[entry.product] }} · {{ channels[entry.channel] }}</p>
          <div v-for="turn in entry.turns" :key="turn.turn" class="turn">
            <strong>第 {{ turn.turn }} 轮 · {{ turn.query }}</strong>
            <p v-if="turn.new_handoff" class="muted">新增转人工</p>
            <p v-else-if="turn.left_handoff" class="muted">取消转人工</p>
            <p v-else class="muted">{{ turn.change === 'citation' ? '仅引用变化' : '回复变化' }}</p>
            <dl>
              <template v-for="[label, reply] in [['较早草稿', turn.previous], ['较晚草稿', turn.current]]" :key="label">
                <dt>{{ label }}</dt>
                <dd>
                  <p>{{ reply.text }}</p>
                  <p v-if="reply.citation" class="muted">
                    规则 {{ reply.citation.rule_id }} · 核对日期 {{ reply.citation.effective_date }}
                    · {{ reply.citation.start }} 生效<span v-if="reply.citation.end">，{{ reply.citation.end }} 起失效</span>
                  </p>
                  <details v-if="reply.citation" class="muted"
                    :open="turn.change === 'citation' || matchesCitation(reply.citation)">
                    <summary>引用原文与编号</summary>
                    <p>{{ reply.citation.excerpt }}</p>
                    <p>快照 {{ reply.citation.snapshot_id }} · 片段 {{ reply.citation.chunk_id }}</p>
                  </details>
                </dd>
              </template>
            </dl>
          </div>
        </details>
      </section>
      <details v-for="entry in opened.report.results" :key="entry.scenario.id">
        <summary>{{ entry.scenario.name }} · {{ entry.evaluation_date }}</summary>
        <SupportReplayResult :result="entry" />
      </details>
    </section>
  </section>
</template>

<style scoped>
.history { display: grid; justify-items: start; gap: .55rem; margin-block: .75rem; }
ul { display: grid; gap: .35rem; padding: 0; margin: 0; list-style: none; }
li { display: flex; align-items: center; flex-wrap: wrap; gap: .4rem .65rem; }
small { color: var(--muted); }
.report { width: 100%; border-top: 1px solid var(--line); padding-top: .65rem; }
h4, p { margin: 0 0 .35rem; }
details { padding-block: .25rem; }
summary { cursor: pointer; }
.compare-controls { display: flex; flex-wrap: wrap; align-items: end; gap: .5rem; margin-block: .5rem; }
.compare-controls label { display: grid; gap: .2rem; }
.differences { border: 1px solid var(--line); padding: .65rem; margin-block: .55rem; }
.turn { padding: .4rem 0 0; overflow-wrap: anywhere; }
.turn dl { margin: .25rem 0; }
.turn dt { color: var(--teal); font-weight: 650; font-size: .82rem; }
.turn dd { margin: .2rem 0 .45rem; white-space: pre-wrap; }
.muted { color: var(--muted); font-size: .82rem; }
</style>
