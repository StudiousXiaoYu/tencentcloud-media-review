# tencentcloud-media-review

把带旁白的软件操作录屏交给桌面 Agent，组合腾讯云 VITA、ASR 和 OCR，生成带时间点、真实截图、界面文字与成功标志的图文 SOP。

它适合自己录制或已经获得授权的软件教程、后台培训和安装演示；不适合影视摘要、会议纪要或没有操作步骤的普通视频。

## 它会交付什么

- `experiment-results.json`：VITA、ASR、OCR 的结构化结果与冲突信息
- `operation-sop.md`：可回到原视频复核的操作步骤
- `evidence/video-contact-sheet-4x4.png`：覆盖完整视频的 16 帧联系图
- `evidence/key-steps-*-2x2.png`：每四张一组的关键步骤图
- 可继续整理成 `tutorial-article.md` 的证据包

## 前置条件

- Windows PowerShell
- Python 3.10+
- FFmpeg 与 FFprobe
- 已安装以下 Skills：
  - `tencentcloud-vita`
  - `tencentcloud-asr`
  - `tencentcloud-ocr`
- 已开通对应腾讯云服务
- VITA 可访问的公网视频 URL

## 安装

将本仓库放入桌面 Agent 的 Skills 目录。以 Codex 为例：

```powershell
git clone https://github.com/StudiousXiaoYu/tencentcloud-media-review.git `
  "$env:USERPROFILE\.codex\skills\tencentcloud-media-review"
```

也可以把仓库路径交给支持本地 Skill 的 Agent，让它先完整读取 `SKILL.md`。

## 使用

先让 Agent 检查视频是否包含账号、通知、客户信息或密钥。确认公网 URL、VITA 完整提示词和费用风险后，再运行：

```powershell
.\scripts\run_video_to_tutorial.ps1 `
  -VideoFile "D:\videos\recording.mp4" `
  -VideoUrl "https://public.example/recording.mp4" `
  -OutputDir "D:\tutorial-output" `
  -ConfirmVitaCost
```

脚本会隐藏读取腾讯云 `SecretId`、`SecretKey` 和 VITA API Key。密钥只进入当前进程环境变量，结束后立即清理。

不要把真实密钥写进命令、聊天记录、源码、`.env`、日志或教程正文。

## 冲突恢复

如果 VITA 已经返回，但时间线覆盖不足或与 ASR/OCR 识别的平台冲突，不要重复调用 VITA。复用原结果，重新全程抽帧和 OCR：

```powershell
python .\scripts\recover_sop.py `
  --results "D:\tutorial-output\experiment-results.json" `
  --video-file "D:\videos\recording.mp4" `
  --output-dir "D:\tutorial-output\recovered"
```

`publish_ready=false` 表示冲突被安全拦截，不代表脚本没有运行。此时只能把结果当作待复核稿。

## 安全边界

- 只处理自己录制、团队授权或许可再利用的视频。
- 上传 VITA 前先脱敏；公网 URL 不等于允许公开传播。
- OCR 识别到按钮文字，不代表按钮真的被点击。
- 接口成功不等于教程正确；每一步仍需结合时间点和截图验收。
- 本仓库不包含任何腾讯云密钥、测试账号、运行视频或调用结果。

## 测试

```powershell
python -m pytest -q
```
