<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import SupportRuleChanges from './SupportRuleChanges.vue'
import SupportDraftHistory from './SupportDraftHistory.vue'
import SupportDraftReplay from './SupportDraftReplay.vue'
import SupportDraftBatchHistory from './SupportDraftBatchHistory.vue'
import SupportPublishedScenarios from './SupportPublishedScenarios.vue'
import { createSupportRequestId, customerServiceRequest } from '../api/index.js'

const staffKey = 'candoit-support-staff'
const staff = ref(sessionStorage.getItem(staffKey) || '')
const tab = ref('tickets')
const busy = ref(false)
const error = ref('')
const queue = ref([])
const queueSearch = ref('')
const queueStatus = ref('')
const notesOnly = ref(false)
const salesOnly = ref(false)
const appliedQueueQuery = ref('')
const queueQuery = computed(() => {
  const params = new URLSearchParams()
  if (queueSearch.value.trim()) params.set('search', queueSearch.value.trim())
  if (queueStatus.value) params.set('status', queueStatus.value)
  if (notesOnly.value) params.set('with_notes', 'true')
  if (salesOnly.value) params.set('after_sales_only', 'true')
  return params.toString()
})
const active = ref(null)
const reply = ref('')
const handoffDrafts = ref({})
const handoffNote = computed(() => handoffDrafts.value[active.value?.id]?.trim() || '')
const catalog = ref(null)
const catalogDate = ref('')
const ruleQuery = ref('')
const ruleStatus = ref('')
const draftFilter = ref('open')
const draftQuery = ref('')
const versionComparison = ref(null)
const editor = ref(null)
const preview = ref(null)
const draftQuality = ref(null)
const draftEvaluationDate = ref('')
const boundaryReview = ref(null)
const publicationNote = ref('')
const publicationBatch = ref(null)
const draftReplay = ref(null)
watch(preview, () => { publicationBatch.value = null })
const draftNotice = ref('')
const runs = ref([])
const report = ref(null)
const failedOnly = ref(false)
const statuses = { pending: '待受理', in_progress: '处理中', resolved: '已结单' }
const categories = { gift: '活动', returns: '售后', product: '商品' }
const ruleStates = { active: '生效中', scheduled: '待生效', expired: '历史版本' }
const draftStates = { ready: '待发布', stale: '待更新基准', published: '已发布', archived: '已归档' }
const channels = { web: '品牌商城', live: '直播间' }
const products = { cream: '舒缓面霜', cleanser: '氨基酸洁面' }
const checkNames = { kind: '处理分支', rule_id: '规则版本', date: '规则核对日期', text: '回复内容', excerpt: '引用原文', order_id: '订单号', status: '售后状态', first_kind: '第一轮处理', private_data: '订单隔离' }
checkNames.checks = '待核实项'
const cases = computed(() => report.value?.cases.filter(item => !failedOnly.value || !item.passed) || [])
const visibleRules = computed(() => {
  const query = ruleQuery.value.trim().toLowerCase()
  return catalog.value?.versions.filter(rule => {
    if (ruleStatus.value && rule.state !== ruleStatus.value) return false
    return !query || [rule.id, rule.title, rule.body].some(value => value.toLowerCase().includes(query))
  }) || []
})
const titlesByRule = computed(() => new Map(catalog.value?.versions.map(rule => [rule.id, rule.title])))
const publishedScenarioSources = computed(() => {
  const base = preview.value?.previous
  if (!base) return []
  return catalog.value?.versions.filter(rule => rule.publication?.batch_run_id &&
    rule.topic === base.topic && rule.product === base.product && rule.channel === base.channel) || []
})
const visibleDrafts = computed(() => {
  const query = draftQuery.value.trim().toLowerCase()
  return catalog.value?.drafts.filter(item => {
    if (draftFilter.value === 'open' && (item.state === 'archived' || item.state === 'published')) return false
    if (draftFilter.value !== 'open' && draftFilter.value !== item.state) return false
    return !query || [item.id, item.body, item.base_rule_id, item.source_rule_id, titlesByRule.value.get(item.base_rule_id)]
      .some(value => value?.toLowerCase().includes(query))
  }) || []
})

function request(path, method = 'get', data) {
  return customerServiceRequest(`/staff${path}`, { staff: staff.value, method, data })
}

async function perform(operation) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await operation()
  } catch (problem) {
    if (problem.response?.status === 401) {
      sessionStorage.removeItem(staffKey)
      staff.value = ''
    }
    const detail = problem.response?.data?.detail
    error.value = typeof detail === 'string' ? detail : '操作失败，请检查输入或稍后再试。'
  } finally {
    busy.value = false
  }
}

async function fetchQueue(query = appliedQueueQuery.value) {
  queue.value = await request(query ? `/tickets?${query}` : '/tickets')
  appliedQueueQuery.value = query
}

function clearQueueFilters() {
  queueSearch.value = ''
  queueStatus.value = ''
  notesOnly.value = false
  salesOnly.value = false
  perform(() => fetchQueue(''))
}

async function reloadQueue() {
  await fetchQueue()
  if (!active.value) return
  try {
    active.value = await request(`/tickets/${active.value.id}`)
  } catch (problem) {
    if (problem.response?.status === 404) {
      delete handoffDrafts.value[active.value.id]
      active.value = null
      reply.value = ''
    }
    throw problem
  }
}

async function enter() {
  await perform(async () => {
    const data = await request('/sessions', 'post')
    staff.value = data.token
    sessionStorage.setItem(staffKey, data.token)
    await reloadQueue()
  })
}

onMounted(() => { if (staff.value) perform(reloadQueue) })

async function chooseTab(name) {
  tab.value = name
  await perform(async () => {
    if (name === 'tickets') await reloadQueue()
    if (name === 'rules') await reloadCatalog()
    if (name === 'quality') {
      runs.value = await request('/quality')
      report.value = runs.value[0] || null
    }
  })
}

async function reloadCatalog(day = catalog.value?.evaluation_date) {
  const path = day ? `/rules?${new URLSearchParams({ as_of: day })}` : '/rules'
  catalog.value = await request(path)
  catalogDate.value = catalog.value.evaluation_date
  versionComparison.value = null
}

async function showTicket(ticket) {
  await perform(async () => {
    active.value = await request(`/tickets/${ticket.id}`)
    reply.value = ''
  })
}

async function ticketAction(action) {
  await perform(async () => {
    const id = active.value.id
    const payload = { action }
    if (action === 'reply' || action === 'resolve') payload.text = reply.value
    if (action === 'release' && handoffNote.value) payload.handoff_note = handoffNote.value
    const updated = await request(`/tickets/${id}/actions`, 'post', payload)
    if (action === 'release' || action === 'resolve') delete handoffDrafts.value[id]
    active.value = action === 'release' ? null : updated
    reply.value = ''
    await fetchQueue()
  })
}

async function startDraft(rule) {
  await perform(async () => {
    const template = await request(`/rules/versions/${rule.id}/draft-template`)
    preview.value = null
    draftNotice.value = ''
    resetDraftReview('')
    publicationNote.value = ''
    editor.value = { ...template, min_start: template.starts_at, ends_at: template.ends_at || '' }
  })
}

async function saveDraft() {
  await perform(async () => {
    const draft = editor.value
    const { id, base_rule_id, source_rule_id, starts_at, ends_at, body, draft_sha256 } = draft
    const payload = { base_rule_id, starts_at, ends_at: ends_at || null, body: body.trim() }
    if (id) {
      preview.value = await request(`/rules/drafts/${id}`, 'patch', { ...payload, draft_sha256 })
    } else {
      payload.source_rule_id = source_rule_id !== base_rule_id ? source_rule_id : null
      const submitted = JSON.stringify(payload)
      if (draft.submission?.payload !== submitted) {
        draft.submission = { payload: submitted, id: createSupportRequestId() }
      }
      preview.value = await request('/rules/drafts', 'post', { ...payload, request_id: draft.submission.id })
    }
    resetDraftReview(preview.value.draft.starts_at)
    editor.value = null
    await reloadCatalog()
  })
}

async function loadDraft(id) {
  await perform(async () => {
    preview.value = await request(`/rules/drafts/${id}`)
    draftNotice.value = ''
    publicationNote.value = ''
    resetDraftReview(preview.value.draft.starts_at)
    editor.value = null
  })
}

async function rebaseDraft() {
  await perform(async () => {
    const { draft, draft_sha256, rebase } = preview.value
    preview.value = await request(`/rules/drafts/${draft.id}/rebase`, 'post', {
      draft_sha256, target_rule_id: rebase.base_rule_id,
    })
    resetDraftReview(preview.value.draft.starts_at)
    draftNotice.value = '已切换到最新版本，请核对生效日期并重新试跑。'
    await reloadCatalog()
  })
}

async function setDraftArchived(archived) {
  await perform(async () => {
    const { draft, draft_sha256 } = preview.value
    preview.value = await request(`/rules/drafts/${draft.id}/archive`, 'patch', { draft_sha256, archived })
    resetDraftReview(preview.value.draft.starts_at)
    draftFilter.value = archived ? 'archived' : 'open'
    draftNotice.value = archived ? '草稿已归档。' : '草稿已恢复，请重新核对后试跑。'
    await reloadCatalog()
  })
}

async function reuseDraftBody(entryId) {
  await perform(async () => {
    const { draft, draft_sha256 } = preview.value
    const path = `/rules/drafts/${draft.id}/history/${entryId}/reuse-body`
    preview.value = await request(path, 'post', { draft_sha256 })
    resetDraftReview(preview.value.draft.starts_at)
    draftNotice.value = '已保存历史正文，请重新试跑。'
    await reloadCatalog()
  })
}

async function publishRule() {
  await perform(async () => {
    preview.value = await request(`/rules/drafts/${preview.value.draft.id}/publish`, 'post', {
      draft_sha256: preview.value.draft_sha256,
      note: publicationNote.value.trim() || null,
      review_sha256: boundaryReview.value?.review_sha256 || null,
      batch_run_id: publicationBatch.value?.id || null,
    })
    draftNotice.value = ''
    resetDraftReview('')
    await reloadCatalog()
  })
}

function editPreview() {
  resetDraftReview(preview.value.draft.starts_at)
  editor.value = { ...preview.value.draft, draft_sha256: preview.value.draft_sha256,
    title: preview.value.previous.title, ends_at: preview.value.draft.ends_at || '' }
}

async function openRuleVersion(id) {
  if (!visibleRules.value.some(rule => rule.id === id)) {
    ruleQuery.value = ''
    ruleStatus.value = ''
    await nextTick()
  }
  const version = document.getElementById(`support-rule-${id}`)
  if (!version) return
  version.open = true
  version.querySelector('summary')?.focus()
  version.scrollIntoView({ block: 'nearest' })
}

function comparableVersions(rule) {
  return catalog.value.versions.filter(other => other.id !== rule.id &&
    other.topic === rule.topic && other.channel === rule.channel && other.product === rule.product)
}

async function compareVersions(rule, withId = rule.previous_id || rule.next_id) {
  await perform(async () => {
    versionComparison.value = { anchor: rule.id, withId, result: null }
    const params = new URLSearchParams({ with_id: withId })
    versionComparison.value.result = await request(`/rules/versions/${rule.id}/compare?${params}`)
  })
}

async function compareDraft() {
  await perform(async () => {
    draftQuality.value = null
    const params = new URLSearchParams({ as_of: draftEvaluationDate.value })
    draftQuality.value = await requestDraftReview(`?${params}`)
  })
}

async function requestDraftReview(suffix) {
  const result = await request(`/rules/drafts/${preview.value.draft.id}/quality${suffix}`)
  if (result.draft_sha256 !== preview.value.draft_sha256) {
    resetDraftReview(preview.value.draft.starts_at)
    error.value = '草稿已更新，请重新打开草稿后试跑。'
    return null
  }
  return result
}

async function compareBoundaries() {
  await perform(async () => {
    resetDraftReview(draftEvaluationDate.value)
    boundaryReview.value = await requestDraftReview('/boundaries')
    if (!boundaryReview.value) return
    const checks = boundaryReview.value.checks
    showBoundary(checks.find(check => check.regressed.length || check.coverage_lost.length) ||
      checks.find(check => check.markers.includes('starts')))
  })
}

function showBoundary(check) {
  draftEvaluationDate.value = check.evaluation_date
  draftQuality.value = check
}

function resetDraftReview(value) {
  boundaryReview.value = null
  selectDraftDate(value)
}

function selectDraftDate(value) {
  draftEvaluationDate.value = value
  draftQuality.value = null
}

async function runQuality() {
  await perform(async () => {
    report.value = await request('/quality', 'post')
    runs.value = await request('/quality')
  })
}

async function downloadReport() {
  await perform(async () => {
    const id = report.value.id
    const content = await request(`/quality/${id}/report`)
    downloadMarkdown(content, `customer-quality-${id}.md`)
  })
}

async function downloadBoundaryReport() {
  await perform(async () => {
    const id = preview.value.draft.id
    const params = new URLSearchParams({ review_sha256: boundaryReview.value.review_sha256 })
    const content = await request(`/rules/drafts/${id}/quality/boundaries/report?${params}`)
    downloadMarkdown(content, `customer-draft-${id}.md`)
  })
}

async function downloadPublishedReport(versionId) {
  await perform(async () => {
    const content = await request(`/rules/versions/${versionId}/report`)
    downloadMarkdown(content, `customer-rule-${versionId}.md`)
  })
}

async function downloadPublishedBatch(versionId, runId) {
  await perform(async () => {
    const content = await request(`/rules/versions/${versionId}/batch-report`)
    downloadMarkdown(content, `customer-scenarios-run-${runId}.md`)
  })
}

function downloadMarkdown(content, filename) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/markdown;charset=utf-8' }))
  const download = document.createElement('a')
  download.href = url
  download.download = filename
  document.body.append(download)
  download.click()
  download.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function timeLabel(value) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium' }).format(new Date(value))
}

</script>

<template>
  <div class="operations">
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <section v-if="!staff" class="panel entry">
      <h2>人工客服工作台</h2>
      <p>使用模拟客服身份受理工单、管理规则和运行质检。</p>
      <button class="primary" :disabled="busy" @click="enter">以模拟客服进入</button>
    </section>
    <template v-else>
      <nav class="ops-nav" aria-label="客服工作台功能">
        <button v-for="[key, label] in [['tickets', '人工接待'], ['rules', '规则知识库'], ['quality', '客服质检']]"
          :key="key" :aria-current="tab === key ? 'page' : undefined" :disabled="busy" @click="chooseTab(key)">{{ label }}</button>
      </nav>

      <div v-if="tab === 'tickets'" class="split">
        <section class="panel">
          <header><h2>工单队列</h2><button :disabled="busy" @click="perform(reloadQueue)">刷新工单</button></header>
          <form class="queue-filters" aria-label="筛选工单" @submit.prevent="perform(() => fetchQueue(queueQuery))">
            <label>搜索工单<input v-model="queueSearch" type="search" maxlength="100"
              placeholder="诉求、订单号或工单号" :disabled="busy" /></label>
            <label>受理状态<select v-model="queueStatus" :disabled="busy">
              <option value="">全部状态</option>
              <option v-for="(label, value) in statuses" :key="value" :value="value">{{ label }}</option>
            </select></label>
            <div class="actions">
              <label><input v-model="notesOnly" type="checkbox" :disabled="busy" />有交接备注</label>
              <label><input v-model="salesOnly" type="checkbox" :disabled="busy" />仅售后申请</label>
            </div>
            <div class="actions">
              <button type="submit" :disabled="busy">筛选工单</button>
              <button v-if="queueQuery || appliedQueueQuery" type="button" :disabled="busy" @click="clearQueueFilters">重置工单筛选</button>
            </div>
          </form>
          <p v-if="queueQuery !== appliedQueueQuery" class="hint">筛选条件尚未应用。</p>
          <p v-if="!queue.length" class="hint" role="status">{{ appliedQueueQuery ? '没有符合条件的工单。' : '暂无待处理工单。' }}</p>
          <p v-else class="hint" role="status">显示 {{ queue.length }} 张工单<span v-if="queue.length === 100">，可缩小筛选范围查找更多</span></p>
          <button v-for="ticket in queue" :key="ticket.id" class="queue-row" :aria-pressed="active?.id === ticket.id"
            :disabled="busy" @click="showTicket(ticket)">
            <span class="queue-meta">顾客 {{ ticket.buyer.toUpperCase() }}<span>{{ statuses[ticket.status] }}</span></span>
            <strong>{{ ticket.summary }}</strong>
            <small v-if="ticket.handoff_count">内部交接 {{ ticket.handoff_count }} 条</small>
            <small v-if="ticket.order_id">{{ ticket.order_id }}<span v-if="ticket.after_sale_id"> · 售后申请</span></small>
          </button>
        </section>
        <section class="panel">
          <header><h2>交接详情</h2><span v-if="active">{{ statuses[active.status] }}</span></header>
          <p v-if="!active" class="hint">从队列选择一张工单。</p>
          <template v-else>
            <small>工单号 {{ active.id }}</small>
            <p v-if="!queue.some(ticket => ticket.id === active.id)" class="hint">当前打开的工单不在列表中。</p>
            <div class="evidence"><strong>顾客诉求</strong><p>{{ active.summary }}</p>
              <p v-if="active.order">{{ active.order.id }} · {{ active.order.product }} · {{ active.order.status }}</p>
              <p v-if="active.checks?.length">待核实：{{ active.checks.join('、') }}</p>
              <details v-if="active.citation"><summary>{{ active.checks?.length ? '本单依据' : '最近查阅的规则' }} · {{ active.citation.title }}</summary>
                <p>{{ active.citation.excerpt }}</p><code>{{ active.citation.rule_id }}</code>
              </details>
            </div>
            <section v-if="active.handoff_notes.length" class="handoff" aria-label="内部交接记录">
              <h3>内部交接记录 · 仅客服可见</h3>
              <ol class="transcript">
                <li v-for="note in active.handoff_notes" :key="note.id">
                  <small>{{ timeLabel(note.created_at) }} · 客服 {{ note.author }}</small>
                  <p>{{ note.note }}</p>
                </li>
              </ol>
            </section>
            <ol v-if="active.messages.length" class="transcript" aria-label="会话记录">
              <li v-for="item in active.messages" :key="item.id">
                <p v-if="item.query"><strong>顾客</strong> {{ item.query }}</p>
                <p><strong>{{ item.answer.kind === 'human' ? '人工客服' : '系统' }}</strong> {{ item.answer.text }}</p>
              </li>
            </ol>
            <button v-if="active.status !== 'resolved' && !active.assigned" class="primary" :disabled="busy" @click="ticketAction('claim')">受理工单</button>
            <template v-else-if="active.status === 'in_progress'">
              <form @submit.prevent="ticketAction('reply')">
                <label>回复或处理说明<textarea v-model="reply" :disabled="busy" rows="3" maxlength="1000" required /></label>
                <div class="actions">
                  <button class="primary" :disabled="busy || !reply.trim()">发送给顾客</button>
                  <button type="button" :disabled="busy || !reply.trim() || !!handoffNote" @click="ticketAction('resolve')">发送说明并结单</button>
                </div>
              </form>
              <section class="handoff" aria-label="退回工单">
                <label>内部交接备注（选填，仅退回时保存）
                  <textarea v-model="handoffDrafts[active.id]" :disabled="busy" rows="2" maxlength="1000"
                    placeholder="记录已核实的内容及下一步，顾客不可见" />
                </label>
                <p v-if="reply.trim()" class="hint">请先发送或清空顾客回复，再退回工单。</p>
                <p v-if="handoffNote" class="hint">如需直接结单，请先清空交接备注。</p>
                <button type="button" :disabled="busy || !!reply.trim()" @click="ticketAction('release')">
                  {{ handoffNote ? '保存备注并退回待受理' : '退回待受理' }}
                </button>
              </section>
            </template>
            <p v-else class="hint">结单说明 · {{ active.resolution }}</p>
          </template>
        </section>
      </div>

      <div v-else-if="tab === 'rules' && catalog" class="split">
        <section class="panel">
          <header><h2>发布记录</h2><span class="hint">{{ catalog.evaluation_date }}</span></header>
          <form class="actions" aria-label="规则核对日期" @submit.prevent="perform(() => reloadCatalog(catalogDate))">
            <label>核对日期<input v-model="catalogDate" type="date" required :disabled="busy" /></label>
            <button :disabled="busy">查看</button>
            <button type="button" :disabled="busy" @click="perform(() => reloadCatalog(catalog.demo_date))">演示日期</button>
          </form>
          <div class="actions" aria-label="筛选发布记录">
            <label>搜索版本<input v-model="ruleQuery" type="search" placeholder="编号、标题或正文" /></label>
            <label>状态<select v-model="ruleStatus">
              <option value="">全部</option>
              <option v-for="(label, state) in ruleStates" :key="state" :value="state">{{ label }}</option>
            </select></label>
          </div>
          <p v-if="!visibleRules.length" class="hint" role="status">没有符合条件的规则版本。</p>
          <details v-for="rule in visibleRules" :id="`support-rule-${rule.id}`" :key="rule.id" class="record">
            <summary>{{ rule.title }} <span class="label">{{ ruleStates[rule.state] }}</span></summary>
            <small>{{ categories[rule.topic] }} · {{ channels[rule.channel] || '全渠道' }} · {{ products[rule.product] || '全商品' }}</small>
            <p>{{ rule.starts_at }} 生效<span v-if="rule.ends_at">，{{ rule.ends_at }} 起失效</span></p>
            <p>{{ rule.body }}</p><code>{{ rule.id }}</code>
            <div v-if="rule.publication" class="evidence">
              <p class="hint">{{ timeLabel(rule.publication.published_at) }} · 模拟客服 {{ rule.publication.publisher }}</p>
              <p v-if="rule.publication.note">{{ rule.publication.note }}</p>
              <button v-if="rule.publication.source_rule_id" @click="openRuleVersion(rule.publication.source_rule_id)">
                查看正文来源 {{ rule.publication.source_rule_id }}
              </button>
              <button v-if="rule.publication.review_sha256" :disabled="busy"
                @click="downloadPublishedReport(rule.id)">下载归档试跑报告</button>
              <button v-if="rule.publication.batch_run_id" :disabled="busy"
                @click="downloadPublishedBatch(rule.id, rule.publication.batch_run_id)">
                下载发布时绑定的复测 #{{ rule.publication.batch_run_id }}
              </button>
            </div>
            <div v-if="rule.previous_id || rule.next_id" class="actions">
              <button v-if="rule.previous_id" @click="openRuleVersion(rule.previous_id)">查看上一版</button>
              <button v-if="rule.next_id" @click="openRuleVersion(rule.next_id)">查看下一版</button>
              <button :disabled="busy" @click="compareVersions(rule)">比对版本</button>
            </div>
            <section v-if="versionComparison?.anchor === rule.id" class="version-comparison evidence" aria-label="规则版本比对">
              <label>比对对象<select :value="versionComparison.withId" :disabled="busy" @change="compareVersions(rule, $event.target.value)">
                <option v-for="other in comparableVersions(rule)" :key="other.id" :value="other.id">
                  {{ other.starts_at }} · {{ other.id }}
                </option>
              </select></label>
              <template v-if="versionComparison.result">
                <dl v-for="[label, version] in [['较早版本', versionComparison.result.previous], ['较晚版本', versionComparison.result.next]]"
                  :key="version.id" class="checks">
                  <dt>{{ label }} · {{ version.id }}</dt>
                  <dd>{{ version.starts_at }} 生效 · {{ version.ends_at ? version.ends_at + ' 起失效' : '无预设失效日' }}</dd>
                </dl>
                <p v-if="versionComparison.result.gap" class="fail">
                  规则空档 {{ versionComparison.result.gap.starts_at }} 至 {{ versionComparison.result.gap.ends_at }} 生效前。
                </p>
                <p v-if="versionComparison.result.intermediate_versions" class="hint">
                  两版之间还有 {{ versionComparison.result.intermediate_versions }} 个版本。
                </p>
                <SupportRuleChanges :changes="versionComparison.result.body_changes" />
              </template>
            </section>
            <button v-if="rule.replaceable" class="block-button" :disabled="busy" @click="startDraft(rule)">新建版本草稿</button>
            <button v-else class="block-button" :disabled="busy" @click="startDraft(rule)">用此版本正文起草</button>
          </details>
        </section>
        <section class="panel">
          <header><h2>政策草稿</h2></header>
          <form v-if="editor" class="draft" @submit.prevent="saveDraft">
            <h3>{{ editor.title }}</h3>
            <p v-if="editor.source_rule_id && editor.source_rule_id !== editor.base_rule_id" class="hint">
              沿用 {{ editor.source_rule_id }} 的正文，基于最新版本 {{ editor.base_rule_id }} 起草。
            </p>
            <label>生效日期<input v-model="editor.starts_at" type="date" :min="editor.min_start || catalog.demo_date" :disabled="busy" required /></label>
            <label>失效日期（选填）<input v-model="editor.ends_at" type="date" :disabled="busy" /></label>
            <label>规则正文<textarea v-model="editor.body" rows="5" maxlength="1000" :disabled="busy" required /></label>
            <div class="actions"><button class="primary" :disabled="busy || !editor.body.trim()">保存并预览</button>
              <button type="button" :disabled="busy" @click="editor = null">取消</button></div>
          </form>
          <div v-else-if="preview" class="draft">
            <h3>{{ preview.previous.title }} · {{ preview.state === 'ready' ? '发布预览' : draftStates[preview.state] }}</h3>
            <div v-if="preview.draft.source_rule_id" class="hint">
              正文来源 <button @click="openRuleVersion(preview.draft.source_rule_id)">{{ preview.draft.source_rule_id }}</button>
            </div>
            <div class="evidence"><strong>上一版</strong><p>{{ preview.previous.body }}</p></div>
            <div class="evidence"><strong>新版本</strong><p>{{ preview.draft.body }}</p>
              <small>{{ preview.draft.starts_at }} 生效<span v-if="preview.draft.ends_at">，{{ preview.draft.ends_at }} 起失效</span></small>
            </div>
            <details class="record" aria-label="草稿正文差异">
              <summary>与 {{ preview.comparison_base_id }} 的正文差异</summary>
              <SupportRuleChanges :changes="preview.body_changes" />
            </details>
            <div v-if="preview.impact?.publishable" class="evidence" aria-label="生效时间">
              <p>发布后，上一版在 {{ preview.impact.old_ends_at }} 起失效，新版在 {{ preview.impact.new_starts_at }} 生效。</p>
              <p v-if="preview.impact.gap" class="fail" role="status">
                {{ preview.impact.gap.starts_at }} 起至 {{ preview.impact.gap.ends_at }} 生效前没有适用规则，相关咨询会转人工。
              </p>
            </div>
            <p v-else-if="preview.impact?.publishable === false" class="fail" role="status">{{ preview.impact.reason }}</p>
            <div v-if="preview.rebase" class="evidence" aria-label="调整草稿基准">
              <p>最新版本 <button @click="openRuleVersion(preview.rebase.base_rule_id)">{{ preview.rebase.base_rule_id }}</button></p>
              <p>调整后 {{ preview.rebase.starts_at }} 生效<span v-if="preview.rebase.ends_at">，{{ preview.rebase.ends_at }} 起失效</span>。</p>
              <button :disabled="busy" @click="rebaseDraft">以最新版本为基准</button>
            </div>
            <p v-if="draftNotice" class="hint" role="status">{{ draftNotice }}</p>
            <div v-if="!preview.published && preview.impact?.publishable" class="evidence">
              <label>试跑日期<input :value="draftEvaluationDate" type="date" :disabled="busy"
                @input="selectDraftDate($event.target.value)" /></label>
              <div class="actions">
                <button :disabled="busy" @click="selectDraftDate(catalog.demo_date)">演示日期</button>
                <button :disabled="busy" @click="selectDraftDate(preview.draft.starts_at)">生效日</button>
                <button v-if="preview.draft.ends_at" :disabled="busy" @click="selectDraftDate(preview.draft.ends_at)">失效日</button>
              </div>
            </div>
            <label v-if="!preview.published && preview.impact?.publishable">
              发布说明（选填）<textarea v-model="publicationNote" rows="2" maxlength="300" :disabled="busy" />
            </label>
            <div v-if="publicationBatch" class="actions" aria-label="待绑定批量复测">
              <p class="hint" role="status">发布时绑定复测记录 #{{ publicationBatch.id }}
                · {{ publicationBatch.scenarios.length }} 个场景 · 新增转人工 {{ publicationBatch.new_handoffs }} 轮</p>
              <button type="button" :disabled="busy" @click="publicationBatch = null">取消绑定</button>
            </div>
            <div v-if="preview.state === 'archived'" class="actions">
              <button :disabled="busy" @click="setDraftArchived(false)">恢复草稿</button>
              <small>{{ timeLabel(preview.draft.archived_at) }} 归档</small>
            </div>
            <div v-else-if="!preview.published" class="actions">
              <button :disabled="busy || preview.impact?.publishable === false" @click="editPreview">继续编辑</button>
              <button :disabled="busy || !preview.impact?.publishable || !draftEvaluationDate" @click="compareDraft">离线试跑草稿</button>
              <button :disabled="busy || !preview.impact?.publishable" @click="compareBoundaries">试跑全部关键日期</button>
              <button class="primary" :disabled="busy || preview.impact?.publishable === false" @click="publishRule">发布规则版本</button>
              <button :disabled="busy" @click="setDraftArchived(true)">归档草稿</button>
            </div>
            <div v-else class="actions">
              <p class="hint" role="status">新版本已发布。<span v-if="preview.publication?.review_sha256">试跑结果已归档。</span></p>
              <button v-if="preview.publication?.batch_run_id" :disabled="busy"
                @click="downloadPublishedBatch(preview.published.id, preview.publication.batch_run_id)">
                下载本次发布附件 #{{ preview.publication.batch_run_id }}
              </button>
              <button :disabled="busy" @click="openRuleVersion(preview.published.id)">查看发布记录</button>
            </div>
            <SupportDraftHistory :key="JSON.stringify([preview.draft.id, preview.draft_sha256, preview.state])"
              :draft-id="preview.draft.id" :draft-hash="preview.draft_sha256" :published-id="preview.draft.published_id"
              :request="request" :perform="perform" :format-time="timeLabel" :busy="busy" @reuse-body="reuseDraftBody" />
            <SupportPublishedScenarios v-if="preview.impact?.publishable && publishedScenarioSources.length"
              :key="`published-scenarios-${preview.draft_sha256}`" :sources="publishedScenarioSources"
              :draft-id="preview.draft.id" :draft-hash="preview.draft_sha256"
              :products="products" :channels="channels" :busy="busy" :request="request" :perform="perform"
              @imported="draftReplay?.restoreBatchSelection($event, true)" />
            <SupportDraftReplay v-if="preview.impact?.publishable" ref="draftReplay" :key="`replay-${preview.draft_sha256}`"
              :draft-id="preview.draft.id" :draft-hash="preview.draft_sha256" :as-of="draftEvaluationDate"
              :topic="preview.previous.topic"
              :initial-product="preview.previous.product || 'cream'" :initial-channel="preview.previous.channel || 'web'"
              :products="products" :channels="channels" :request="request" :perform="perform" :busy="busy"
              @select-date="selectDraftDate" @download-report="downloadMarkdown" @open-version="openRuleVersion" />
            <SupportDraftBatchHistory :key="preview.draft.id" :draft-id="preview.draft.id"
              :products="products" :channels="channels"
              :can-attach="preview.state === 'ready'" :attached-run-id="publicationBatch?.id"
              :request="request" :perform="perform" :format-time="timeLabel" :busy="busy"
              @download-report="downloadMarkdown" @attach-run="publicationBatch = $event"
              @restore-selection="draftReplay?.restoreBatchSelection($event)" />
            <section v-if="boundaryReview" class="evidence" aria-label="关键日期试跑">
              <p role="status">已试跑 {{ boundaryReview.checks.length }} 个关键日期</p>
              <p class="hint">发布时会核验并归档这次试跑结果。</p>
              <button :disabled="busy" @click="downloadBoundaryReport">下载草稿试跑报告</button>
              <button v-for="check in boundaryReview.checks" :key="check.evaluation_date" class="queue-row"
                :disabled="busy" :aria-pressed="draftQuality === check" @click="showBoundary(check)">
                <span class="queue-meta">{{ check.evaluation_date }}<span>{{ check.proposed_passed }}/{{ check.total }} 通过</span></span>
                <small>{{ check.markers.map(marker => boundaryReview.marker_labels[marker]).join('、') }}</small>
                <small v-if="check.regressed.length || check.coverage_lost.length" class="fail">
                  新增失败 {{ check.regressed.length }} 题 · 规则空档 {{ check.coverage_lost.length }} 题
                </small>
              </button>
            </section>
            <section v-if="draftQuality" class="evidence" aria-label="草稿试跑结果">
              <p role="status">{{ draftQuality.evaluation_date }} 规则试跑。现行 {{ draftQuality.current_passed }}/{{ draftQuality.total }}，草稿 {{ draftQuality.proposed_passed }}/{{ draftQuality.total }}。</p>
              <p v-if="draftQuality.regressed.length" class="fail">新增失败 {{ draftQuality.regressed.length }} 题</p>
              <p v-if="draftQuality.coverage_lost?.length" class="fail">规则空档需转人工 {{ draftQuality.coverage_lost.length }} 题</p>
              <p v-if="!draftQuality.changes.length">本组用例的回复没有变化。</p>
              <details v-for="item in draftQuality.changes" :key="item.id" class="record">
                <summary>{{ item.queries[0] }} · 草稿{{ item.proposed_passed ? '通过' : '失败' }}
                  <span v-if="item.coverage_lost"> · 规则空档</span>
                </summary>
                <template v-for="(query, turn) in item.queries" :key="turn">
                  <p v-if="item.queries.length > 1" class="hint">{{ query }}</p>
                  <template v-for="[label, reply] in [['现行', item.current_replies[turn]], ['草稿', item.proposed_replies[turn]]]" :key="label">
                    <p><strong>{{ label }}</strong> {{ reply.text }}</p>
                    <p v-if="reply.citation" class="hint">
                      规则 {{ reply.citation.rule_id }} · 核对日期 {{ reply.citation.effective_date }}
                      · {{ reply.citation.start }} 生效<span v-if="reply.citation.end">，{{ reply.citation.end }} 起失效</span>
                    </p>
                  </template>
                </template>
              </details>
            </section>
          </div>
          <p v-else class="hint">展开发布记录中的规则，可为最新版本建立草稿。</p>
          <section aria-label="草稿列表">
            <div class="actions">
              <label>搜索草稿<input v-model="draftQuery" type="search" placeholder="标题、编号或正文" /></label>
              <label>草稿状态<select v-model="draftFilter">
                <option value="open">待处理</option>
                <option v-for="(label, state) in draftStates" :key="state" :value="state">{{ label }}</option>
              </select></label>
            </div>
            <button v-for="item in visibleDrafts" :key="item.id" class="queue-row" :disabled="busy"
              :aria-pressed="preview?.draft.id === item.id && !editor" @click="loadDraft(item.id)">
              <span class="queue-meta">{{ titlesByRule.get(item.base_rule_id) || item.base_rule_id }}
                <span>{{ draftStates[item.state] }}</span></span>
              <small>{{ item.starts_at }} 生效 · {{ item.body.slice(0, 64) }}{{ item.body.length > 64 ? '…' : '' }}</small>
            </button>
            <p v-if="!visibleDrafts.length" class="hint" role="status">没有符合条件的草稿。</p>
          </section>
        </section>
      </div>

      <section v-else-if="tab === 'quality'" class="panel quality">
        <header><h2>客服质检</h2><div class="quality-buttons">
          <button v-if="report" :disabled="busy" @click="downloadReport">下载评估报告</button>
          <button class="primary" :disabled="busy" @click="runQuality">运行回归评估</button>
        </div></header>
        <p v-if="!report" class="hint">用模拟用例检验当前发布的规则和客服流程。</p>
        <template v-else>
          <div class="quality-controls">
            <label>评估记录<select :value="report.created_at" @change="report = runs.find(run => run.created_at === $event.target.value)">
              <option v-for="run in runs" :key="run.created_at" :value="run.created_at">{{ timeLabel(run.created_at) }} · {{ run.passed }}/{{ run.total }}</option>
            </select></label>
            <label class="checkbox"><input v-model="failedOnly" type="checkbox" />仅看失败</label>
          </div>
          <p class="score" role="status"><strong>{{ report.passed }} / {{ report.total }} 通过</strong>
            <span v-if="report.baseline_passed != null">同题旧流程 {{ report.baseline_passed }}/{{ report.total }} · 模型返回有效分类 {{ report.model_turns }} 轮</span>
            <span>规则引用命中率 {{ Math.round(report.policy_recall_at_1 * 100) }}%<template v-if="report.policy_citation_queries != null">（{{ report.policy_citation_queries }} 题）</template></span>
            <span v-if="report.comparison_run_id !== null">较上次新增失败 {{ report.regressed.length }} 项</span>
            <span v-else>暂无同条件的上次评估</span></p>
          <details v-for="item in cases" :key="item.id" class="record">
            <summary>{{ item.category }} · {{ item.queries[0] }} <span class="label" :class="{ fail: !item.passed }">{{ item.passed ? '通过' : '失败' }}</span></summary>
            <dl class="checks"><dt>预期</dt><dd><span v-for="(value, key) in item.expected" :key="key">{{ checkNames[key] }} {{ value }} </span></dd></dl>
            <p v-if="item.baseline_replies" class="hint">旧流程{{ item.baseline_passed ? '通过' : '失败' }} · {{ item.baseline_replies.at(-1)?.text }}</p>
            <ol class="transcript"><li v-for="(answer, index) in item.replies" :key="index">
              <p><strong>顾客</strong> {{ item.queries[index] }}</p><p><strong>实际回复</strong> {{ answer.text }}</p>
              <p v-if="answer.citation" class="hint">{{ answer.citation.rule_id }} · {{ answer.citation.effective_date }}</p>
              <p v-if="answer.citation && answer.citation.excerpt !== answer.text"><strong>引用原文</strong> {{ answer.citation.excerpt }}</p>
            </li></ol>
            <p v-if="!item.passed" class="fail">差异 · {{ item.differences.map(key => checkNames[key]).join('、') }}</p>
          </details>
          <p v-if="!cases.length" class="hint">没有失败用例。</p>
        </template>
      </section>
      <p v-else-if="busy" role="status">正在加载…</p>
    </template>
  </div>
</template>

<style scoped>
.operations { margin: auto; max-width: 88rem; }
.ops-nav, header, .queue-meta, .actions, .quality-controls, .quality-buttons, .score { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem; }
.ops-nav { margin-bottom: .8rem; }
.ops-nav [aria-current], .queue-row[aria-pressed='true'] { background: #e3efeb; border-color: #81aaa1; }
.split { display: grid; grid-template-columns: minmax(14rem, 1fr) minmax(0, 1.7fr); gap: 1rem; align-items: start; }
.panel { min-width: 0; background: white; border: 1px solid var(--line); padding: 1rem; border-radius: .65rem; }
header { justify-content: space-between; border-bottom: 1px solid var(--line); padding-bottom: .65rem; margin-bottom: .6rem; }
h2 { font-family: 'Noto Serif CJK SC', 'Songti SC', SimSun, serif; font-size: 1.2rem; font-weight: 700; }
h3 { font-weight: 700; }.entry { max-width: 36rem; }.entry p { margin: .4rem 0 .85rem; }
button, textarea, input, select { border: 1px solid var(--line); border-radius: .35rem; padding: .42rem .6rem; min-width: 0; }
button { color: var(--teal); } button:hover { background: var(--paper); }
button:disabled { opacity: .55; cursor: default; }
.primary, .primary:hover { background: var(--teal); border-color: var(--teal); color: white; }
.queue-row { display: grid; width: 100%; text-align: left; margin: .45rem 0; color: var(--ink); padding: .6rem; overflow-wrap: anywhere; }
.queue-meta { justify-content: space-between; font-size: .8rem; color: var(--teal); }
.queue-filters { display: grid; gap: .5rem; margin-bottom: .65rem; }
.queue-filters .actions { margin-top: 0; }
.queue-filters .actions label { display: flex; gap: .3rem; align-items: center; }
.hint, small, code { color: var(--muted); font-size: .82rem; overflow-wrap: anywhere; }
.evidence, .score { padding: .65rem .8rem; background: var(--paper); border-left: .2rem solid var(--teal); overflow-wrap: anywhere; }
.evidence p, .record p { white-space: pre-wrap; overflow-wrap: anywhere; margin-top: .3rem; }
.version-comparison { margin-top: .6rem; }
.handoff { margin-top: .8rem; padding: .75rem; border: 1px solid var(--line); background: var(--paper); border-radius: .5rem; }
.handoff button { margin-top: .5rem; }
.version-comparison select { max-width: 100%; }
.transcript { max-height: 23rem; overflow: auto; margin: .6rem 0; }
.transcript li { border-bottom: 1px solid var(--line); padding: .4rem .1rem; overflow-wrap: anywhere; white-space: pre-wrap; }
.transcript strong { color: var(--teal); font-size: .8rem; }
label { display: grid; gap: .2rem; color: var(--muted); font-size: .85rem; }
textarea, select, input { background: white; color: var(--ink); }
.actions, .block-button, .quality-controls { margin-top: .65rem; }
.draft { display: grid; gap: .65rem; margin-bottom: .75rem; }
.draft > button { justify-self: start; }
.record { padding: .65rem .1rem; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
summary { cursor: pointer; } .label { color: var(--teal); margin-left: .35rem; font-size: .8rem; }
.fail, .error { color: #922c23; } .error { margin-bottom: .6rem; }
.checkbox { display: flex; align-items: center; }
.score { margin: .75rem 0; } .score span { color: var(--muted); font-size: .85rem; }
.checks { margin-top: .5rem; font-size: .85rem; }.checks dt { font-weight: 650; }
.checks dd { display: flex; flex-wrap: wrap; gap: .4rem; }
.checks dd span { background: var(--paper); padding: .1rem .3rem; }
:is(button, input, select, textarea, summary):focus-visible { outline: 2px solid var(--teal); outline-offset: 2px; }
@media (max-width: 820px) { .split { grid-template-columns: minmax(0, 1fr); } }
</style>
