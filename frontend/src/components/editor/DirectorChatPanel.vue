<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'

import DirectorArtifactCard from '@/components/editor/DirectorArtifactCard.vue'
import { useDirectorConversationStore } from '@/stores/directorConversation'
import { useEditingStore } from '@/stores/editing'
import type { DirectorArtifact } from '@/types/directorConversation'
import { formatDateTime } from '@/utils/format'

const director = useDirectorConversationStore()
const editing = useEditingStore()

const draft = ref('')
const listRef = ref<HTMLElement | null>(null)

const busy = computed(() => director.sending || director.loading)
const canSend = computed(() => Boolean(draft.value.trim()) && !busy.value)
const contextHint = computed(() => {
  const items = editing.selectedItems
  if (items.length) {
    const names = items
      .map((item) => item.name)
      .filter((name): name is string => Boolean(name))
    return `已引用 ${items.length} 个片段${names.length ? `：${names.join('、')}` : ''}`
  }
  if (editing.playheadMs > 0) {
    const seconds = Math.floor(editing.playheadMs / 1000)
    return `已引用当前位置 ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
  }
  return '未引用片段，可直接描述要改的地方'
})
const sessionLabel = computed(() => {
  const session = director.session
  if (!session) return '未连接'
  return `方案 v${session.active_plan_revision}`
})
const bindingLabel = computed(() =>
  director.bindingReady ? '已绑定时间线' : '首轮剪辑未绑定',
)

function formatElapsed(ms: number): string {
  if (!ms) return ''
  const seconds = Math.floor(ms / 1000)
  if (seconds < 60) return `${seconds}s`
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
}

function artifactsFor(ids: string[]): DirectorArtifact[] {
  return ids
    .map((id) => director.artifacts[id])
    .filter((artifact): artifact is DirectorArtifact => Boolean(artifact))
}

function scrollToBottom(): void {
  void nextTick(() => {
    const node = listRef.value
    if (node) node.scrollTop = node.scrollHeight
  })
}

async function sendMessage(): Promise<void> {
  const text = draft.value.trim()
  if (!text || busy.value) return
  draft.value = ''
  await director.send(text)
  scrollToBottom()
}

async function handleConfirm(id: string): Promise<void> {
  const ok = await director.confirmArtifact(id)
  if (!ok) return
  const artifact = director.artifacts[id]
  if (artifact?.status === 'applied' && artifact.kind === 'storyline_brief') {
    ElMessage.success('已生成剪辑提案，请确认后再写入时间线')
  } else if (
    artifact?.status === 'applied' &&
    artifact.kind === 'edit_proposal'
  ) {
    ElMessage.success('剪辑提案已应用')
  } else if (artifact?.status === 'applied') {
    ElMessage.success('修改已应用')
  } else if (artifact?.status === 'unsupported') {
    ElMessage.warning('剪辑 Agent 尚未接入，修改指令已生成但未执行')
  } else if (
    ['failed', 'rejected', 'conflict'].includes(artifact?.status ?? '')
  ) {
    ElMessage.error('应用失败，请查看卡片里的回执')
  } else {
    ElMessage.info('修改已处理')
  }
  scrollToBottom()
}

async function handleRegenerate(id: string): Promise<void> {
  const ok = await director.regenerateBrief(id)
  if (ok) {
    ElMessage.success('已按当前导演方案重新生成故事线 brief')
  }
  scrollToBottom()
}

async function handleCancel(id: string): Promise<void> {
  const ok = await director.cancelArtifact(id)
  if (ok) {
    ElMessage.info('已取消这条修改')
  }
  scrollToBottom()
}

function handleKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault()
    void sendMessage()
  }
}

onMounted(() => {
  void director.ensureSession().then(scrollToBottom)
})

watch(
  () => editing.projectId,
  () => {
    director.reset()
    draft.value = ''
    void director.ensureSession().then(scrollToBottom)
  },
)

watch(
  () => director.messages.length,
  () => scrollToBottom(),
)
</script>

<template>
  <section class="director-chat">
    <header class="chat-head">
      <div>
        <h3>导演对话</h3>
        <p>{{ sessionLabel }} · {{ bindingLabel }}</p>
      </div>
      <span class="chat-state" :class="{ 'chat-state--ready': director.bindingReady }">
        {{ director.bindingReady ? '就绪' : '预览模式' }}
      </span>
    </header>

    <div v-if="director.loading" class="chat-empty">
      <p>正在读取导演会话…</p>
    </div>

    <div v-else-if="!director.sessionReady" class="chat-empty">
      <h4>还没有可用的导演会话</h4>
      <p>先在项目详情页生成一版导演方案，再回到工作台对话。</p>
      <p v-if="director.error" class="chat-error">{{ director.error }}</p>
    </div>

    <template v-else>
      <div ref="listRef" class="chat-list">
        <div v-if="!director.messages.length" class="chat-empty chat-empty--in-list">
          <h4>可以直接说你想怎么改</h4>
          <p>比如“把开头字幕改得口语一点”“给整体加一段悬浮文字”。</p>
          <p>选中时间线片段后再发送，导演会优先按选中项理解。</p>
        </div>

        <div
          v-for="message in director.messages"
          :key="message.id"
          class="chat-message"
          :class="`chat-message--${message.role}`"
        >
          <div class="chat-bubble">
            <p>{{ message.text }}</p>
            <time v-if="message.created_at" class="chat-time">
              {{ formatDateTime(message.created_at) }}
            </time>
          </div>

          <template v-if="message.role === 'director'">
            <DirectorArtifactCard
              v-for="artifact in artifactsFor(message.artifact_ids)"
              :key="artifact.id"
              :artifact="artifact"
              :busy="director.isConfirming(artifact.id)"
              @confirm="handleConfirm"
              @cancel="handleCancel"
              @regenerate="handleRegenerate"
            />
          </template>
        </div>
      </div>

      <p v-if="director.error" class="chat-error">{{ director.error }}</p>

      <div
        v-if="director.sending && director.progressText"
        class="chat-progress"
      >
        <span class="chat-progress-dot" aria-hidden="true"></span>
        <span class="chat-progress-text">{{ director.progressText }}</span>
        <span v-if="director.progressElapsedMs" class="chat-progress-time">
          {{ formatElapsed(director.progressElapsedMs) }}
        </span>
      </div>

      <footer class="chat-composer">
        <p class="chat-context">{{ contextHint }}</p>
        <el-input
          v-model="draft"
          type="textarea"
          :rows="3"
          maxlength="500"
          resize="none"
          placeholder="告诉导演你想怎么改：改哪段、想达到什么效果"
          @keydown="handleKeydown"
        />
        <div class="chat-composer-foot">
          <span>{{ draft.length }} / 500</span>
          <el-button
            type="primary"
            size="small"
            :loading="director.sending"
            :disabled="!canSend"
            @click="sendMessage"
          >
            发送
          </el-button>
        </div>
      </footer>
    </template>
  </section>
</template>

<style scoped>
.director-chat {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 0 0 14px 14px;
  background: #ffffff;
}

.chat-head {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 11px 12px 9px;
  border-bottom: 1px solid var(--line);
}

.chat-head h3 {
  font-family: var(--font-display);
  font-size: 14px;
  font-weight: 700;
}

.chat-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 9px;
}

.chat-state {
  padding: 2px 7px;
  border-radius: 999px;
  color: #8a7560;
  font-size: 8px;
  white-space: nowrap;
  background: #fdf8ee;
}

.chat-state--ready {
  color: #3f7a5c;
  background: #edf7f1;
}

.chat-list {
  min-height: 0;
  flex: 1;
  overflow-y: auto;
  padding: 10px 10px 4px;
}

.chat-message {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 10px;
}

.chat-message--user {
  align-items: flex-end;
}

.chat-message--director {
  align-items: flex-start;
}

.chat-bubble {
  max-width: 92%;
  padding: 7px 9px;
  border-radius: 10px;
  color: var(--text-soft);
  font-size: 10px;
  line-height: 1.6;
  background: #f5f8f6;
}

.chat-message--user .chat-bubble {
  color: #ffffff;
  background: #4c8c74;
}

.chat-time {
  display: block;
  margin-top: 2px;
  color: var(--faint);
  font-size: 8px;
}

.chat-message--user .chat-time {
  color: rgba(255, 255, 255, 0.7);
}

.chat-empty {
  padding: 24px 16px;
  text-align: center;
}

.chat-empty--in-list {
  padding-top: 30px;
}

.chat-empty h4 {
  font-family: var(--font-display);
  font-size: 12px;
  font-weight: 700;
}

.chat-empty p {
  margin-top: 5px;
  color: var(--muted);
  font-size: 9px;
  line-height: 1.7;
}

.chat-error {
  margin: 0 10px 6px;
  padding: 6px 8px;
  border-radius: 8px;
  color: #9b5b4a;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf2ee;
}

.chat-progress {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 10px 6px;
  padding: 6px 9px;
  border-radius: 8px;
  color: var(--text-soft);
  font-size: 10px;
  background: #f1f8f4;
}

.chat-progress-dot {
  width: 6px;
  height: 6px;
  flex: 0 0 auto;
  border-radius: 50%;
  background: var(--ember);
  animation: chat-progress-pulse 1.1s ease-in-out infinite;
}

.chat-progress-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chat-progress-time {
  margin-left: auto;
  color: var(--faint);
  font-size: 9px;
}

@keyframes chat-progress-pulse {
  0%,
  100% {
    opacity: 0.35;
  }
  50% {
    opacity: 1;
  }
}

.chat-composer {
  flex: 0 0 auto;
  padding: 8px 10px 10px;
  border-top: 1px solid var(--line);
  background: #ffffff;
}

.chat-context {
  margin-bottom: 5px;
  overflow: hidden;
  color: var(--faint);
  font-size: 8px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chat-composer :deep(.el-textarea__inner) {
  font-size: 10px;
  line-height: 1.6;
}

.chat-composer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 5px;
  color: var(--faint);
  font-size: 8px;
}

@media (max-width: 1200px) {
  .chat-head p {
    max-width: 150px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}
</style>