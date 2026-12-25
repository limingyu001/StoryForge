<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, VideoPlay } from '@element-plus/icons-vue'

import {
  isClipItem,
  type BeatInputPayload,
  type EditingCandidateRef,
  type EditingShot,
  type NarrativeRole,
  type ShotStatus,
  type StoryboardMode,
} from '@/types/editing'
import { useEditingStore } from '@/stores/editing'
import { useStoryboardStore } from '@/stores/storyboard'
import { formatDuration } from '@/utils/time'

const editing = useEditingStore()
const board = useStoryboardStore()

const adding = ref(false)
const intent = ref('')
const target = ref(6000)
const rangeMin = ref(4000)
const rangeMax = ref(8000)

const editingShotId = ref<string | null>(null)
const editIntent = ref('')
const editTarget = ref(6000)
const editMin = ref(0)
const editMax = ref(0)
const editStatus = ref<ShotStatus>('draft')
const editNotes = ref('')

interface BeatDraft {
  id: string | null
  purpose: string
  narrative_role: NarrativeRole | ''
  duration_target_ms: number
  duration_min_ms: number
  duration_max_ms: number
  preferred_asset_ids: string[]
  locked_asset_ids: string[]
  must_include_text: string
  must_avoid_text: string
  notes: string
}

const showCreateForm = ref(false)
const createName = ref('主故事板')
const createBrief = ref('')
const createMode = ref<StoryboardMode>('shots')
const createTarget = ref(15000)
const beatDrafts = ref<BeatDraft[]>([])
const beatsDirty = ref(false)
const storyboard = computed(() => board.storyboard)

const assetOptions = computed(() =>
  Object.values(editing.assetsById ?? {}).map((asset) => ({
    id: asset.id,
    name: asset.name,
  })),
)

const reconcileByBeat = computed(() => {
  const map: Record<
    string,
    { status: string; actual: number; deviation: number; itemIds: string[] }
  > = {}
  for (const beat of board.reconcile?.beats ?? []) {
    map[beat.beat_id] = {
      status: beat.status,
      actual: beat.actual_duration_ms,
      deviation: beat.deviation_ms,
      itemIds: beat.item_ids,
    }
  }
  return map
})

function toBeatDraft(beat: NonNullable<typeof storyboard.value>['beats'][number]): BeatDraft {
  return {
    id: beat.id,
    purpose: beat.purpose,
    narrative_role: beat.narrative_role ?? '',
    duration_target_ms: beat.duration_target_ms,
    duration_min_ms: beat.duration_range_ms[0],
    duration_max_ms: beat.duration_range_ms[1],
    preferred_asset_ids: [...beat.preferred_asset_ids],
    locked_asset_ids: [...beat.locked_asset_ids],
    must_include_text: beat.must_include.join(', '),
    must_avoid_text: beat.must_avoid.join(', '),
    notes: beat.notes ?? '',
  }
}

watch(
  () => [storyboard.value?.id, storyboard.value?.revision, storyboard.value?.mode],
  () => {
    if (storyboard.value?.mode === 'beats') {
      beatDrafts.value = storyboard.value.beats.map(toBeatDraft)
      beatsDirty.value = false
    } else {
      beatDrafts.value = []
    }
  },
  { immediate: true, deep: true },
)

function splitList(value: string): string[] {
  return value
    .split(new RegExp('[,，\n]'))
    .map((item) => item.trim())
    .filter(Boolean)
}

function addBeatDraft(): void {
  beatDrafts.value.push({
    id: null,
    purpose: '',
    narrative_role: '',
    duration_target_ms: 3000,
    duration_min_ms: 2000,
    duration_max_ms: 5000,
    preferred_asset_ids: [],
    locked_asset_ids: [],
    must_include_text: '',
    must_avoid_text: '',
    notes: '',
  })
  beatsDirty.value = true
}

function removeBeatDraft(index: number): void {
  beatDrafts.value.splice(index, 1)
  beatsDirty.value = true
}

function moveBeatDraft(index: number, direction: -1 | 1): void {
  const target = index + direction
  if (target < 0 || target >= beatDrafts.value.length) return
  const copy = [...beatDrafts.value]
  const [entry] = copy.splice(index, 1)
  copy.splice(target, 0, entry)
  beatDrafts.value = copy
  beatsDirty.value = true
}

function beatPayload(draft: BeatDraft, index: number): BeatInputPayload {
  return {
    ...(draft.id ? { id: draft.id } : {}),
    order: index + 1,
    purpose: draft.purpose.trim() || `段落 ${index + 1}`,
    narrative_role: draft.narrative_role || null,
    duration_target_ms: Math.max(1, Math.round(draft.duration_target_ms)),
    duration_range_ms: [
      Math.max(0, Math.round(draft.duration_min_ms)),
      Math.max(0, Math.round(draft.duration_max_ms)),
    ],
    preferred_asset_ids: [...draft.preferred_asset_ids],
    locked_asset_ids: [...draft.locked_asset_ids],
    must_include: splitList(draft.must_include_text),
    must_avoid: splitList(draft.must_avoid_text),
    notes: draft.notes.trim() || null,
  }
}

async function saveBeats(): Promise<void> {
  if (!beatDrafts.value.length) {
    ElMessage.warning('beats 故事板至少需要一个段落')
    return
  }
  const ok = await board.update({
    mode: 'beats',
    beats: beatDrafts.value.map(beatPayload),
  })
  if (ok) {
    beatsDirty.value = false
    ElMessage.success('段落已保存')
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}

function locateBeat(beatId: string): void {
  const entry = reconcileByBeat.value[beatId]
  const itemId = entry?.itemIds?.[0]
  if (itemId) editing.selectItem(itemId)
}

async function submitCreate(): Promise<void> {
  if (board.busy) return
  const name = createName.value.trim()
  if (!name) {
    ElMessage.warning('先给故事板起个名字')
    return
  }
  const ok = await board.create(name, createBrief.value.trim(), {
    mode: createMode.value,
    target_duration_ms: Math.max(0, Math.round(createTarget.value)),
    ...(createMode.value === 'beats'
      ? {
          beats: [
            {
              order: 1,
              purpose: '开场',
              narrative_role: 'hook',
              duration_target_ms: 3000,
              duration_range_ms: [1500, 5000],
            },
          ],
        }
      : {}),
  })
  if (ok) {
    showCreateForm.value = false
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}

const reconcileByShot = computed(() => {
  const map: Record<string, { status: string; actual: number; deviation: number }> = {}
  for (const shot of board.reconcile?.shots ?? []) {
    map[shot.shot_id] = {
      status: shot.status,
      actual: shot.actual_duration_ms,
      deviation: shot.deviation_ms,
    }
  }
  return map
})
const selectedClipCandidate = computed<EditingCandidateRef | null>(() => {
  const item = editing.selectedItem
  if (!item || !isClipItem(item)) return null
  return {
    asset_id: item.source.asset_id,
    in_ms: item.source.in_ms,
    out_ms: item.source.out_ms,
    score: null,
    reason: '来自当前片段',
  }
})

watch(
  () => [
    editing.project?.project_id,
    storyboard.value?.id,
    storyboard.value?.revision,
    editing.sequence?.revision,
  ],
  () => {
    if (storyboard.value) void board.loadReconcile()
  },
  { immediate: true },
)

function createBoard(): void {
  if (storyboard.value) {
    showCreateForm.value = false
    return
  }
  showCreateForm.value = true
}

async function addShot(): Promise<void> {
  if (!intent.value.trim()) {
    ElMessage.warning('先写一句镜头意图')
    return
  }
  const ok = await board.addShot({
    intent: intent.value.trim(),
    duration_target_ms: Math.max(1, Math.round(target.value)),
    duration_range_ms: [Math.round(rangeMin.value), Math.round(rangeMax.value)],
    candidate_refs: [],
  })
  if (ok) {
    adding.value = false
    intent.value = ''
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}

async function addCandidate(shot: EditingShot): Promise<void> {
  const candidate = selectedClipCandidate.value
  if (!candidate) {
    ElMessage.warning('先选中一个视频片段，再把它添加为候选')
    return
  }
  const ok = await board.updateShot(shot.id, {
    candidate_refs: [...shot.candidate_refs, candidate],
  })
  if (!ok && board.error) ElMessage.error(board.error)
}

async function place(shot: EditingShot, candidate: EditingCandidateRef): Promise<void> {
  const ok = await board.placeShot(shot, candidate)
  if (!ok && board.error) ElMessage.error(board.error)
}

function startEdit(shot: EditingShot): void {
  editingShotId.value = shot.id
  editIntent.value = shot.intent
  editTarget.value = shot.duration_target_ms
  editMin.value = shot.duration_range_ms[0]
  editMax.value = shot.duration_range_ms[1]
  editStatus.value = shot.status
  editNotes.value = shot.notes ?? ''
}

async function saveEdit(shot: EditingShot): Promise<void> {
  const ok = await board.updateShot(shot.id, {
    intent: editIntent.value.trim(),
    duration_target_ms: Math.max(1, Math.round(editTarget.value)),
    duration_range_ms: [Math.round(editMin.value), Math.round(editMax.value)],
    status: editStatus.value,
    notes: editNotes.value.trim() || null,
  })
  if (ok) {
    editingShotId.value = null
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}

async function removeShot(shot: EditingShot): Promise<void> {
  try {
    await ElMessageBox.confirm('删除这个镜头？', '删除镜头', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await board.deleteShot(shot.id)
}

async function approve(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      '批准后时间线可以绑定这一版故事板。批准后仍可继续修改。',
      '批准故事板',
      { confirmButtonText: '批准', cancelButtonText: '先不用' },
    )
  } catch {
    return
  }
  const ok = await board.approve()
  if (ok) ElMessage.success('故事板已批准')
  else if (board.error) ElMessage.error(board.error)
}

async function bind(): Promise<void> {
  const ok = await board.bind()
  if (ok) ElMessage.success('时间线已绑定当前故事板版本')
  else if (board.error) ElMessage.error(board.error)
}

async function runValidate(): Promise<void> {
  const ok = await board.runValidation()
  if (!ok && board.validation?.issues.length) {
    ElMessage.warning(board.validation.issues[0])
  } else if (board.error) {
    ElMessage.error(board.error)
  }
}
</script>

<template>
  <section class="storyboard-panel">
    <header class="panel-head">
      <div>
        <h2>故事板</h2>
        <p>{{ storyboard ? `第 ${storyboard.revision} 版` : '还没有故事板' }}</p>
      </div>
      <div v-if="storyboard" class="panel-actions">
        <el-button size="small" @click="runValidate">校验</el-button>
        <el-button
          v-if="storyboard.status !== 'approved'"
          size="small"
          type="primary"
          :loading="board.busy"
          @click="approve"
        >
          批准
        </el-button>
        <el-button v-else size="small" :loading="board.busy" @click="bind">
          绑定时间线
        </el-button>
      </div>
    </header>

    <div class="board-body">
    <template v-if="!storyboard">
    <div v-if="!showCreateForm" class="board-empty">
      <h3>还没有故事板</h3>
      <p>选择“镜头模式”逐个写镜头，或选择“段落模式”让 AI 按节拍铺片。</p>
      <el-button type="primary" :loading="board.busy" @click="createBoard">
        <el-icon><Plus /></el-icon>
        新建故事板
      </el-button>
    </div>

    <form v-else class="board-create" @submit.prevent="submitCreate">
      <label>
        <span>故事板名称</span>
        <el-input v-model="createName" size="small" maxlength="120" placeholder="主故事板" />
      </label>
      <div class="create-mode-row" role="radiogroup" aria-label="故事板模式">
        <button
          type="button"
          :class="{ active: createMode === 'shots' }"
          role="radio"
          :aria-checked="createMode === 'shots'"
          @click="createMode = 'shots'"
        >
          <strong>镜头模式</strong>
          <small>逐镜头指定素材与精确入出点</small>
        </button>
        <button
          type="button"
          :class="{ active: createMode === 'beats' }"
          role="radio"
          :aria-checked="createMode === 'beats'"
          @click="createMode = 'beats'"
        >
          <strong>段落模式</strong>
          <small>按叙事节拍约束时长与素材倾向</small>
        </button>
      </div>
      <label>
        <span>创作简述</span>
        <el-input
          v-model="createBrief"
          type="textarea"
          :rows="2"
          maxlength="500"
          placeholder="这支片子的目的、平台或风格"
        />
      </label>
      <label>
        <span>目标时长（毫秒）</span>
        <el-input-number v-model="createTarget" size="small" :min="0" :step="1000" controls-position="right" />
      </label>
      <div class="shot-form-actions">
        <el-button size="small" :disabled="board.busy" @click="showCreateForm = false">取消</el-button>
        <el-button size="small" type="primary" :loading="board.busy" @click="submitCreate">
          创建故事板
        </el-button>
      </div>
    </form>
    </template>

    <template v-else>
      <div v-if="storyboard.status !== 'approved'" class="board-note">
        故事板还没批准，批准后才能绑定时间线。
      </div>
      <div v-if="board.isStale" class="board-note board-note--stale">
        故事板已更新，当前时间线仍基于第
        {{ editing.sequence?.storyboard_ref?.revision ?? 1 }} 版。
      </div>

      <div class="board-title-row">
        <strong>{{ storyboard.name }}</strong>
        <span class="board-status" :class="`board-status--${storyboard.status}`">
          {{ storyboard.status === 'approved' ? '已批准' : '草稿' }}
        </span>
        <span class="board-mode">{{ storyboard.mode === 'beats' ? '段落' : '镜头' }}</span>
        <span class="board-target">目标 {{ formatDuration(storyboard.target_duration_ms) }}</span>
      </div>

      <template v-if="storyboard.mode !== 'beats'">
      <div class="shot-list">
        <article
          v-for="shot in storyboard.shots"
          :key="shot.id"
          class="shot-card"
          :class="{ 'shot-card--selected': board.selectedShotId === shot.id }"
          @click="board.selectShot(shot.id)"
        >
          <div class="shot-head">
            <span class="shot-order">{{ shot.order }}</span>
            <div class="shot-copy">
              <strong>{{ shot.intent || '未命名镜头' }}</strong>
              <span>
                目标 {{ formatDuration(shot.duration_target_ms) }} ·
                候选 {{ shot.candidate_refs.length }}
              </span>
            </div>
            <span
              v-if="reconcileByShot[shot.id]"
              class="shot-state"
              :class="`shot-state--${reconcileByShot[shot.id].status}`"
            >
              {{
                reconcileByShot[shot.id].status === 'landed'
                  ? '已落地'
                  : reconcileByShot[shot.id].status === 'missing'
                    ? '缺失'
                    : `偏离 ${reconcileByShot[shot.id].deviation}ms`
              }}
            </span>
          </div>

          <div v-if="shot.candidate_refs.length" class="candidate-list">
            <div
              v-for="(candidate, index) in shot.candidate_refs"
              :key="`${candidate.in_ms}-${candidate.out_ms}-${index}`"
              class="candidate-row"
            >
              <span class="candidate-time">
                {{ formatDuration(candidate.in_ms) }} - {{ formatDuration(candidate.out_ms) }}
              </span>
              <span class="candidate-reason">{{ candidate.reason || '候选区间' }}</span>
              <el-button
                size="small"
                type="primary"
                text
                @click.stop="place(shot, candidate)"
              >
                <el-icon><VideoPlay /></el-icon>
                铺到 V1
              </el-button>
            </div>
          </div>
          <p v-else class="candidate-empty">还没有候选区间。</p>

          <div v-if="editingShotId === shot.id" class="shot-edit">
            <el-input v-model="editIntent" size="small" placeholder="镜头意图" />
            <div class="shot-form-row">
              <label>目标<input v-model.number="editTarget" type="number" min="1" /></label>
              <label>最短<input v-model.number="editMin" type="number" min="0" /></label>
              <label>最长<input v-model.number="editMax" type="number" min="0" /></label>
              <label>
                状态
                <select v-model="editStatus">
                  <option value="draft">草稿</option>
                  <option value="approved">通过</option>
                  <option value="rejected">否决</option>
                </select>
              </label>
            </div>
            <el-input v-model="editNotes" size="small" placeholder="备注" />
            <div class="shot-form-actions">
              <el-button size="small" @click="editingShotId = null">取消</el-button>
              <el-button size="small" type="primary" :loading="board.busy" @click="saveEdit(shot)">
                保存
              </el-button>
            </div>
          </div>
          <div v-else class="shot-actions">
            <el-button size="small" text @click.stop="addCandidate(shot)">
              <el-icon><Plus /></el-icon>
              用当前片段作候选
            </el-button>
            <el-button size="small" text @click.stop="startEdit(shot)">编辑</el-button>
            <el-button size="small" text type="danger" @click.stop="removeShot(shot)">
              删除
            </el-button>
          </div>
        </article>
      </div>

      <div v-if="adding" class="shot-form">
        <el-input v-model="intent" size="small" placeholder="镜头意图，比如：用第一句回答开场" />
        <div class="shot-form-row">
          <label>目标 ms<input v-model.number="target" type="number" min="1" /></label>
          <label>最短<input v-model.number="rangeMin" type="number" min="0" /></label>
          <label>最长<input v-model.number="rangeMax" type="number" min="0" /></label>
        </div>
        <div class="shot-form-actions">
          <el-button size="small" @click="adding = false">取消</el-button>
          <el-button size="small" type="primary" :loading="board.busy" @click="addShot">
            保存镜头
          </el-button>
        </div>
      </div>

      <el-button v-else class="add-shot" size="small" @click="adding = true">
        <el-icon><Plus /></el-icon>
        添加镜头
      </el-button>
      </template>

      <div v-else class="beats-editor">
        <div class="beats-head">
          <span>{{ beatDrafts.length }} 个段落 · 整表保存保留已有 beat ID</span>
          <div class="beats-actions">
            <el-button size="small" :disabled="board.busy" @click="addBeatDraft">
              <el-icon><Plus /></el-icon>
              添加段落
            </el-button>
            <el-button
              size="small"
              type="primary"
              :disabled="!beatsDirty"
              :loading="board.busy"
              @click="saveBeats"
            >
              保存段落
            </el-button>
          </div>
        </div>

        <div v-if="!beatDrafts.length" class="beats-empty">
          这个段落故事板还没有 beat。添加一个段落再保存。
        </div>

        <article
          v-for="(beat, index) in beatDrafts"
          :key="beat.id ?? `new-${index}`"
          class="beat-card"
        >
          <header class="beat-card__head">
            <span class="shot-order">{{ index + 1 }}</span>
            <el-input
              v-model="beat.purpose"
              size="small"
              placeholder="这一段的目的，比如：抛出问题"
              @update:model-value="beatsDirty = true"
            />
            <span
              v-if="beat.id && reconcileByBeat[beat.id]"
              class="shot-state"
              :class="`shot-state--${reconcileByBeat[beat.id].status}`"
            >
              {{
                reconcileByBeat[beat.id].status === 'landed'
                  ? '已落地'
                  : reconcileByBeat[beat.id].status === 'missing'
                    ? '缺失'
                    : `偏离 ${reconcileByBeat[beat.id].deviation}ms`
              }}
            </span>
          </header>

          <div class="beat-grid">
            <label>
              <span>叙事角色</span>
              <select v-model="beat.narrative_role" @change="beatsDirty = true">
                <option value="">未指定</option>
                <option value="hook">hook · 钩子</option>
                <option value="build">build · 铺垫</option>
                <option value="turn">turn · 转折</option>
                <option value="payoff">payoff · 高潮/回报</option>
                <option value="outro">outro · 收束</option>
              </select>
            </label>
            <label>
              <span>目标 ms</span>
              <input
                v-model.number="beat.duration_target_ms"
                type="number"
                min="1"
                @input="beatsDirty = true"
              />
            </label>
            <label>
              <span>最短 ms</span>
              <input
                v-model.number="beat.duration_min_ms"
                type="number"
                min="0"
                @input="beatsDirty = true"
              />
            </label>
            <label>
              <span>最长 ms</span>
              <input
                v-model.number="beat.duration_max_ms"
                type="number"
                min="0"
                @input="beatsDirty = true"
              />
            </label>
          </div>

          <div class="beat-selects">
            <label>
              <span>倾向素材</span>
              <el-select
                v-model="beat.preferred_asset_ids"
                multiple
                collapse-tags
                collapse-tags-tooltip
                size="small"
                placeholder="可选"
                @change="beatsDirty = true"
              >
                <el-option
                  v-for="asset in assetOptions"
                  :key="asset.id"
                  :label="asset.name"
                  :value="asset.id"
                />
              </el-select>
            </label>
            <label>
              <span>锁定素材</span>
              <el-select
                v-model="beat.locked_asset_ids"
                multiple
                collapse-tags
                collapse-tags-tooltip
                size="small"
                placeholder="可选"
                @change="beatsDirty = true"
              >
                <el-option
                  v-for="asset in assetOptions"
                  :key="asset.id"
                  :label="asset.name"
                  :value="asset.id"
                />
              </el-select>
            </label>
          </div>

          <div class="beat-texts">
            <label>
              <span>必须包含（逗号分隔）</span>
              <el-input
                v-model="beat.must_include_text"
                size="small"
                placeholder="例如：人物正面, 城市夜景"
                @update:model-value="beatsDirty = true"
              />
            </label>
            <label>
              <span>必须避免（逗号分隔）</span>
              <el-input
                v-model="beat.must_avoid_text"
                size="small"
                placeholder="例如：黑屏, 模糊"
                @update:model-value="beatsDirty = true"
              />
            </label>
          </div>

          <label class="beat-notes">
            <span>备注</span>
            <el-input
              v-model="beat.notes"
              size="small"
              placeholder="导演备注"
              @update:model-value="beatsDirty = true"
            />
          </label>

          <footer class="beat-card__foot">
            <span v-if="beat.id && reconcileByBeat[beat.id]" class="beat-actual">
              实际 {{ formatDuration(reconcileByBeat[beat.id].actual) }}
            </span>
            <span v-else class="beat-actual">尚未落地</span>
            <div class="beat-card__tools">
              <el-button
                v-if="beat.id"
                size="small"
                text
                :disabled="!reconcileByBeat[beat.id]?.itemIds?.length"
                @click="locateBeat(beat.id)"
              >
                定位片段
              </el-button>
              <el-button size="small" text :disabled="index === 0" @click="moveBeatDraft(index, -1)">上移</el-button>
              <el-button
                size="small"
                text
                :disabled="index === beatDrafts.length - 1"
                @click="moveBeatDraft(index, 1)"
              >
                下移
              </el-button>
              <el-button size="small" text type="danger" @click="removeBeatDraft(index)">删除</el-button>
            </div>
          </footer>
        </article>
      </div>

      <div v-if="board.validation && !board.validation.valid" class="board-alert">
        {{ board.validation.issues.slice(0, 3).join('；') }}
      </div>
      <div v-else-if="board.validation?.warnings.length" class="board-warn">
        {{ board.validation.warnings.slice(0, 3).join('；') }}
      </div>
      <div v-if="board.error" class="board-alert">{{ board.error }}</div>
      <div class="reconcile-foot">
        <el-button size="small" text @click="board.loadReconcile">
          <el-icon><Refresh /></el-icon>
          刷新对账
        </el-button>
        <span v-if="board.reconcile">
          <template v-if="storyboard.mode === 'beats'">
            {{ board.reconcile.beats.filter((beat) => beat.missing).length }} 个缺失段落
            · {{ board.reconcile.orphan_item_ids.length }} 个未绑定片段
          </template>
          <template v-else>
            {{ board.reconcile.shots.filter((shot) => shot.missing).length }} 个缺失镜头
          </template>
        </span>
      </div>
    </template>
    </div>
  </section>
</template>

<style scoped>
.storyboard-panel {
  display: flex;
  min-height: 0;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #ffffff;
}

/* 标题栏固定，其余内容统一在一个滚动区里，滚轮/触控板都能滚动故事板。 */
.board-body {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.board-body > * {
  flex: 0 0 auto;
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
  margin-top: 2px;
  color: var(--faint);
  font-size: 10px;
}

.panel-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.board-empty {
  display: flex;
  align-items: center;
  flex: 1;
  flex-direction: column;
  justify-content: center;
  padding: 34px 18px;
  text-align: center;
}

.board-empty h3 {
  font-size: 13px;
  font-weight: 600;
}

.board-empty p {
  margin: 5px 0 14px;
  color: var(--faint);
  font-size: 11px;
  line-height: 1.6;
}

.board-note {
  padding: 7px 14px;
  border-bottom: 1px solid #f4e3c5;
  color: #8a7560;
  font-size: 10px;
  background: #fdf8ee;
}

.board-note--stale {
  border-bottom-color: #d9e6f0;
  color: #527d9e;
  background: #f2f7fb;
}

.board-title-row {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 10px 14px 6px;
}

.board-title-row strong {
  font-size: 13px;
}

.board-status {
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--muted);
  font-size: 9px;
  background: var(--surface-soft);
}

.board-status--approved {
  color: #3f7a5c;
  background: #e4f2e9;
}

.board-target {
  margin-left: auto;
  color: var(--faint);
  font-size: 9px;
}

.shot-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px 10px;
}

.shot-card {
  padding: 9px 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
  cursor: pointer;
}

.shot-card--selected {
  border-color: var(--ember);
  background: #ffffff;
}

.shot-head {
  display: flex;
  align-items: flex-start;
  gap: 7px;
}

.shot-order {
  display: grid;
  width: 20px;
  height: 20px;
  flex: 0 0 auto;
  place-items: center;
  border-radius: 50%;
  color: var(--ember-bright);
  font-family: var(--font-mono);
  font-size: 9px;
  background: var(--ember-soft);
}

.shot-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.shot-copy strong {
  overflow: hidden;
  color: var(--text-soft);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.shot-copy span {
  color: var(--faint);
  font-size: 9px;
}

.shot-state {
  flex: 0 0 auto;
  padding: 1px 5px;
  border-radius: 999px;
  color: var(--faint);
  font-size: 8px;
  background: var(--surface-soft);
}

.shot-state--landed {
  color: #3f7a5c;
  background: #e4f2e9;
}

.shot-state--missing {
  color: #b55f54;
  background: #fbe9e7;
}

.shot-state--deviation {
  color: #a97623;
  background: #fdf1dc;
}

.candidate-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
}

.candidate-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 9px;
}

.candidate-time {
  flex: 0 0 auto;
  color: var(--ember-bright);
  font-family: var(--font-mono);
}

.candidate-reason {
  overflow: hidden;
  flex: 1;
  color: var(--faint);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.candidate-empty {
  margin-top: 6px;
  color: var(--faint);
  font-size: 9px;
}

.shot-actions {
  display: flex;
  justify-content: space-between;
  margin-top: 4px;
}

.shot-edit {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--line);
}

.shot-edit select {
  padding: 3px 4px;
  border: 1px solid var(--line);
  border-radius: 5px;
  font-size: 10px;
}

.shot-form {
  margin: 4px 10px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: 10px;
  background: #fbfcfa;
}

.shot-form-row {
  display: flex;
  gap: 6px;
  margin-top: 7px;
}

.shot-form-row label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--faint);
  font-size: 8px;
}

.shot-form-row input {
  width: 64px;
  padding: 4px 5px;
  border: 1px solid var(--line);
  border-radius: 5px;
  font-size: 10px;
}

.shot-form-actions {
  display: flex;
  justify-content: flex-end;
  gap: 4px;
  margin-top: 8px;
}

.add-shot {
  margin: 4px 10px 8px;
}

.board-alert,
.board-warn {
  margin: 4px 10px;
  padding: 6px 8px;
  border-radius: 7px;
  color: #a8584d;
  font-size: 9px;
  line-height: 1.5;
  background: #fdf4f2;
}

.board-warn {
  color: #8a7560;
  background: #fdf8ee;
}

.reconcile-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: auto;
  padding: 7px 12px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 9px;
  background: #fbfcfa;
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.list-label,
.history-label,
.param-label,
.output-label,
.audio-section-head,
.section-head,
.row-note,
.board-note,
.transcript-meta {
  color: var(--bold-muted, #5f5f57);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.panel-head,
.filter-head,
.inspector-head,
.speed-head,
.render-current-head {
  padding-bottom: 8px;
  border-bottom: 2px solid var(--bold-ink, #0a0a0a);
}

.panel-head h2,
.panel-head h3,
.filter-head h2,
.inspector-head h2,
.speed-head h2,
.render-current-head h2 {
  margin: 0;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 14px;
  font-weight: 900;
  letter-spacing: -0.02em;
}

.empty-mark {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}
.type-chip,
.imported-badge,
.type-badge,
.shot-order,
.shot-state,
.board-status,
.track-count,
.offline-tag,
.preset-chip,
.speed-mode,
.cover-mode,
.output-chip,
.segment-time,
.segment-speaker,
.candidate-time,
.applied-title {
  padding: 1px 6px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.08em;
  line-height: 1.6;
  text-transform: uppercase;
  white-space: nowrap;
}

.shot-state--approved,
.board-status--approved,
.shot-state--landed,
.speed-mode--active,
.cover-mode--active,
.output-chip--active,
.preset-chip.is-active,
.type-chip.is-active,
.imported-badge {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.shot-state--deviation {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
}

.shot-state--missing,
.offline-tag {
  color: #fff;
  background: var(--bold-red, #ff3b30);
}

.shot-card {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.shot-card:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.shot-card:active {
  box-shadow: 1px 1px 0 var(--bold-ink, #0a0a0a);
  transform: translate(0, 0) scale(0.985);
  transition:
    transform 90ms var(--ease-paper),
    box-shadow 90ms var(--ease-paper);
}

.shot-card--selected {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  box-shadow: inset 0 0 0 2px var(--bold-ink, #0a0a0a);
}

.candidate-row {
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  transition:
    transform 0.16s var(--bold-ease, ease),
    box-shadow 0.16s var(--bold-ease, ease),
    background-color 0.16s var(--bold-ease, ease);
}

.candidate-row:hover {
  box-shadow: 4px 4px 0 var(--bold-ink, #0a0a0a);
  transform: translate(-2px, -2px);
}

.shot-head,
.shot-copy strong {
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
}

.shot-copy span,
.candidate-reason,
.reconcile-foot {
  color: var(--bold-muted, #5f5f57);
  font-size: 11px;
  line-height: 1.7;
}

.shot-form,
.candidate-list {
  padding: 8px;
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.storyboard-panel :deep(button) {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  cursor: pointer;
}

.storyboard-panel :deep(.add-shot) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
}

.board-warn, .board-alert, .board-note--stale {
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-warn, #ffcf6b);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-size: 11px;
  font-weight: 600;
}

.board-empty, .candidate-empty {
  color: var(--bold-muted, #5f5f57);
  background: var(--bold-paper, #f3f0e4);
  border: 2px dashed var(--bold-ink, #0a0a0a);
  font-size: 12px;
  text-align: center;
}

.storyboard-panel :deep(.el-button) {
  min-height: 26px;
  padding: 0 9px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-body, sans-serif);
  font-size: 11px;
  font-weight: 800;
  box-shadow: none;
}

.storyboard-panel :deep(.el-button:hover:not(.is-disabled)) {
  color: var(--bold-panel, #fffdf4);
  background: var(--bold-ink, #0a0a0a);
}

.storyboard-panel :deep(.el-button--primary) {
  color: var(--bold-acid-ink, #080b20);
  background: var(--bold-acid, #6f8cff);
  border-color: var(--bold-ink, #0a0a0a);
}

.storyboard-panel :deep(.el-input__wrapper),
.storyboard-panel :deep(.el-select__wrapper),
.storyboard-panel :deep(.el-textarea__inner),
.storyboard-panel :deep(.el-input-number) {
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  box-shadow: none;
}</style>
<style scoped>
.board-create,
.beats-editor {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.board-create {
  padding: 14px;
}

.board-create > label,
.beat-grid label,
.beat-selects label,
.beat-texts label,
.beat-notes {
  display: grid;
  gap: 4px;
  color: var(--ink-600, var(--ink-700));
  font-size: 11px;
}

.create-mode-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.create-mode-row button {
  display: grid;
  gap: 2px;
  padding: 9px 10px;
  color: var(--ink-700);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 4px;
  text-align: left;
}

.create-mode-row button strong {
  color: var(--ink-900);
  font-size: 12px;
}

.create-mode-row button small {
  color: var(--ink-500);
  font-size: 10px;
  line-height: 1.4;
}

.create-mode-row button.active {
  background: var(--note-yellow);
  border-color: var(--ink-900);
  box-shadow: 1px 1px 0 rgba(35, 28, 22, 0.5);
}

.board-mode {
  padding: 1px 6px;
  color: var(--ink-500);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 2px;
  font-family: var(--font-mono);
  font-size: 9px;
}

.beats-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 2px 14px 0;
  color: var(--ink-500);
  font-size: 10px;
}

.beats-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.beats-empty {
  margin: 10px 14px;
  padding: 14px;
  color: var(--ink-500);
  background: var(--ed-surface-2);
  border: 1px dashed var(--ed-line-strong);
  border-radius: 4px;
  font-size: 11px;
  text-align: center;
}

.beat-card {
  display: grid;
  gap: 8px;
  margin: 0 14px;
  padding: 10px;
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 4px;
  box-shadow: 0 1px 2px rgba(35, 28, 22, 0.06);
}

.beat-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.beat-card__head :deep(.el-input) {
  flex: 1 1 auto;
}

.beat-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.beat-grid select,
.beat-grid input {
  width: 100%;
  height: 28px;
  padding: 0 5px;
  color: var(--ink-900);
  background: var(--paper-50);
  border: 1px solid var(--ed-line);
  border-radius: 3px;
  font: inherit;
  font-size: 11px;
}

.beat-selects,
.beat-texts {
  display: grid;
  grid-template-columns: 1fr;
  gap: 6px;
}

.beat-card__foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  padding-top: 6px;
  border-top: 1px dashed var(--ed-line);
}

.beat-actual {
  color: var(--ink-500);
  font-family: var(--font-mono);
  font-size: 10px;
}

.beat-card__tools {
  display: flex;
  flex-wrap: wrap;
  gap: 2px;
}

@media (max-width: 480px) {
  .beat-grid,
  .beat-selects,
  .beat-texts {
    grid-template-columns: 1fr 1fr;
  }
}
</style>
