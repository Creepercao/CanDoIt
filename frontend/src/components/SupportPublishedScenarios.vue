<script setup>
import { computed, ref, watch } from 'vue'
import { dateModeLabels } from '../utils/supportScenarioDates'

const props = defineProps({
  draftId: { type: String, required: true },
  draftHash: { type: String, required: true },
  sources: { type: Array, required: true },
  products: { type: Object, required: true },
  channels: { type: Object, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  busy: Boolean,
})
const emit = defineEmits(['imported'])

const versionId = ref(props.sources[0]?.id || '')
const manifest = ref(null)
const selectedIds = ref([])
const notice = ref('')
const dateMode = ref('keep')
const overrides = ref({})
const selectedOverrides = computed(() => Object.fromEntries(
  selectedIds.value.filter(id => overrides.value[id]).map(id => [id, overrides.value[id]])
))
const needsPreview = computed(() => selectedIds.value.some(id => (overrides.value[id] || dateMode.value) !== 'keep'))
const datePreview = ref(null)
const restoreIds = ref([])
watch(datePreview, () => { restoreIds.value = [] })

const boundaryLabels = {
  before_start: '生效前一天',
  starts: '生效首日',
  last_active: '最后有效日',
  ends: '失效首日',
}

function formatBoundaries(boundaries) {
  return boundaries.map(day => boundaryLabels[day]).join('、') || '非边界日'
}

function missingDateAnchors(row) {
  const missing = row.source_boundaries.filter(day => !row.draft_boundaries.includes(day))
  const options = []
  if (missing.some(day => day === 'starts' || day === 'before_start')) options.push('shift')
  if (datePreview.value.draft_ends_at && missing.some(day => day === 'ends' || day === 'last_active')) {
    options.push('shift_end')
  }
  return options
}

watch([selectedIds, selectedOverrides, dateMode, manifest, () => props.draftHash], () => {
  datePreview.value = null
  notice.value = ''
})

function clearSelection() {
  selectedIds.value = []
  overrides.value = {}
  notice.value = ''
}

function resetSelectedDates() {
  for (const id of selectedIds.value) delete overrides.value[id]
}

async function loadScenarios() {
  await props.perform(async () => {
    manifest.value = await props.request(`/rules/versions/${versionId.value}/batch-scenarios`)
    clearSelection()
  })
}

function importPath() {
  return `/rules/drafts/${props.draftId}/quality/scenarios/import/${manifest.value.version_id}`
}

function importPayload() {
  return { draft_sha256: props.draftHash, scenario_ids: selectedIds.value,
    date_mode: dateMode.value, date_overrides: selectedOverrides.value }
}

async function previewDates() {
  await props.perform(async () => {
    datePreview.value = null
    datePreview.value = await props.request(`${importPath()}/preview`, 'post', importPayload())
  })
}

async function importSelected() {
  let imported
  await props.perform(async () => {
    const restoreArchives = Object.fromEntries((datePreview.value?.scenarios || [])
      .map(row => row.existing_scenario)
      .filter(existing => existing?.archived_at && restoreIds.value.includes(existing.id))
      .map(existing => [existing.id, existing.archived_at]))
    imported = await props.request(importPath(), 'post', { ...importPayload(), restore_archives: restoreArchives })
    datePreview.value = null
    notice.value = `已导入 ${imported.scenarios.length} 个场景，本次新增 ${imported.created} 个。`
    const archived = imported.scenarios.filter(row => row.archived_at).length
    if (archived) notice.value += `其中 ${archived} 个保持归档，可重新预览并勾选恢复。`
  })
  if (imported) emit('imported', imported.scenarios.map(scenario => scenario.id))
}
</script>

<template>
  <details class="published-scenarios" aria-label="已发布规则的试跑场景">
    <summary>从发布附件复用场景</summary>
    <div class="source">
      <label>来源版本
        <select v-model="versionId" :disabled="busy" @change="manifest = null; clearSelection()">
          <option v-for="rule in sources" :key="rule.id" :value="rule.id">
            {{ rule.starts_at }} · 发布复测 #{{ rule.publication.batch_run_id }}
          </option>
        </select>
      </label>
      <button type="button" :disabled="busy || !versionId" @click="loadScenarios">查看发布附件场景</button>
    </div>
    <template v-if="manifest">
      <p class="meta">规则 {{ manifest.version_id }} · 发布复测 #{{ manifest.run_id }}</p>
      <ul>
        <li v-for="scenario in manifest.scenarios" :key="scenario.id">
          <label class="pick">
            <input v-model="selectedIds" type="checkbox" :value="scenario.id" :disabled="busy" />
            导入 {{ scenario.name }}
          </label>
          <label v-if="selectedIds.includes(scenario.id)">本场景日期
            <select v-model="overrides[scenario.id]" :aria-label="scenario.name + '的日期策略'" :disabled="busy">
              <option :value="undefined">使用批次设置</option>
              <option v-for="(label, mode) in dateModeLabels" :key="mode" :value="mode">{{ label }}</option>
            </select>
          </label>
          <details>
            <summary>{{ scenario.name }} · {{ scenario.as_of }} · {{ scenario.questions.length }} 轮</summary>
            <p class="meta">顾客 {{ scenario.buyer.toUpperCase() }} · {{ products[scenario.product] }} · {{ channels[scenario.channel] }}</p>
            <ol>
              <li v-for="(question, index) in scenario.questions" :key="index">{{ question }}</li>
            </ol>
          </details>
        </li>
      </ul>
      <div class="source">
        <label>批次模拟日期
          <select v-model="dateMode" aria-label="批次模拟日期" :disabled="busy">
            <option v-for="(label, mode) in dateModeLabels" :key="mode" :value="mode">{{ label }}</option>
          </select>
        </label>
        <button type="button" :disabled="busy || !selectedIds.length"
          @click="previewDates">{{ needsPreview ? '预览平移日期' : '预览原日期' }}</button>
        <button v-if="Object.keys(selectedOverrides).length" type="button" :disabled="busy"
          @click="resetSelectedDates">所选场景恢复批次设置</button>
      </div>
      <section v-if="datePreview" aria-label="模拟日期预览">
        <p class="meta">原发布规则 · 生效日 {{ datePreview.source_starts_at }} · 失效日 {{ datePreview.source_ends_at || '未设置' }}</p>
        <p class="meta">目标草稿 · 生效日 {{ datePreview.draft_starts_at }} · 失效日 {{ datePreview.draft_ends_at || '未设置' }}</p>
        <p v-if="datePreview.lost_boundaries.length" role="status">
          所选场景导入后将不再覆盖：{{ formatBoundaries(datePreview.lost_boundaries) }}。
        </p>
        <ul>
          <li v-for="scenario in datePreview.scenarios" :key="scenario.id">
            {{ scenario.name }} · {{ scenario.as_of }} → {{ scenario.target_as_of }}
            <span class="meta">（{{ dateModeLabels[scenario.date_mode] }}）</span>
            <p v-if="scenario.existing_scenario" class="meta">
              将复用「{{ scenario.existing_scenario.name }}」 · 首次策略：{{ dateModeLabels[scenario.existing_scenario.date_mode] || '无历史记录' }}
            </p>
            <label v-if="scenario.existing_scenario?.archived_at" class="pick">
              <input v-model="restoreIds" type="checkbox" :value="scenario.existing_scenario.id" :disabled="busy" />
              导入时恢复已归档的「{{ scenario.existing_scenario.name }}」
            </label>
            <p class="meta">来源：{{ formatBoundaries(scenario.source_boundaries) }} · 草稿：{{ formatBoundaries(scenario.draft_boundaries) }}</p>
            <button v-for="mode in missingDateAnchors(scenario)" :key="mode" type="button" :disabled="busy"
              @click="overrides[scenario.id] = mode">此场景改为{{ dateModeLabels[mode] }}</button>
          </li>
        </ul>
      </section>
      <button type="button" :disabled="busy || !selectedIds.length || (needsPreview && !datePreview)"
        @click="importSelected">{{ needsPreview ? '导入平移后的场景' : '导入所选场景' }}</button>
      <p v-if="notice" role="status" class="meta">{{ notice }}</p>
    </template>
  </details>
</template>

<style scoped>
.published-scenarios { margin-block: .65rem; padding: .6rem; border: 1px solid var(--line); border-radius: .5rem; }
summary { cursor: pointer; }
.source { display: flex; flex-wrap: wrap; align-items: end; gap: .55rem; margin-block: .55rem; }
.source label { display: grid; gap: .25rem; }
.meta { color: var(--muted); font-size: .82rem; overflow-wrap: anywhere; margin-block: .4rem; }
ul { padding: 0; margin-block: .45rem; list-style: none; }
ul > li { padding-block: .35rem; }
.pick { display: flex; align-items: center; gap: .4rem; margin-bottom: .15rem; }
ol { padding-left: 1.5rem; list-style: decimal; overflow-wrap: anywhere; }
</style>
