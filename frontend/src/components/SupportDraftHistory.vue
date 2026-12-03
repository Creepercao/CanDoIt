<script setup>
import { ref } from 'vue'

const props = defineProps({
  draftId: { type: String, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  formatTime: { type: Function, required: true },
  busy: Boolean,
})

const actions = {
  created: '创建草稿',
  edited: '编辑草稿',
  rebased: '调整基准',
  archived: '归档草稿',
  restored: '恢复草稿',
  published: '发布规则',
}
const history = ref(null)

async function loadHistory(before = null) {
  await props.perform(async () => {
    const suffix = before === null ? '' : `?${new URLSearchParams({ before })}`
    const page = await props.request(`/rules/drafts/${props.draftId}/history${suffix}`)
    const entries = before === null ? page.entries : [...history.value.entries, ...page.entries]
    history.value = { ...page, entries }
  })
}
</script>

<template>
  <section class="draft-history" aria-label="草稿操作历史">
    <button :disabled="busy" @click="loadHistory()">{{ history ? '刷新操作记录' : '查看操作记录' }}</button>
    <template v-if="history">
      <p v-if="!history.entries.length" class="meta" role="status">暂无操作记录。</p>
      <ol v-else>
        <li v-for="entry in history.entries" :key="entry.id">
          <details>
            <summary>{{ actions[entry.action] }} <small class="meta">{{ formatTime(entry.recorded_at) }} · 模拟客服 {{ entry.operator }}</small></summary>
            <p class="meta">基准版本 {{ entry.snapshot.base_rule_id }} · {{ entry.snapshot.starts_at }} 生效<span v-if="entry.snapshot.ends_at">，{{ entry.snapshot.ends_at }} 起失效</span></p>
            <p v-if="entry.snapshot.source_rule_id" class="meta">正文来源 {{ entry.snapshot.source_rule_id }}</p>
            <p class="snapshot-body">{{ entry.snapshot.body }}</p>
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
button { border: 1px solid var(--line); border-radius: .35rem; color: var(--teal); padding: .42rem .6rem; }
button:hover { background: var(--paper); }
button:disabled { opacity: .55; cursor: default; }
</style>
