#!/usr/bin/env python3
"""일레븐랩스 내레이션 생성 (음성 + 글자별 타임코드)

  export ELEVENLABS_API_KEY=...      (키는 환경변수로만. 파일·채팅에 남기지 않음)
  python3 pipeline/tts_elevenlabs.py --list-voices
  python3 pipeline/tts_elevenlabs.py --voice <voice_id>

결과: work/tts/Nxx.mp3, work/tts/Nxx.json (characters / start / end 초 단위)
이미 있는 블록은 건너뜀(--force 로 다시 생성).
"""
import argparse, base64, json, os, re, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "임희정_내레이션_일레븐랩스용_v3.md"
OUT = ROOT / "work" / "tts"
API = "https://api.elevenlabs.io"

def blocks():
    text = SRC.read_text(encoding="utf-8")
    for m in re.finditer(r"## (N\d\d)[^\n]*\n\n```\n(.*?)\n```", text, re.S):
        yield m.group(1), m.group(2)

def call(path, body=None):
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        sys.exit("ELEVENLABS_API_KEY 환경변수가 없습니다.")
    req = urllib.request.Request(API + path, method="POST" if body else "GET",
                                 headers={"xi-api-key": key, "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice")
    ap.add_argument("--model", default="eleven_multilingual_v2")
    ap.add_argument("--list-voices", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only", help="예: N03")
    a = ap.parse_args()
    if a.list_voices:
        for v in call("/v1/voices")["voices"]:
            print(v["voice_id"], "|", v["name"], "|", v.get("labels", {}))
        return
    if not a.voice:
        sys.exit("--voice 가 필요합니다 (--list-voices 로 확인).")
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in blocks():
        if a.only and name != a.only:
            continue
        mp3, js = OUT / f"{name}.mp3", OUT / f"{name}.json"
        if mp3.exists() and js.exists() and not a.force:
            print("skip", name); continue
        print("TTS", name, len(text), "chars")
        res = call(f"/v1/text-to-speech/{a.voice}/with-timestamps?output_format=mp3_44100_192",
                   {"text": text, "model_id": a.model,
                    "voice_settings": {"stability": 0.5, "similarity_boost": 0.8, "style": 0.0, "use_speaker_boost": True}})
        mp3.write_bytes(base64.b64decode(res["audio_base64"]))
        al = res.get("alignment") or res.get("normalized_alignment")
        json.dump({"text": text, "characters": al["characters"],
                   "start": al["character_start_times_seconds"], "end": al["character_end_times_seconds"]},
                  js.open("w", encoding="utf-8"), ensure_ascii=False)
    print("done ->", OUT)

if __name__ == "__main__":
    main()
