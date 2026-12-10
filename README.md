# youtube-maker — 유튜브 쇼츠·롱폼 자동 제작기

Streamlit 웹앱 하나로 **9:16 쇼츠**와 **16:9 롱폼** 영상을 대본(JSON)만 넣어 만듭니다.
Pixabay 무료 영상 API 키를 넣으면 장면마다 실제 배경 영상이 깔리고, 키가 없으면 다크 카드 배경으로 만듭니다.

## 영상 포맷

| 포맷 | 해상도 · fps | 컷 호흡 | 유튜브 분류 |
|---|---|---|---|
| 📱 쇼츠 (기본) | 1080×1920 · 30fps | 2.2~4.5초 | 3분 이하이면 **쇼츠**로 분류 |
| 🖥️ 롱폼 720p (기본) | 1280×720 · 30fps | 3.5~7.0초 | 길이와 무관하게 일반 동영상 |
| 🖥️ 롱폼 1080p | 1920×1080 · 30fps | 3.5~7.0초 | 길이와 무관하게 일반 동영상 |

## 길이에 대해 (중요)

- **코드에 180초(3분) 하드 리밋은 없습니다.** 영상 길이는 각 장면의 TTS 음성을 실제로 합성해 잰 길이의 합과 1:1로 같습니다. (첫 커밋부터 전체 이력 확인)
- 그래서 "4분 30초짜리로 만들었는데 3분으로 올라갔다"는 현상은 이 앱의 출력 파일이 아니라 **유튜브의 분류 규칙** 때문입니다.
  유튜브는 업로드 메뉴와 상관없이 **3분 이하 + 세로(9:16)·정사각(1:1) 영상을 쇼츠로 돌립니다.** (실제로 180.01초 세로 영상이 `/shorts/`로 올라간 사례 있음)
  → 일반 동영상으로 올리려면 **롱폼(16:9)** 을 쓰거나 세로라면 **3분 5초 이상**으로 만드세요.
- 합성 직후 ffmpeg로 결과 파일의 길이·해상도를 실측해서, 음성 길이와 다르면(잘림·느려짐) 완성본을 내보내지 않고 오류로 알립니다.
- 앱에서 생성 전에 대본 글자 수와 예상 길이를 보여주고, 쇼츠로 분류될 길이면 경고합니다.
  한국어 기준 대략 **1,800~1,900자 ≈ 4분 30초**(rate +4%). 4분 30초 예시 대본이 앱 안에 들어 있습니다.

## 대본(JSON) 형식

```json
{
  "mode": "longform",
  "format": "longform_720p",
  "channel_name": "슬기로운 경제생활",
  "title": "제목 (\\n으로 줄바꿈)",
  "voice": "ko-KR-HyunsuMultilingualNeural",
  "rate": "+4%",
  "pitch": "-6Hz",
  "scenes": [
    {"keyword": "stock market chart", "keywords": ["stock market chart"],
     "heading": "장면 제목", "narration": "읽을 문장입니다. 문장 단위로 끊어 합성합니다.",
     "subtitle": "화면 자막\n둘째 줄"}
  ]
}
```

- `format`: `shorts` / `longform_720p` / `longform_1080p` (앱 상단 선택이 우선)
- 예전 JSON의 `"mode": "longform"`(+`"resolution": "1080p"`)도 그대로 동작합니다.
- `cut_min` / `cut_max` / `sentence_gap` / `fps`(24·25·30 등 24000과 나누어떨어지는 값) 를 JSON에서 직접 지정할 수 있습니다.

## 백그라운드 생성 · 화면 이탈 대응 (v5)

- **영상 만들기**를 누르면 작업 ID(`20261210-163102-a1b2c3`)를 발급하고 `threading.Thread`로 생성을 돌립니다. 화면은 잠기지 않아서 생성 중에도 대본을 고치거나 다른 작업을 볼 수 있습니다.
- 작업 폴더: `/tmp/ytm_jobs/<job_id>/` (환경변수 `YTM_JOBS_DIR`로 변경 가능)
  - `job.json` — 상태(`queued`/`running`/`done`/`error`), 진행률(0~1), 진행 문구, 제목, 길이·해상도·쇼츠/롱폼 구분, 경고, 출력 파일 경로
  - `video.mp4` — 완성 파일(대본의 `output_name`)
- 시작하자마자 URL에 `?job=<job_id>`가 붙고 `st.session_state["active_job_id"]`에도 기억합니다. **폰에서 다른 앱을 보고 돌아오거나, 새로고침하거나, 링크를 다시 열어도** 진행률·미리보기(`st.video`)·다운로드 버튼이 그대로 나옵니다.
- 실행 중에는 `st.fragment(run_every=1.5)`로 진행률이 자동 갱신되고, "🔄 상태 확인" 버튼으로 직접 새로고침할 수도 있습니다. 끝나는 순간 자동 갱신을 멈추고 완성 패널로 바뀝니다.
- 최근 작업 최대 5건을 목록으로 보여주고, "보기"를 누르면 그 작업의 결과로 이동합니다.
- **정리 정책**: 2시간이 지난 완료 작업과 최근 5건을 넘는 완료 작업의 폴더를 지워 `/tmp`가 넘치지 않게 합니다. 실행 중인 작업은 지우지 않습니다. 서버가 재시작되어 스레드가 사라진 작업은 화면에서 "작업이 중단되었습니다"로 표시합니다.

## 실행 · 배포

```bash
pip install -r requirements.txt
streamlit run youtube_app.py
```

Streamlit Community Cloud에는 그대로 올리면 됩니다(`packages.txt`의 `fonts-nanum` 필요).

## 테스트

```bash
python3 tests/test_video_timing.py    # 타이밍 계산
python3 tests/test_options.py         # 음성 톤·옵션
python3 tests/test_formats.py         # 포맷·길이 제한 없음·쇼츠 판정·오버레이 크기
python3 tests/test_jobs.py            # 백그라운드 작업 저장소: 진행률·새로고침 복구·정리 정책
python3 tests/test_app_background.py  # Streamlit 화면: 작업 생성→진행률→완성 복구·?job= 링크
python3 tests/test_e2e_render.py      # 실제 ffmpeg E2E: 9:16 30초 + 16:9 4분40초(잘림 없음) + 1080p
```

세부 원리는 각 파일 상단 주석 참고: `video_timing.py`(프레임/샘플 격자 계산), `video_engine.py`(TTS·컷·렌더·합성·검증).
