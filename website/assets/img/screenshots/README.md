# 界面截图清单

页面截图区位于 `website/index.html` 的 `#screenshots` 区块。所有图片放在本目录下，引用路径为 `assets/img/screenshots/<文件名>`。

| 文件 | 页面位置 | 状态 | 说明 |
| --- | --- | --- | --- |
| `home-story-wall.png` | 故事墙首页（大图） | 已有真实截图 | 来自 `build/phase4/smoke-final-installed/data/logs/smoke-window.png`，1424×835，包含故事墙与无 Key 引导条。 |
| `editor-workbench.png` | 剪辑工作台 | 占位 · 待替换 | 建议截多轨时间线 + 预览 + 检查器 + AI 面板。 |
| `agent-panel.png` | 导演 / 剪辑 Agent 面板 | 占位 · 待替换 | 建议截对话需求、草稿变化与 checkpoint 提示。 |
| `analysis-search.png` | 素材分析与语义检索 | 占位 · 待替换 | 建议截分析进度、素材卡片或检索结果。 |
| `render-export.png` | 导出成片 | 占位 · 待替换 | 建议截分辨率/帧率/码率/封面设置与渲染进度。 |

## 替换占位块

1. 把实际界面截图按上表文件名放入本目录（推荐 16:10，宽度 1400–1600 px，PNG 或 JPG 均可）。
2. 在 `index.html` 中找到对应 `<figure class="shot-card shot-card--pending ...">`，把其中的 `<div class="shot-ph" ...>...</div>` 整块替换为：

```html
<button class="shot-open" type="button" data-lightbox="assets/img/screenshots/editor-workbench.png" data-caption="剪辑工作台 · 实际界面截图">
  <img src="assets/img/screenshots/editor-workbench.png" width="1440" height="900" loading="lazy" alt="StoryForge 剪辑工作台：多轨时间线、预览与检查器">
  <span class="shot-open__hint">点击看大图</span>
</button>
```

3. 把 `shot-tag--pending` 改为 `shot-tag--real`，文案从「占位 · 待替换」改为「真实截图」，并删除说明里的 `<code>assets/img/screenshots/....png</code>` 行。
4. 如果新增图片尺寸不是 16:10，无需改样式（`img` 会按宽度自适应）；`width` / `height` 属性按实际像素填写即可。
5. 删除页面底部 `.shots-foot` 中关于占位块的说明，或改成实际截图说明。

页面为纯静态 HTML/CSS/JS，修改后直接刷新即可，无需构建。
