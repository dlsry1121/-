#!/usr/bin/env python3
"""원고 v3 + 대조표 → timeline.csv

행 종류
  narr : 내레이션 한 줄. 음성은 일레븐랩스 블록(Nxx)의 line 번째 줄. 화면은 현재 cue 클립(무음).
  orig : 원음 구간. 화면과 소리 모두 cue 클립 그대로.
  title: 타이틀 카드(검은 화면 + 제목). 소리 없음.

사용: python3 pipeline/build_timeline.py
"""
import csv, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "임희정_원고_v3.md"
CUES = ROOT / "임희정_자료화면_대조표_v1.md"
OUT = ROOT / "pipeline" / "timeline.csv"
CUES_OUT = ROOT / "pipeline" / "cues.csv"

MONTAGE = [7, 21, 48, 65]   # 엔딩 회상: 태백 → 2019 올포유 우승 → 2022 한국여자오픈 → 2026 마지막 퍼트
DEFAULT_LEN = 12            # 끝 시간이 없는 cue의 기본 길이(초) — 검수에서 구간 확정

def mmss(s):
    m, x = s.split(":")
    return int(m) * 60 + int(x)

def parse_cues():
    """대조표 표 행 → {cue: (video_id, start_s, end_s, status)} (첫 번째 링크 기준)"""
    cues = {}
    for line in CUES.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*(\d+)\s*\|", line)
        if not m:
            continue
        n = int(m.group(1))
        cols = [c.strip() for c in line.strip().strip("|").split("|")]
        status = cols[-1]
        link = re.search(r"youtu\.be/([\w-]{11})(?:\?t=(\d+))?\)\s*([0-9:]+)?\s*[–-]?\s*([0-9:]+)?", line)
        if not link:
            cues[n] = (None, None, None, status)
            continue
        vid = link.group(1)
        if link.group(3) and link.group(4):
            s, e = mmss(link.group(3)), mmss(link.group(4))
        else:
            s = int(link.group(2) or 0)
            e = s + DEFAULT_LEN
            status += " (구간 미확정)"
        cues[n] = (vid, s, e, status)
    return cues

def main():
    cues = parse_cues()
    with CUES_OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["cue", "video_id", "start_s", "end_s", "status"])
        for n in sorted(cues):
            w.writerow([n, *cues[n]])

    text = SCRIPT.read_text(encoding="utf-8")
    body = "## #0." + text.split("## #0.", 1)[1]
    sections = re.split(r"\n(?=## #\d)", body)
    rows = []
    for bi, sec in enumerate(sections):
        lines = sec.strip().splitlines()
        chapter = lines[0].replace("## ", "").strip()
        cur_cue = None
        narr_idx = 0
        for raw in lines[1:]:
            t = raw.strip()
            if not t or t == "---":
                continue
            tag = re.search(r"`\[cue (\d+)[^\]]*\]`", t)
            if tag:
                cur_cue = int(tag.group(1))
            clean = re.sub(r"`\[cue[^`]*\]`", "", t).strip()
            if clean.startswith("**[타이틀]**"):
                rows.append(dict(kind="title", block=f"N{bi:02d}", line="", cue="", chapter=chapter,
                                 text=clean.replace("**[타이틀]**", "").strip()))
                continue
            if clean.startswith("**["):  # 원음
                label = re.match(r"\*\*\[([^\]]+)\]\*\*", clean).group(1)
                quote = re.sub(r"^\*\*\[[^\]]+\]\*\*\s*", "", clean)
                quote = re.findall(r"“([^”]+)”|\"([^\"]+)\"", quote)
                sub = " ".join(a or b for a, b in quote)
                rows.append(dict(kind="orig", block="", line="", cue=cur_cue or "", chapter=chapter,
                                 text=sub, label=label))
                continue
            if clean.startswith("**") and clean.endswith("**"):
                # 굵은 단독 줄(예: **사막여우.**) — 내레이션에서 제외됨. 화면 자막 강조용
                rows.append(dict(kind="card", block="", line="", cue=cur_cue or "", chapter=chapter,
                                 text=clean.strip("*")))
                continue
            clean = clean.replace("**", "")
            if clean:
                rows.append(dict(kind="narr", block=f"N{bi:02d}", line=narr_idx, cue=cur_cue or "",
                                 chapter=chapter, text=clean))
                narr_idx += 1

    # 1) 엔딩 몽타주(cue 70): 줄마다 앞에서 쓴 실제 장면을 차례로 배정
    montage = iter(MONTAGE)
    for r in rows:
        if r["kind"] == "narr" and str(r["cue"]) == "70":
            r["cue"] = next(montage, MONTAGE[-1])
            r["cue_src"] = "montage"
    # 2) cue가 없는 내레이션 줄: 같은 장(chapter)에서 바로 뒤에 나오는 cue를 화면으로 씀 (검수 대상 표시)
    for i, r in enumerate(rows):
        if r["kind"] == "narr" and r["cue"] == "":
            nxt = next((x["cue"] for x in rows[i + 1:] if x["chapter"] == r["chapter"] and x["cue"] != ""), "")
            r["cue"] = nxt
            r["cue_src"] = "lookahead" if nxt != "" else "none"

    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["order", "kind", "chapter", "block", "line", "cue", "cue_src", "text", "label"])
        w.writeheader()
        for i, r in enumerate(rows):
            w.writerow({"order": i, "label": "", "cue_src": r.get("cue_src", "tag"), **r})
    missing = sorted({r["cue"] for r in rows if r["cue"] != "" and cues.get(int(r["cue"]), (None,))[0] is None})
    print(f"timeline rows: {len(rows)}  -> {OUT}")
    print(f"cues: {len(cues)} -> {CUES_OUT}")
    if missing:
        print("영상 링크가 없는 cue(❌):", missing)

if __name__ == "__main__":
    sys.exit(main())
