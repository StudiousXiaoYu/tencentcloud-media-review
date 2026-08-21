#!/usr/bin/env python3
"""Rebuild a safe SOP from a saved run without calling VITA or ASR again."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import screen_to_sop as core


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="复用已保存的 VITA/ASR 结果，全程抽帧并重新 OCR")
    parser.add_argument("--results", required=True)
    parser.add_argument("--video-file", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--skills-root", default=str(core.SKILLS_ROOT))
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--max-frames", type=int, default=6)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    missing = [name for name in ("TENCENTCLOUD_SECRET_ID", "TENCENTCLOUD_SECRET_KEY") if not os.getenv(name)]
    if missing:
        print(json.dumps({"status": "blocked", "missing_environment_variables": missing}, ensure_ascii=False, indent=2))
        return 2

    source_path = Path(args.results).expanduser().resolve()
    video = Path(args.video_file).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    frames_dir = output_dir / "frames"
    evidence_dir = output_dir / "evidence"
    frames_dir.mkdir(parents=True, exist_ok=True)
    source = json.loads(source_path.read_text(encoding="utf-8-sig"))

    structured = source.get("vita", {}).get("structured") or {}
    asr_text = source.get("asr", {}).get("text") or ""
    duration = float(source.get("input", {}).get("duration_seconds") or 0)
    if duration <= 0:
        raise SystemExit("保存结果中缺少有效视频时长")

    skills_root = Path(args.skills_root).expanduser().resolve()
    ocr_script = skills_root / "tencentcloud-ocr" / "scripts" / "main.py"
    if not ocr_script.is_file():
        raise SystemExit(f"找不到 OCR Skill 脚本：{ocr_script}")

    ffmpeg = core.find_binary("ffmpeg")
    video_contact_sheet = evidence_dir / "video-contact-sheet-4x4.png"
    core.build_video_contact_sheet(ffmpeg, video, duration, video_contact_sheet)
    steps = [item for item in structured.get("steps", []) if isinstance(item, dict)]
    key_times = core.select_key_times(steps, duration, max(1, min(args.max_frames, 8)))
    runs: list[core.Run] = []
    frames: list[dict[str, object]] = []
    for index, second in enumerate(key_times, start=1):
        filename = f"step-{index:02d}-{second:05.2f}s.png"
        frame_path = frames_dir / filename
        core.extract_frame(ffmpeg, video, second, frame_path)
        run = core.run_command(f"ocr-{index:02d}", [args.python, str(ocr_script), "--image-base64", str(frame_path)])
        runs.append(run)
        payload = core.first_mapping(run)
        frames.append({
            "file": filename,
            "second": second,
            "sha256": core.sha256(frame_path),
            "ocr_returncode": run.returncode,
            "ocr_text": payload.get("raw_text", ""),
            "step": core.step_for_time(steps, second),
        })

    key_step_sheets = core.build_key_step_sheets(
        ffmpeg,
        [frames_dir / str(frame["file"]) for frame in frames],
        evidence_dir,
    )

    conflicts = core.detect_semantic_conflicts(structured, asr_text, frames, duration)
    failed = [str(frame["file"]) for frame in frames if frame["ocr_returncode"] != 0]
    if failed:
        conflicts.append("以下关键帧 OCR 失败：" + "、".join(failed))
    if conflicts:
        for frame in frames:
            frame["step"] = {}

    for run in runs:
        (output_dir / f"{run.name}.json").write_text(
            json.dumps(core.safe_record(run), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "recovered_from": source_path.name,
        "input": source.get("input", {}),
        "summary": {
            "vita_reused": bool(structured),
            "asr_reused": bool(asr_text),
            "ocr_successful_frames": sum(frame["ocr_returncode"] == 0 for frame in frames),
            "ocr_total_frames": len(frames),
            "recovery_ocr_seconds": round(sum(run.elapsed_seconds for run in runs), 3),
            "publish_ready": not conflicts and not failed,
        },
        "vita": source.get("vita", {}),
        "asr": source.get("asr", {}),
        "frames": frames,
        "evidence": {
            "video_contact_sheet": str(video_contact_sheet.relative_to(output_dir)).replace("\\", "/"),
            "key_step_sheets": [str(path.relative_to(output_dir)).replace("\\", "/") for path in key_step_sheets],
        },
        "conflicts": conflicts,
        "manual_review_required": True,
    }
    (output_dir / "recovered-results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "operation-sop-safe.md").write_text(core.render_sop(result), encoding="utf-8")
    print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
