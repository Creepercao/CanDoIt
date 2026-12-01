<script setup>
defineProps({ changes: { type: Array, required: true } })

const labels = { deleted: '删减', added: '新增', unchanged: '保留' }
</script>

<template>
  <p v-if="changes.every(block => block.kind === 'unchanged')" class="unchanged-note">正文无变化。</p>
  <ul v-else class="body-changes" aria-label="规则正文变化">
    <li v-for="(block, index) in changes" :key="index" :class="block.kind">
      <strong>{{ labels[block.kind] }}</strong>
      <p v-for="(line, lineIndex) in block.lines" :key="lineIndex">{{ line || '（空行）' }}</p>
    </li>
  </ul>
</template>

<style scoped>
.unchanged-note, strong { font-size: .82rem; }
.unchanged-note { color: var(--muted); }
.body-changes { margin-top: .6rem; }
li { padding: .4rem .6rem; margin-top: .25rem; border-radius: .3rem; }
p { white-space: pre-wrap; overflow-wrap: anywhere; margin-top: .3rem; }
.added { background: #e3efeb; }
.deleted { background: #f9e9e6; }
</style>
