#!/usr/bin/env python3
"""Turn a narrated screen recording into an auditable Markdown SOP."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SKILLS_ROOT = Path.home() / ".codex" / "skills"
VITA_PROMPT = """你是软件操作录屏分析员。只依据视频画面，不依赖音频猜测。返回纯 JSON：
{"title":"任务名称","goal":"用户最终完成什么","steps":[{"start_seconds":0.0,"end_seconds":1.0,"action":"用户做了什么","visible_change":"画面发生了什么变化","confidence":"high|medium|low"}],"success_state":"画面中可见的成功状态","uncertain_items":["无法确认的内容"]}
要求：步骤按时间排序；时间用秒；按钮名看不清就写入 uncertain_items；不要输出 Markdown。"""

SOFTWARE_MARKERS = (
    "SkillHub",
    "Hugging Face",
    "GitHub",
    "飞书",
    "钉钉",
    "微信",
    "Notion",
    "Jira",
)


@dataclass
class Run:
    name: str
    command: list[str]
    returncode: int
    elapsed_seconds: float
    stdout: str
    stderr: str
    payloads: list[Any]


def parse_json_stream(text: str) -> list[Any]:
    decoder = json.JSONDecoder()
    values: list[Any] = []
    index = 0
    while index < len(text):
        positions = [position for position in (text.find("{", index), text.find("[", index)) if position >= 0]
        if not positions:
            break
        start = min(positions)
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            index = start + 1
            continue
        values.append(value)
        index = end
    return values


def parse_json_object(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    cleaned = value.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def run_command(name: str, command: list[str]) -> Run:
    environment = os.environ.copy()
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUTF8"] = "1"
    started = time.perf_counter()
    completed = subprocess.run(command, capture_output=True, env=environment, check=False)
    stdout = completed.stdout.decode("utf-8", errors="strict")
    stderr = completed.stderr.decode("utf-8", errors="strict")
    return Run(
        name=name,
        command=command,
        returncode=completed.returncode,
        elapsed_seconds=round(time.perf_counter() - started, 3),
        stdout=stdout,
        stderr=stderr,
        payloads=parse_json_stream(stdout),
    )


def first_mapping(run: Run) -> dict[str, Any]:
    return next((item for item in run.payloads if isinstance(item, dict)), {})


def safe_record(run: Run) -> dict[str, Any]:
    command = [f"<local>/{Path(part).name}" if Path(part).is_absolute() else part for part in run.command]
    return {
        "name": run.name,
        "command": command,
        "returncode": run.returncode,
        "elapsed_seconds": run.elapsed_seconds,
        "payloads": run.payloads,
        "stderr": run.stderr,
    }


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_binary(name: str) -> Path:
    discovered = shutil.which(name)
    if discovered:
        return Path(discovered)
    winget_root = Path(os.getenv("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    candidates = sorted(winget_root.glob(f"Gyan.FFmpeg*/**/{name}.exe")) if winget_root.is_dir() else []
    if candidates:
        return candidates[0]
    raise SystemExit(f"找不到 {name}。请先按 ASR Skill 规则运行 ensure_ffmpeg.py --execute")


def media_duration(ffprobe: Path, video: Path) -> float:
    completed = subprocess.run(
        [str(ffprobe), "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(video)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        raise SystemExit(f"无法读取视频时长：{completed.stderr.strip()}")
    return float(completed.stdout.strip())


def extract_audio(ffmpeg: Path, video: Path, output: Path) -> None:
    completed = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(output)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0 or not output.is_file():
        raise SystemExit(f"提取音频失败：{completed.stderr.strip()}")


def wav_info(path: Path) -> dict[str, Any]:
    with wave.open(str(path), "rb") as source:
        rate = source.getframerate()
        return {
            "duration_seconds": round(source.getnframes() / rate, 3),
            "sample_rate": rate,
            "channels": source.getnchannels(),
            "sample_width_bytes": source.getsampwidth(),
        }


def timeline_coverage(steps: list[dict[str, Any]], duration: float) -> float:
    if duration <= 0:
        return 0.0
    ends: list[float] = []
    for step in steps:
        try:
            ends.append(float(step.get("end_seconds", 0)))
        except (TypeError, ValueError):
            continue
    return min(1.0, max(ends, default=0.0) / duration)


def select_key_times(steps: list[dict[str, Any]], duration: float, limit: int = 6) -> list[float]:
    candidates: list[float] = []
    if timeline_coverage(steps, duration) >= 0.65:
        for step in steps:
            try:
                start = float(step.get("start_seconds", 0))
                end = float(step.get("end_seconds", start))
            except (TypeError, ValueError):
                continue
            candidates.append(max(0.0, min(duration - 0.1, (start + end) / 2)))
    if not candidates:
        interval = duration / max(1, limit)
        candidates = [min(duration - 0.1, interval * (index + 0.5)) for index in range(limit)]
    selected: list[float] = []
    for value in candidates:
        rounded = round(value, 2)
        if all(abs(rounded - previous) >= 1.0 for previous in selected):
            selected.append(rounded)
        if len(selected) >= limit:
            break
    return selected


def detected_markers(value: str) -> set[str]:
    lowered = value.casefold()
    return {marker for marker in SOFTWARE_MARKERS if marker.casefold() in lowered}


def detect_semantic_conflicts(
    structured: dict[str, Any],
    asr_text: str,
    frames: list[dict[str, Any]],
    duration: float,
) -> list[str]:
    conflicts: list[str] = []
    steps = [item for item in structured.get("steps", []) if isinstance(item, dict)]
    coverage = timeline_coverage(steps, duration)
    if coverage < 0.65:
        conflicts.append(
            f"VITA 时间线只覆盖约 {coverage * 100:.1f}% 的视频；关键帧已改为全程均匀抽样，步骤不得直接发布。"
        )

    vita_text = json.dumps(structured, ensure_ascii=False)
    evidence_text = "\n".join([asr_text, *(str(frame.get("ocr_text") or "") for frame in frames)])
    vita_markers = detected_markers(vita_text)
    evidence_markers = detected_markers(evidence_text)
    if vita_markers and evidence_markers and vita_markers.isdisjoint(evidence_markers):
        conflicts.append(
            "VITA 识别的平台与旁白/OCR 不一致："
            f"VITA={','.join(sorted(vita_markers))}；旁白/OCR={','.join(sorted(evidence_markers))}。"
        )
    return conflicts


def extract_frame(ffmpeg: Path, video: Path, second: float, output: Path) -> None:
    completed = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{second:.2f}", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(output)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0 or not output.is_file():
        raise SystemExit(f"截取 {second:.2f}s 画面失败：{completed.stderr.strip()}")


def build_video_contact_sheet(
    ffmpeg: Path,
    video: Path,
    duration: float,
    output: Path,
    frame_count: int = 16,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    fps = frame_count / max(duration, 0.1)
    filter_value = (
        f"fps={fps:.8f},scale=448:-2,"
        f"tile=4x4:nb_frames={frame_count}:padding=6:margin=8:color=white"
    )
    completed = subprocess.run(
        [
            str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(video), "-vf", filter_value,
            "-frames:v", "1", "-update", "1", str(output),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0 or not output.is_file():
        raise SystemExit(f"生成 4x4 视频联系图失败：{completed.stderr.strip()}")


def build_key_step_sheets(ffmpeg: Path, frame_paths: list[Path], output_dir: Path) -> list[Path]:
    if not frame_paths:
        return []
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    for sheet_index, start in enumerate(range(0, len(frame_paths), 4), start=1):
        chunk = frame_paths[start:start + 4]
        while len(chunk) < 4:
            chunk.append(chunk[-1])
        output = output_dir / f"key-steps-{sheet_index:02d}-2x2.png"
        command = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-y"]
        for path in chunk:
            command.extend(["-i", str(path)])
        command.extend([
            "-filter_complex",
            "[0:v]scale=640:360[a];[1:v]scale=640:360[b];"
            "[2:v]scale=640:360[c];[3:v]scale=640:360[d];"
            "[a][b][c][d]xstack=inputs=4:layout=0_0|640_0|0_360|640_360:fill=white[out]",
            "-map", "[out]", "-frames:v", "1", "-update", "1", str(output),
        ])
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if completed.returncode != 0 or not output.is_file():
            raise SystemExit(f"生成 2x2 关键步骤图失败：{completed.stderr.strip()}")
        outputs.append(output)
    return outputs


def asr_mode_for_duration(duration: float) -> str:
    return "sentence" if duration <= 60 else "routed"


def step_for_time(steps: list[dict[str, Any]], second: float) -> dict[str, Any]:
    for step in steps:
        try:
            if float(step.get("start_seconds", 0)) <= second <= float(step.get("end_seconds", 0)):
                return step
        except (TypeError, ValueError):
            continue
    return {}


def compact_text(value: str, limit: int = 180) -> str:
    text = " ".join(value.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def render_sop(result: dict[str, Any]) -> str:
    vita = result["vita"]["structured"]
    has_conflicts = bool(result.get("conflicts"))
    title = "操作录屏生成的 SOP（待复核）" if has_conflicts else (vita.get("title") or "操作录屏生成的 SOP")
    lines = [
        f"# {title}",
        "",
        "> 本文由录屏画面、旁白转写和关键帧 OCR 联合生成。时间点为近似定位，执行前请人工复核。",
        "",
        "## 要完成什么",
        "",
        ("VITA 与其他证据存在冲突，请以下列全程截图和旁白为线索人工复核。" if has_conflicts else str(vita.get("goal") or "请结合下列步骤完成录屏中的操作。")),
        "",
        "## 操作步骤",
        "",
    ]
    for index, frame in enumerate(result["frames"], start=1):
        step = {} if has_conflicts else (frame.get("step") or {})
        action = step.get("action") or "查看该时间点的画面并确认操作"
        change = step.get("visible_change") or "未识别到明确的界面变化"
        lines.extend([
            f"### {index}. {action}",
            "",
            f"![步骤 {index}](frames/{frame['file']})",
            "",
            f"- 视频位置：约 {frame['second']:.2f} 秒",
            f"- 画面变化：{change}",
            f"- OCR 读到：{compact_text(frame.get('ocr_text') or '未识别到文字')}",
            f"- VITA 置信度：{step.get('confidence', '未提供')}",
            "",
        ])
    lines.extend([
        "## 成功标志",
        "",
        ("VITA 与其他证据冲突，原成功状态已撤回；请根据全程截图人工确认任务是否完成。" if has_conflicts else str(vita.get("success_state") or "录屏未提供明确成功标志，请人工补充。")),
        "",
        "## 旁白中的补充说明",
        "",
        result["asr"].get("text") or "ASR 未取得可用转写。",
        "",
        "## 需要人工确认",
        "",
    ])
    uncertain = list(vita.get("uncertain_items") or [])
    uncertain.extend(result.get("conflicts") or [])
    if uncertain:
        lines.extend(f"- {item}" for item in uncertain)
    else:
        lines.append("- VITA 未主动报告不确定项；仍需逐步回看关键截图。")
    lines.extend([
        "",
        "## 证据边界",
        "",
        "- OCR 只读取画面文字，不能单独证明某个按钮真的被点击。",
        "- ASR 反映旁白内容，可能与实际画面不一致。",
        "- VITA 负责步骤顺序和时间定位，低置信度内容不得改写成确定事实。",
    ])
    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="组合腾讯云 VITA、ASR、OCR，把操作录屏生成图文 SOP")
    parser.add_argument("--video-file", required=True)
    parser.add_argument("--video-url", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--skills-root", default=str(SKILLS_ROOT))
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--confirm-vita-cost", action="store_true")
    parser.add_argument("--max-frames", type=int, default=6)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.confirm_vita_cost:
        raise SystemExit("VITA 会调用外部 API；确认视频 URL、提示词和费用后，传入 --confirm-vita-cost")
    missing = [name for name in ("TENCENTCLOUD_SECRET_ID", "TENCENTCLOUD_SECRET_KEY", "VITA_API_KEY") if not os.getenv(name)]
    if missing:
        print(json.dumps({"status": "blocked", "missing_environment_variables": missing}, ensure_ascii=False, indent=2))
        return 2

    video = Path(args.video_file).expanduser().resolve()
    if not video.is_file():
        raise SystemExit(f"视频不存在：{video}")
    output_dir = Path(args.output_dir).expanduser().resolve()
    frames_dir = output_dir / "frames"
    evidence_dir = output_dir / "evidence"
    frames_dir.mkdir(parents=True, exist_ok=True)
    skills_root = Path(args.skills_root).expanduser().resolve()
    ffmpeg = find_binary("ffmpeg")
    ffprobe = find_binary("ffprobe")
    duration = media_duration(ffprobe, video)
    video_contact_sheet = evidence_dir / "video-contact-sheet-4x4.png"
    build_video_contact_sheet(ffmpeg, video, duration, video_contact_sheet)

    required_scripts = {
        "vita": skills_root / "tencentcloud-vita" / "scripts" / "main.py",
        "asr_inspect": skills_root / "tencentcloud-asr" / "scripts" / "inspect_audio.py",
        "asr": skills_root / "tencentcloud-asr" / "scripts" / "sentence_recognize.py",
        "asr_cli": skills_root / "tencentcloud-asr" / "scripts" / "cli_transcribe.py",
        "ocr": skills_root / "tencentcloud-ocr" / "scripts" / "main.py",
    }
    for script in required_scripts.values():
        if not script.is_file():
            raise SystemExit(f"找不到 Skill 脚本：{script}")

    runs: list[Run] = []
    vita_run = run_command("vita", [args.python, str(required_scripts["vita"]), "--video", args.video_url, "--prompt", VITA_PROMPT, "--temperature", "0.1"])
    runs.append(vita_run)
    vita_payload = first_mapping(vita_run)
    structured = parse_json_object(vita_payload.get("result"))
    if vita_run.returncode != 0 or not structured.get("steps"):
        for run in runs:
            (output_dir / f"{run.name}.json").write_text(json.dumps(safe_record(run), ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"status": "failed", "stage": "vita", "output_dir": str(output_dir)}, ensure_ascii=False, indent=2))
        return 1

    audio = output_dir / "narration.wav"
    extract_audio(ffmpeg, video, audio)
    audio_info = wav_info(audio)
    inspect_run = run_command("asr-inspect", [args.python, str(required_scripts["asr_inspect"]), str(audio)])
    asr_mode = asr_mode_for_duration(duration)
    if asr_mode == "sentence":
        asr_run = run_command("asr", [args.python, str(required_scripts["asr"]), str(audio), "--engine", "16k_zh"])
        asr_payload = first_mapping(asr_run)
        asr_text = asr_payload.get("result", "")
    else:
        asr_run = run_command("asr", [args.python, str(required_scripts["asr_cli"]), str(audio)])
        asr_text = asr_run.stdout.strip()
    runs.extend([inspect_run, asr_run])

    steps = [item for item in structured.get("steps", []) if isinstance(item, dict)]
    key_times = select_key_times(steps, duration, max(1, min(args.max_frames, 8)))
    frame_results: list[dict[str, Any]] = []
    for index, second in enumerate(key_times, start=1):
        filename = f"step-{index:02d}-{second:05.2f}s.png"
        frame_path = frames_dir / filename
        extract_frame(ffmpeg, video, second, frame_path)
        ocr_run = run_command(f"ocr-{index:02d}", [args.python, str(required_scripts["ocr"]), "--image-base64", str(frame_path)])
        runs.append(ocr_run)
        payload = first_mapping(ocr_run)
        frame_results.append({
            "file": filename,
            "second": second,
            "sha256": sha256(frame_path),
            "ocr_returncode": ocr_run.returncode,
            "ocr_text": payload.get("raw_text", ""),
            "step": step_for_time(steps, second),
        })

    key_step_sheets = build_key_step_sheets(
        ffmpeg,
        [frames_dir / str(frame["file"]) for frame in frame_results],
        evidence_dir,
    )

    for run in runs:
        (output_dir / f"{run.name}.json").write_text(json.dumps(safe_record(run), ensure_ascii=False, indent=2), encoding="utf-8")

    conflicts = detect_semantic_conflicts(structured, asr_text, frame_results, duration)
    if asr_run.returncode != 0:
        conflicts.append("ASR 调用失败，旁白补充说明不可用。")
    failed_ocr = [frame["file"] for frame in frame_results if frame["ocr_returncode"] != 0]
    if failed_ocr:
        conflicts.append("以下关键帧 OCR 失败：" + "、".join(failed_ocr))

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {"video": video.name, "size_bytes": video.stat().st_size, "sha256": sha256(video), "duration_seconds": round(duration, 3), "public_url": args.video_url},
        "summary": {
            "vita_success": vita_run.returncode == 0 and bool(structured),
            "asr_success": asr_run.returncode == 0 and bool(asr_text),
            "asr_mode": asr_mode,
            "ocr_successful_frames": sum(frame["ocr_returncode"] == 0 for frame in frame_results),
            "ocr_total_frames": len(frame_results),
            "total_api_seconds": round(sum(run.elapsed_seconds for run in runs if run.name == "vita" or run.name == "asr" or run.name.startswith("ocr-")), 3),
        },
        "vita": {"prompt": VITA_PROMPT, "raw_result": vita_payload.get("result"), "structured": structured, "usage": vita_payload.get("usage"), "elapsed_seconds": vita_run.elapsed_seconds},
        "asr": {"text": asr_text, "mode": asr_mode, "elapsed_seconds": asr_run.elapsed_seconds, "audio_info": audio_info, "inspect_returncode": inspect_run.returncode},
        "frames": frame_results,
        "evidence": {
            "video_contact_sheet": str(video_contact_sheet.relative_to(output_dir)).replace("\\", "/"),
            "key_step_sheets": [str(path.relative_to(output_dir)).replace("\\", "/") for path in key_step_sheets],
        },
        "conflicts": conflicts,
        "manual_review_required": True,
    }
    (output_dir / "experiment-results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "operation-sop.md").write_text(render_sop(result), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if result["summary"]["vita_success"] and result["summary"]["asr_success"] and result["summary"]["ocr_successful_frames"] == result["summary"]["ocr_total_frames"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
