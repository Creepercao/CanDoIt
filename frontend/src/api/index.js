import axios from 'axios'
import { startChatRun } from './runStream.js'

const api = axios.create({
  baseURL: '/api',
  timeout: 300000,
})

export function createSupportRequestId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('')
}

export async function customerServiceRequest(path, { method = 'get', token, staff, data } = {}) {
  const response = await api.request({
    url: `/customer-service${path}`,
    method,
    headers: { ...(token ? { 'X-Demo-Session': token } : {}), ...(staff ? { 'X-Demo-Staff': staff } : {}) },
    data,
    timeout: method === 'post' && path === '/staff/quality' ? 240000 : 10000,
  })
  return response.data
}

export async function fetchProviders() {
  const { data } = await api.get('/providers')
  return data
}

export async function createProvider({ name, type, baseUrl, apiKey }) {
  const { data } = await api.post('/providers', {
    name, type, base_url: baseUrl, api_key: apiKey,
  })
  return data
}

export async function updateProvider(name, { type, baseUrl, apiKey }) {
  const { data } = await api.put(`/providers/${encodeURIComponent(name)}`, {
    type, base_url: baseUrl, api_key: apiKey,
  })
  return data
}

export async function deleteProvider(name) {
  const { data } = await api.delete(`/providers/${encodeURIComponent(name)}`)
  return data
}

export async function fetchModels(type = '') {
  const { data } = await api.get('/models', { params: { type } })
  return data
}

export async function fetchChatModels() {
  const { data } = await api.get('/models/chat')
  return data
}

export async function fetchImageModels() {
  const { data } = await api.get('/models/image')
  return data
}

export async function fetchVideoModels() {
  const { data } = await api.get('/models/video')
  return data
}

export async function refreshModels() {
  const { data } = await api.post('/refresh-models')
  return data
}

// ── Shared SSE stream reader ──────────────────────────────────────────

async function readSSEStream(response, onEvent) {
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let currentEvent = 'message'

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''

    for (const line of lines) {
      if (line.startsWith('event: ')) {
        currentEvent = line.slice(7).trim()
      } else if (line.startsWith('data: ')) {
        try {
          const data = JSON.parse(line.slice(6))
          onEvent(currentEvent, data)
        } catch {}
        currentEvent = 'message'
      }
    }
  }
}


// ── Chat ──────────────────────────────────────────────────────────────

export async function sendMessage({
  message,
  chatModelId = '',
  imageModelId = '',
  videoModelId = '',
  sessionId = '',
  history = [],
  stream = false,
  onEvent = null,
  abortSignal = null,
  resume = null,
  onSubmitted = null,
}) {
  if (stream && onEvent) {
    return await streamChat({ message, chatModelId, imageModelId, videoModelId, sessionId, history, onEvent, abortSignal, resume, onSubmitted })
  }
  const { data } = await api.post('/chat/sync', {
    message,
    chat_model_id: chatModelId,
    image_model_id: imageModelId,
    video_model_id: videoModelId,
    stream: false,
  })
  return data
}

async function streamChat({ message, chatModelId, imageModelId, videoModelId, sessionId, history, onEvent, abortSignal, resume, onSubmitted }) {
  return startChatRun({
    message,
    chat_model_id: chatModelId,
    image_model_id: imageModelId,
    video_model_id: videoModelId,
    session_id: sessionId || '',
    history: (history || []).map(({ role, content }) => ({ role, content })),
  }, onEvent, { signal: abortSignal, resume, onSubmitted })
}


// ── PPT ───────────────────────────────────────────────────────────────

export async function streamPPT({ topic, theme, slideCount, purpose, chatModelId, onEvent, abortSignal }) {
  const response = await fetch('/api/generate-ppt', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      topic,
      theme,
      slide_count: slideCount,
      purpose,
      chat_model_id: chatModelId,
      stream: true,
    }),
    signal: abortSignal,
  })
  return await readSSEStream(response, onEvent)
}


// ── Scholar Notes ─────────────────────────────────────────────────────

export async function streamNote({ topic, style, chatModelId, onEvent, abortSignal }) {
  const response = await fetch('/api/generate-note', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      topic,
      style,
      chat_model_id: chatModelId,
      stream: true,
    }),
    signal: abortSignal,
  })
  return await readSSEStream(response, onEvent)
}

export async function generateImage({ prompt, modelId = '', negativePrompt = '', width = 1024, height = 1024, steps = 20 }) {
  const { data } = await api.post('/generate-image', {
    prompt, model_id: modelId, negative_prompt: negativePrompt,
    width, height, steps,
  })
  return data
}

export async function generateVideo({ prompt, modelId = '', duration = 5 }) {
  const { data } = await api.post('/generate-video', { prompt, model_id: modelId, duration })
  return data
}

export async function fetchSkills() {
  const { data } = await api.get('/skills')
  return data
}

export async function toggleSkill(name, enabled) {
  const { data } = await api.post(`/skills/${encodeURIComponent(name)}/toggle`, null, {
    params: { enabled },
  })
  return data
}

export async function installSkillPackage(file) {
  const formData = new FormData()
  formData.append('file', file)
  const { data } = await api.post('/skills/packages/install', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return data
}

export async function uninstallSkillPackage(name) {
  const { data } = await api.delete(`/skills/packages/${encodeURIComponent(name)}`)
  return data
}

export async function fetchSkillPackages() {
  const { data } = await api.get('/skills/packages')
  return data
}

export async function fetchSkillReadme(name) {
  const { data } = await api.get(`/skills/${encodeURIComponent(name)}/readme`)
  return data
}

export async function exportPptx({
  htmlContent = '',
  htmlUrl = '',
  title = '',
  mode = 'final',
  framesPerSlide = 3,
}) {
  const { data } = await api.post('/skills/ppt-animation/export-pptx', {
    html_content: htmlContent,
    html_url: htmlUrl,
    title,
    mode,
    frames_per_slide: framesPerSlide,
  })
  return data
}

// ---- Session API ----

export async function createSession() {
  const { data } = await api.post('/sessions')
  return data
}

export async function fetchSessions() {
  const { data } = await api.get('/sessions')
  return data
}

export async function fetchSession(id) {
  const { data } = await api.get(`/sessions/${encodeURIComponent(id)}`)
  return data
}

export async function saveSession(id, messages) {
  const { data } = await api.put(`/sessions/${encodeURIComponent(id)}`, { messages })
  return data
}

export async function deleteSessionApi(id) {
  const { data } = await api.delete(`/sessions/${encodeURIComponent(id)}`)
  return data
}

// ---- Safety / execution review ----

export async function fetchSafetyStatus() {
  const { data } = await api.get('/safety/status')
  return data
}

export async function fetchSafetyPolicy() {
  const { data } = await api.get('/safety/policy')
  return data
}

export async function fetchSafetySettings() {
  const { data } = await api.get('/safety/settings')
  return data
}

export async function updateSafetySettings(changes) {
  const { data } = await api.patch('/safety/settings', changes)
  return data
}

export async function fetchAuditTrail(params = {}) {
  const { data } = await api.get('/safety/audit', { params })
  return data
}

export async function fetchRunAudit(runId) {
  const { data } = await api.get(`/safety/audit/${encodeURIComponent(runId)}`)
  return data
}

export async function verifyAuditChain(day = '') {
  const { data } = await api.get('/safety/audit/verify', { params: day ? { day } : {} })
  return data
}

export async function fetchApprovals() {
  const { data } = await api.get('/safety/approvals')
  return data
}

export async function decideApproval(approvalId, approved, note = '', runId = '') {
  const prefix = runId ? '/runs/' + encodeURIComponent(runId) : '/safety'
  const { data } = await api.post(`${prefix}/approvals/${encodeURIComponent(approvalId)}`, {
    approved, note, decided_by: 'user',
  })
  return data
}

export async function reviewText({ text, stage = 'action', agent = '' }) {
  const { data } = await api.post('/safety/review', { text, stage, agent })
  return data
}

// ---- Run history / observability ----

export async function fetchRuns({ limit = 100, sessionId = '' } = {}) {
  const { data } = await api.get('/runs', {
    params: { limit, ...(sessionId ? { session_id: sessionId } : {}) },
  })
  return data
}

export async function fetchRun(runId) {
  const { data } = await api.get(`/runs/${encodeURIComponent(runId)}`)
  return data
}

export async function fetchRunStats(limit = 200) {
  const { data } = await api.get('/runs/stats', { params: { limit } })
  return data
}

export async function fetchRunChain(runId, format = 'json') {
  const { data } = await api.get(`/runs/${encodeURIComponent(runId)}/chain`, {
    params: format === 'text' ? { format: 'text' } : {},
  })
  return data
}

export async function fetchRunPricing() {
  const { data } = await api.get('/runs/pricing')
  return data
}

export async function deleteRun(runId) {
  const { data } = await api.delete(`/runs/${encodeURIComponent(runId)}`)
  return data
}

// ---- Cross-session memory ----

export async function fetchMemories(params = {}) {
  const { data } = await api.get('/memory', { params })
  return data
}

export async function fetchMemoryStats() {
  const { data } = await api.get('/memory/stats')
  return data
}

export async function createMemory({ text, kind = 'fact', status = '', tags = [] }) {
  const { data } = await api.post('/memory', { text, kind, status: status || null, tags })
  return data
}

export async function confirmMemory(memoryId) {
  const { data } = await api.post(`/memory/${encodeURIComponent(memoryId)}/confirm`)
  return data
}

export async function rejectMemory(memoryId) {
  const { data } = await api.post(`/memory/${encodeURIComponent(memoryId)}/reject`)
  return data
}

export async function deleteMemory(memoryId) {
  const { data } = await api.delete(`/memory/${encodeURIComponent(memoryId)}`)
  return data
}

export async function searchMemory(query, topK = 5) {
  const { data } = await api.post('/memory/search', { query, top_k: topK })
  return data
}
