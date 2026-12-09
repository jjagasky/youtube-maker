"""
모바일 & PC 겸용 유튜브 쇼츠(9:16) · 롱폼(16:9) 자동 영상 제작기 v4 (Pixabay 무료 영상 연동)
- 출력 포맷 선택: 📱 쇼츠(9:16 세로 1080×1920) / 🖥️ 롱폼(16:9 가로 1280×720·1920×1080)
- 길이 제한 없음: 대본(음성) 전체 길이가 그대로 영상 길이가 됩니다(180초 잘림 없음)
- 생성 결과의 실제 길이·해상도를 확인해 보여주고, 유튜브 쇼츠 자동 분류 여부를 경고
- Pixabay 무료 영상 API 연동: 장면마다 실제 배경 영상을 자동으로 받아 결합
- 한 장면(STEP) 안에서도 2~3컷 이상으로 잘라 화면이 자주 바뀝니다
- 음성은 문장 단위로 합성해 실제 오디오 길이에 영상 길이를 1:1로 맞춥니다
- API 키가 없거나 검색 결과가 없을 때는 다크 그라데이션 카드 배경으로 자동 대체
"""

import json

import streamlit as st

import video_engine as ve

st.set_page_config(page_title="유튜브 쇼츠·롱폼 자동 제작기 v4", page_icon="🎬", layout="centered")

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

# 4분 30초(270초) 롱폼 예시 — 실제 추정 길이 약 4분 3x초(음성 +4% 기준).
SAMPLE_LONGFORM_JSON = {
    "mode": "longform",
    "format": "longform_720p",
    "output_name": "rate_cut_longform.mp4",
    "channel_name": "슬기로운 경제생활",
    "title": "금리 인하가 시작되면\n월급·예금·주식은 어떻게 바뀔까",
    "voice": "ko-KR-HyunsuMultilingualNeural",
    "rate": "+4%",
    "pitch": "-6Hz",
    "sentence_gap": 0.2,
    "scenes": [
        {
            "keyword": "stock market chart",
            "keywords": ["stock market chart", "economy news"],
            "heading": "금리 인하, 왜 다들 기다릴까",
            "narration": "요즘 뉴스를 보면 금리 인하라는 말이 하루도 빠지지 않습니다. 그런데 금리가 내려간다는 게 내 통장과 월급, 그리고 주식 계좌에 어떤 순서로 영향을 주는지는 잘 설명해 주지 않아요. 오늘은 그 순서를 처음부터 하나씩 짚어 보려고 합니다. 어렵게 느껴지는 금리 이야기를 생활의 언어로 풀어 볼게요. 금리를 이해하면 세상이 조금 다르게 보입니다. 왜 예금 이자가 오르내리는지, 왜 대출 상환액이 달라지는지, 왜 어떤 주식이 먼저 움직이는지가 한 줄로 연결되거든요. 천천히 따라오시면 오늘부터 뉴스가 조금 더 잘 읽히실 거예요.",
            "subtitle": "금리 인하가 내 통장과 월급,\n주식 계좌에 닿는 순서",
        },
        {
            "keyword": "bank building",
            "keywords": ["bank building", "money coins"],
            "heading": "금리란 무엇인가",
            "narration": "금리는 돈을 빌리는 값, 그리고 돈을 맡기는 값입니다. 은행에 예금하면 이자를 받고, 대출을 받으면 이자를 냅니다. 이 값은 시장에서 아무렇게나 정해지지 않고, 중앙은행이 정한 기준금리를 중심으로 움직입니다. 기준금리가 오르면 돈을 빌리는 값이 비싸지고, 내리면 싸집니다. 그래서 금리 뉴스는 곧 돈의 값이 바뀐다는 신호인 셈입니다. 우리나라에서는 한국은행 금융통화위원회가 기준금리를 정하고, 시중은행의 예금과 대출 금리가 그 위에서 조금씩 조정됩니다. 금리를 볼 때는 오른다 내린다보다 왜 그렇게 됐는지에 주목하면 훨씬 이해가 빨라집니다.",
            "subtitle": "돈을 빌리는 값, 맡기는 값을\n한 줄로 움직이는 기준금리",
        },
        {
            "keyword": "piggy bank",
            "keywords": ["piggy bank", "savings money"],
            "heading": "예금·적금 이자의 방향",
            "narration": "금리가 내려가면 가장 먼저 체감하는 곳이 예금 통장입니다. 예금 금리가 낮아지면 같은 돈을 맡겨도 이자가 줄어들죠. 반대로 금리가 오르던 시기에는 예금만으로도 나름의 수익이 났습니다. 그래서 금리 인하기에는 사람들이 예금에서 조금씩 눈을 돌립니다. 채권이나 배당주처럼 다른 곳에서 이자를 대신 받으려는 움직임이 생기는 거예요. 다만 예금은 원금이 보장되는 대신 수익이 낮고, 다른 자산은 수익이 클 수 있는 만큼 위험도 함께 커집니다. 그래서 금리가 내릴 때일수록 내가 감당할 수 있는 위험이 어디까지인지 먼저 정해 두는 게 중요합니다.",
            "subtitle": "예금 이자는 줄고\n다른 곳으로 눈이 돌아갑니다",
        },
        {
            "keyword": "house loan",
            "keywords": ["house keys", "document contract"],
            "heading": "대출 이자와 월급의 관계",
            "narration": "금리는 대출에도 바로 영향을 줍니다. 주택담보대출이나 신용대출의 금리가 내려가면 매달 갚는 돈이 줄어듭니다. 반대로 오르면 같은 원금이라도 이자 부담이 커지죠. 그래서 금리 인하기는 대출이 있는 사람에게는 숨통이 트이는 시기입니다. 다만 변동금리 대출은 금리가 다시 오를 때 부담도 함께 커지니, 고정금리로 바꿀지 함께 따져 보셔야 합니다. 월급은 금리와 직접 연결되지 않아 보이지만, 회사가 돈을 빌리는 비용이 줄면 투자와 채용 여력이 조금씩 늘어납니다. 그래서 금리 방향은 몇 달 뒤의 고용과 임금에도 영향을 줍니다. 내 통장의 숫자만 보지 말고 회사의 자금 사정도 함께 보라는 이유가 여기에 있습니다.",
            "subtitle": "대출 이자는 줄고\n회사의 채용 여력은 늘어납니다",
        },
        {
            "keyword": "trading screen",
            "keywords": ["stock trading", "city skyline night"],
            "heading": "주식시장은 먼저 움직인다",
            "narration": "주식시장은 금리 변화에 가장 먼저 반응합니다. 금리가 내려가면 기업이 돈을 빌리는 비용이 줄고, 미래의 이익을 현재 가치로 환산할 때 쓰는 할인율도 낮아집니다. 그래서 성장주와 기술주가 먼저 움직입니다. 반대로 금리가 오르면 이런 종목들이 먼저 조정을 받죠. 다만 금리 인하가 경기 침체 때문에 이뤄지는 경우에는 이야기가 달라집니다. 좋은 신호로 시작된 인하인지, 나쁜 신호로 시작된 인하인지를 구분해야 하는 이유입니다. 시장이 금리만 보고 반응하지 않는 날에는 그 배경을 함께 확인해 보세요.",
            "subtitle": "좋은 인하인지 나쁜 인하인지\n배경부터 확인해야 합니다",
        },
        {
            "keyword": "personal finance",
            "keywords": ["calculator notebook", "coffee notebook"],
            "heading": "정리: 내 돈 관리 순서",
            "narration": "정리해 볼게요. 금리가 내려가면 예금 이자는 줄고, 대출 이자도 줄고, 주식시장은 먼저 반응합니다. 셋 중 내 생활에 가장 크게 닿는 것은 대출과 예금입니다. 그래서 금리 뉴스가 나오면 내 대출 금리와 예금 만기를 먼저 확인하시고, 그다음에 투자 계획을 조정하는 순서가 안전합니다. 금리는 하루아침에 바뀌지 않습니다. 몇 개월에 걸쳐 서서히 움직이니, 오늘 결정하지 않아도 되는 일은 천천히 판단하셔도 됩니다. 대신 방향이 정해졌을 때 바로 움직일 수 있도록 내 돈의 구조를 미리 정리해 두세요. 오늘 이야기가 통장을 한 번 들여다보는 계기가 되었으면 좋겠습니다.",
            "subtitle": "대출 금리와 예금 만기 먼저,\n그다음이 투자 계획입니다",
        },
    ],
}

st.title("유튜브 쇼츠 · 롱폼 자동 제작기 v4")
st.caption("Pixabay 무료 API 키를 입력하면 장면마다 실제 배경 영상이 깔립니다. "
           "쇼츠(9:16)와 롱폼(16:9)을 골라 만들 수 있고, 길이는 대본 분량 그대로 나옵니다.")

# ── 1) 영상 포맷 ────────────────────────────────────────────────────────
SHORTS_LABEL = "📱 쇼츠 (9:16 세로)"
LONGFORM_LABEL = "🖥️ 롱폼 (16:9 가로)"

format_choice = st.radio(
    "영상 포맷",
    [SHORTS_LABEL, LONGFORM_LABEL],
    index=0,
    horizontal=True,
    help="유튜브는 3분 이하의 세로(9:16) 영상을 업로드 경로와 상관없이 쇼츠로 분류합니다. "
         "일반 동영상으로 올리려면 롱폼(16:9)을 고르세요.",
)

if format_choice == LONGFORM_LABEL:
    res_label = st.selectbox(
        "롱폼 해상도",
        ["1280×720 (가볍고 빠름 · 권장)", "1920×1080 (고화질 · 렌더링 오래 걸림)"],
        index=0,
    )
    format_key = "longform_720p" if res_label.startswith("1280") else "longform_1080p"
else:
    format_key = "shorts"

fmt = ve.FORMATS[format_key]
st.caption(f"출력: **{fmt['width']}×{fmt['height']} · 30fps** · 길이 제한 없음 "
           f"(대본·음성 전체 길이가 그대로 영상 길이가 됩니다)")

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

# ── 2) 대본(JSON) ──────────────────────────────────────────────────────
if "script_json" not in st.session_state:
    st.session_state["script_json"] = json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2)

sample_a, sample_b = st.columns(2)
if sample_a.button("📱 쇼츠 예시 채우기", use_container_width=True):
    st.session_state["script_json"] = json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2)
    st.rerun()
if sample_b.button("🖥️ 롱폼 4분 30초 예시 채우기", use_container_width=True):
    st.session_state["script_json"] = json.dumps(SAMPLE_LONGFORM_JSON, ensure_ascii=False, indent=2)
    st.rerun()

json_input = st.text_area(
    "대본(JSON)을 붙여넣으세요 (keyword / keywords 항목으로 무료 영상을 자동 검색합니다)",
    height=340,
    key="script_json",
)

overrides = {"tone": tone, "format": format_key}
if preset is not None:
    overrides.update(
        {
            "voice": ve.VOICE_OPTIONS.get(voice_label),
            "rate_pct": rate_pct,
            "pitch_hz": pitch_hz,
        }
    )

# ── 3) 대본 분량 미리보기 ───────────────────────────────────────────────
parsed_cfg = None
try:
    parsed_cfg = json.loads(json_input)
except json.JSONDecodeError:
    parsed_cfg = None

if isinstance(parsed_cfg, dict) and parsed_cfg.get("scenes"):
    try:
        stats = ve.estimate_script(parsed_cfg, overrides)
    except Exception:
        stats = None
    if stats:
        m1, m2, m3 = st.columns(3)
        m1.metric("장면", f"{stats['scenes']}개")
        m2.metric("대본 분량", f"{stats['chars']:,}자")
        m3.metric("예상 길이", ve.format_seconds(stats["seconds"]))

        rate_now = int(overrides.get("rate_pct", 4))
        if format_key == "shorts":
            if ve.will_be_youtube_shorts(stats["seconds"], fmt["width"], fmt["height"]):
                st.warning(
                    "⚠️ 예상 길이가 3분 이하인 **세로(9:16)** 영상은 업로드 메뉴와 상관없이 "
                    "유튜브가 자동으로 **쇼츠**로 분류합니다. 일반 동영상으로 올리시려면 "
                    "**롱폼(16:9)** 을 고르시거나 대본을 늘려 **3분 5초 이상**으로 만드세요."
                )
            else:
                st.caption("3분을 넘는 세로 영상은 유튜브에 일반 동영상으로 올라갑니다.")
        else:
            need_chars = max(0, ve.chars_needed_for(270, rate_now) - stats["chars"])
            if stats["seconds"] < 240:
                st.info(
                    f"4분 30초(270초) 분량을 원하시면 대본을 약 **{need_chars:,}자** 더 늘리면 됩니다. "
                    f"(현재 약 {ve.format_seconds(stats['seconds'])})"
                )
            else:
                st.caption("가로(16:9) 영상은 길이와 상관없이 유튜브에 일반 동영상으로 올라갑니다.")

if st.button("영상 만들기", type="primary", use_container_width=True):
    if parsed_cfg is None:
        st.error("대본(JSON) 형식이 올바르지 않습니다. 쉼표·따옴표를 확인해 주세요.")
        st.stop()

    progress = st.progress(0.0, text="영상 생성 준비 중...")

    def report(frac, text):
        progress.progress(min(max(float(frac), 0.0), 1.0), text=text)

    meta: dict = {}
    try:
        mp4_data = ve.build_video_sync(
            parsed_cfg, pixabay_key, progress=report, overrides=overrides, meta=meta
        )
        st.video(mp4_data)

        st.success(
            f"완성! **{meta['width']}×{meta['height']} · {ve.format_seconds(meta['duration'])}** · "
            f"장면 {meta['scenes']}개 / 컷 {meta['cuts']}개 · 음성·영상 길이 일치"
        )
        if meta.get("youtube_shorts"):
            st.warning(
                "이 파일은 **3분 이하 + 세로(9:16)** 라서 유튜브에 올리면 **쇼츠**로 분류됩니다. "
                "일반 동영상으로 올리시려면 롱폼(16:9)으로 다시 만들거나 3분 5초 이상으로 늘려 주세요."
            )
        else:
            st.caption("가로(16:9) 영상이라 유튜브에 일반 동영상으로 올라갑니다.")

        st.download_button(
            label="MP4 파일 다운로드",
            data=mp4_data,
            file_name=parsed_cfg.get("output_name") or f"{format_key}_video.mp4",
            mime="video/mp4",
            use_container_width=True,
        )
    except Exception as e:
        st.error(f"오류가 발생했습니다: {e}")
