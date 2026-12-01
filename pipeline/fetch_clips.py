#!/usr/bin/env python3
"""대조표 cue 구간만 내려받기 + 검수용 프레임 추출 (사용자 컴퓨터에서 실행)

  python3 pipeline/fetch_clips.py                     # 전체
  python3 pipeline/fetch_clips.py --cookies chrome    # YouTube가 막을 때
  python3 pipeline/fetch_clips.py --only 40,41

결과: work/clips/cueNN.mp4 (앞뒤 2초 여유 포함, 원본 해상도 최대 1080p)
      work/frames/cueNN/%03d.jpg (1초 간격) — 장면·로고 위치 확인용
      work/clips/fetch_log.csv
"""
import argparse, csv, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CUES = ROOT / "pipeline" / "cues.csv"
CLIPS = ROOT / "work" / "clips"
FRAMES = ROOT / "work" / "frames"
PAD = 2

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cookies", help="브라우저 이름 (chrome, edge, safari, firefox)")
    ap.add_argument("--only")
    a = ap.parse_args()
    only = {int(x) for x in a.only.split(",")} if a.only else None
    CLIPS.mkdir(parents=True, exist_ok=True)
    log = []
    for r in csv.DictReader(CUES.open(encoding="utf-8")):
        n = int(r["cue"])
        if only and n not in only:
            continue
        if not r["video_id"]:
            log.append((n, "", "없음", "대조표에 장면 없음(❌)")); continue
        s = max(0, int(r["start_s"]) - PAD)
        e = int(r["end_s"]) + PAD
        out = CLIPS / f"cue{n:02d}.mp4"
        if not out.exists():
            cmd = ["yt-dlp", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
                   "--download-sections", f"*{s}-{e}", "--force-keyframes-at-cuts",
                   "--merge-output-format", "mp4", "-o", str(out),
                   f"https://www.youtube.com/watch?v={r['video_id']}"]
            if a.cookies:
                cmd[1:1] = ["--cookies-from-browser", a.cookies]
            p = subprocess.run(cmd, capture_output=True, text=True)
            if p.returncode != 0 or not out.exists():
                err = (p.stderr.strip().splitlines() or ["?"])[-1]
                log.append((n, r["video_id"], "실패", err)); print("FAIL", n, err); continue
        fd = FRAMES / f"cue{n:02d}"
        fd.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(out), "-vf", "fps=1,scale=960:-2",
                        str(fd / "%03d.jpg")])
        log.append((n, r["video_id"], "확보", f"원본 {s}s~{e}s (앞뒤 {PAD}s 여유)"))
        print("OK", n)
    with (CLIPS / "fetch_log.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["cue", "video_id", "result", "note"]); w.writerows(log)

if __name__ == "__main__":
    sys.exit(main())
