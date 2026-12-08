"""
모바일 & PC 겸용 유튜브 쇼츠(9:16) · 롱폼(16:9) 자동 영상 제작기 v3 (Pixabay 무료 영상 연동)
- Pixabay 무료 영상 API 연동: 장면마다 실제 배경 영상을 자동으로 받아 결합
- 한 장면(STEP) 안에서도 2~3컷 이상으로 잘라 약 3~5초마다 화면이 바뀝니다
- 음성은 문장 단위로 합성해 실제 오디오 길이에 영상 길이를 1:1로 맞춥니다
- API 키가 없거나 검색 결과가 없을 때는 다크 그라데이션 카드 배경으로 자동 대체
"""

import json

import streamlit as st

import video_engine as ve

st.set_page_config(page_title="유튜브 쇼츠·롱폼 자동 제작기 v3", page_icon="🎬", layout="centered")

SAMPLE_JSON = {
    "mode": "shorts",
    "output_name": "brain_doorway_video.mp4",
    "channel_name": "1분 뇌과학 연구소",
    "title": "방에 들어가자마자\n까먹는 진짜 이유",
    "voice": "ko-KR-HyunsuMultilingualNeural",
    "rate": "+4%",
    "pitch": "-6Hz",
    "sentence_gap": 0.2,
    "cut_max": 4.5,
    "scenes": [
        {
            "keyword": "door open",
            "keywords": ["door open", "walking hallway"],
            "heading": "현관문만 지나면 까먹는 이유",
            "narration": "방금까지 손에 뭘 가지러 왔는지, 문만 열고 들어가면 머릿속이 하얘진 적 있으시죠?",
            "subtitle": "문만 열고 들어가면\n머릿속이 하얘지는 이유!",
        },
        {
            "keyword": "brain network",
            "keywords": ["brain network", "science laboratory"],
            "heading": "뇌의 문지방 효과",
            "narration": "심리학에서는 이걸 문지방 효과라고 부릅니다. 우리 뇌는 문을 통과할 때마다 새로운 공간이 시작됐다고 판단해요.",
            "subtitle": "뇌는 문을 통과할 때마다\n새 공간이 시작됐다고 판단합니다.",
        },
        {
            "keyword": "desk work",
            "keywords": ["desk work", "office window"],
            "heading": "기억 파일 자동 정리",
            "narration": "그래서 방금 전 방에서 만든 기억을 서랍에 넣고 리셋 버튼을 눌러버리는 겁니다.",
            "subtitle": "이전 방의 기억을 서랍에 넣고\n리셋 버튼을 눌러버리는 것!",
        },
        {
            "keyword": "thinking idea",
            "keywords": ["thinking idea", "sunlight window"],
            "heading": "1초 해결 꿀팁",
            "narration": "기억이 안 날 땐 방금 있던 방으로 한 걸음만 다시 돌아가 보세요. 뇌가 아까 서랍을 금방 다시 열어줍니다.",
            "subtitle": "방금 있던 방으로\n한 걸음만 다시 돌아가 보세요!",
        },
    ],
}

st.title("유튜브 쇼츠 · 롱폼 자동 제작기 v3")
st.caption("Pixabay 무료 API 키를 입력하면 장면마다 실제 배경 영상이 3~5초 간격으로 바뀌며 깔립니다.")

pixabay_key = st.text_input(
    "Pixabay 무료 API 키 (선택 사항 — 비워두면 깔끔한 카드 배경으로 제작)",
    type="password",
    help="pixabay.com/api/docs/ 에서 로그인하면 바로 보이는 API 키를 붙여넣으세요.",
)

with st.expander("🎙️ 음성 톤 설정 (기본: 차분한 중저음)", expanded=False):
    tone = st.selectbox("톤 프리셋", list(ve.TONE_PRESETS.keys()), index=0)
    preset = ve.TONE_PRESETS.get(tone)
    default_voice = preset["voice"] if preset else ve.DEFAULT_VOICE
    default_rate = preset["rate"] if preset else 4
    default_pitch = preset["pitch"] if preset else -6

    voice_label = st.selectbox(
        "음성",
        list(ve.VOICE_OPTIONS.keys()),
        index=list(ve.VOICE_OPTIONS.values()).index(default_voice)
        if default_voice in ve.VOICE_OPTIONS.values()
        else 0,
        key=f"voice_{tone}",
    )
    rate_pct = st.slider("말 속도 (%)", min_value=-10, max_value=20, value=int(default_rate), step=1,
                         key=f"rate_{tone}")
    pitch_hz = st.slider("피치 (Hz · 낮을수록 중저음)", min_value=-15, max_value=6,
                         value=int(default_pitch), step=1, key=f"pitch_{tone}")
    st.caption("프리셋을 고른 뒤 슬라이더로 중저음·속도를 더 다듬을 수 있습니다. "
               "'JSON 설정 그대로'를 고르면 아래 대본 안의 voice/rate/pitch 값이 쓰입니다.")

json_input = st.text_area(
    "대본(JSON)을 붙여넣으세요 (keyword / keywords 항목으로 무료 영상을 자동 검색합니다)",
    value=json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2),
    height=340,
)

if st.button("무료 영상 결합 MP4 만들기", type="primary", use_container_width=True):
    try:
        cfg = json.loads(json_input)
    except json.JSONDecodeError as e:
        st.error(f"대본(JSON) 형식이 올바르지 않습니다: {e}")
        st.stop()

    progress = st.progress(0.0, text="영상 생성 준비 중...")

    def report(frac, text):
        progress.progress(min(max(float(frac), 0.0), 1.0), text=text)

    overrides = {"tone": tone}
    if preset is not None:
        overrides.update(
            {
                "voice": ve.VOICE_OPTIONS.get(voice_label),
                "rate_pct": rate_pct,
                "pitch_hz": pitch_hz,
            }
        )
    try:
        mp4_data = ve.build_video_sync(cfg, pixabay_key, progress=report, overrides=overrides)
        st.video(mp4_data)
        st.success("완성! 오디오와 영상 길이가 정확히 일치합니다.")
        st.download_button(
            label="MP4 파일 다운로드",
            data=mp4_data,
            file_name=cfg.get("output_name", "youtube_video.mp4"),
            mime="video/mp4",
            use_container_width=True,
        )
    except Exception as e:
        st.error(f"오류가 발생했습니다: {e}")
