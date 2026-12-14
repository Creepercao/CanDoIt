<script setup>
import { dateModeLabels } from '../utils/supportScenarioDates'

defineProps({ origin: { type: Object, required: true } })
</script>

<template>
  <span v-if="origin.original_as_of">原模拟日期 {{ origin.original_as_of }} · </span>
  <span v-if="dateModeLabels[origin.date_mode]">首次导入日期策略：{{ dateModeLabels[origin.date_mode] }} </span>
  <span v-if="origin.source_anchor && origin.draft_anchor">
    · 平移基准日（来源 → 导入时草稿）：{{ origin.source_anchor }} → {{ origin.draft_anchor }}
  </span>
</template>
