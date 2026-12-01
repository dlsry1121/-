# 영상 제작 파이프라인 (사용자 컴퓨터에서 실행)

필요: Python 3.9+, ffmpeg, yt-dlp. 외부 Python 패키지는 쓰지 않습니다.

| 순서 | 명령 | 결과 |
|---|---|---|
| 1 | `python3 pipeline/build_timeline.py` | `pipeline/timeline.csv`(156행), `pipeline/cues.csv` — 원고 v3 + 대조표에서 생성 |
| 2 | `python3 pipeline/fetch_clips.py --cookies chrome` | `work/clips/cueNN.mp4`(대조표 구간 ±2초), `work/frames/cueNN/*.jpg`(1초 간격), `work/clips/fetch_log.csv` |
| 3 | 프레임을 보고 `pipeline/crops.csv` 작성 | 컷마다 `cue,x,y,w,h,mode` (클립 픽셀 기준. mode=`fill` 또는 `blurfill`) |
| 4 | 원음 구간 확정 `pipeline/orig_cuts.csv` | `order,in_s,out_s` (원본 영상 초). 샷 결과·반응까지 포함 |
| 5 | 원음 자막 `pipeline/orig_subs.csv` | `order,start,end,text` (구간 안 상대 초, 실제 발화를 듣고 기입) |
| 6 | `export ELEVENLABS_API_KEY=...` 후 `python3 pipeline/tts_elevenlabs.py --list-voices` → `--voice <id>` | `work/tts/Nxx.mp3` + `Nxx.json`(글자별 타임코드) |
| 7 | `python3 pipeline/render.py --note "변경 내용"` | `output/vNNN/final.mp4`, `final.srt`, `render_log.json`, `segments/` — 이전 버전은 보존, `output/HISTORY.md`에 기록 |
| 8 | `python3 pipeline/review.py output/vNNN` | `review/report.md`(싱크·말끝 잘림 검사), `review/frames/`, `review/review_cut.mp4`(약 1분) |

## 규칙이 코드에 들어간 부분
- 화면: 1920×1080, 30fps. 크롭 영역 기준으로 확대해 로고·스코어 박스·방송 자막을 밖으로 뺌. `blurfill`은 같은 크롭 영역을 흐리게 깔아 좌우를 채움(로고 흔적 없음). 출처·정보 박스는 넣지 않음.
- 자막: 한 줄(줄바꿈 금지), 하단, 흰 글자 + 검정 받침, 24자 이내 구절 단위. 시간은 일레븐랩스 글자별 타임코드(실제 음성)에서 가져옴.
- 음성: 문장 사이 공백만 최대 0.45초로 줄임. 첫음절 앞 0.10초, 끝음절 뒤 0.30초(숨) 유지. 속도 변경·무음 삽입 없음.
- 원음: `orig_cuts.csv`로 확정하지 않은 구간은 12초로 제한하고 경고. 자막이 `orig_subs.csv`에 없으면 경고.
- 장면이 없는 내레이션 줄(`cue_src=lookahead`)은 같은 장의 다음 실제 장면을 쓰고 timeline에 표시 → 검수 대상.

## 시험 결과 (가짜 소스, 클라우드)
실제 클립·음성 없이 가짜 영상(가짜 로고·스코어 박스·방송 자막 포함)과 가짜 내레이션으로 1~8단계를 끝까지 돌렸습니다.
- 크롭 후 가짜 로고·스코어 박스·방송 자막이 화면에서 사라짐을 프레임으로 확인
- 자동 검수: 내레이션 자막 205개 싱크 어긋남 0, 말끝 잘림 0
- 버전 보존(v001~v004)과 HISTORY 기록 확인
실제 영상·음성으로는 아직 돌려 보지 않았습니다.
