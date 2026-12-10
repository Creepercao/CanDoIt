<script setup>
import { ref } from 'vue'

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

function clearSelection() {
  selectedIds.value = []
  notice.value = ''
}

async function loadScenarios() {
  await props.perform(async () => {
    manifest.value = await props.request(`/rules/versions/${versionId.value}/batch-scenarios`)
    clearSelection()
  })
}

async function importSelected() {
  let imported
  await props.perform(async () => {
    const path = `/rules/drafts/${props.draftId}/quality/scenarios/import/${manifest.value.version_id}`
    imported = await props.request(path, 'post', { draft_sha256: props.draftHash, scenario_ids: selectedIds.value })
    notice.value = `已导入 ${imported.scenarios.length} 个场景，本次新增 ${imported.created} 个。`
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
          <details>
            <summary>{{ scenario.name }} · {{ scenario.as_of }} · {{ scenario.questions.length }} 轮</summary>
            <p class="meta">顾客 {{ scenario.buyer.toUpperCase() }} · {{ products[scenario.product] }} · {{ channels[scenario.channel] }}</p>
            <ol>
              <li v-for="(question, index) in scenario.questions" :key="index">{{ question }}</li>
            </ol>
          </details>
        </li>
      </ul>
      <p class="meta">导入会保留原模拟日期、顾客、商品、渠道和问句。</p>
      <button type="button" :disabled="busy || !selectedIds.length" @click="importSelected">导入所选场景</button>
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
