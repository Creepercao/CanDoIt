<script setup>
import { ref } from 'vue'
import SupportRuleChanges from './SupportRuleChanges.vue'

const props = defineProps({
  draftId: { type: String, required: true },
  draftHash: { type: String, required: true },
  publishedId: { type: String, default: null },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  formatTime: { type: Function, required: true },
  busy: Boolean,
})
const emit = defineEmits(['reuse-body'])

const actions = {
  created: '创建草稿',
  edited: '编辑草稿',
  rebased: '调整基准',
  archived: '归档草稿',
  restored: '恢复草稿',
  published: '发布规则',
  reused_body: '复用历史正文',
}
const fieldLabels = {
  base_rule_id: '基准版本',
  starts_at: '生效日期',
  ends_at: '失效日期',
  archived_at: '归档时间',
  published_id: '发布版本',
}
const history = ref(null)
const comparison = ref(null)
const changedElsewhere = ref(false)
const previewReuse = ref(false)
const reuseSource = ref(null)

async function loadHistory(before = null) {
  await props.perform(async () => {
    const suffix = before === null ? '' : `?${new URLSearchParams({ before })}`
    const page = await props.request(`/rules/drafts/${props.draftId}/history${suffix}`)
    const entries = before === null ? page.entries : [...history.value.entries, ...page.entries]
    history.value = { ...page, entries }
    if (before === null) {
      comparison.value = null
      previewReuse.value = false
      reuseSource.value = null
    }
  })
}

async function compareEntry(id) {
  await props.perform(async () => {
    comparison.value = null
    changedElsewhere.value = false
    previewReuse.value = false
    const result = await props.request(`/rules/drafts/${props.draftId}/history/${id}/compare`)
    if (result.draft_sha256 !== props.draftHash || result.published_id !== props.publishedId) {
      changedElsewhere.value = true
      return
    }
    comparison.value = result
  })
}

async function toggleReuseSource(entry) {
  if (reuseSource.value?.parentId === entry.id) {
    reuseSource.value = null
    return
  }
  await props.perform(async () => {
    const sourceId = entry.snapshot.source_entry_id
    const source = await props.request(`/rules/drafts/${props.draftId}/history/${sourceId}`)
    reuseSource.value = { parentId: entry.id, source }
  })
}

function formatField(field, value) {
  if (value === null) return '无'
  return field === 'archived_at' ? props.formatTime(value) : value
}
</script>

<template>
  <section class="draft-history" aria-label="草稿操作历史">
    <button :disabled="busy" @click="loadHistory()">{{ history ? '刷新操作记录' : '查看操作记录' }}</button>
    <p v-if="changedElsewhere" class="meta" role="status">草稿已更新，请从草稿列表重新打开后比对。</p>
    <template v-if="history">
      <p v-if="!history.entries.length" class="meta" role="status">暂无操作记录。</p>
      <ol v-else>
        <li v-for="entry in history.entries" :key="entry.id">
          <details>
            <summary>{{ actions[entry.action] }} <small class="meta">{{ formatTime(entry.recorded_at) }} · 模拟客服 {{ entry.operator }}</small></summary>
            <p class="meta">基准版本 {{ entry.snapshot.base_rule_id }} · {{ entry.snapshot.starts_at }} 生效<span v-if="entry.snapshot.ends_at">，{{ entry.snapshot.ends_at }} 起失效</span></p>
            <p v-if="entry.snapshot.source_rule_id" class="meta">正文来源 {{ entry.snapshot.source_rule_id }}</p>
            <p class="snapshot-body">{{ entry.snapshot.body }}</p>
            <button v-if="entry.snapshot.source_entry_id" :disabled="busy"
              :aria-expanded="reuseSource?.parentId === entry.id" @click="toggleReuseSource(entry)">
              {{ reuseSource?.parentId === entry.id ? '收起复用来源' : '查看复用来源' }}
            </button>
            <section v-if="reuseSource?.parentId === entry.id" class="differences" aria-label="历史正文来源">
              <p class="meta">{{ actions[reuseSource.source.action] }} · {{ formatTime(reuseSource.source.recorded_at) }}
                · 模拟客服 {{ reuseSource.source.operator }}</p>
              <p class="snapshot-body">{{ reuseSource.source.snapshot.body }}</p>
            </section>
            <button :disabled="busy" @click="compareEntry(entry.id)">与当前草稿比对</button>
            <section v-if="comparison?.entry.id === entry.id" class="differences" aria-label="历史草稿差异">
              <dl v-if="comparison.field_changes.length" class="meta">
                <template v-for="item in comparison.field_changes" :key="item.field">
                  <dt>{{ fieldLabels[item.field] }}</dt>
                  <dd>原值 {{ formatField(item.field, item.previous) }} · 当前 {{ formatField(item.field, item.current) }}</dd>
                </template>
              </dl>
              <SupportRuleChanges :changes="comparison.body_changes" />
              <button v-if="comparison.reuse_body_changes && !previewReuse" :disabled="busy" @click="previewReuse = true">
                预览复用正文
              </button>
              <section v-if="previewReuse" class="differences" aria-label="复用历史正文预览">
                <p class="meta">确认后仅替换当前草稿的正文，沿用当前生效日期和规则基准。</p>
                <SupportRuleChanges :changes="comparison.reuse_body_changes" />
                <button :disabled="busy" @click="emit('reuse-body', entry.id)">确认复用正文</button>
                <button :disabled="busy" @click="previewReuse = false">取消复用</button>
              </section>
            </section>
          </details>
        </li>
      </ol>
      <button v-if="history.next_before !== null" :disabled="busy" @click="loadHistory(history.next_before)">加载更早记录</button>
    </template>
  </section>
</template>

<style scoped>
.draft-history { border-top: 1px solid var(--line); padding-top: .6rem; }
.meta { color: var(--muted); font-size: .82rem; overflow-wrap: anywhere; }
ol { list-style: none; margin: .5rem 0; padding: 0; }
li { padding: .45rem 0; border-bottom: 1px solid var(--line); }
summary { cursor: pointer; }
small { margin-left: .35rem; }
p { margin: .25rem 0; }
.snapshot-body { white-space: pre-wrap; overflow-wrap: anywhere; }
.differences { margin-top: .4rem; padding: .5rem; background: var(--paper); }
dt { font-weight: 650; }
dd { margin: 0 0 .25rem; }
button { border: 1px solid var(--line); border-radius: .35rem; color: var(--teal); padding: .42rem .6rem; }
button:hover { background: var(--paper); }
button:disabled { opacity: .55; cursor: default; }
</style>
