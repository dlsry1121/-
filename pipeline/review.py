#!/usr/bin/env python3
"""렌더 결과 검수

  python3 pipeline/review.py output/v003

검사
  1) 자막-음성 싱크: 내레이션 자막 시작 시각과 실제 음성 시작(무음 감지) 비교 → 0.15초 넘게 어긋나면 경고
  2) 말끝 잘림: 내레이션 조각 마지막 40ms의 음량이 큰 경우 경고
  3) 검수 프레임: 도입부, 각 장 첫 컷, 숫자·이름이 나오는 줄, 엔딩 → review/frames/*.jpg (자막이 찍힌 화면)
  4) 1분 안팎의 검수본: review/review_cut.mp4 (도입·장 전환·숫자 컷·엔딩을 이어 붙임)
결과: review/report.md
"""
import json, re, subprocess, sys
from pathlib import Path

def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)

def speech_onsets(f):
    """silencedetect 로 '소리 시작' 시각 목록"""
    err = run(["ffmpeg", "-i", str(f), "-af", "silencedetect=n=-35dB:d=0.12", "-f", "null", "-"]).stderr
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    return [0.0] + ends

def tail_level(f, dur):
    err = run(["ffmpeg", "-ss", f"{max(0, dur - 0.04):.3f}", "-i", str(f), "-af", "volumedetect", "-f", "null", "-"]).stderr
    m = re.search(r"max_volume: ([-\d.]+) dB", err)
    return float(m.group(1)) if m else -99

def main():
    v = Path(sys.argv[1])
    info = json.loads((v / "render_log.json").read_text(encoding="utf-8"))
    final = v / "final.mp4"
    rv = v / "review"; (rv / "frames").mkdir(parents=True, exist_ok=True)
    segs = [s for s in info["segments"] if "start" in s]
    rep = [f"# 검수 리포트 {info['version']}", "",
           f"- 길이 {info['duration_s']}초, 해상도 {info['resolution']}", ""]

    # 1) 싱크
    srt = (v / "final.srt").read_text(encoding="utf-8")
    subs = []
    for blk in srt.strip().split("\n\n"):
        ln = blk.splitlines()
        if len(ln) >= 3:
            a, b = ln[1].split(" --> ")
            ts = lambda x: sum(float(p) * m for p, m in zip(x.replace(",", ".").split(":"), (3600, 60, 1)))
            subs.append((ts(a), ts(b), " ".join(ln[2:])))
    onsets = speech_onsets(final)
    narr_ranges = [(s["start"], s["start"] + s["dur"]) for s in segs if s["kind"] == "narr"]
    bad = []
    for s, e, t in subs:
        if not any(a <= s < b for a, b in narr_ranges):
            continue
        near = min(onsets, key=lambda x: abs(x - s))
        if abs(near - s) > 0.15 and not any(0 <= s - o <= 0.15 for o in onsets):
            # 구절이 문장 중간에서 시작하면 무음 경계가 없을 수 있음 → 문장 첫 구절만 엄격히 봄
            seg = next(x for x in segs if x["start"] <= s < x["start"] + x["dur"])
            if abs(s - seg["start"]) < 0.5:
                bad.append(f"- {s:7.2f}s 자막 '{t}' / 가장 가까운 음성 시작 {near:.2f}s (차이 {near - s:+.2f}s)")
    rep += ["## 자막-음성 싱크", f"검사한 내레이션 자막 {len(subs)}개, 어긋남 {len(bad)}개", *bad, ""]

    # 2) 말끝 잘림
    cut = []
    for s in segs:
        if s["kind"] != "narr":
            continue
        segf = v / "segments" / f"{s['order']:03d}_narr.mp4"
        lvl = tail_level(segf, s["dur"])
        if lvl > -30:
            cut.append(f"- [{s['order']:03d}] '{s['text'][:30]}' 끝 음량 {lvl} dB → 말끝 잘림 의심")
    rep += ["## 말끝 잘림 의심", f"{len(cut)}개", *cut, ""]

    # 3) 검수 프레임
    pick, seen = [], set()
    if segs:
        pick += segs[:3] + segs[-3:]
    for s in segs:
        ch = s.get("chapter")
    chapters = {}
    tl = {int(r.split(",")[0]): r for r in (v / "timeline_used.csv").read_text(encoding="utf-8").splitlines()[1:] if r[:1].isdigit()}
    for s in segs:
        row = tl.get(s["order"], "")
        chap = row.split(",")[2] if row else ""
        if chap and chap not in chapters:
            chapters[chap] = s; pick.append(s)
        if re.search(r"\d", s["text"]) and s["kind"] == "narr" and len([p for p in pick if p["kind"] == "narr"]) < 40:
            pick.append(s)
    pick = [p for p in pick if not (p["order"] in seen or seen.add(p["order"]))]
    pick.sort(key=lambda s: s["start"])
    rep += ["## 검수 프레임 (자막이 찍힌 화면)", ""]
    for s in pick:
        t = s["start"] + min(1.0, s["dur"] / 2)
        jpg = rv / "frames" / f"{s['order']:03d}_{t:07.2f}s.jpg"
        run(["ffmpeg", "-y", "-ss", f"{t:.2f}", "-i", str(final), "-frames:v", "1", "-vf", "scale=960:-2", str(jpg)])
        rep.append(f"- {jpg.name} — [{s['kind']} cue{s['cue']}] {s['text'][:40]}")
    rep.append("")

    # 4) 1분 검수본
    order = []
    total = 0
    for s in pick:
        if total > 62:
            break
        d = min(s["dur"], 6.0)
        order.append((s, d)); total += d
    lst = rv / "cut.txt"
    parts = []
    for i, (s, d) in enumerate(order):
        p = rv / f"part{i:02d}.mp4"
        run(["ffmpeg", "-y", "-ss", f"{s['start']:.3f}", "-t", f"{d:.3f}", "-i", str(final), "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(p)])
        parts.append(p)
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(rv / "review_cut.mp4")])
    for p in parts:
        p.unlink()
    lst.unlink()
    rep += ["## 1분 검수본", f"review/review_cut.mp4 ({total:.1f}초, {len(order)}컷)", ""]
    warns = [s for s in info["segments"] if s.get("warn")]
    rep += ["## 렌더 경고", *[f"- [{s['order']:03d} cue{s['cue']}] " + " / ".join(s["warn"]) for s in warns]]
    (rv / "report.md").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep[:12]))
    print("...", rv / "report.md")

if __name__ == "__main__":
    main()
