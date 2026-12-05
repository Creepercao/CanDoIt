<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  draftId: { type: String, required: true },
  draftHash: { type: String, required: true },
  asOf: { type: String, required: true },
  initialProduct: { type: String, default: 'cream' },
  initialChannel: { type: String, default: 'web' },
  products: { type: Object, required: true },
  channels: { type: Object, required: true },
  request: { type: Function, required: true },
  perform: { type: Function, required: true },
  busy: Boolean,
})

const buyer = ref('a')
const product = ref(props.initialProduct)
const channel = ref(props.initialChannel)
const questions = ref('')
const result = ref(null)
const turns = computed(() => questions.value.split(/\r?\n/).map(line => line.trim()).filter(Boolean))
const invalid = computed(() => turns.value.length > 6 || turns.value.some(question => question.length > 1000))

watch([questions, buyer, product, channel, () => props.asOf], () => { result.value = null })

async function replay() {
  await props.perform(async () => {
    result.value = null
    result.value = await props.request(`/rules/drafts/${props.draftId}/quality/replay`, 'post', {
      draft_sha256: props.draftHash,
      as_of: props.asOf,
      buyer: buyer.value,
      product: product.value,
      channel: channel.value,
      questions: turns.value,
    })
  })
}
</script>

<template>
  <details class="draft-replay" aria-label="自定义对话试跑">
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
      <label>顾客问题，每行一轮，最多 6 轮
        <textarea v-model="questions" rows="4" maxlength="6005" :disabled="busy" required />
      </label>
      <p v-if="invalid" class="validation" role="status">请限制在 6 轮以内，每轮最多 1000 字。</p>
      <p class="meta">试跑日期 {{ asOf || '请先选择试跑日期' }}</p>
      <button type="submit" :disabled="busy || !asOf || !turns.length || invalid">试跑自定义对话</button>
    </form>
    <section v-if="result" aria-label="自定义对话结果">
      <p role="status">已试跑 {{ result.turns.length }} 轮，{{ result.changed_turns }} 轮有变化。</p>
      <ol>
        <li v-for="(turn, index) in result.turns" :key="index">
          <p><strong>{{ turn.query }}</strong></p>
          <p>现行 · {{ turn.current.text }}</p>
          <p>草稿 · {{ turn.proposed.text }}</p>
        </li>
      </ol>
    </section>
  </details>
</template>

<style scoped>
.draft-replay { border-top: 1px solid var(--line); padding-top: .6rem; }
summary { cursor: pointer; }
form { display: grid; gap: .5rem; margin: .5rem 0; }
.scope { display: flex; flex-wrap: wrap; gap: .45rem; }
label { display: grid; gap: .2rem; color: var(--muted); font-size: .85rem; }
button, select, textarea { border: 1px solid var(--line); border-radius: .35rem; padding: .42rem .6rem; }
textarea { min-width: 0; resize: vertical; }
button { color: var(--teal); justify-self: start; }
button:disabled { opacity: .55; }
p { white-space: pre-wrap; overflow-wrap: anywhere; margin: .25rem 0; }
.meta { color: var(--muted); font-size: .82rem; }
.validation { color: #922c23; }
</style>
