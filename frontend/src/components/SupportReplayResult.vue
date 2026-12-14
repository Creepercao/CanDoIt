<script setup>
import SupportScenarioOrigin from './SupportScenarioOrigin.vue'

defineProps({ result: { type: Object, required: true } })

const changeLabels = { unchanged: '无变化', citation: '仅引用变化', reply: '回复变化' }
const replyLabels = {
  policy: '规则答复', order: '订单查询', gift_review: '赠品核实',
  after_sale: '售后进度', unavailable: '订单不可用', clarify: '需要澄清', handoff: '转人工',
}
</script>

<template>
  <p role="status">{{ result.evaluation_date }} 试跑 {{ result.turns.length }} 轮，{{ result.changed_turns }} 轮有变化。</p>
  <p v-if="result.scenario?.imported_from?.date_mode || result.scenario?.imported_from?.original_as_of" class="meta">
    <SupportScenarioOrigin :origin="result.scenario.imported_from" />
  </p>
  <p v-if="result.new_handoffs" class="warning">草稿新增转人工 {{ result.new_handoffs }} 轮。</p>
  <ol>
    <li v-for="(turn, index) in result.turns" :key="index" class="turn">
      <p><strong>{{ turn.query }}</strong> <span class="meta">{{ changeLabels[turn.change] }}</span></p>
      <dl>
        <template v-for="[label, reply] in [['现行', turn.current], ['草稿', turn.proposed]]" :key="label">
          <dt>{{ label }} · {{ replyLabels[reply.kind] || reply.kind }}</dt>
          <dd>
            <p>{{ reply.text }}</p>
            <p v-if="reply.citation" class="meta">
              规则 {{ reply.citation.rule_id }} · 核对日期 {{ reply.citation.effective_date }}
              · {{ reply.citation.start }} 生效<span v-if="reply.citation.end">，{{ reply.citation.end }} 起失效</span>
            </p>
          </dd>
        </template>
      </dl>
    </li>
  </ol>
</template>

<style scoped>
ol { margin: .5rem 0; padding-left: 1.5rem; list-style: decimal; }
.turn { border-top: 1px solid var(--line); padding: .5rem 0; }
dt { color: var(--teal); font-weight: 650; font-size: .82rem; margin-top: .35rem; }
dd { margin: 0; }
p { white-space: pre-wrap; overflow-wrap: anywhere; margin: .25rem 0; }
.meta { color: var(--muted); font-size: .82rem; }
.warning { color: #922c23; }
</style>
