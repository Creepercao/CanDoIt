<script setup>
import { computed, ref, watch } from 'vue'
import SupportReplayResult from './SupportReplayResult.vue'
import SupportScenarioOrigin from './SupportScenarioOrigin.vue'
import { planScenarioRestore } from '../utils/supportScenarioRestore.js'

const props = defineProps({
  draftId: { type: String, required: true },
  draftHash: { type: String, required: true },
  asOf: { type: String, required: true },
  topic: { type: String, required: true },
  initialProduct: { type: String, default: 'cream' },
  initialChannel: { type: String, default: 'web' },
  products: { type: Object, required: true },
  channels: { type: Object, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  busy: Boolean,
})
const emit = defineEmits(['select-date', 'download-report', 'open-version'])

const buyer = ref('a')
const product = ref(props.initialProduct)
const channel = ref(props.initialChannel)
const questions = ref('')
const result = ref(null)
const scenarioName = ref('')
const savedScenarios = ref(null)
const showArchived = ref(false)
const searchText = ref('')
const filterProduct = ref('')
const filterChannel = ref('')
const filterOrigin = ref('')
const scenarioNotice = ref('')
const replayPanel = ref(null)
const selectedScenarioIds = ref([])
const pendingRestoreIds = ref([])
const approvedArchives = ref([])
const needsRestoreRefresh = ref(false)
const restorePlan = computed(() => planScenarioRestore(
  pendingRestoreIds.value, savedScenarios.value || [], approvedArchives.value
))
const batchResult = ref(null)
const resultFilter = ref('all')
const visibleResults = computed(() => (batchResult.value?.results || []).filter(entry => {
  if (resultFilter.value === 'changed') return entry.changed_turns > 0
  if (resultFilter.value === 'handoff') return entry.new_handoffs > 0
  return true
}))
const savedBatch = ref(null)
const maxBatchScenarios = 12
const scenarioPath = `/rules/drafts/${props.draftId}/quality/scenarios`
const ruleQuestions = {
  gift: '当前活动有什么赠品？',
  returns: '这款商品拆封后能退换吗？',
  product: '这款商品的规格是什么？',
}
const demoOrder = computed(() => buyer.value === 'a' ? 'DEMO-1001' : 'DEMO-2001')
const turns = computed(() => questions.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean))
const invalid = computed(() => turns.value.length > 6 || turns.value.some(question => question.length > 1000))
const canSubmit = computed(() => !props.busy && props.asOf && turns.value.length && !invalid.value)
const visibleScenarios = computed(() => {
  const query = searchText.value.trim().toLowerCase()
  return (savedScenarios.value || []).filter(scenario => {
    if (scenario.archived_at && !showArchived.value) return false
    if (filterProduct.value && scenario.product !== filterProduct.value) return false
    if (filterChannel.value && scenario.channel !== filterChannel.value) return false
    if (filterOrigin.value && filterOrigin.value !== (scenario.imported_from ? 'imported' : 'local')) return false
    return !query || [scenario.name, ...scenario.questions].some(text => text.toLowerCase().includes(query))
  })
})

const addableScenarios = computed(() => visibleScenarios.value.filter(
  scenario => !scenario.archived_at && !selectedScenarioIds.value.includes(scenario.id)
).slice(0, maxBatchScenarios - selectedScenarioIds.value.length))

function addMatchingScenarios() {
  selectedScenarioIds.value = [...selectedScenarioIds.value, ...addableScenarios.value.map(row => row.id)]
}

const selectedScenarios = computed(() => {
  const byId = new Map((savedScenarios.value || []).map(row => [row.id, row]))
  return selectedScenarioIds.value.map(id => byId.get(id)).filter(Boolean)
})

watch([questions, buyer, product, channel, () => props.asOf], () => { result.value = null })
watch(selectedScenarioIds, () => { batchResult.value = null })
watch(batchResult, () => { resultFilter.value = 'all' })
watch([pendingRestoreIds, savedScenarios], () => { approvedArchives.value = [] })

function clearFilters() {
  searchText.value = ''
  filterProduct.value = ''
  filterChannel.value = ''
  filterOrigin.value = ''
}

async function replay() {
  await props.perform(async () => {
    result.value = null
    result.value = await props.request(`/rules/drafts/${props.draftId}/quality/replay`, 'post', replayInput())
  })
}

function replayInput() {
  return {
    draft_sha256: props.draftHash,
    as_of: props.asOf,
    buyer: buyer.value,
    product: product.value,
    channel: channel.value,
    questions: turns.value,
  }
}

async function refreshSavedScenarios() {
  savedScenarios.value = await props.request(scenarioPath)
  needsRestoreRefresh.value = false
  const available = new Set(savedScenarios.value.filter(scenario => !scenario.archived_at).map(scenario => scenario.id))
  const retained = selectedScenarioIds.value.filter(id => available.has(id))
  if (retained.length !== selectedScenarioIds.value.length) selectedScenarioIds.value = retained
  return available
}

async function loadScenarios() {
  await props.perform(async () => {
    await refreshSavedScenarios()
    scenarioNotice.value = pendingRestoreIds.value.length ? '场景状态已刷新，请重新确认要取消归档的场景。' : ''
  })
}

function applySelection(ids, total) {
  pendingRestoreIds.value = []
  clearFilters()
  selectedScenarioIds.value = ids
  batchResult.value = null
  scenarioNotice.value = ids.length === total
    ? `已恢复 ${ids.length} 个场景，可按当前草稿重新复测。`
    : `已选中 ${ids.length} 个可复测场景，跳过 ${total - ids.length} 个不可用场景。`
}

async function restoreBatchSelection(scenarioIds, allowPartial = false) {
  await props.perform(async () => {
    const available = await refreshSavedScenarios()
    const active = scenarioIds.filter(id => available.has(id))
    if (allowPartial || active.length === scenarioIds.length) {
      applySelection(active, scenarioIds.length)
    } else {
      pendingRestoreIds.value = scenarioIds
      scenarioNotice.value = ''
    }
    replayPanel.value.open = true
    replayPanel.value.querySelector('summary').focus()
  })
}

async function confirmSelection() {
  await props.perform(async () => {
    const plan = restorePlan.value
    let confirmed
    try {
      confirmed = await props.request(`${scenarioPath}/batch/restore`, 'post', {
        draft_sha256: props.draftHash,
        scenario_ids: plan.selected,
        restore_archives: plan.restoreArchives,
      })
    } catch (error) {
      if ([404, 409].includes(error.response?.status)) {
        approvedArchives.value = []
        needsRestoreRefresh.value = true
        scenarioNotice.value = ''
      }
      throw error
    }
    const byId = new Map(confirmed.map(row => [row.id, row]))
    savedScenarios.value = savedScenarios.value.map(row => byId.get(row.id) || row)
    const skipped = pendingRestoreIds.value.length - confirmed.length
    applySelection(confirmed.map(row => row.id), pendingRestoreIds.value.length)
    const restored = Object.keys(plan.restoreArchives).length
    if (restored) {
      scenarioNotice.value = `已取消归档 ${restored} 个场景，本次勾选 ${confirmed.length} 个，跳过 ${skipped} 个。`
    }
  })
}

defineExpose({ restoreBatchSelection })

async function saveScenario() {
  await props.perform(async () => {
    const saved = await props.request(scenarioPath, 'post', { ...replayInput(), name: scenarioName.value.trim() })
    if (savedScenarios.value) savedScenarios.value = [saved, ...savedScenarios.value]
    else savedScenarios.value = await props.request(scenarioPath)
    scenarioName.value = ''
    scenarioNotice.value = '场景已保存。'
  })
}

function loadScenario(scenario) {
  result.value = null
  buyer.value = scenario.buyer
  product.value = scenario.product
  channel.value = scenario.channel
  questions.value = scenario.questions.join('\n')
  emit('select-date', scenario.as_of)
}

async function replayScenario(scenario) {
  await props.perform(async () => {
    loadScenario(scenario)
    result.value = await props.request(`${scenarioPath}/${scenario.id}/replay`, 'post', { draft_sha256: props.draftHash })
  })
}

async function replayBatch() {
  await props.perform(async () => {
    batchResult.value = null
    savedBatch.value = null
    batchResult.value = await props.request(`${scenarioPath}/batch`, 'post', {
      draft_sha256: props.draftHash,
      scenario_ids: selectedScenarioIds.value,
    })
  })
}

function reviewedBatchPayload() {
  const report = batchResult.value
  return {
    draft_sha256: report.draft_sha256,
    scenario_ids: report.results.map(entry => entry.scenario.id),
    batch_sha256: report.batch_sha256,
  }
}

async function saveBatchReport() {
  await props.perform(async () => {
    savedBatch.value = await props.request(`${scenarioPath}/batch/save`, 'post', reviewedBatchPayload())
  })
}

async function downloadBatchReport() {
  await props.perform(async () => {
    const content = await props.request(`${scenarioPath}/batch/report`, 'post', reviewedBatchPayload())
    emit('download-report', content, `customer-scenarios-${props.draftId}.md`)
  })
}

async function setScenarioArchived(scenario, archived) {
  await props.perform(async () => {
    const updated = await props.request(`${scenarioPath}/${scenario.id}/archive`, 'patch', { archived })
    savedScenarios.value = savedScenarios.value.map(item => item.id === updated.id ? updated : item)
    if (archived && selectedScenarioIds.value.includes(scenario.id)) {
      selectedScenarioIds.value = selectedScenarioIds.value.filter(id => id !== scenario.id)
    }
    if (archived && result.value?.scenario?.id === scenario.id) result.value = null
    scenarioNotice.value = archived ? '场景已归档。' : '场景已恢复。'
  })
}
</script>

<template>
  <details ref="replayPanel" class="draft-replay" aria-label="自定义对话试跑">
    <summary>自定义对话试跑</summary>
    <form @submit.prevent="replay">
      <div class="scope">
        <label>顾客<select v-model="buyer" :disabled="busy"><option value="a">顾客 A</option><option value="b">顾客 B</option></select></label>
        <label>商品<select v-model="product" :disabled="busy">
          <option v-for="(label, key) in products" :key="key" :value="key">{{ label }}</option>
        </select></label>
        <label>渠道<select v-model="channel" :disabled="busy">
          <option v-for="(label, key) in channels" :key="key" :value="key">{{ label }}</option>
        </select></label>
      </div>
      <div class="scope" aria-label="示例问题">
        <button v-if="ruleQuestions[topic]" type="button" :disabled="busy" @click="questions = ruleQuestions[topic]">填入规则咨询</button>
        <button type="button" :disabled="busy" @click="questions = '下单时的赠品规则是什么？\n' + demoOrder">填入历史订单追问</button>
      </div>
      <label>顾客问题，每行一轮，最多 6 轮
        <textarea v-model="questions" rows="4" maxlength="6005" :disabled="busy" required />
      </label>
      <p v-if="invalid" class="validation" role="status">请限制在 6 轮以内，每轮最多 1000 字。</p>
      <p class="meta">试跑日期 {{ asOf || '请先选择试跑日期' }}</p>
      <button type="submit" :disabled="!canSubmit">试跑自定义对话</button>
    </form>
    <section class="scenarios" aria-label="已保存试跑场景">
      <form @submit.prevent="saveScenario">
        <label>场景名称<input v-model="scenarioName" maxlength="80" :disabled="busy" required /></label>
        <button :disabled="!canSubmit || !scenarioName.trim()">保存当前场景</button>
      </form>
      <button type="button" :disabled="busy" @click="loadScenarios">{{ savedScenarios ? '刷新场景' : '查看已保存场景' }}</button>
      <div v-if="savedScenarios?.length" class="scope" aria-label="筛选已保存场景">
        <label>搜索场景名称或问句<input v-model="searchText" type="search" /></label>
        <label>筛选商品<select v-model="filterProduct">
          <option value="">全部商品</option>
          <option v-for="(label, key) in products" :key="key" :value="key">{{ label }}</option>
        </select></label>
        <label>筛选渠道<select v-model="filterChannel">
          <option value="">全部渠道</option>
          <option v-for="(label, key) in channels" :key="key" :value="key">{{ label }}</option>
        </select></label>
        <label>筛选来源<select v-model="filterOrigin">
          <option value="">全部来源</option><option value="local">草稿内创建</option><option value="imported">发布附件导入</option>
        </select></label>
        <button v-if="searchText || filterProduct || filterChannel || filterOrigin" type="button" @click="clearFilters">清除筛选</button>
      </div>
      <label v-if="savedScenarios?.some(scenario => scenario.archived_at)" class="archive-toggle">
        <input v-model="showArchived" type="checkbox" />显示已归档场景
      </label>
      <p v-if="scenarioNotice" role="status" class="meta">{{ scenarioNotice }}</p>
      <section v-if="pendingRestoreIds.length" class="restore-review" aria-label="核对历史场景">
        <strong>核对历史场景</strong>
        <p>本次共 {{ pendingRestoreIds.length }} 个场景，{{ restorePlan.archived.length }} 个已归档。确认后将替换当前勾选。</p>
        <p v-if="restorePlan.missing.length" class="validation">找不到 {{ restorePlan.missing.length }} 个场景，将跳过。</p>
        <p v-if="restorePlan.archived.length" class="meta">勾选要取消归档的场景。未勾选的保持归档。</p>
        <label v-for="row in restorePlan.archived" :key="row.id" class="archive-toggle">
          <input v-model="approvedArchives" type="checkbox" :value="row.id" :disabled="busy || needsRestoreRefresh" />
          {{ row.name }} · {{ row.as_of }} · {{ products[row.product] }} · {{ channels[row.channel] }}
        </label>
        <p v-if="needsRestoreRefresh" class="validation" role="alert">本次未替换勾选，请重新核对场景。若草稿已更新，请重新打开草稿。</p>
        <div class="scope">
          <button type="button" :disabled="busy || needsRestoreRefresh || !restorePlan.selected.length" @click="confirmSelection">
            <template v-if="approvedArchives.length">取消归档 {{ approvedArchives.length }} 个并勾选共 {{ restorePlan.selected.length }} 个场景</template>
            <template v-else>仅勾选可用的 {{ restorePlan.selected.length }} 个场景</template>
          </button>
          <button type="button" :disabled="busy" @click="loadScenarios">重新核对场景</button>
          <button type="button" :disabled="busy" @click="pendingRestoreIds = []; scenarioNotice = ''">取消替换</button>
        </div>
      </section>
      <p v-if="savedScenarios && !visibleScenarios.length" class="meta" role="status">{{ searchText.trim() || filterProduct || filterChannel || filterOrigin ? '当前条件下没有可见场景。' : '暂无可用场景。' }}</p>
      <ul v-if="visibleScenarios.length">
        <li v-for="scenario in visibleScenarios" :key="scenario.id">
          <p><strong>{{ scenario.name }}</strong> <span class="meta">{{ scenario.as_of }} · {{ scenario.questions.length }} 轮</span></p>
          <p class="meta">顾客 {{ scenario.buyer.toUpperCase() }} · {{ products[scenario.product] }} · {{ channels[scenario.channel] }}
            <span v-if="scenario.saved_draft_sha256 !== draftHash"> · 草稿已修订</span>
          </p>
          <p v-if="scenario.imported_from" class="meta">
            <SupportScenarioOrigin :origin="scenario.imported_from" />
            <button type="button" :disabled="busy" @click="emit('open-version', scenario.imported_from.version_id)">
              查看来源发布记录 #{{ scenario.imported_from.run_id }}
            </button>
          </p>
          <div v-if="!scenario.archived_at" class="scope">
            <label class="archive-toggle">
              <input v-model="selectedScenarioIds" type="checkbox" :value="scenario.id"
                :disabled="busy || (selectedScenarioIds.length >= maxBatchScenarios && !selectedScenarioIds.includes(scenario.id))" />
              选入批量复测
            </label>
            <button type="button" :disabled="busy" @click="loadScenario(scenario)">载入问句和条件</button>
            <button type="button" :disabled="busy" @click="replayScenario(scenario)">复测试跑场景</button>
            <button type="button" :disabled="busy" @click="setScenarioArchived(scenario, true)">归档场景</button>
          </div>
          <div v-else class="scope">
            <span class="meta">已归档</span>
            <button type="button" :disabled="busy" @click="setScenarioArchived(scenario, false)">恢复场景</button>
          </div>
        </li>
      </ul>
      <div v-if="visibleScenarios.some(scenario => !scenario.archived_at) || selectedScenarioIds.length" class="scope batch-controls">
        <button v-if="addableScenarios.length" type="button" :disabled="busy" @click="addMatchingScenarios">
          加入当前结果中的 {{ addableScenarios.length }} 个场景
        </button>
        <button type="button" :disabled="busy || !selectedScenarioIds.length" @click="replayBatch">批量复测所选场景</button>
        <span class="meta">已选 {{ selectedScenarioIds.length }} / {{ maxBatchScenarios }}</span>
      </div>
      <details v-if="selectedScenarios.length" aria-label="本批次场景">
        <summary>核对已选场景（{{ selectedScenarios.length }}）</summary>
        <ol>
          <li v-for="scenario in selectedScenarios" :key="scenario.id">
            {{ scenario.name }} · {{ scenario.as_of }}
            <button type="button" :aria-label="'移出批次：' + scenario.name" :disabled="busy"
              @click="selectedScenarioIds = selectedScenarioIds.filter(id => id !== scenario.id)">移出</button>
          </li>
        </ol>
        <button type="button" :disabled="busy" @click="selectedScenarioIds = []">清空本批次</button>
      </details>
    </section>
    <section v-if="batchResult" class="results" aria-label="批量复测结果">
      <p role="status">已复测 {{ batchResult.results.length }} 个场景，{{ batchResult.changed_scenarios }} 个场景有变化。</p>
      <p class="meta">{{ batchResult.changed_turns }} 轮有变化 · 新增转人工 {{ batchResult.new_handoffs }} 轮</p>
      <div class="actions">
        <button type="button" :disabled="busy || !!savedBatch" @click="saveBatchReport">保存批量复测记录</button>
        <button type="button" :disabled="busy" @click="downloadBatchReport">下载批量复测报告</button>
      </div>
      <p v-if="savedBatch" role="status">已保存复测记录 #{{ savedBatch.id }}。</p>
      <label>筛选复测结果<select v-model="resultFilter">
        <option value="all">全部场景</option><option value="changed">有变化的场景</option><option value="handoff">新增转人工的场景</option>
      </select></label>
      <p v-if="!visibleResults.length" class="meta" role="status">本批次没有符合此条件的结果。</p>
      <details v-for="entry in visibleResults" :key="entry.scenario.id" class="batch-entry">
        <summary>
          {{ entry.scenario.name }} · {{ entry.evaluation_date }}
          <span v-if="entry.new_handoffs" class="validation">新增转人工 {{ entry.new_handoffs }} 轮</span>
          <span v-else class="meta">{{ entry.changed_turns }} 轮有变化</span>
        </summary>
        <p class="meta">顾客 {{ entry.buyer.toUpperCase() }} · {{ products[entry.product] }} · {{ channels[entry.channel] }}</p>
        <SupportReplayResult :result="entry" />
      </details>
    </section>
    <section v-if="result" class="results" aria-label="自定义对话结果">
      <p v-if="result.scenario" class="meta">场景 {{ result.scenario.name }}</p>
      <SupportReplayResult :result="result" />
    </section>
  </details>
</template>

<style scoped>
.draft-replay { border-top: 1px solid var(--line); padding-top: .6rem; }
summary { cursor: pointer; }
form { display: grid; gap: .5rem; margin: .5rem 0; }
.scope { display: flex; flex-wrap: wrap; gap: .45rem; }
label { display: grid; gap: .2rem; color: var(--muted); font-size: .85rem; }
button, select, textarea, input { border: 1px solid var(--line); border-radius: .35rem; padding: .42rem .6rem; min-width: 0; }
.scenarios { border-top: 1px solid var(--line); margin-top: .65rem; padding-top: .35rem; }
.scenarios li { border-bottom: 1px solid var(--line); margin-top: .4rem; padding-bottom: .45rem; }
.archive-toggle { display: flex; align-items: center; margin-top: .4rem; }
.restore-review { border: 1px solid var(--line); border-radius: .4rem; padding: .65rem; margin: .6rem 0; overflow-wrap: anywhere; }
.restore-review .scope { margin-top: .55rem; }
.batch-controls { align-items: center; margin-top: .5rem; }
textarea { min-width: 0; resize: vertical; }
button { color: var(--teal); justify-self: start; }
button:disabled { opacity: .55; }
p { white-space: pre-wrap; overflow-wrap: anywhere; margin: .25rem 0; }
.meta { color: var(--muted); font-size: .82rem; }
.validation { color: #922c23; }
.batch-entry { border-top: 1px solid var(--line); padding: .5rem 0; overflow-wrap: anywhere; }
</style>
