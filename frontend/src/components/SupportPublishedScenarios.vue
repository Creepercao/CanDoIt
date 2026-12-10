<script setup>
import { ref } from 'vue'

const props = defineProps({
  sources: { type: Array, required: true },
  products: { type: Object, required: true },
  channels: { type: Object, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  busy: Boolean,
})

const versionId = ref(props.sources[0]?.id || '')
const manifest = ref(null)

async function loadScenarios() {
  await props.perform(async () => {
    manifest.value = await props.request(`/rules/versions/${versionId.value}/batch-scenarios`)
  })
}
</script>

<template>
  <details class="published-scenarios" aria-label="已发布规则的试跑场景">
    <summary>从发布附件复用场景</summary>
    <div class="source">
      <label>来源版本
        <select v-model="versionId" :disabled="busy" @change="manifest = null">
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
          <details>
            <summary>{{ scenario.name }} · {{ scenario.as_of }} · {{ scenario.questions.length }} 轮</summary>
            <p class="meta">顾客 {{ scenario.buyer.toUpperCase() }} · {{ products[scenario.product] }} · {{ channels[scenario.channel] }}</p>
            <ol>
              <li v-for="(question, index) in scenario.questions" :key="index">{{ question }}</li>
            </ol>
          </details>
        </li>
      </ul>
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
ol { padding-left: 1.5rem; list-style: decimal; overflow-wrap: anywhere; }
</style>
