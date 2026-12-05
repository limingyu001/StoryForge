<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { MagicStick, Refresh } from '@element-plus/icons-vue'

import { extractErrorMessage } from '@/api/client'
import { getDirectorPlan, listDirectorJobs } from '@/api/director'
import type { EditingAsset } from '@/types/editing'
import type {
  DirectorJob,
  DirectorJobStatus,
  DirectorMusicCue,
  DirectorPlan,
  DirectorRole,
  DirectorShot,
  DirectorStructure,
} from '@/types/director'
import { formatDateTime } from '@/utils/format'
import { formatDuration } from '@/utils/time'

const props = defineProps<{
  projectId: string
  assetsById: Record<string, EditingAsset>
}>()

const router = useRouter()
const loading = ref(false)
const error = ref('')
const plan = ref<DirectorPlan | null>(null)
const job = ref<DirectorJob | null>(null)
const activeJob = ref<DirectorJob | null>(null)
const detailVisible = ref(false)
const detailActId = ref('')

const STRUCTURE_LABELS: Record<DirectorStructure, string> = {
  chaptered: '分章结构',
  chronological: '按时间顺序',
  three_act: '三幕结构',
  hook_first: '钩子前置',
  montage: '蒙太奇',
}

const ROLE_LABELS: Record<DirectorRole, string> = {
  hook: '开场钩子',
  build: '发展',
  turn: '转折',
  payoff: '高潮',
  outro: '收尾',
}

const STATUS_LABELS: Partial<Record<DirectorJobStatus, string>> = {
  queued: '排队中',
  loading: '读取素材',
  briefing: '理解需求',
  planning: '规划故事板',
  scripting: '生成分镜',
  validating: '校验方案',
  repairing: '修正镜头',
  awaiting_review: '等待确认',
}

const mediaNames = computed<Record<string, string>>(() => {
  const names: Record<string, string> = {}
  for (const asset of Object.values(props.assetsById)) {
    if (asset.media_id) names[asset.media_id] = asset.name
  }
  return names
})

const planActs = computed(() => {
  const current = plan.value
  if (!current) return []
  return current.story.acts.map((act) => ({
    ...act,
    shots: current.shots.filter((shot) => shot.act_id === act.act_id),
  }))
})

const structureLabel = computed(() =>
  plan.value ? STRUCTURE_LABELS[plan.value.story.structure] ?? plan.value.story.structure : '',
)
const warnings = computed(() => {
  if (!plan.value) return []
  const seen = new Set<string>()
  const result: string[] = []
  for (const warning of plan.value.self_check.warnings) {
    if (!warning || seen.has(warning)) continue
    seen.add(warning)
    result.push(warning)
  }
  return result
})
const generatedAt = computed(() =>
  job.value?.finished_at ? formatDateTime(job.value.finished_at) : '',
)

const detailAct = computed(
  () => planActs.value.find((act) => act.act_id === detailActId.value) ?? null,
)
const detailCues = computed<DirectorMusicCue[]>(() => {
  const current = plan.value
  const act = detailAct.value
  if (!current || !act) return []
  return (current.audio_plan?.music_cues ?? []).filter(
    (cue) => cue.act_id === act.act_id,
  )
})
const detailTitle = computed(() => {
  const act = detailAct.value
  return act ? `${act.act_id} · ${act.purpose || '未命名段落'}` : '幕详情'
})
const detailAudioMode = computed(() =>
  plan.value?.audio_plan?.mode
    ? audioModeLabel(plan.value.audio_plan.mode)
    : '',
)

function mediaName(mediaId: string): string {
  return mediaNames.value[mediaId] ?? mediaId
}

function roleLabel(role: DirectorRole): string {
  return ROLE_LABELS[role] ?? role
}

function formatPrecise(ms: number): string {
  const safe = Number.isFinite(ms) ? Math.max(0, Math.round(ms)) : 0
  const minutes = Math.floor(safe / 60_000)
  const seconds = Math.floor((safe % 60_000) / 1000)
  const millis = safe % 1000
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}.${String(millis).padStart(3, '0')}`
}

function shotSourceRange(shot: DirectorShot): string {
  return `${formatPrecise(shot.source.in_ms)} – ${formatPrecise(shot.source.out_ms)}`
}

function shotSourceDuration(shot: DirectorShot): string {
  return formatPrecise(shot.source.out_ms - shot.source.in_ms)
}

function shotScreenDuration(shot: DirectorShot): string {
  const speed = Math.max(shot.speed, 0.01)
  return formatPrecise((shot.source.out_ms - shot.source.in_ms) / speed)
}

function transitionLabel(shot: DirectorShot): string {
  const labels = {
    cut: '硬切',
    fade: '淡入',
    dissolve: '叠化',
    whip: '甩镜',
  }
  return labels[shot.transition_in] ?? shot.transition_in
}

function framingLabel(shot: DirectorShot): string {
  const labels = {
    original: '原画',
    crop_center: '居中裁切',
    kenburns: '缓慢推拉',
  }
  const mode = shot.framing?.mode ?? 'original'
  return labels[mode] ?? mode
}

function framingScale(shot: DirectorShot): number {
  return shot.framing?.scale ?? 1
}

function audioModeLabel(mode: string): string {
  const labels: Record<string, string> = {
    native_only: '仅原声',
    music_over: '配乐铺底',
    music_only: '仅配乐',
    ducked_mix: '原声 + 配乐闪避',
  }
  return labels[mode] ?? mode
}

function cueLabel(cueId: string): string {
  const cue = plan.value?.audio_plan.music_cues.find(
    (item) => item.cue_id === cueId,
  )
  return cue?.mood ? `${cueId}（${cue.mood}）` : cueId
}

function subtitleSummary(shot: DirectorShot): string {
  const subtitle = shot.subtitle
  if (!subtitle?.text) return '无'
  return `「${subtitle.text}」 · ${subtitle.style} / ${subtitle.position} · 偏移 ${subtitle.in_offset_ms}ms / ${subtitle.out_offset_ms}ms`
}

function audioSummary(shot: DirectorShot): string {
  const audio = shot.audio
  if (!audio) return '未指定'
  const parts = [audio.keep_native ? '保留原声' : '静音原声']
  if (audio.native_gain_db) parts.push(`原声 ${audio.native_gain_db}dB`)
  if (audio.music_cue_id) parts.push(`配乐 ${cueLabel(audio.music_cue_id)}`)
  if (audio.duck_db) parts.push(`闪避 ${audio.duck_db}dB`)
  return parts.join(' · ')
}

function evidenceGroups(shot: DirectorShot): Array<{ label: string; ids: string[] }> {
  return [
    { label: '场景', ids: shot.evidence_refs.scene_ids },
    { label: '高光', ids: shot.evidence_refs.moment_ids },
    { label: '台词', ids: shot.evidence_refs.utterance_ids },
  ].filter((group) => group.ids.length)
}

function shortEvidence(evidenceId: string): string {
  const index = evidenceId.indexOf(':')
  return index >= 0 ? evidenceId.slice(index + 1) : evidenceId
}

function openActDetail(act: { act_id: string }): void {
  detailActId.value = act.act_id
  detailVisible.value = true
}

function activeJobLabel(status: DirectorJobStatus): string {
  return STATUS_LABELS[status] ?? '生成中'
}

async function load(): Promise<void> {
  if (!props.projectId || loading.value) return
  loading.value = true
  error.value = ''
  try {
    const jobs = await listDirectorJobs(props.projectId)
    activeJob.value =
      jobs.find(
        (item) =>
          !['completed', 'failed', 'cancelled'].includes(item.status),
      ) ?? null
    const completed = jobs.find(
      (item) => item.status === 'completed' && item.has_plan,
    )
    if (!completed) {
      plan.value = null
      job.value = null
      return
    }
    job.value = completed
    plan.value = await getDirectorPlan(props.projectId, completed.id)
  } catch (raw) {
    error.value = extractErrorMessage(raw)
  } finally {
    loading.value = false
  }
}

function goToProject(): void {
  void router.push({
    name: 'project-detail',
    params: { projectId: props.projectId },
  })
}

onMounted(() => {
  void load()
})

watch(
  () => props.projectId,
  () => {
    void load()
  },
)
</script>

<template>
  <section class="director-plan-panel">
    <header class="panel-head">
      <div>
        <h2>导演方案</h2>
        <p>
          {{ plan ? plan.story.logline || '已生成的故事板' : '导演 Agent 生成的故事板' }}
        </p>
      </div>
      <div class="panel-actions">
        <el-button size="small" :loading="loading" @click="load">
          <el-icon><Refresh /></el-icon>
          刷新
        </el-button>
      </div>
    </header>

    <div v-if="loading && !plan" class="plan-state">
      <h3>正在读取导演方案</h3>
      <p>稍等一下，正在从项目里取最近一版方案。</p>
    </div>

    <div v-else-if="error && !plan" class="plan-state">
      <h3>导演方案没有读出来</h3>
      <p>{{ error }}</p>
      <el-button size="small" @click="load">再试一次</el-button>
    </div>

    <div v-else-if="!plan" class="plan-state">
      <span class="plan-empty-icon">
        <el-icon :size="20"><MagicStick /></el-icon>
      </span>
      <h3>还没有导演方案</h3>
      <p>
        回到项目详情页，把需求交给导演 Agent。生成完成后，故事板会出现在这里。
      </p>
      <el-button size="small" type="primary" @click="goToProject">
        去项目详情
      </el-button>
    </div>

    <template v-else>
      <div v-if="activeJob" class="plan-notice">
        新的导演方案正在{{ activeJobLabel(activeJob.status) }}，下面显示最近完成的一版。
      </div>
      <div v-if="plan.status === 'degraded'" class="plan-notice plan-notice--warn">
        {{ plan.degraded_reason || '这版方案使用了规则兜底，建议人工检查。' }}
      </div>

      <div class="plan-body">
        <div class="plan-summary">
          <span class="plan-structure">{{ structureLabel }}</span>
          <span>{{ plan.story.acts.length }} 幕</span>
          <span>{{ plan.shots.length }} 个镜头</span>
          <span>{{ formatDuration(plan.render_spec.total_duration_ms) }}</span>
          <span v-if="job?.model" class="plan-model">{{ job.model }}</span>
          <span v-if="generatedAt" class="plan-time">{{ generatedAt }}</span>
        </div>

        <div v-if="warnings.length" class="plan-warnings">
          <p v-for="(warning, index) in warnings" :key="`${warning}-${index}`">
            {{ warning }}
          </p>
        </div>

        <div class="plan-acts">
          <section
            v-for="act in planActs"
            :key="act.act_id"
            class="plan-act"
          >
            <button
              type="button"
              class="plan-act-head"
              title="查看这一幕的完整镜头信息"
              @click="openActDetail(act)"
            >
              <span class="plan-act-id">{{ act.act_id }}</span>
              <strong>{{ act.purpose || '未命名段落' }}</strong>
              <span class="plan-act-meta">
                {{ formatDuration(act.target_ms) }} · {{ act.shots.length }} 镜
              </span>
              <span class="plan-act-open">详情 ›</span>
            </button>

            <ol v-if="act.shots.length" class="plan-shots">
              <li
                v-for="(shot, index) in act.shots"
                :key="shot.shot_id"
                class="plan-shot"
              >
                <span class="plan-shot-index">{{ String(index + 1).padStart(2, '0') }}</span>
                <div class="plan-shot-main">
                  <div class="plan-shot-line">
                    <span class="plan-shot-role">{{ roleLabel(shot.role) }}</span>
                    <strong>{{ shot.purpose || shot.shot_id }}</strong>
                  </div>
                  <p class="plan-shot-source">
                    {{ mediaName(shot.source.media_id) }} ·
                    {{ formatDuration(shot.source.in_ms) }}–{{ formatDuration(shot.source.out_ms) }}
                    <template v-if="shot.transition_in !== 'cut'">
                      · {{ shot.transition_in }} {{ shot.transition_ms }}ms
                    </template>
                  </p>
                  <p v-if="shot.subtitle?.text" class="plan-shot-subtitle">
                    字幕「{{ shot.subtitle.text }}」
                  </p>
                </div>
              </li>
            </ol>
            <p v-else class="plan-shot-empty">这一幕还没有可用镜头。</p>
            <button
              type="button"
              class="plan-act-more"
              @click="openActDetail(act)"
            >
              查看完整镜头信息 ›
            </button>
          </section>
        </div>
      </div>
    </template>

    <el-dialog
      v-model="detailVisible"
      :title="detailTitle"
      width="780px"
      class="director-act-dialog"
    >
      <template v-if="detailAct">
        <div class="act-detail-summary">
          <span class="act-detail-id">{{ detailAct.act_id }}</span>
          <span>{{ detailAct.purpose || '未命名段落' }}</span>
          <span class="act-detail-meta">
            {{ formatDuration(detailAct.target_ms) }} · {{ detailAct.shots.length }} 个镜头
          </span>
        </div>

        <div class="act-detail-media">
          <span class="act-detail-label">可用素材</span>
          <span
            v-for="mediaId in detailAct.media_ids"
            :key="mediaId"
            class="act-detail-chip"
          >
            {{ mediaName(mediaId) }}
          </span>
          <template v-if="detailAct.scene_ids.length">
            <span class="act-detail-label act-detail-label--gap">主要场景</span>
            <span
              v-for="sceneId in detailAct.scene_ids"
              :key="sceneId"
              class="act-detail-chip act-detail-chip--mono"
              :title="sceneId"
            >
              {{ shortEvidence(sceneId) }}
            </span>
          </template>
        </div>

        <div v-if="detailCues.length" class="act-detail-cues">
          <span class="act-detail-label">本幕配乐</span>
          <p v-for="cue in detailCues" :key="cue.cue_id">
            <code>{{ cue.cue_id }}</code>
            {{ cue.mood || '情绪铺底' }} ·
            {{ formatPrecise(cue.in_ms) }}–{{ formatPrecise(cue.out_ms) }} ·
            {{ cue.gain_db }}dB · 淡入 {{ cue.fade_in_ms }}ms / 淡出 {{ cue.fade_out_ms }}ms
          </p>
        </div>

        <div class="act-detail-shots">
          <p v-if="!detailAct.shots.length" class="act-detail-empty">
            这一幕还没有可用镜头。
          </p>
          <article
            v-for="shot in detailAct.shots"
            :key="shot.shot_id"
            class="act-detail-shot"
          >
            <header class="detail-shot-head">
              <span class="detail-shot-id">{{ shot.shot_id }}</span>
              <span class="detail-shot-role">{{ roleLabel(shot.role) }}</span>
              <strong>{{ shot.purpose || '未命名镜头' }}</strong>
              <span class="detail-shot-confidence">
                把握 {{ Math.round(shot.confidence * 100) }}%
              </span>
            </header>

            <dl class="detail-grid">
              <div>
                <dt>素材</dt>
                <dd>{{ mediaName(shot.source.media_id) }}</dd>
              </div>
              <div>
                <dt>素材区间</dt>
                <dd>{{ shotSourceRange(shot) }}</dd>
              </div>
              <div>
                <dt>素材时长</dt>
                <dd>{{ shotSourceDuration(shot) }}</dd>
              </div>
              <div>
                <dt>成片时长</dt>
                <dd>{{ shotScreenDuration(shot) }} · {{ shot.speed }}x</dd>
              </div>
              <div>
                <dt>转场</dt>
                <dd>
                  {{ transitionLabel(shot) }}
                  <template v-if="shot.transition_ms"> · {{ shot.transition_ms }}ms</template>
                </dd>
              </div>
              <div>
                <dt>构图</dt>
                <dd>{{ framingLabel(shot) }} · {{ framingScale(shot) }}x</dd>
              </div>
              <div>
                <dt>音频</dt>
                <dd>{{ audioSummary(shot) }}</dd>
              </div>
              <div>
                <dt>字幕</dt>
                <dd>{{ subtitleSummary(shot) }}</dd>
              </div>
            </dl>

            <div v-if="evidenceGroups(shot).length" class="detail-evidence">
              <div
                v-for="group in evidenceGroups(shot)"
                :key="group.label"
                class="detail-evidence-row"
              >
                <span>{{ group.label }}</span>
                <code
                  v-for="evidenceId in group.ids"
                  :key="evidenceId"
                  :title="evidenceId"
                >
                  {{ shortEvidence(evidenceId) }}
                </code>
              </div>
            </div>

            <p v-if="shot.uncertain_reason" class="detail-uncertain">
              低置信原因：{{ shot.uncertain_reason }}
            </p>
          </article>
        </div>

        <div class="act-detail-footer">
          <span>音频模式：{{ detailAudioMode }}</span>
          <span v-if="plan">成片 {{ formatDuration(plan.render_spec.total_duration_ms) }}</span>
        </div>
      </template>

      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.director-plan-panel {
  display: flex;
  max-height: min(760px, calc(100vh - 190px));
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 14px 14px 12px;
  border-bottom: 1px solid var(--line);
}

.panel-head h2 {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 700;
}

.panel-head p {
  max-width: 190px;
  margin-top: 2px;
  overflow: hidden;
  color: var(--faint);
  font-size: 10px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.panel-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.plan-state {
  display: flex;
  flex: 1;
  align-items: center;
  flex-direction: column;
  justify-content: center;
  padding: 36px 20px;
  text-align: center;
}

.plan-empty-icon {
  display: grid;
  width: 38px;
  height: 38px;
  margin-bottom: 10px;
  place-items: center;
  border-radius: 12px;
  color: var(--ember);
  background: var(--ember-soft);
}

.plan-state h3 {
  font-family: var(--font-display);
  font-size: 15px;
  font-weight: 700;
}

.plan-state p {
  max-width: 220px;
  margin-top: 5px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.7;
}

.plan-state .el-button {
  margin-top: 12px;
}

.plan-notice {
  padding: 7px 14px;
  border-bottom: 1px solid #d9e6f0;
  color: #527d9e;
  font-size: 10px;
  line-height: 1.6;
  background: #f2f7fb;
}

.plan-notice--warn {
  border-bottom-color: #f4e3c5;
  color: #8a7560;
  background: #fdf8ee;
}

.plan-body {
  overflow-y: auto;
  padding: 10px 10px 12px;
}

.plan-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px 8px;
  padding: 0 4px 9px;
  color: var(--faint);
  font-size: 9px;
}

.plan-structure {
  padding: 2px 7px;
  border-radius: 999px;
  color: var(--ember-bright);
  background: var(--ember-soft);
}

.plan-model,
.plan-time {
  overflow: hidden;
  max-width: 120px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-warnings {
  margin: 0 4px 9px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: #7c6a45;
  background: #fbfcfa;
  font-size: 9px;
  line-height: 1.6;
}

.plan-warnings p + p {
  margin-top: 3px;
}

.plan-acts {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.plan-act {
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 11px;
  background: #fcfdfc;
}

.plan-act-head {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 6px;
  padding: 0 0 7px;
  border: 0;
  border-bottom: 1px dashed var(--line);
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  background: transparent;
}

.plan-act-head:hover .plan-act-open {
  color: var(--ember);
}

.plan-act-id {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 5px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  background: var(--surface-soft);
}

.plan-act-head strong {
  overflow: hidden;
  flex: 1;
  color: var(--text-soft);
  font-size: 10px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-act-meta {
  flex: 0 0 auto;
  color: var(--faint);
  font-size: 8px;
}

.plan-act-open {
  flex: 0 0 auto;
  color: var(--faint);
  font-size: 8px;
  transition: color 160ms ease;
}

.plan-act-more {
  display: block;
  width: 100%;
  margin-top: 7px;
  padding: 0;
  border: 0;
  color: var(--ember);
  font-size: 9px;
  text-align: right;
  cursor: pointer;
  background: transparent;
}

.plan-act-more:hover {
  color: var(--ember-bright);
}

.plan-shots {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-top: 7px;
  padding: 0;
  list-style: none;
}

.plan-shot {
  display: flex;
  gap: 7px;
}

.plan-shot-index {
  flex: 0 0 20px;
  padding-top: 2px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 8px;
  font-variant-numeric: tabular-nums;
}

.plan-shot-main {
  flex: 1;
  min-width: 0;
}

.plan-shot-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
}

.plan-shot-role {
  padding: 1px 5px;
  border-radius: 999px;
  color: var(--ember-bright);
  background: var(--ember-soft);
  font-size: 8px;
}

.plan-shot-line strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 10px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-shot-source {
  margin-top: 2px;
  overflow: hidden;
  color: var(--muted);
  font-size: 9px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-shot-subtitle {
  margin-top: 1px;
  overflow: hidden;
  color: #2f7d5f;
  font-size: 9px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plan-shot-empty {
  margin-top: 7px;
  color: var(--faint);
  font-size: 9px;
}

.director-act-dialog :deep(.el-dialog__body) {
  max-height: 70vh;
  padding-top: 4px;
  overflow: auto;
}

.act-detail-summary {
  display: flex;
  align-items: center;
  gap: 8px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
}

.act-detail-id {
  padding: 2px 7px;
  border-radius: 6px;
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 10px;
  background: var(--surface-soft);
}

.act-detail-summary > span:nth-child(2) {
  font-size: 13px;
  font-weight: 600;
}

.act-detail-meta {
  margin-left: auto;
  color: var(--faint);
  font-size: 10px;
}

.act-detail-media {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
}

.act-detail-label {
  color: var(--muted);
  font-size: 10px;
}

.act-detail-label--gap {
  margin-left: 8px;
}

.act-detail-chip {
  padding: 2px 7px;
  border-radius: 999px;
  color: #3f7a5c;
  font-size: 10px;
  background: #f4faf6;
}

.act-detail-chip--mono {
  font-family: var(--font-mono);
  font-size: 9px;
}

.act-detail-cues {
  margin-top: 10px;
  padding: 9px 11px;
  border: 1px solid var(--line);
  border-radius: 9px;
  color: var(--muted);
  font-size: 10px;
  line-height: 1.7;
  background: #fbfcfa;
}

.act-detail-cues p {
  margin-top: 3px;
}

.act-detail-cues code {
  padding: 1px 4px;
  border-radius: 4px;
  font-family: var(--font-mono);
  font-size: 9px;
  background: var(--surface-soft);
}

.act-detail-shots {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 12px;
}

.act-detail-empty {
  color: var(--faint);
  font-size: 11px;
}

.act-detail-shot {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  background: #fcfdfc;
}

.detail-shot-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  padding-bottom: 8px;
  border-bottom: 1px dashed var(--line);
}

.detail-shot-id {
  color: var(--faint);
  font-family: var(--font-mono);
  font-size: 10px;
}

.detail-shot-role {
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--ember-bright);
  font-size: 9px;
  background: var(--ember-soft);
}

.detail-shot-head strong {
  font-size: 12px;
  font-weight: 600;
}

.detail-shot-confidence {
  margin-left: auto;
  color: var(--faint);
  font-size: 9px;
}

.detail-grid {
  display: grid;
  gap: 6px 18px;
  margin-top: 9px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.detail-grid > div {
  display: flex;
  min-width: 0;
  gap: 8px;
  font-size: 10px;
  line-height: 1.6;
}

.detail-grid dt {
  flex: 0 0 52px;
  color: var(--faint);
}

.detail-grid dd {
  margin: 0;
  color: var(--text-soft);
  word-break: break-word;
}

.detail-evidence {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 9px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
}

.detail-evidence-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  color: var(--faint);
  font-size: 9px;
}

.detail-evidence-row span {
  flex: 0 0 34px;
}

.detail-evidence-row code {
  padding: 1px 5px;
  border-radius: 4px;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 9px;
  background: var(--surface-soft);
}

.detail-uncertain {
  margin-top: 8px;
  color: #a97623;
  font-size: 10px;
  line-height: 1.6;
}

.act-detail-footer {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
  padding-top: 9px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 10px;
}

@media (max-width: 900px) {
  .director-act-dialog {
    width: 94vw !important;
  }

  .detail-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>