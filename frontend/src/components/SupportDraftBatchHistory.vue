<script setup>
import { ref } from 'vue'
import SupportReplayResult from './SupportReplayResult.vue'

const props = defineProps({
  draftId: { type: String, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  formatTime: { type: Function, required: true },
  busy: Boolean,
})

const basePath = `/rules/drafts/${props.draftId}/quality/scenarios/batch/runs`
const runs = ref(null)
const nextBefore = ref(null)
const opened = ref(null)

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
</style>
