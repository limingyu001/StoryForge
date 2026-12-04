<script setup lang="ts">
import { computed } from 'vue'
import { Delete, Link, Scissor } from '@element-plus/icons-vue'

import TransformInspector from '@/components/editor/TransformInspector.vue'
import {
  isClipItem,
  isTextItem,
  type EditingAsset,
  type EditingItem,
} from '@/types/editing'
import { formatDuration, formatTimecode } from '@/utils/time'

const props = defineProps<{
  item: EditingItem | null
  asset: EditingAsset | null
  fps: number
  playheadMs: number
  disabled: boolean
  trackType: 'video' | 'audio' | 'subtitle' | null
  linked: boolean
}>()

const emit = defineEmits<{
  (event: 'split'): void
  (event: 'delete'): void
  (event: 'unlink'): void
}>()

const assetName = computed(() => {
  if (props.item && isTextItem(props.item)) return '字幕片段'
  return props.asset?.name ?? '片段素材'
})

const canSplit = computed(() => {
  const item = props.item
  if (!item || props.disabled) return false
  return props.playheadMs > item.timeline_start_ms && props.playheadMs < item.timeline_end_ms
})

const splitHint = computed(() => {
  if (!props.item) return ''
  return canSplit.value
    ? '在当前播放头位置分割'
    : '把播放头放到片段内部才能分割'
})

const kindLabel = computed(() => {
  if (!props.item) return ''
  if (isTextItem(props.item)) return '字幕'
  if (props.trackType === 'audio') return '音频'
  return '视频'
})
</script>

<template>
  <aside class="clip-inspector">
    <header class="inspector-head">
      <h2>片段检查器</h2>
      <p>看看选中片段的素材窗口</p>
    </header>

    <div v-if="!item" class="inspector-empty">
      <span class="empty-mark">片</span>
      <h3>还没有选中片段</h3>
      <p>点一个片段看看。</p>
    </div>

    <template v-else>
      <div class="inspector-asset">
        <span class="asset-label">{{ kindLabel }}</span>
        <strong :title="assetName">{{ assetName }}</strong>
        <span v-if="asset?.availability === 'offline'" class="offline-tag">素材离线</span>
      </div>

      <dl class="inspector-rows">
        <div class="inspector-row">
          <dt>时间线起点</dt>
          <dd>{{ formatTimecode(item.timeline_start_ms, fps) }}</dd>
        </div>
        <template v-if="isClipItem(item)">
          <div class="inspector-row">
            <dt>素材入点</dt>
            <dd>{{ formatTimecode(item.source.in_ms, fps) }}</dd>
          </div>
          <div class="inspector-row">
            <dt>素材出点</dt>
            <dd>{{ formatTimecode(item.source.out_ms, fps) }}</dd>
          </div>
        </template>
        <div class="inspector-row">
          <dt>片段时长</dt>
          <dd>{{ formatDuration(item.duration_ms) }}</dd>
        </div>
        <div class="inspector-row">
          <dt>速度</dt>
          <dd>{{ item.speed.toFixed(2) }}×</dd>
        </div>
        <div class="inspector-row">
          <dt>结束位置</dt>
          <dd>{{ formatTimecode(item.timeline_end_ms, fps) }}</dd>
        </div>
        <template v-if="isTextItem(item)">
          <div class="inspector-row">
            <dt>字幕内容</dt>
            <dd class="text-cell">{{ item.text.content }}</dd>
          </div>
        </template>
        <template v-if="linked">
          <div class="inspector-row">
            <dt>联动</dt>
            <dd>已联动（视频 + 音频）</dd>
          </div>
        </template>
      </dl>

      <TransformInspector
        v-if="isClipItem(item) && trackType === 'video'"
        :item="item"
        :disabled="disabled"
      />

      <div class="inspector-actions">
        <el-button type="primary" :disabled="!canSplit" @click="emit('split')">
          <el-icon><Scissor /></el-icon>
          分割
        </el-button>
        <el-button :disabled="disabled" @click="emit('delete')">
          <el-icon><Delete /></el-icon>
          删除
        </el-button>
      </div>
      <div v-if="linked" class="inspector-link">
        <el-button size="small" text @click="emit('unlink')">
          <el-icon><Link /></el-icon>
          解除联动
        </el-button>
        <span>解除后可单独调整音频，做 J/L cut。</span>
      </div>
      <p v-if="splitHint" class="inspector-hint">{{ splitHint }}</p>
    </template>

    <footer class="inspector-foot">
      快捷键：S 分割，Delete 删除，空格播放/暂停，M 标记，L 解除联动，Ctrl+Z 撤销；按 ? 查看全部。
    </footer>
  </aside>
</template>

<style scoped>
.clip-inspector {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.inspector-head {
  padding: 14px 16px 12px;
  border-bottom: 1px solid var(--line);
}

.inspector-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.inspector-head p {
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.inspector-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 34px 18px;
  text-align: center;
}

.empty-mark {
  display: grid;
  width: 46px;
  height: 46px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 14px;
  color: var(--ember);
  font-size: 16px;
  background: var(--ember-soft);
}

.inspector-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.inspector-empty p {
  margin-top: 4px;
  color: var(--faint);
  font-size: 11px;
}

.inspector-asset {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 12px 16px;
  border-bottom: 1px dashed var(--line);
}

.asset-label {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--ember-bright);
  font-size: 9px;
  background: var(--ember-soft);
}

.inspector-asset strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.offline-tag {
  flex: 0 0 auto;
  margin-left: auto;
  color: #b55f54;
  font-size: 9px;
}

.inspector-rows {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 8px 16px 4px;
}

.inspector-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px dashed var(--line);
}

.inspector-row:last-child {
  border-bottom: 0;
}

.inspector-row dt {
  color: var(--faint);
  font-size: 10px;
}

.inspector-row dd {
  margin: 0;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 10px;
  text-align: right;
}

.text-cell {
  max-width: 180px;
  font-family: var(--font-body) !important;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.inspector-actions {
  display: flex;
  gap: 6px;
  padding: 10px 16px 0;
}

.inspector-actions :deep(.el-button) {
  flex: 1;
}

.inspector-link {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 16px 0;
  color: var(--faint);
  font-size: 9px;
}

.inspector-hint {
  padding: 7px 16px 0;
  color: var(--faint);
  font-size: 9px;
  line-height: 1.5;
}

.inspector-foot {
  margin-top: auto;
  padding: 11px 16px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  line-height: 1.6;
  background: #fbfcfa;
}
</style>