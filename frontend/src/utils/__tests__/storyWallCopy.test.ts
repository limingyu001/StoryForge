import { describe, expect, it } from 'vitest'

import type { MediaFile, Project } from '@/types/project'
import { buildWallMemoTexts, captionText } from '@/utils/storyWallCopy'

function media(id: string, fileType = 'video'): MediaFile {
  return {
    id,
    file_name: `${id}.${fileType === 'audio' ? 'mp3' : 'mp4'}`,
    file_type: fileType,
    file_size: 1024,
    created_at: '2026-12-19T10:00:00+08:00',
  }
}

function project(id: string, patch: Partial<Project> = {}): Project {
  return {
    id,
    name: id,
    status: 'editing',
    orientation: 'landscape',
    agent_mode: null,
    created_at: '2026-12-19T10:00:00+08:00',
    updated_at: '2026-12-19T10:00:00+08:00',
    media_files: [],
    analysis: null,
    ...patch,
  }
}

describe('story wall memo copy', () => {
  it('fills every paper note from real project data', () => {
    const memos = buildWallMemoTexts([
      project('p1', {
        name: 'gqq口播',
        analysis: {
          title: '食堂自拍',
          one_line_summary: '两名学生在食堂聊天。',
          content_type: 'Vlog/校园日常',
          keywords: ['食堂自拍', '制服女生', '清明假期'],
          tone: ['轻松'],
          scene_count: 5,
          key_moment_count: 5,
          audio_event_count: 14,
          analyzed_media_count: 1,
        },
      }),
      project('馒头合集', {
        analysis: {
          title: '蒸锅揭盖',
          one_line_summary: '掀开蒸锅露出面点。',
          content_type: '美食制作短视频',
          keywords: ['蒸锅', '掀盖', '蒸汽'],
          tone: ['平静'],
          scene_count: 1,
          key_moment_count: 2,
          audio_event_count: 3,
          analyzed_media_count: 6,
        },
      }),
      project('山茶油', {
        analysis: {
          title: '庭院晾晒',
          one_line_summary: '庭院里晾晒颗粒。',
          content_type: '生活记录/农事晾晒/环境观察',
          keywords: ['晾晒', '鸡鸣'],
          tone: ['日常'],
          scene_count: 2,
          key_moment_count: 6,
          audio_event_count: 6,
          analyzed_media_count: 12,
        },
      }),
      project('海岸线', {
        media_files: [media('m1'), media('m2'), media('m3')],
      }),
      project('第五个收藏', {
        media_files: [media('m4'), media('m5')],
      }),
      project('第六个收藏', {
        media_files: [media('m6')],
      }),
      project('第七个收藏', {
        media_files: [media('m7'), media('m8')],
      }),
      project('第八个收藏', {
        media_files: [media('m9'), media('m10'), media('m11')],
      }),
      project('第九个收藏', {
        media_files: [media('m12'), media('m13')],
      }),
      project('第十个收藏', {
        media_files: [media('m14'), media('m15'), media('m16'), media('m17')],
      }),
    ])

    expect(memos).toEqual({
      'focus-title': 'gqq口播',
      'focus-keywords': '食堂自拍·制服女生',
      'second-type': '美食制作短视频',
      'second-keywords': '蒸锅·掀盖',
      'third-content': '生活记录',
      'third-audio': '环境声 6 段',
      'fourth-media': '素材3项·已入库',
      'fifth-media': '素材2项·已入库',
      'sixth-media': '素材1项·已入库',
      'seventh-media': '素材2项·已入库',
      'eighth-media': '素材3项·已入库',
      'ninth-media': '素材2项·已入库',
      'tenth-media': '素材4项·已入库',
    })
  })

  it('falls back to media counts, audio files and status instead of demo copy', () => {
    const memos = buildWallMemoTexts([
      project('第一个项目', { status: 'analyzed', media_files: [media('m1'), media('m2')] }),
      project('第二个项目', { media_files: [media('m3')] }),
      project('第三个项目', { media_files: [media('a1', 'audio')] }),
      project('第四个项目'),
    ])

    expect(memos['focus-title']).toBe('第一个项目')
    expect(memos['focus-keywords']).toBe('2个素材·分析完成')
    expect(memos['second-keywords']).toBe('1个素材·剪辑中')
    expect(memos['third-audio']).toBe('音频素材 1 条')
    expect(memos['fourth-media']).toBe('尚无素材')
    expect(memos['ninth-media']).toBe('尚无素材')
    expect(memos['tenth-media']).toBe('尚无素材')
    expect(captionText({ binding: 'fourth-media' }, memos)).toBe('尚无素材')
    expect(captionText({ text: '静态批注' }, memos)).toBe('静态批注')
  })

  it('clips long labels without throwing away the beginning', () => {
    const memos = buildWallMemoTexts([
      project('这是一个非常非常长的项目名字', {
        analysis: {
          title: '长标题',
          one_line_summary: '一句很长很长的项目摘要。',
          content_type: '超长内容类型名称/第二段',
          keywords: ['关键词一', '关键词二'],
          tone: [],
          scene_count: 0,
          key_moment_count: 0,
          audio_event_count: 0,
          analyzed_media_count: 1,
        },
      }),
      project('p2', {
        analysis: {
          title: '第二段',
          one_line_summary: '第二段摘要。',
          content_type: '特别特别长的内容类型/第二段',
          keywords: ['关键词甲', '关键词乙'],
          tone: [],
          scene_count: 0,
          key_moment_count: 0,
          audio_event_count: 0,
          analyzed_media_count: 1,
        },
      }),
      project('p3'),
      project('p4', { media_files: [media('m')] }),
    ])

    expect(Array.from(memos['focus-title'])).toHaveLength(9)
    expect(memos['focus-title'].endsWith('…')).toBe(true)
    expect(Array.from(memos['second-type'])).toHaveLength(7)
  })
})
