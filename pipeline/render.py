#!/usr/bin/env python3
"""타임라인 → 완성 영상 (1920x1080, 30fps, 한 줄 하단 자막)

입력
  pipeline/timeline.csv, pipeline/cues.csv          (build_timeline.py)
  work/clips/cueNN.mp4                               (fetch_clips.py, 앞뒤 2초 여유 포함)
  work/tts/Nxx.mp3 + Nxx.json                        (tts_elevenlabs.py)
  pipeline/crops.csv   (선택) cue,x,y,w,h,mode       mode: fill(기본) | blurfill
  pipeline/orig_subs.csv (선택) order,start,end,text 원음 구간 자막(실제 발화 기준, 구간 내 상대 초)
  pipeline/orig_cuts.csv (선택) order,in_s,out_s     원음 구간 확정(원본 영상 기준 초). 샷 결과·반응까지 포함

출력 (기존 버전은 절대 덮어쓰지 않음)
  output/vNNN/final.mp4, final.srt, segments/, timeline_used.csv, render_log.json
  output/HISTORY.md 에 한 줄 추가

  python3 pipeline/render.py [--note "변경 내용"] [--only-orders 0-20]
"""
import argparse, csv, json, math, re, shutil, subprocess, sys, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
P = ROOT / "pipeline"
WORK = ROOT / "work"
OUTROOT = ROOT / "output"
FONT_DIR = P / "fonts"
FONT_NAME = "Pretendard"
W, H, FPS = 1920, 1080, 30
PAD = 2.0            # fetch_clips.py 의 앞쪽 여유(초)
MAXGAP = 0.45        # 문장 사이 공백 최대치(초) — 이보다 긴 공백만 줄임
LEAD = 0.10          # 첫음절 앞 여유
TAIL = 0.30          # 끝음절 뒤 여유(숨)
DEFAULT_ZOOM = 1.18  # crops.csv 가 없을 때 중앙 확대 배율 (로고·자막을 밖으로)
MAX_SUB = 24         # 자막 한 줄 최대 글자 수
ORIG_MAX = 12.0      # orig_cuts.csv 로 확정하지 않은 원음 구간의 최대 길이(초)

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(" ".join(map(str, cmd))[:300] + "\n" + p.stderr[-1500:])
    return p

def probe_dur(f):
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)]).stdout)

def probe_wh(f):
    o = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
             "-of", "csv=p=0", str(f)]).stdout.strip().split(",")
    return int(o[0]), int(o[1])

def has_audio(f):
    return bool(run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                     "-of", "csv=p=0", str(f)]).stdout.strip())

# ---------- 자막 ----------
def split_phrases(text, n=MAX_SUB):
    """한 줄 자막용 구절 분할: 쉼표·마침표 우선, 그다음 띄어쓰기. 각 조각 ≤ n자(가능한 한)."""
    text = text.strip()
    if len(text) <= n:
        return [text]
    parts = [p for p in re.split(r"(?<=[,.?!…])\s+", text) if p]
    out = []
    for p in parts:
        while len(p) > n:
            cut = p.rfind(" ", 0, n + 1)
            if cut <= 0:
                cut = n
            out.append(p[:cut].strip()); p = p[cut:].strip()
        if p:
            out.append(p)
    # 너무 짧은 조각은 앞과 합침
    merged = []
    for p in out:
        if merged and len(merged[-1]) + 1 + len(p) <= n and (len(p) < 6 or len(merged[-1]) < 6):
            merged[-1] += " " + p
        else:
            merged.append(p)
    return merged

def ass_time(t):
    t = max(0, t); h = int(t // 3600); m = int(t % 3600 // 60); s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def write_ass(path, events, big=None):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{FONT_NAME},54,&H00FFFFFF,&H00FFFFFF,&H33000000,&H00000000,-1,0,0,0,100,100,0,0,3,14,0,2,80,80,64,1
Style: Big,{FONT_NAME},120,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,4,0,1,0,6,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [head]
    for s, e, t in events:
        lines.append(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Sub,,0,0,0,,{t}\n")
    if big:
        s, e, t = big
        lines.append(f"Dialogue: 1,{ass_time(s)},{ass_time(e)},Big,,0,0,0,,{{\\fad(250,250)}}{t}\n")
    path.write_text("".join(lines), encoding="utf-8")

# ---------- 내레이션 정렬 ----------
def load_align(block):
    js = json.loads((WORK / "tts" / f"{block}.json").read_text(encoding="utf-8"))
    text = js["text"]; chars = js["characters"]
    if "".join(chars) != text:
        # 일레븐랩스 정렬 문자열을 기준으로 씀
        text = "".join(chars)
    lines, spans, pos = text.split("\n"), [], 0
    for ln in lines:
        a = pos + (len(ln) - len(ln.lstrip()))
        b = pos + len(ln.rstrip()) - 1
        spans.append((a, b, ln.strip()))
        pos += len(ln) + 1
    return js, spans

def narr_cut(js, spans, i):
    """i번째 줄의 오디오 잘라낼 구간(초)과, 구간 안에서 글자별 상대 시간 함수"""
    st, en = js["start"], js["end"]
    a, b, _ = spans[i]
    s0, e0 = st[a], en[b]
    prev_end = en[spans[i - 1][1]] if i > 0 else 0.0
    next_start = st[spans[i + 1][0]] if i + 1 < len(spans) else e0 + 2.0
    cut_s = max(s0 - LEAD, (prev_end + s0) / 2 if i > 0 else 0.0)
    gap_after = next_start - e0
    cut_e = e0 + min(TAIL, max(0.05, gap_after / 2)) if gap_after < MAXGAP * 2 else e0 + min(MAXGAP, TAIL + 0.15)
    return cut_s, cut_e, (lambda k: st[k] - cut_s), (lambda k: en[k] - cut_s)

def narr_events(text, js, span, cut_s, dur):
    """구절 단위 자막: 각 구절의 첫 글자 시작~마지막 글자 끝(실제 음성 기준)"""
    a, b, line = span
    full = "".join(js["characters"])
    phrases, ev, cursor = split_phrases(line), [], a
    for k, ph in enumerate(phrases):
        idx = full.find(ph.split(" ")[0], cursor)
        if idx < 0 or idx > b:
            idx = cursor
        end_idx = min(b, idx + len(ph) - 1)
        s = js["start"][idx] - cut_s
        e = js["end"][end_idx] - cut_s
        ev.append([max(0, s), min(dur, e), ph])
        cursor = end_idx + 1
    # 구절 사이 깜빡임 방지: 다음 구절 시작까지 이어 붙임(0.25초 이내 공백)
    for k in range(len(ev) - 1):
        if ev[k + 1][0] - ev[k][1] < 0.25:
            ev[k][1] = ev[k + 1][0]
    return ev

# ---------- 화면 ----------
def load_crops():
    f = P / "crops.csv"
    if not f.exists():
        return {}
    return {int(r["cue"]): r for r in csv.DictReader(f.open(encoding="utf-8"))}

def video_filter(cue, clip, crops):
    iw, ih = probe_wh(clip)
    c = crops.get(cue)
    if c and c.get("w"):
        x, y, w, h = (int(float(c[k])) for k in ("x", "y", "w", "h"))
    else:
        w, h = int(iw / DEFAULT_ZOOM), int(ih / DEFAULT_ZOOM)
        x, y = (iw - w) // 2, (ih - h) // 2
    mode = (c or {}).get("mode", "fill") or "fill"
    if mode == "blurfill":
        # 배경도 크롭 영역에서 만든다 → 로고·방송 자막의 흐린 흔적도 남지 않음
        return (f"[0:v]crop={w}:{h}:{x}:{y},split[bg][fg];"
                f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:2,eq=brightness=-0.08[b];"
                f"[fg]scale=-2:{H}[f];"
                f"[b][f]overlay=(W-w)/2:0,fps={FPS},format=yuv420p,setsar=1")
    return (f"[0:v]crop={w}:{h}:{x}:{y},scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},fps={FPS},format=yuv420p,setsar=1")

ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", "-r", str(FPS),
       "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]

def subs_filter(ass):
    p = str(ass).replace("\\", "/").replace(":", "\\:")
    fd = str(FONT_DIR).replace("\\", "/").replace(":", "\\:")
    return f"subtitles='{p}':fontsdir='{fd}'"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--note", default="")
    ap.add_argument("--only-orders", help="예: 0-20 (부분 렌더 검수용)")
    ap.add_argument("--ambience", type=float, default=0.0, help="내레이션 아래 원본 현장음 볼륨(0=무음)")
    a = ap.parse_args()

    tl = list(csv.DictReader((P / "timeline.csv").open(encoding="utf-8")))
    cues = {int(r["cue"]): r for r in csv.DictReader((P / "cues.csv").open(encoding="utf-8"))}
    crops = load_crops()
    osubs = {}
    if (P / "orig_subs.csv").exists():
        for r in csv.DictReader((P / "orig_subs.csv").open(encoding="utf-8")):
            osubs.setdefault(int(r["order"]), []).append((float(r["start"]), float(r["end"]), r["text"]))
    ocuts = {}
    if (P / "orig_cuts.csv").exists():
        for r in csv.DictReader((P / "orig_cuts.csv").open(encoding="utf-8")):
            ocuts[int(r["order"])] = (float(r["in_s"]), float(r["out_s"]))
    if a.only_orders:
        lo, hi = map(int, a.only_orders.split("-"))
        tl = [r for r in tl if lo <= int(r["order"]) <= hi]

    OUTROOT.mkdir(exist_ok=True)
    nver = 1 + max([int(p.name[1:]) for p in OUTROOT.glob("v[0-9][0-9][0-9]")] or [0])
    out = OUTROOT / f"v{nver:03d}"
    seg_dir = out / "segments"; seg_dir.mkdir(parents=True)
    tmp = out / "tmp"; tmp.mkdir()

    aligns, cursor, log, segs, srt, t_acc = {}, {}, [], [], [], 0.0
    for r in tl:
        o = int(r["order"]); kind = r["kind"]
        cue = int(r["cue"]) if r["cue"] not in ("", None) else None
        seg = seg_dir / f"{o:03d}_{kind}.mp4"
        ass = tmp / f"{o:03d}.ass"
        entry = {"order": o, "kind": kind, "cue": cue, "text": r["text"], "warn": []}
        clip = WORK / "clips" / f"cue{cue:02d}.mp4" if cue is not None else None
        if kind in ("narr", "orig", "card") and (clip is None or not clip.exists()):
            entry["warn"].append("클립 없음 → 건너뜀"); log.append(entry); continue

        if kind == "title":
            dur = 3.0
            write_ass(ass, [], big=(0.2, dur - 0.2, r["text"]))
            run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={FPS}:d={dur}",
                 "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo", "-t", str(dur),
                 "-vf", subs_filter(ass), *ENC, str(seg)])
            events = []

        elif kind == "narr":
            blk = r["block"]
            if blk not in aligns:
                aligns[blk] = load_align(blk)
            js, spans = aligns[blk]
            li = int(r["line"])
            if li >= len(spans):
                entry["warn"].append("내레이션 줄 번호 불일치"); log.append(entry); continue
            cut_s, cut_e, _, _ = narr_cut(js, spans, li)
            dur = cut_e - cut_s
            events = narr_events(r["text"], js, spans[li], cut_s, dur)
            if spans[li][2] != r["text"].strip():
                entry["warn"].append(f"음성 문장과 원고 다름: '{spans[li][2]}'")
            wav = tmp / f"{o:03d}.wav"
            run(["ffmpeg", "-y", "-ss", f"{cut_s:.3f}", "-t", f"{dur:.3f}", "-i", str(WORK / "tts" / f"{blk}.mp3"),
                 "-af", "afade=t=in:d=0.02,afade=t=out:st=%.3f:d=0.04" % max(0, dur - 0.04), str(wav)])
            clen = probe_dur(clip) - PAD
            cs = cursor.get(cue, PAD)
            if cs + dur > PAD + clen:
                cs = PAD; entry["warn"].append("클립보다 문장이 길어 처음부터 재사용")
            cursor[cue] = cs + dur
            write_ass(ass, events)
            vf = video_filter(cue, clip, crops) + f",{subs_filter(ass)}[v]"
            if a.ambience > 0 and has_audio(clip):
                af = f"[0:a]volume={a.ambience}[amb];[1:a][amb]amix=inputs=2:duration=first:normalize=0[a]"
            else:
                af = "[1:a]anull[a]"
            run(["ffmpeg", "-y", "-ss", f"{cs:.3f}", "-t", f"{dur:.3f}", "-i", str(clip), "-i", str(wav),
                 "-filter_complex", vf + ";" + af, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.3f}", *ENC, str(seg)])

        elif kind in ("orig", "card"):
            c = cues[cue]
            s_rel = PAD
            dur = float(c["end_s"]) - float(c["start_s"])
            if kind == "orig":
                if o in ocuts:   # 실제 발화·샷 결과 기준으로 확정한 구간 (원본 영상 초)
                    s_rel = PAD + ocuts[o][0] - float(c["start_s"])
                    dur = ocuts[o][1] - ocuts[o][0]
                elif dur > ORIG_MAX:
                    dur = ORIG_MAX
                    entry["warn"].append(f"원음 구간 미확정 → {ORIG_MAX:.0f}초로 제한 (orig_cuts.csv 필요)")
            if kind == "card":
                dur = 2.2
                s_rel = cursor.get(cue, PAD)
            dur = min(dur, probe_dur(clip) - s_rel)
            events = []
            if kind == "orig":
                if o in osubs:
                    events = [[s, min(e, dur), t] for s, e, t in osubs[o]]
                elif r["text"]:
                    events = [[0.15, dur - 0.1, ph] for ph in split_phrases(r["text"])][:1]
                    entry["warn"].append("원음 자막 타이밍 미검증 (orig_subs.csv 필요)")
                else:
                    entry["warn"].append("원음 자막 텍스트 없음 (전사 필요)")
            write_ass(ass, events, big=(0.1, dur - 0.1, r["text"]) if kind == "card" else None)
            vf = video_filter(cue, clip, crops) + f",{subs_filter(ass)}[v]"
            if has_audio(clip) and kind == "orig":
                af = "[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:d=0.05,afade=t=out:st=%.3f:d=0.15[a]" % max(0, dur - 0.15)
                maps = ["-filter_complex", vf + ";" + af, "-map", "[v]", "-map", "[a]"]
                inputs = ["-ss", f"{s_rel:.3f}", "-t", f"{dur:.3f}", "-i", str(clip)]
            else:
                maps = ["-filter_complex", vf, "-map", "[v]", "-map", "1:a"]
                inputs = ["-ss", f"{s_rel:.3f}", "-t", f"{dur:.3f}", "-i", str(clip),
                          "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            run(["ffmpeg", "-y", *inputs, *maps, "-t", f"{dur:.3f}", *ENC, str(seg)])
        else:
            continue

        real = probe_dur(seg)
        for s, e, t in events:
            srt.append((t_acc + s, t_acc + e, t))
        entry.update(start=round(t_acc, 3), dur=round(real, 3))
        t_acc += real
        segs.append(seg); log.append(entry)

    lst = tmp / "concat.txt"
    lst.write_text("".join(f"file '{s.resolve().as_posix()}'\n" for s in segs), encoding="utf-8")
    final = out / "final.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart", str(final)])

    def st(t):
        ms = int(round(t * 1000)); return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}"
    (out / "final.srt").write_text("".join(f"{i+1}\n{st(s)} --> {st(e)}\n{t}\n\n" for i, (s, e, t) in enumerate(srt)),
                                   encoding="utf-8")
    shutil.copy(P / "timeline.csv", out / "timeline_used.csv")
    if (P / "crops.csv").exists():
        shutil.copy(P / "crops.csv", out / "crops_used.csv")
    info = {"version": out.name, "created": datetime.datetime.now().isoformat(timespec="seconds"),
            "note": a.note, "duration_s": round(probe_dur(final), 2), "resolution": "x".join(map(str, probe_wh(final))),
            "segments": log}
    (out / "render_log.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    shutil.rmtree(tmp)
    warns = [e for e in log if e["warn"]]
    with (OUTROOT / "HISTORY.md").open("a", encoding="utf-8") as f:
        f.write(f"- {out.name} | {info['created']} | {info['duration_s']}s | {info['resolution']} | 경고 {len(warns)}건 | {a.note}\n")
    print(f"{final}  {info['duration_s']}s  {info['resolution']}  경고 {len(warns)}건")
    for e in warns:
        print(f"  [{e['order']:03d} cue{e['cue']}] " + " / ".join(e["warn"]))

if __name__ == "__main__":
    sys.exit(main())
