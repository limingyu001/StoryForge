<script setup lang="ts">
import { usePortrait } from '@/composables/usePortrait'

const visible = defineModel<boolean>({ default: false })
// 竖屏整屏显示，桌面仍是 600px 窄弹窗。
const { isPortrait } = usePortrait()

interface ShortcutItem {
  keys: string[]
  description: string
}

interface ShortcutGroup {
  title: string
  items: ShortcutItem[]
}

const groups: ShortcutGroup[] = [
  {
    title: '播放',
    items: [
      { keys: ['空格'], description: '播放 / 暂停整条时间线' },
      { keys: ['拖动蓝线'], description: '拖动播放头，把画面定位到任意帧' },
    ],
  },
  {
    title: '剪辑',
    items: [
      { keys: ['S'], description: '在播放头位置分割主选中片段' },
      { keys: ['Ctrl', 'C'], description: '复制选中片段（保持相对时间与轨道）' },
      { keys: ['Ctrl', 'V'], description: '把剪贴板片段粘贴到播放头，一次完成' },
      { keys: ['Ctrl', 'D'], description: '把选中片段复制到其后；多选时按整块时长偏移' },
      { keys: ['Delete', 'Backspace'], description: '删除所有选中片段（多选时一次删除）' },
      { keys: ['L'], description: '解除主选中视频与音频的联动' },
      { keys: ['M'], description: '在播放头位置添加标记' },
      { keys: ['Ctrl', 'Z'], description: '撤销上一步操作（批量操作也只撤一次）' },
    ],
  },
  {
    title: '画面直接操控',
    items: [
      { keys: ['单击元素'], description: '在预览画面选中文字、贴纸或视频，显示选框与手柄' },
      { keys: ['拖动手柄'], description: '拖动选框移动；拖四角等比缩放；拖顶部圆柄旋转（Shift 吸附 15°）' },
      { keys: ['Alt', '点击'], description: '在重叠元素之间循环切换选中' },
      { keys: ['方向键'], description: '微调选中元素 1 像素；Shift + 方向键每次 10 像素' },
      { keys: ['Ctrl'], description: '拖动时按住可临时关闭吸附；Shift 拖动锁定水平或垂直方向' },
      { keys: ['Esc'], description: '拖拽中取消并恢复原位置' },
    ],
  },
  {
    title: '多轨 / 文字 / 关键帧',
    items: [
      { keys: ['轨道'], description: '工具栏“轨道”或轨道头右键，可添加视频/音频/字幕轨；空轨道可删除' },
      { keys: ['拖动素材'], description: '拖到任意兼容轨道；同类轨道放不下时会自动补一条' },
      { keys: ['右键片段'], description: '“移动到 V2/A2/…”可把片段换到其他轨道' },
      { keys: ['文字'], description: '工具栏“文字”在播放头处新建自定义文字，可在右侧改字体/描边/阴影' },
      { keys: ['◇'], description: '基础属性中每个属性右侧的菱形用于添加/删除关键帧' },
      { keys: ['导出'], description: '标题栏“导出成片”后台渲染 MP4，显示进度并可下载' },
    ],
  },
  {
    title: '时间线',
    items: [
      { keys: ['滚轮'], description: '鼠标在轨道区时横向滚动时间轴' },
      { keys: ['Ctrl', '滚轮'], description: '鼠标在轨道区时缩放时间线，其他区域保持浏览器缩放' },
      { keys: ['Ctrl', '点击'], description: '把片段加入或移出多选' },
      { keys: ['拖动空白'], description: '在轨道空白处拖出选框，框选片段；按住 Ctrl 追加选择' },
      { keys: ['拖动片段'], description: '拖动任一选中片段，整组按相同偏移移动' },
      { keys: ['右键'], description: '在片段、轨道头、标尺、标记、素材上打开对应菜单' },
      { keys: [''], description: '片段菜单支持定位、分割、删除、解除联动；轨道菜单支持锁定、静音、独奏、隐藏' },
    ],
  },
  {
    title: '界面',
    items: [
      { keys: ['Esc'], description: '关闭右键菜单 / 快捷键说明 / 取消选中' },
      { keys: ['?'], description: '打开这份快捷键说明' },
    ],
  },
]
</script>

<template>
  <el-dialog
    v-model="visible"
    title="快捷键与操作说明"
    :width="isPortrait ? '100%' : '600px'"
    :fullscreen="isPortrait"
    append-to-body
    class="shortcuts-dialog"
    :class="{ 'shortcuts-dialog--portrait': isPortrait }"
  >
    <div class="shortcut-groups">
      <section v-for="group in groups" :key="group.title" class="shortcut-group">
        <h3>{{ group.title }}</h3>
        <dl class="shortcut-list">
          <div v-for="item in group.items" :key="`${group.title}-${item.description}`" class="shortcut-row">
            <dt>
              <template v-if="item.keys[0]">
                <kbd v-for="(key, index) in item.keys" :key="`${key}-${index}`">
                  {{ key }}
                </kbd>
              </template>
              <span v-else class="shortcut-dot">·</span>
            </dt>
            <dd>{{ item.description }}</dd>
          </div>
        </dl>
      </section>
    </div>
    <p class="shortcut-note">
      macOS 上 Ctrl 亦可使用 ⌘。输入框、文本框和字幕编辑区保留系统默认快捷键。
    </p>
    <template #footer>
      <el-button type="primary" @click="visible = false">知道了</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.shortcut-groups {
  display: grid;
  gap: 18px;
  grid-template-columns: 1fr 1fr;
}

.shortcut-group h3 {
  margin-bottom: 7px;
  color: var(--ember-bright);
  font-family: var(--font-display);
  font-size: 12px;
  font-weight: 700;
}

.shortcut-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
}

.shortcut-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  min-height: 24px;
  padding-bottom: 5px;
  border-bottom: 1px dashed var(--line);
}

.shortcut-row dt {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 4px;
  margin: 0;
}

.shortcut-row dd {
  margin: 0;
  color: var(--muted);
  font-size: 11px;
  line-height: 1.5;
  text-align: right;
}

kbd {
  display: inline-flex;
  min-width: 20px;
  height: 20px;
  align-items: center;
  justify-content: center;
  padding: 0 5px;
  border: 1px solid var(--line-strong);
  border-radius: 5px;
  color: var(--text-soft);
  font-family: var(--font-mono);
  font-size: 9px;
  background: #fbfcfa;
  box-shadow: 0 1px 0 var(--line);
}

.shortcut-dot {
  padding-left: 4px;
  color: var(--faint);
}

.shortcut-note {
  margin-top: 16px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
  color: var(--faint);
  font-size: 10px;
  line-height: 1.6;
}

@media (max-width: 640px) {
  .shortcut-groups {
    grid-template-columns: 1fr;
  }
}
/* ===== Gether Bold UI 皮肤层（追加，靠后覆盖） ===== */

.shortcut-groups {
  display: grid;
  gap: 12px;
}

.shortcut-group {
  padding: 10px;
  background: var(--bold-panel, #fffdf4);
  border: 2px solid var(--bold-ink, #0a0a0a);
}

.shortcut-group h3,
.shortcut-group h4 {
  margin: 0 0 8px;
  color: var(--bold-ink, #0a0a0a);
  font-family: var(--bold-display, sans-serif);
  font-size: 12px;
  font-weight: 900;
  letter-spacing: -0.01em;
}

.shortcut-list {
  display: grid;
  gap: 6px;
}

.shortcut-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 4px 0;
  border-bottom: 1px solid #d8d5c8;
  color: var(--bold-ink, #0a0a0a);
  font-size: 11px;
}

.shortcut-row:last-child {
  border-bottom: 0;
}

.shortcut-row kbd,
.shortcut-dot {
  padding: 1px 6px;
  color: var(--bold-ink, #0a0a0a);
  background: var(--bold-paper, #f3f0e4);
  border: 2px solid var(--bold-ink, #0a0a0a);
  font-family: var(--bold-mono, monospace);
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.06em;
}
/* ---------- 竖屏：整屏快捷键说明（append-to-body，用 :global 才能命中 teleport 出去的节点） ---------- */
:global(.shortcuts-dialog--portrait .el-dialog__body) {
  padding: 0 12px 12px;
  overflow-y: auto;
  -webkit-overflow-scrolling: touch;
}

:global(.shortcuts-dialog--portrait .shortcut-groups) {
  grid-template-columns: 1fr;
}
</style>
