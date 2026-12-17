"""Lồng tiếng bằng Microsoft Edge TTS: nhiều giọng Việt, giọng đa ngôn ngữ & bộ Giọng AI chuyên dụng
(AI Review phim, AI Studio, AI Đa ngôn ngữ, AI Kỹ thuật số), khớp nhịp điệu & cảm xúc lời gốc.
"""
import asyncio
import logging
import math
import re

import edge_tts
import numpy as np

from . import media

log = logging.getLogger("dichphim.tts")
SR = media.SR

# Cho phép 4 kết nối WebSocket song song tới Bing TTS để lồng tiếng & đổi giọng trực tiếp nhanh gấp đôi
_WS_SEM = asyncio.Semaphore(4)
_PREVIEW_CACHE: dict[tuple[str, str], bytes] = {}

VOICES = {
    "vi": {"female": "vi-VN-HoaiMyNeural", "male": "vi-VN-NamMinhNeural"},
    "en": {"female": "en-US-AriaNeural", "male": "en-US-GuyNeural"},
    "zh": {"female": "zh-CN-XiaoxiaoNeural", "male": "zh-CN-YunxiNeural"},
    "ja": {"female": "ja-JP-NanamiNeural", "male": "ja-JP-KeitaNeural"},
    "ko": {"female": "ko-KR-SunHiNeural", "male": "ko-KR-InJoonNeural"},
    "th": {"female": "th-TH-PremwadeeNeural", "male": "th-TH-NiwatNeural"},
    "id": {"female": "id-ID-GadisNeural", "male": "id-ID-ArdiNeural"},
    "fr": {"female": "fr-FR-DeniseNeural", "male": "fr-FR-HenriNeural"},
    "es": {"female": "es-ES-ElviraNeural", "male": "es-ES-AlvaroNeural"},
}

# Bộ giọng thuyết minh tiếng Việt (5 giọng nữ + 5 giọng nam + 4 giọng AI chuyên dụng)
VOICE_PRESETS: dict[str, dict] = {
    "hoaimy": {
        "id": "hoaimy", "gender": "female", "voice": "vi-VN-HoaiMyNeural",
        "base_pitch": 0, "base_rate": 0, "ai_fx": None,
        "label": "Hoài My · Chuẩn Việt (Mượt mà)",
    },
    "hoaimy_soft": {
        "id": "hoaimy_soft", "gender": "female", "voice": "vi-VN-HoaiMyNeural",
        "base_pitch": -2, "base_rate": -4, "ai_fx": None,
        "label": "Hoài My · Dịu dàng, truyền cảm",
    },
    "hoaimy_young": {
        "id": "hoaimy_young", "gender": "female", "voice": "vi-VN-HoaiMyNeural",
        "base_pitch": 5, "base_rate": 3, "ai_fx": None,
        "label": "Hoài My · Trẻ trung, trong sáng",
    },
    "ava_multi": {
        "id": "ava_multi", "gender": "female", "voice": "en-US-AvaMultilingualNeural",
        "base_pitch": 0, "base_rate": -2, "ai_fx": None,
        "label": "Ava · Nữ biểu cảm tự nhiên",
    },
    "emma_multi": {
        "id": "emma_multi", "gender": "female", "voice": "en-US-EmmaMultilingualNeural",
        "base_pitch": 0, "base_rate": 0, "ai_fx": None,
        "label": "Emma · Nữ đối thoại tươi vui",
    },
    "namminh": {
        "id": "namminh", "gender": "male", "voice": "vi-VN-NamMinhNeural",
        "base_pitch": 0, "base_rate": 0, "ai_fx": None,
        "label": "Nam Minh · Chuẩn Việt (Thuyết minh)",
    },
    "namminh_deep": {
        "id": "namminh_deep", "gender": "male", "voice": "vi-VN-NamMinhNeural",
        "base_pitch": -5, "base_rate": -4, "ai_fx": None,
        "label": "Nam Minh · Trầm ấm, cổ trang",
    },
    "namminh_young": {
        "id": "namminh_young", "gender": "male", "voice": "vi-VN-NamMinhNeural",
        "base_pitch": 5, "base_rate": 3, "ai_fx": None,
        "label": "Nam Minh · Trẻ trung, linh hoạt",
    },
    "andrew_multi": {
        "id": "andrew_multi", "gender": "male", "voice": "en-US-AndrewMultilingualNeural",
        "base_pitch": 0, "base_rate": -2, "ai_fx": None,
        "label": "Andrew · Nam ấm áp, kể chuyện",
    },
    "brian_multi": {
        "id": "brian_multi", "gender": "male", "voice": "en-US-BrianMultilingualNeural",
        "base_pitch": 0, "base_rate": 0, "ai_fx": None,
        "label": "Brian · Nam gần gũi, đời thường",
    },
    # Bộ Tiếng AI chuyên biệt (Review phim / Phòng thu AI / Đa ngôn ngữ / Kỹ thuật số)
    "ai_review": {
        "id": "ai_review", "gender": "ai", "voice": "vi-VN-NamMinhNeural",
        "base_pitch": 2, "base_rate": 10, "ai_fx": "crisp",
        "label": "AI Review Phim · Cuốn hút, rõ nhịp",
    },
    "ai_studio": {
        "id": "ai_studio", "gender": "ai", "voice": "vi-VN-HoaiMyNeural",
        "base_pitch": 1, "base_rate": 5, "ai_fx": "crisp",
        "label": "AI Studio Nữ · Sắc nét, chuẩn tin tức",
    },
    "ai_multilingual": {
        "id": "ai_multilingual", "gender": "ai",
        "voice": "en-US-AndrewMultilingualNeural",
        "voice_female": "en-US-AvaMultilingualNeural",
        "base_pitch": 0, "base_rate": 2, "ai_fx": "crisp",
        "label": "AI Neural Đa vai · Tự phân nam nữ siêu mượt",
    },
    "ai_digital": {
        "id": "ai_digital", "gender": "ai", "voice": "vi-VN-NamMinhNeural",
        "base_pitch": -2, "base_rate": 6, "ai_fx": "digital",
        "label": "AI Kỹ thuật số · Giọng máy hiện đại",
    },
}

DUB_STYLES: dict[str, dict] = {
    "natural": {
        "id": "natural", "label": "Tự nhiên theo lời gốc",
        "rate_bias": 0, "pitch_bias": 0, "pitch_scale": 1.0,
    },
    "cinema": {
        "id": "cinema", "label": "Thuyết minh phim rạp",
        "rate_bias": -4, "pitch_bias": -2, "pitch_scale": 0.65,
    },
    "lively": {
        "id": "lively", "label": "Sôi động / Anime",
        "rate_bias": 5, "pitch_bias": 2, "pitch_scale": 1.25,
    },
}

TONE_PROSODY: dict[str, tuple[int, int, float]] = {
    "normal": (0, 0, 1.0),
    "calm": (-5, -2, 0.94),
    "sad": (-7, -3, 0.90),
    "whisper": (-6, -2, 0.78),
    "narrator": (-3, -1, 0.98),
    "excited": (5, 3, 1.07),
    "angry": (4, 2, 1.10),
}


def public_voice_catalog() -> dict:
    return {
        "female": [
            {"id": p["id"], "label": p["label"]}
            for p in VOICE_PRESETS.values() if p["gender"] == "female"
        ],
        "male": [
            {"id": p["id"], "label": p["label"]}
            for p in VOICE_PRESETS.values() if p["gender"] == "male"
        ],
        "ai": [
            {"id": p["id"], "label": p["label"]}
            for p in VOICE_PRESETS.values() if p["gender"] == "ai"
        ],
        "styles": [
            {"id": s["id"], "label": s["label"]}
            for s in DUB_STYLES.values()
        ],
    }


def pick_voice(lang: str, pref: str, gender: str) -> str:
    v = VOICES.get(lang, VOICES["vi"])
    if pref in ("female", "male"):
        return v[pref]
    return v["female"] if gender == "female" else v["male"]


def pick_voice_profile(
    lang: str,
    pref: str,
    gender: str,
    female_preset: str = "hoaimy",
    male_preset: str = "namminh",
    ai_preset: str = "ai_review",
) -> tuple[str, int, int, str, str | None]:
    """Chọn cấu hình giọng (edge_voice, base_pitch_hz, base_rate_pct, eff_gender, ai_fx)."""
    if pref == "ai":
        preset = VOICE_PRESETS.get(ai_preset) or VOICE_PRESETS["ai_review"]
        if preset.get("voice_female") and gender == "female":
            edge_v = preset["voice_female"]
            eff = "female"
        elif lang != "vi" and not preset.get("voice_female"):
            edge_v = pick_voice(lang, "auto", gender)
            eff = "female" if gender == "female" else "male"
        else:
            edge_v = preset["voice"]
            eff = "female" if "HoaiMy" in edge_v or "Ava" in edge_v else "male"
        return edge_v, int(preset["base_pitch"]), int(preset["base_rate"]), eff, preset.get("ai_fx")

    eff_gender = pref if pref in ("female", "male") else ("female" if gender == "female" else "male")
    if lang == "vi":
        pid = female_preset if eff_gender == "female" else male_preset
        preset = VOICE_PRESETS.get(pid) or VOICE_PRESETS["hoaimy" if eff_gender == "female" else "namminh"]
        return preset["voice"], int(preset["base_pitch"]), int(preset["base_rate"]), eff_gender, preset.get("ai_fx")
    return pick_voice(lang, pref, gender), 0, 0, eff_gender, None


def compute_pitch_hz(
    gender: str,
    f0_hz: float,
    pref: str = "auto",
    *,
    base_pitch: int = 0,
    dub_style: str = "natural",
    tone: str = "normal",
) -> int:
    """Ánh xạ cao độ giọng gốc (F0) + tông cảm xúc + phong cách thuyết minh sang độ lệch pitch mượt mà."""
    st = DUB_STYLES.get(dub_style, DUB_STYLES["natural"])
    _, tone_pitch, _ = TONE_PROSODY.get(tone or "normal", TONE_PROSODY["normal"])

    f0_delta = 0.0
    if f0_hz > 50.0:
        eff_gender = pref if pref in ("female", "male") else ("female" if gender == "female" else "male")
        if eff_gender == "female":
            f0_delta = (f0_hz - 235.0) * 0.075
        else:
            f0_delta = (f0_hz - 142.0) * 0.095
        scale = 0.45 if pref == "ai" else float(st["pitch_scale"])
        f0_delta = max(-5.0, min(6.0, f0_delta)) * scale

    total = round(base_pitch + int(st["pitch_bias"]) + tone_pitch + f0_delta)
    return int(max(-9, min(10, total)))


def tone_volume_scale(tone: str = "normal") -> float:
    return float(TONE_PROSODY.get(tone or "normal", TONE_PROSODY["normal"])[2])


def _clean_for_tts(text: str) -> str:
    t = re.sub(r"[\[\]【】「」『』<>《》*#_~`♪♫🎵🎶🎤🎧]+", " ", (text or "").strip())
    t = re.sub(r"\s*([,;:])\s*", r"\1 ", t)
    t = re.sub(r"\.{2,}", "… ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _estimate_natural_duration(text: str, lang: str) -> float:
    if lang in ("zh", "ja", "ko", "th"):
        chars = len(re.sub(r"[\s,.;:?!…—\-]", "", text))
        sec_per_unit = 0.19
        units = max(1, chars)
    else:
        words = [w for w in re.split(r"\s+", text) if w]
        sec_per_unit = 0.215
        units = max(1, len(words))
    pauses = max(0, len(re.findall(r"[,;:…—]", text)) + len(re.findall(r"[.?!](?!$)", text)))
    return units * sec_per_unit + pauses * 0.17 + 0.14


async def _synth_mp3_bytes(text: str, voice: str, rate: int = 0, pitch_hz: int = 0) -> bytes:
    clean = _clean_for_tts(text)
    if not clean:
        return b""

    last_err = None
    for attempt in range(3):
        try:
            async with _WS_SEM:
                comm = edge_tts.Communicate(
                    clean,
                    voice,
                    rate=f"{rate:+d}%",
                    pitch=f"{pitch_hz:+d}Hz",
                    connect_timeout=12,
                    receive_timeout=25,
                )
                buf = bytearray()
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        buf += chunk["data"]
            if buf:
                return bytes(buf)
        except Exception as e:
            last_err = e
            log.warning("Edge TTS thử lại lần %d (%s): %s", attempt + 1, clean[:32], e)
        await asyncio.sleep(0.55 * (attempt + 1))

    if last_err:
        raise last_err
    return b""


async def _synth(text: str, voice: str, rate: int = 0, pitch_hz: int = 0) -> np.ndarray:
    raw = await _synth_mp3_bytes(text, voice, rate=rate, pitch_hz=pitch_hz)
    if not raw:
        return np.zeros((0, 2), np.float32)
    pcm = await media.decode_audio(raw)
    return media.trim_silence(pcm)


async def preview_mp3(preset_id: str, dub_style: str = "natural") -> bytes:
    """Trả về đoạn MP3 nghe thử giọng thuyết minh (có cache trong RAM)."""
    preset = VOICE_PRESETS.get(preset_id) or VOICE_PRESETS["hoaimy"]
    style = DUB_STYLES.get(dub_style) or DUB_STYLES["natural"]
    key = (preset["id"], style["id"])
    if key in _PREVIEW_CACHE:
        return _PREVIEW_CACHE[key]
    sample_text = (
        "Xin chào, chúc bạn mùa Giáng sinh an lành và đón Xuân Đinh Mùi 2027 "
        "với thật nhiều bộ phim hay cùng giọng thuyết minh này nhé."
    )
    rate = int(max(-14, min(18, preset["base_rate"] + style["rate_bias"])))
    pitch = int(max(-8, min(8, preset["base_pitch"] + style["pitch_bias"])))
    if preset.get("ai_fx"):
        pcm = await _synth(sample_text, preset["voice"], rate=rate, pitch_hz=pitch)
        pcm = await media.apply_ai_voice_fx(pcm, preset["ai_fx"])
        tmp = await media.run([
            "ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "pipe:0",
            "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3", "-",
        ], input=pcm.astype(np.float32).tobytes())
        data = tmp
    else:
        data = await _synth_mp3_bytes(sample_text, preset["voice"], rate=rate, pitch_hz=pitch)
    if data:
        _PREVIEW_CACHE[key] = data
    return data


async def synth_fit(
    text: str,
    voice: str,
    avail: float,
    *,
    orig_dur: float | None = None,
    lang: str = "vi",
    pitch_hz: int = 0,
    base_rate: int = 0,
    dub_style: str = "natural",
    tone: str = "normal",
    ai_fx: str | None = None,
) -> np.ndarray:
    """Tổng hợp câu thuyết minh uyển chuyển bám sát nhịp lời gốc, không bị trễ dồn về sau."""
    avail = max(avail, 0.45)
    orig = max(0.38, orig_dur if orig_dur is not None else avail)
    # Bám sát khung giờ gốc (+0.12s tối đa thay vì +0.48s) để câu sau không bao giờ bị đẩy trễ dây chuyền
    target_slot = min(avail, max(orig * 1.02, min(avail, orig + 0.12)))

    st = DUB_STYLES.get(dub_style, DUB_STYLES["natural"])
    tone_rate, _, _ = TONE_PROSODY.get(tone or "normal", TONE_PROSODY["normal"])
    pref_rate = base_rate + int(st["rate_bias"]) + tone_rate

    est = _estimate_natural_duration(text, lang)
    est_with_pref = est / max(0.75, 1.0 + pref_rate / 100.0)

    if est_with_pref < orig * 0.68 and orig >= 2.2 and not ai_fx:
        slow = int(round((est / (orig * 0.85) - 1.0) * 100))
        rate = max(-10, min(pref_rate, slow))
    elif est_with_pref > target_slot * 0.98:
        needed = int(math.ceil((est / target_slot - 1.0) * 98))
        rate = min(42, max(pref_rate, needed))
    else:
        rate = max(-10, min(26, pref_rate))

    pcm = await _synth(text, voice, rate=rate, pitch_hz=pitch_hz)
    if len(pcm) == 0:
        return pcm

    if ai_fx:
        pcm = await media.apply_ai_voice_fx(pcm, ai_fx)

    d = len(pcm) / SR
    if d > avail * 1.01:
        tempo = min(d / avail, 1.32)
        if tempo > 1.02:
            pcm = await media.atempo(pcm, tempo)

    max_len = int((avail + 0.06) * SR)
    if len(pcm) > max_len:
        pcm = pcm[:max_len].copy()
    return media.shape_voice_clip(pcm)
