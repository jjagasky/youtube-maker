"""
모바일 & PC 겸용 유튜브 쇼츠(9:16) · 롱폼(16:9) 자동 영상 제작기 v2
- Pexels 무료 영상 API 연동: 장면별 영어 키워드("keyword")로 무료 고화질 배경 영상을 자동 검색·결합
- Pexels API 키가 없거나 검색 결과가 없을 때는 깔끔한 다크 그라데이션 카드 배경으로 자동 대체
"""

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFont

st.set_page_config(page_title="유튜브 쇼츠·롱폼 자동 제작기 v2", page_icon="🎬", layout="centered")

SAMPLE_JSON = {
    "mode": "shorts",
    "output_name": "brain_doorway_pexels.mp4",
    "channel_name": "1분 뇌과학 연구소",
    "title": "방에 들어가자마자\n까먹는 진짜 이유",
    "voice": "ko-KR-InJoonNeural",
    "rate": "+8%",
    "scenes": [
        {
            "keyword": "person opening door",
            "heading": "현관문만 지나면 까먹는 이유",
            "narration": "방금까지 손에 뭘 가지러 왔는지, 문만 열고 들어가면 머릿속이 하얘진 적 있으시죠?",
            "subtitle": "문만 열고 들어가면\n머릿속이 하얘지는 이유!",
        },
        {
            "keyword": "brain network technology",
            "heading": "뇌의 문지방 효과",
            "narration": "심리학에서는 이걸 문지방 효과라고 부릅니다. 우리 뇌는 문을 통과할 때마다 새로운 공간이 시작됐다고 판단해요.",
            "subtitle": "뇌는 문을 통과할 때마다\n새 공간이 시작됐다고 판단합니다.",
        },
        {
            "keyword": "organizing files desk",
            "heading": "기억 파일 자동 정리",
            "narration": "그래서 방금 전 방에서 만든 기억을 서랍에 넣고 리셋 버튼을 눌러버리는 겁니다.",
            "subtitle": "이전 방의 기억을 서랍에 넣고\n리셋 버튼을 눌러버리는 것!",
        },
        {
            "keyword": "person thinking lightbulb",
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


def render_overlay_png(mode, channel_name, title, heading, subtitle, scene_idx, total_scenes, save_path, transparent=False):
    W, H = (1080, 1920) if mode == "shorts" else (1920, 1080)
    if transparent:
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # 영상 위 가독성을 위한 반투명 어두운 상하단 그라데이션 박스
        if mode == "shorts":
            draw.rectangle([0, 0, W, 520], fill=(10, 15, 30, 165))
            draw.rectangle([0, 1180, W, H], fill=(10, 15, 30, 185))
        else:
            draw.rectangle([0, 0, W, 240], fill=(10, 15, 30, 160))
            draw.rectangle([0, 760, W, H], fill=(10, 15, 30, 185))
    else:
        img = Image.new("RGB", (W, H), (15, 23, 42))
        draw = ImageDraw.Draw(img)
        for y in range(H):
            ratio = y / H
            r = int(15 + (24 - 15) * ratio)
            g = int(23 + (42 - 23) * ratio)
            b = int(42 + (72 - 42) * ratio)
            draw.line([(0, y), (W, y)], fill=(r, g, b))

    f_badge = get_font(bold=True, size=34 if mode == "shorts" else 30)
    f_title = get_font(bold=True, size=62 if mode == "shorts" else 50)
    f_head = get_font(bold=True, size=44 if mode == "shorts" else 40)
    f_sub = get_font(bold=True, size=52 if mode == "shorts" else 44)

    if mode == "shorts":
        draw.rounded_rectangle([80, 120, 540, 190], radius=35, fill=(16, 185, 129, 255))
        draw.text((310, 155), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")

        y_cursor = 230
        for line in title.split("\n"):
            draw.text((80, y_cursor), line, font=f_title, fill=(255, 255, 255, 255))
            y_cursor += 80

        if not transparent:
            draw.rounded_rectangle([70, 620, W - 70, 1120], radius=32, fill=(30, 41, 59), outline=(51, 65, 85), width=3)

        # 소제목 + 자막
        draw.text((W // 2, 1250), f"STEP {scene_idx + 1} · {heading}", font=f_head, fill=(52, 211, 153, 255), anchor="mm")
        sub_lines = wrap_text(draw, subtitle, f_sub, W - 160)
        sy = 1360
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
            sy += 74
    else:
        draw.rounded_rectangle([80, 50, 500, 110], radius=30, fill=(16, 185, 129, 255))
        draw.text((290, 80), channel_name, font=f_badge, fill=(255, 255, 255, 255), anchor="mm")
        draw.text((80, 140), title.replace("\n", " "), font=f_title, fill=(255, 255, 255, 255))

        draw.text((W // 2, 815), heading, font=f_head, fill=(52, 211, 153, 255), anchor="mm")
        sub_lines = wrap_text(draw, subtitle, f_sub, W - 220)
        sy = 895 if len(sub_lines) > 1 else 925
        for sl in sub_lines:
            draw.text((W // 2, sy), sl, font=f_sub, fill=(253, 224, 71, 255), anchor="mm")
            sy += 60

    img.save(save_path)


def fetch_pexels_video(keyword: str, api_key: str, mode: str, out_mp4: str) -> bool:
    if not api_key or not keyword:
        return False
    orientation = "portrait" if mode == "shorts" else "landscape"
    headers = {"Authorization": api_key.strip()}
    params = {"query": keyword, "orientation": orientation, "per_page": 3, "size": "medium"}
    try:
        resp = requests.get("https://api.pexels.com/videos/search", headers=headers, params=params, timeout=12)
        if resp.status_code != 200:
            return False
        videos = resp.json().get("videos", [])
        if not videos:
            return False
        files = videos[0].get("video_files", [])
        # 적당한 HD 화질 선택
        chosen = None
        for vf in files:
            if vf.get("file_type") == "video/mp4" and vf.get("width", 0) >= 720:
                chosen = vf.get("link")
                break
        if not chosen and files:
            chosen = files[0].get("link")
        if not chosen:
            return False
        v_resp = requests.get(chosen, timeout=25)
        if v_resp.status_code == 200:
            with open(out_mp4, "wb") as f:
                f.write(v_resp.content)
            return True
    except Exception:
        return False
    return False


async def generate_tts(text: str, voice: str, rate: str, out_mp3: str):
    communicate = edge_tts.Communicate(text, voice=voice, rate=rate)
    await communicate.save(out_mp3)


async def build_mp4_bytes(cfg: dict, pexels_key: str) -> bytes:
    mode = cfg.get("mode", "shorts")
    channel_name = cfg.get("channel_name", "내 유튜브 채널")
    title = cfg.get("title", "제목")
    voice = cfg.get("voice", "ko-KR-InJoonNeural")
    rate = cfg.get("rate", "+8%")
    scenes = cfg.get("scenes", [])
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    W, H = (1080, 1920) if mode == "shorts" else (1920, 1080)

    with tempfile.TemporaryDirectory() as tmpdir:
        clip_paths = []
        total = len(scenes)
        progress = st.progress(0, text="영상 생성 준비 중...")

        for idx, sc in enumerate(scenes):
            progress.progress(idx / max(total, 1), text=f"장면 {idx + 1}/{total} 무료 영상 검색 · 음성 합성 중...")
            mp3_path = os.path.join(tmpdir, f"audio_{idx}.mp3")
            bg_vid_path = os.path.join(tmpdir, f"bg_{idx}.mp4")
            overlay_path = os.path.join(tmpdir, f"overlay_{idx}.png")
            clip_path = os.path.join(tmpdir, f"clip_{idx}.mp4")

            await generate_tts(sc["narration"], voice, rate, mp3_path)
            has_bg = fetch_pexels_video(sc.get("keyword", ""), pexels_key, mode, bg_vid_path)

            render_overlay_png(
                mode=mode,
                channel_name=channel_name,
                title=title,
                heading=sc.get("heading", ""),
                subtitle=sc.get("subtitle", sc.get("narration", "")),
                scene_idx=idx,
                total_scenes=total,
                save_path=overlay_path,
                transparent=has_bg,
            )

            if has_bg:
                # 무료 배경 영상 반복(-stream_loop -1) + 화면 비율 맞춰 자르기 + 투명 자막 PNG 덮어씌우기
                vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[bg];[bg][1:v]overlay=0:0"
                cmd = [
                    ffmpeg_exe, "-y",
                    "-stream_loop", "-1", "-i", bg_vid_path,
                    "-i", overlay_path,
                    "-i", mp3_path,
                    "-filter_complex", vf,
                    "-map", "2:a",
                    "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-b:a", "192k",
                    "-pix_fmt", "yuv420p", "-shortest", clip_path,
                ]
            else:
                cmd = [
                    ffmpeg_exe, "-y",
                    "-loop", "1", "-i", overlay_path,
                    "-i", mp3_path,
                    "-c:v", "libx264", "-tune", "stillimage", "-c:a", "aac", "-b:a", "192k",
                    "-pix_fmt", "yuv420p", "-shortest", clip_path,
                ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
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


st.title("유튜브 쇼츠 · 롱폼 자동 제작기 v2")
st.caption("Pexels 무료 영상 API 키를 입력하면 장면마다 실제 배경 영상이 자동으로 깔립니다.")

pexels_key = st.text_input(
    "Pexels 무료 API 키 (선택 사항 — 비워두면 깔끔한 카드 배경으로 제작)",
    type="password",
    help="pexels.com/api 에서 무료 가입 후 발급받은 API 키를 넣으면 움직이는 배경 영상이 자동 결합됩니다.",
)

json_input = st.text_area(
    "대본(JSON)을 붙여넣으세요 (keyword 항목으로 무료 영상을 자동 검색합니다)",
    value=json.dumps(SAMPLE_JSON, ensure_ascii=False, indent=2),
    height=340,
)

if st.button("무료 영상 결합 MP4 만들기", type="primary", use_container_width=True):
    try:
        cfg = json.loads(json_input)
        mp4_data = asyncio.run(build_mp4_bytes(cfg, pexels_key))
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
