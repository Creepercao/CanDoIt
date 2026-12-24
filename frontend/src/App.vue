<script setup>
import { onMounted, watch } from 'vue'
import { useChatStore } from './stores/chat.js'
import ChatPanel from './components/ChatPanel.vue'
import CustomerService from './components/CustomerService.vue'
import ImageGenerator from './components/ImageGenerator.vue'
import VideoGenerator from './components/VideoGenerator.vue'
import SkillManager from './components/SkillManager.vue'
import PPTGenerator from './components/PPTGenerator.vue'
import ScholarNotes from './components/ScholarNotes.vue'
import ProviderEditor from './components/ProviderEditor.vue'
import SafetyPanel from './components/SafetyPanel.vue'
import RunHistory from './components/RunHistory.vue'
import MemoryPanel from './components/MemoryPanel.vue'
import ModelSelector from './components/ModelSelector.vue'

const store = useChatStore()

onMounted(async () => {
  await Promise.all([
    store.loadModels(),
    store.loadSkills(),
    store.loadSessions(),
    store.loadProviders(),
  ])
})

const tabs = [
  { key: 'support', label: '🛍 客服', component: CustomerService },
  { key: 'chat', label: '💬 对话', component: ChatPanel },
  { key: 'image', label: '🎨 文生图', component: ImageGenerator },
  { key: 'video', label: '🎬 文生视频', component: VideoGenerator },
  { key: 'ppt', label: '📊 PPT', component: PPTGenerator },
  { key: 'notes', label: '📓 笔记', component: ScholarNotes },
  { key: 'skills', label: '🔧 技能', component: SkillManager },
  { key: 'safety', label: '🔒 安全', component: SafetyPanel },
  { key: 'runs', label: '📈 运行', component: RunHistory },
  { key: 'memory', label: '🧠 记忆', component: MemoryPanel },
  { key: 'providers', label: '⚙️ Providers', component: ProviderEditor },
]
async function deleteSession(session) {
  const title = session.meta?.title || 'New Chat'
  if (!window.confirm(`删除会话「${title}」？`)) return
  await store.deleteSession(session.id)
}
</script>

<template>
  <div class="flex h-screen bg-gray-950 overflow-hidden">
    <!-- Sidebar -->
    <aside class="w-16 lg:w-64 bg-white border-r border-gray-700/60 flex flex-col shrink-0">
      <!-- Logo -->
      <div class="px-4 py-4 border-b border-gray-700/50">
        <div class="flex items-center gap-3">
          <span class="text-2xl">🤖</span>
          <span class="hidden lg:block font-bold text-lg">CanDoIt</span>
        </div>
        <p class="hidden lg:block text-xs text-gray-500 mt-1">多智能体协作平台</p>
      </div>

      <!-- Tabs -->
      <nav class="flex-1 min-h-0 overflow-y-auto py-4 space-y-1 px-2">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          :aria-label="tab.label.slice(3)"
          :aria-current="store.activeTab === tab.key ? 'page' : undefined"
          @click="store.activeTab = tab.key"
          :class="[
            'flex items-center gap-3 w-full px-3 py-2.5 rounded-xl text-sm font-medium transition-colors',
            store.activeTab === tab.key
              ? 'bg-primary-600/20 text-primary-400 border border-primary-500/30'
              : 'text-gray-400 hover:text-slate-900 hover:bg-gray-800',
          ]"
        >
          <span class="text-lg">{{ tab.label.slice(0, 2) }}</span>
          <span class="hidden lg:block">{{ tab.label.slice(3) }}</span>
        </button>
      </nav>

      <!-- Sessions -->
      <div v-if="store.activeTab !== 'support'" class="hidden lg:block px-2 py-2 border-t border-gray-700/30">
        <div class="flex items-center justify-between px-2 mb-1">
          <span class="text-[10px] text-gray-500 uppercase tracking-wider">Sessions</span>
          <button
            @click="store.newSession()"
            :disabled="store.chatLocked"
            class="text-xs text-gray-500 hover:text-slate-900 px-2 py-0.5 rounded hover:bg-surface-700 transition-colors"
            title="New Chat"
          >+</button>
        </div>
        <div class="space-y-0.5 max-h-48 overflow-y-auto">
          <div
            v-for="s in store.sessions"
            :key="s.id"
            :class="[
              'group flex items-center gap-1 rounded-lg text-xs transition-colors',
              store.currentSessionId === s.id
                ? 'bg-primary-600/20 text-primary-400'
                : 'text-gray-400 hover:text-slate-900 hover:bg-gray-800',
            ]"
          >
            <button
              @click="store.switchSession(s.id)"
              :disabled="store.chatLocked"
              class="min-w-0 flex-1 text-left px-2 py-1.5 truncate"
              :title="s.meta?.title || 'New Chat'"
            >
              {{ s.meta?.title || 'New Chat' }}
            </button>
            <button
              @click.stop="deleteSession(s)"
              :disabled="store.chatLocked && store.currentSessionId === s.id"
              class="shrink-0 w-6 h-6 rounded-md text-gray-600 hover:text-red-300 hover:bg-red-500/10 opacity-0 group-hover:opacity-100 transition"
              title="Delete session"
              aria-label="Delete session"
            >
              ×
            </button>
          </div>
          <div v-if="store.sessions.length === 0" class="text-[10px] text-gray-600 px-2">
            No sessions yet
          </div>
        </div>
      </div>

      <!-- Model info footer -->
      <div v-if="store.activeTab !== 'support'" class="hidden lg:block px-4 py-3 border-t border-gray-700/50 space-y-2 text-xs text-gray-500">
        <div class="flex items-center justify-between">
          <span>对话</span>
          <span class="text-gray-400 truncate ml-2 max-w-[120px]">{{ store.selectedChatModel || '未选择' }}</span>
        </div>
        <div class="flex items-center justify-between">
          <span>图像</span>
          <span class="text-gray-400 truncate ml-2 max-w-[120px]">{{ store.selectedImageModel || '未选择' }}</span>
        </div>
        <div class="flex items-center justify-between">
          <span>视频</span>
          <span class="text-gray-400 truncate ml-2 max-w-[120px]">{{ store.selectedVideoModel || '未选择' }}</span>
        </div>
        <div class="flex items-center justify-between">
          <span>技能</span>
          <span class="text-gray-400">{{ store.enabledSkills.length }}/{{ store.skills.length }}</span>
        </div>
      </div>
    </aside>

    <!-- Main content -->
    <main class="flex-1 flex flex-col min-w-0">
      <!-- Top bar with model selectors -->
      <header v-if="store.activeTab !== 'support'" class="px-4 py-2 border-b border-gray-700/60 bg-white/85 backdrop-blur flex items-center gap-4 shrink-0 overflow-x-auto">
        <div class="flex items-center gap-4 flex-1 min-w-0">
          <ModelSelector model-type="chat" class="min-w-[180px] max-w-[300px]" />
          <div class="hidden md:flex items-center gap-1 text-gray-600 text-xs">
            <span class="w-1 h-1 rounded-full bg-green-500"></span>
            <span v-if="store.chatModels.length">{{ store.chatModels.length }} 对话模型</span>
            <span v-else class="text-yellow-500">加载中...</span>
          </div>
          <div class="hidden md:flex items-center gap-1 text-gray-600 text-xs">
            <span class="w-1 h-1 rounded-full bg-purple-500"></span>
            <span>{{ store.imageModels.length }} 图像模型</span>
          </div>
          <div class="hidden md:flex items-center gap-1 text-gray-600 text-xs">
            <span class="w-1 h-1 rounded-full bg-pink-500"></span>
            <span>{{ store.videoModels.length }} 视频模型</span>
          </div>
        </div>
        <button
          v-if="store.pendingApprovals.length"
          @click="store.activeTab = 'safety'"
          class="text-xs px-3 py-1 rounded-lg bg-orange-600/20 border border-orange-500/40 text-orange-300
                 hover:bg-orange-600/30 transition-colors shrink-0 animate-pulse"
          title="有动作正在等待人工审批"
        >
          ⏸ {{ store.pendingApprovals.length }} 项待审批
        </button>
        <button
          @click="store.doRefreshModels()"
          class="text-xs text-gray-500 hover:text-slate-900 px-3 py-1 rounded-lg hover:bg-surface-700 transition-colors shrink-0"
          title="刷新模型"
        >
          🔄 刷新
        </button>
      </header>

      <!-- Tab content -->
      <div class="flex-1 min-h-0">
        <KeepAlive>
          <CustomerService v-if="store.activeTab === 'support'" key="support" />
          <ChatPanel v-else-if="store.activeTab === 'chat'" key="chat" />
          <ImageGenerator v-else-if="store.activeTab === 'image'" key="image" />
          <VideoGenerator v-else-if="store.activeTab === 'video'" key="video" />
          <PPTGenerator v-else-if="store.activeTab === 'ppt'" key="ppt" />
          <ScholarNotes v-else-if="store.activeTab === 'notes'" key="notes" />
          <SkillManager v-else-if="store.activeTab === 'skills'" key="skills" />
          <SafetyPanel v-else-if="store.activeTab === 'safety'" key="safety" />
          <RunHistory v-else-if="store.activeTab === 'runs'" key="runs" />
          <MemoryPanel v-else-if="store.activeTab === 'memory'" key="memory" />
          <ProviderEditor v-else-if="store.activeTab === 'providers'" key="providers" />
        </KeepAlive>
      </div>
    </main>
  </div>
</template>
