import { STATUS_META, type Project } from '@/types/project'

import type { CaptionSpec, WallCaptionBinding } from './storyWallLayouts'

const FALLBACK_TEXT = '—'

function clip(value: string | null | undefined, maxChars: number): string {
  const normalized = (value ?? '').replace(/\s+/g, ' ').trim()
  if (!normalized) return FALLBACK_TEXT
  const chars = Array.from(normalized)
  if (chars.length <= maxChars) return normalized
  return `${chars.slice(0, Math.max(1, maxChars - 1)).join('')}…`
}

function clipOptional(value: string | null | undefined, maxChars: number): string {
  const normalized = (value ?? '').replace(/\s+/g, ' ').trim()
  if (!normalized) return ''
  const chars = Array.from(normalized)
  if (chars.length <= maxChars) return normalized
  return `${chars.slice(0, Math.max(1, maxChars - 1)).join('')}…`
}

function statusLabel(project: Project | undefined): string {
  return project ? STATUS_META[project.status]?.label ?? '待整理' : '待补充'
}

function mediaCount(project: Project | undefined): number {
  return project?.media_files.length ?? 0
}

function keywordPair(project: Project | undefined, maxChars: number): string {
  const keywords = project?.analysis?.keywords ?? []
  const joined = keywords.slice(0, 2).join('·')
  return clipOptional(joined, maxChars)
}

function shortContentType(project: Project | undefined, maxChars: number): string {
  const raw = project?.analysis?.content_type ?? ''
  const first = raw.split(/[\/｜|·]/)[0]?.trim() ?? ''
  return clipOptional(first, maxChars)
}

/**
 * 把项目里真实存在的标题、分析关键词、内容类型和素材统计，缩成可以压在小纸片上的短句。
 * 文案不写死：没有分析结果时也会退回项目状态和素材数量，而不是留下示例文本。
 */
export function buildWallMemoTexts(
  projects: Project[],
): Record<WallCaptionBinding, string> {
  const lead = projects[0]
  const second = projects[1]
  const third = projects[2]
  const fourth = projects[3]
  const fifth = projects[4]
  const sixth = projects[5]
  const seventh = projects[6]
  const eighth = projects[7]
  const ninth = projects[8]
  const tenth = projects[9]

  const leadKeywords =
    keywordPair(lead, 10) ||
    clipOptional(lead?.analysis?.one_line_summary, 10) ||
    `${mediaCount(lead)}个素材·${statusLabel(lead)}`

  const secondKeywords =
    keywordPair(second, 8) || `${mediaCount(second)}个素材·${statusLabel(second)}`

  const secondType =
    shortContentType(second, 7) || clipOptional(statusLabel(second), 7) || FALLBACK_TEXT

  const thirdType =
    shortContentType(third, 7) || clipOptional(statusLabel(third), 7) || FALLBACK_TEXT

  const thirdAudioEvents = third?.analysis?.audio_event_count ?? 0
  const thirdAudioFiles = third?.media_files.filter((media) => media.file_type === 'audio').length ?? 0
  const thirdAudio =
    thirdAudioEvents > 0
      ? `环境声 ${thirdAudioEvents} 段`
      : thirdAudioFiles > 0
        ? `音频素材 ${thirdAudioFiles} 条`
        : '暂无音频线索'

  const fourthMedia = mediaCount(fourth)
  const fourthDetail = fourthMedia > 0 ? `素材${fourthMedia}项·已入库` : '尚无素材'
  const fifthMedia = mediaCount(fifth)
  const fifthDetail = fifthMedia > 0 ? `素材${fifthMedia}项·已入库` : '尚无素材'
  const sixthMedia = mediaCount(sixth)
  const sixthDetail = sixthMedia > 0 ? `素材${sixthMedia}项·已入库` : '尚无素材'
  const seventhMedia = mediaCount(seventh)
  const seventhDetail = seventhMedia > 0 ? `素材${seventhMedia}项·已入库` : '尚无素材'
  const eighthMedia = mediaCount(eighth)
  const eighthDetail = eighthMedia > 0 ? `素材${eighthMedia}项·已入库` : '尚无素材'
  const ninthMedia = mediaCount(ninth)
  const ninthDetail = ninthMedia > 0 ? `素材${ninthMedia}项·已入库` : '尚无素材'
  const tenthMedia = mediaCount(tenth)
  const tenthDetail = tenthMedia > 0 ? `素材${tenthMedia}项·已入库` : '尚无素材'

  return {
    'focus-title': clip(lead?.name, 9),
    'focus-keywords': clip(leadKeywords, 10),
    'second-type': secondType,
    'second-keywords': clip(secondKeywords, 8),
    'third-content': thirdType,
    'third-audio': clip(thirdAudio, 8),
    'fourth-media': clip(fourthDetail, 9),
    'fifth-media': clip(fifthDetail, 9),
    'sixth-media': clip(sixthDetail, 9),
    'seventh-media': clip(seventhDetail, 9),
    'eighth-media': clip(eighthDetail, 9),
    'ninth-media': clip(ninthDetail, 9),
    'tenth-media': clip(tenthDetail, 9),
  }
}

export function captionText(
  caption: Pick<CaptionSpec, 'text' | 'binding'>,
  memos: Record<WallCaptionBinding, string>,
): string {
  if (caption.binding) return memos[caption.binding] || FALLBACK_TEXT
  return caption.text ?? FALLBACK_TEXT
}
