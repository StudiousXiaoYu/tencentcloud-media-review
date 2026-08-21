---
name: tencentcloud-media-review
description: 将带旁白的软件操作录屏整理成带关键截图、界面文字、时间点和成功标志的图文 SOP 或教程文章。适用于把自己录制或获授权的产品演示、安装视频和软件操作视频交给桌面 Agent，直接生成可复核教程；不适用于影视摘要、会议纪要或无操作步骤的普通视频。
---

# 录屏转图文教程

把一段带旁白的操作录屏交给三个腾讯云 Skill 协作处理：VITA 划分操作步骤，ASR 提取讲解，OCR 读取关键画面中的按钮与提示。Codex 再把证据包整理成可回看原视频的 Markdown SOP 或教程文章。

## 执行

1. 先确认录屏不含密钥、账号、私人通知或其他不应公开的信息。
2. VITA 只接受公网视频 URL。执行前向用户展示该 URL、分析提示词和可能费用，取得明确同意；失败时不得自行补写步骤。
3. Windows 下使用通用入口，视频路径和输出目录不写死：

```powershell
.\scripts\run_video_to_tutorial.ps1 `
  -VideoFile "C:\path\to\recording.mp4" `
  -VideoUrl "https://public.example/recording.mp4" `
  -OutputDir "C:\path\to\output" `
  -ConfirmVitaCost
```

脚本会生成 4x4 全程联系图，并把关键步骤按每 4 张合成 2x2 组图。60 秒内使用一句话 ASR；更长的本地教程音频交给 ASR 路由脚本选择极速版、录音文件识别或自动切片。

4. 检查 `experiment-results.json` 中三个 Skill 的返回码，再通读 `operation-sop.md`：
   - 每个步骤必须能回到一个视频时间点和真实截图。
   - OCR 文本只证明画面中出现过哪些文字，不自动证明按钮被点击。
   - ASR 补充讲解和注意事项，不覆盖画面证据。
   - VITA 的时间点允许近似，但低置信度或冲突项必须进入人工复核区。
   - VITA 时间线覆盖不足 65% 时，改为全程均匀抽帧；VITA 与旁白/OCR 的平台名称冲突时，标题、目标和步骤都降级为待复核，不得把接口成功写成 SOP 成功。

5. 如果 VITA 已成功返回、但覆盖或语义冲突，不要重复调用 VITA。复用保存结果，只重做全程抽帧与 OCR：

```powershell
python scripts/recover_sop.py `
  --results "C:\path\to\experiment-results.json" `
  --video-file "C:\path\to\recording.mp4" `
  --output-dir "C:\path\to\recovered"
```

恢复结果的 `publish_ready=false` 表示安全拦截生效；此时 `operation-sop-safe.md` 只是带全程证据的复核稿。

6. 用户需要文章时，读取 [教程文章交付](references/tutorial-article.md)，基于证据包生成 `tutorial-article.md`、来源表和待确认项。不要停在接口报告，也不要把 4x4/2x2 组图写成文章主角。

## 边界

- 60 秒内使用一句话 ASR；更长录屏由 ASR CLI 根据时长、大小、AppId 和公网音频条件选择长音频路由或切片。超过服务上限时停止并说明需要分段。
- 生成物是教程草稿，不是无障碍规范、合规证明或产品官方文档。
- 不把生成式示意图伪装成操作截图，不把接口成功等同于教程正确。
- 密钥只从当前进程环境变量读取，不写入工作区、日志或 SOP。
