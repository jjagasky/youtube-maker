"""
모바일 & PC 겸용 유튜브 쇼츠(9:16) · 롱폼(16:9) 제작 웹앱 (Streamlit Cloud 배포용)
"""

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import streamlit as st
from PIL import Image, ImageDraw, ImageFont

st.set_page_config(page_title="유튜브 쇼츠·롱폼 자동 제작기", page_icon="🎬", layout="centered")

SAMPLE_JSON = {
    "mode": "shorts",
    "output_name": "my_video.mp4",
    "channel_name": "1분 뇌과학 연구소",
    "title": "방에 들어가자마자\n까먹는 진짜 이유",
    "voice": "ko-KR-InJoonNeural",
    "rate": "+8%",
    "scenes": [
        {
            "heading": "현관문만 지나면 까먹는 이유",
            "narration": "방금까지 손에 뭘 가지러 왔는지, 문만 열고 들어가면 머릿속이 하얘진 적 있으시죠?",
            "subtitle": "문만 열고 들어가면\n머릿속이 하얘지는 이유!",
        },
        {
            "heading": "뇌의 문지방 효과",
            "narration": "심리학에서는 이걸 문지방 효과라고 부릅니다. 우리 뇌는 문을 통과할 때마다 새로운 공간이 시작됐다고 판단해요.",
            "subtitle": "뇌는 문을 통과할 때마다\n새 공간이 시작됐다고 판단합니다.",
        },
        {
            "heading": "기억 파일 자동 정리",
            "narration": "그래서 방금 전 방에서 만든 기억을 서랍에 넣고 리셋 버튼을 눌러버리는 겁니다.",
            "subtitle": "이전 방의 기억을 서랍에 넣고\n리셋 버튼을 눌러버리는 것!",
        },
        {
            "heading": "1초 해결 꿀팁",
            "narration": "기억이 안 날 땐 방금 있던 방으로 한 걸음만 다시 돌아가 보세요. 뇌가 아까 서랍을 금방 다시 열어줍니다.",
            "subtitle": "방금 있던 방으로\n한 걸음만 다시 돌아가 보세요!",
        },
    ],
}


def get_font(bold: bool = False, size: int = 48):
    candidates = (
        [
            "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "C:/Windows/Fonts/malgunbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "C:/Windows/Fonts/malgun.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int):
    lines = []
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        current = ""
        for w in words:
            test = (current + " " + w).strip()
            bbox = draw.textbbox((0, 0), test, font=font)
            if bbox[2] - bbox[0] <= max_width:
                current = test
            else:
                if current:
                    lines.append(current)
                current = w
        if current:
            lines.append(current)
    return lines


def render_slide_image(mode, channel_name, title, heading, subtitle, scene_idx, total_scenes, save_path):
    W, H = (1080, 1920) if mode == "shorts" else (1920, 1080)
    img = Image.new("RGB", (W, H), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    for y in range(H):
        ratio = y / H
        r = int(15 + (24 - 15) * ratio)
        g = int(23 + (42 - 23) * ratio)
        b = int(42 + (72 - 42) * ratio)
        draw.line([(0, y), (W, y)], fill=(r, g, b))

    f_badge = get_font(bold=True, size=34 if mode == "shorts" else 30)
    f_title = get_font(bold=True, size=66 if mode == "shorts" else 56)
    f_head = get_font(bold=True, size=46 if mode == "shorts" else 44)
    f_sub = get_font(bold=True, size=52 if mode == "shorts" else 42)
    f_page = get_font(bold=False, size=30)

    if mode == "shorts":
        draw.rounded_rectangle([80, 140, 540, 210], radius=35, fill=(16, 185, 129))
        draw.text((310, 175), channel_name, font=f_badge, fill=(255, 255, 255), anchor="mm")

        y_cursor = 270
        for line in title.split("\n"):
            draw.text((80, y_cursor), line, font=f_title, fill=(255, 255, 255))
            y_cursor += 86

        card_top, card_bot = 620, 1280
        draw.rounded_rectangle([70, card_top, W - 70, card_bot], radius=32, fill=(30, 41, 59), outline=(51, 65, 85), width=3)
        draw.text((W // 2, card_top + 90), f"STEP {scene_idx + 1} / {total_scenes}", font=f_badge, fill=(52, 211, 153), anchor="mm")

        head_lines = wrap_text(draw, heading, f_head, W - 220)
        hy = card_top + 200
        for hl in head_lines:
            draw.text((W // 2, hy), hl, font=f_head, fill=(248, 250, 252), anchor="mm")
            hy += 66

        sub_lines = wrap_text(draw, subtitle, f_sub, W - 180)
        sy = 840
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71), anchor="mm")
            sy += 74
    else:
        draw.rounded_rectangle([80, 60, 500, 120], radius=30, fill=(16, 185, 129))
        draw.text((290, 90), channel_name, font=f_badge, fill=(255, 255, 255), anchor="mm")
        draw.text((W - 90, 90), f"{scene_idx + 1} / {total_scenes}", font=f_page, fill=(148, 163, 184), anchor="rm")

        draw.rounded_rectangle([80, 170, W - 80, 760], radius=28, fill=(30, 41, 59), outline=(51, 65, 85), width=3)
        draw.text((130, 230), title.replace("\n", " "), font=f_badge, fill=(52, 211, 153))

        head_lines = wrap_text(draw, heading, f_title, W - 280)
        hy = 340
        for hl in head_lines:
            draw.text((130, hy), hl, font=f_title, fill=(255, 255, 255))
            hy += 82

        draw.rounded_rectangle([80, 810, W - 80, 1000], radius=24, fill=(15, 23, 42), outline=(71, 85, 105), width=2)
        sub_lines = wrap_text(draw, subtitle, f_sub, W - 240)
        sy = 865 if len(sub_lines) > 1 else 905
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71), anchor="mm")
            sy += 62

    img.save(save_path)


async def generate_tts(text: str, voice: str, rate: str, out_mp3: str):
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate)
    await communicate.save(out_mp3)


async def build_mp4_bytes(cfg: dict) -> bytes:
    mode = cfg.get("mode", "shorts")
    channel_name = cfg.get("channel_name", "내 유튜브 채널")
    title = cfg.get("title", "제목")
    voice = cfg.get("voice", "ko-KR-InJoonNeural")
    rate = cfg.get("rate", "+8%")
    scenes = cfg.get("scenes", [])
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    with tempfile.TemporaryDirectory() as tmpdir:
        clip_paths = []
        total = len(scenes)
        progress = st.progress(0, text="영상 생성 준비 중...")
        for idx, sc in enumerate(scenes):
            progress.progress(idx / max(total, 1), text=f"장면 {idx + 1}/{total} 음성·자막 합성 중...")
            img_path = os.path.join(tmpdir, f"slide_{idx}.png")
            mp3_path = os.path.join(tmpdir, f"audio_{idx}.mp3")
            clip_path = os.path.join(tmpdir, f"clip_{idx}.mp4")

            render_slide_image(
                mode=mode,
                channel_name=channel_name,
                title=title,
                heading=sc.get("heading", ""),
                subtitle=sc.get("subtitle", sc.get("narration", "")),
                scene_idx=idx,
                total_scenes=total,
                save_path=img_path,
            )
            await generate_tts(sc["narration"], voice, rate, mp3_path)

            subprocess.run(
                [
                    ffmpeg_exe, "-y", "-loop", "1", "-i", img_path, "-i", mp3_path,
                    "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac", "-b:a", "192k",
                    "-pix_fmt", "yuv420p", "-shortest", clip_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            clip_paths.append(clip_path)

        progress.progress(0.95, text="최종 MP4 파일 합치는 중...")
        list_txt = os.path.join(tmpdir, "concat.txt")
        with open(list_txt, "w", encoding="utf-8") as f:
            for cp in clip_paths:
                f.write(f"file '{Path(cp).as_posix()}'\n")

        final_out = os.path.join(tmpdir, "final.mp4")
        subprocess.run(
            [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", final_out],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        progress.progress(1.0, text="완성되었습니다!")
        with open(final_out, "rb") as f:
            return f.read()


st.title("유튜브 쇼츠 · 롱폼 자동 제작기")
st.caption("폰이나 PC에서 대본만 입력하면 AI 음성 + 자막 MP4를 바로 내려받을 수 있습니다.")

tab1, tab2 = st.tabs(["JSON 한 번에 붙여넣기 (추천)", "직접 입력하기"])

with tab1:
    json_input = st.text_area(
        "윤비서가 만들어준 대본(JSON)을 그대로 붙여넣으세요",
        value=json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2),
        height=320,
    )
    if st.button("MP4 영상 만들기", type="primary", use_container_width=True, key="btn_json"):
        try:
            cfg = json.loads(json_input)
            mp4_data = asyncio.run(build_mp4_bytes(cfg))
            st.video(mp4_data)
            st.download_button(
                label="MP4 파일 다운로드",
                data=mp4_data,
                file_name=cfg.get("output_name", "youtube_video.mp4"),
                mime="video/mp4",
                use_container_width=True,
            )
        except Exception as e:
            st.error(f"오류가 발생했습니다: {e}")

with tab2:
    col1, col2 = st.columns(2)
    with col1:
        mode = st.selectbox("영상 비율", ["shorts", "longform"], format_func=lambda x: "쇼츠 (9:16 세로)" if x == "shorts" else "롱폼 (16:9 가로)")
        channel = st.selectbox("채널명", ["1분 뇌과학 연구소", "슬기로운경제생활"])
    with col2:
        voice = st.selectbox("AI 목소리", ["ko-KR-InJoonNeural", "ko-KR-SunHiNeural"], format_func=lambda x: "남성 차분톤 (인준)" if "InJoon" in x else "여성 또렷톤 (선희)")
        rate = st.selectbox("말하기 속도", ["+0%", "+8%", "+15%"], index=1)

    title_txt = st.text_input("영상 제목 (줄바꿈은 \\n 입력)", value="방에 들어가자마자\\n까먹는 진짜 이유").replace("\\n", "\n")
    raw_lines = st.text_area(
        "장면별 대사를 한 줄씩 입력하세요 (한 줄 = 한 장면)",
        value="방금까지 손에 뭘 가지러 왔는지 문만 열면 까먹은 적 있으시죠?\n심리학에서는 이걸 문지방 효과라고 부릅니다.\n뇌가 문을 통과할 때마다 새 공간이 시작됐다고 판단하기 때문이에요.\n기억이 안 날 땐 방금 있던 방으로 한 걸음만 돌아가 보세요.",
        height=160,
    )
    if st.button("간편 모드로 MP4 만들기", type="primary", use_container_width=True, key="btn_simple"):
        lines = [ln.strip() for ln in raw_lines.splitlines() if ln.strip()]
        cfg = {
            "mode": mode,
            "output_name": f"{mode}_video.mp4",
            "channel_name": channel,
            "title": title_txt,
            "voice": voice,
            "rate": rate,
            "scenes": [{"heading": f"포인트 {i+1}", "narration": ln, "subtitle": ln} for i, ln in enumerate(lines)],
        }
        try:
            mp4_data = asyncio.run(build_mp4_bytes(cfg))
            st.video(mp4_data)
            st.download_button(
                label="MP4 파일 다운로드",
                data=mp4_data,
                file_name=cfg["output_name"],
                mime="video/mp4",
                use_container_width=True,
            )
        except Exception as e:
            st.error(f"오류가 발생했습니다: {e}")
