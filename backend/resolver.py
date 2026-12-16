"""Lấy link luồng video trực tiếp từ YouTube, Facebook, Bilibili, TikTok, Douyin, Twitch... bằng yt-dlp."""
import re
import urllib.parse
import urllib.request
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

from . import config

# Các CDN không cho phép gắn Referer giả của trang web khác (gắn vào dễ trả 403 Forbidden)
_NO_FORCE_REFERER_HOSTS = ("googlevideo.com", "fbcdn.net", "cdninstagram.com")


class ResolveError(Exception):
    pass


def extract_first_url(raw: str) -> str:
    """Tách URL đầu tiên nếu người dùng dán cả đoạn văn bản chia sẻ từ ứng dụng Bilibili/TikTok/Douyin/FB."""
    m = re.search(r"https?://[^\s<>\"'】\]）)]+", (raw or "").strip(), re.IGNORECASE)
    return m.group(0).rstrip(".,;!?") if m else (raw or "").strip()


def normalize_url(url: str) -> str:
    """Chuẩn hoá các link di động, iframe/player nhúng về đường dẫn video gốc."""
    url = extract_first_url(url)
    if url.startswith("//"):
        url = "https:" + url
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return url

    host = (parsed.netloc or "").lower()
    qs = urllib.parse.parse_qs(parsed.query)

    # Bilibili embed player: https://player.bilibili.com/player.html?bvid=BV1DpCizLEVv&page=1
    if "player.bilibili.com" in host or ("bilibili.com" in host and "player.html" in parsed.path):
        bvid = (qs.get("bvid") or [None])[0]
        aid = (qs.get("aid") or [None])[0]
        page = (qs.get("page") or qs.get("p") or [None])[0]
        suffix = f"?p={page}" if page and str(page).isdigit() and int(page) > 1 else ""
        if bvid:
            if not bvid.upper().startswith("BV"):
                bvid = "BV" + bvid
            return f"https://www.bilibili.com/video/{bvid}{suffix}"
        if aid and str(aid).isdigit():
            return f"https://www.bilibili.com/video/av{aid}{suffix}"

    # Facebook embed player: https://www.facebook.com/plugins/video.php?href=...
    if "facebook.com" in host and "/plugins/video.php" in parsed.path:
        href = (qs.get("href") or [None])[0]
        if href:
            return urllib.parse.unquote(href)

    # Mobile YouTube -> desktop URL chuẩn
    if host == "m.youtube.com":
        return parsed._replace(netloc="www.youtube.com").geturl()

    # Mobile Facebook -> desktop URL chuẩn (yt-dlp đọc ổn định hơn m.facebook.com)
    if host in ("m.facebook.com", "mbasic.facebook.com"):
        return parsed._replace(netloc="www.facebook.com").geturl()

    return url


def _format_selector(prefer_muxed: bool = False) -> str:
    h = config.MAX_HEIGHT
    if prefer_muxed:
        return (
            f"b[height<={h}][vcodec^=avc1][url!*=akamaized]/"
            f"b[height<={h}][url!*=akamaized]/"
            f"b[height<={h}]/b/"
            f"bv*[height<={h}]+ba/bv*+ba"
        )
    # Ưu tiên CDN trực tiếp (ví dụ .bilivideo.com thay vì mirror akamaized hay chặn 403) và H.264 ≤ 720p.
    return (
        f"bv*[height<={h}][vcodec^=avc1][url!*=akamaized]+ba[ext=m4a][url!*=akamaized]/"
        f"b[height<={h}][vcodec^=avc1][url!*=akamaized]/"
        f"bv*[height<={h}][url!*=akamaized]+ba[url!*=akamaized]/"
        f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/"
        f"b[height<={h}][vcodec^=avc1]/"
        f"bv*[height<={h}]+ba/"
        f"b[height<={h}]/"
        "bv*+ba/b"
    )


def _extract_cookie_header(cookiejar, target_url: str) -> str | None:
    if not cookiejar or not target_url.startswith(("http://", "https://")):
        return None
    try:
        req = urllib.request.Request(target_url)
        cookiejar.add_cookie_header(req)
        return req.get_header("Cookie") or req.unredirected_hdrs.get("Cookie")
    except Exception:
        return None


def _is_youtube(url: str) -> bool:
    u = url.lower()
    return "youtube.com/" in u or "youtu.be/" in u


def _extract_with_opts(url: str, opts: dict) -> tuple[dict, YoutubeDL]:
    ydl = YoutubeDL(opts)
    with ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("_type") in ("playlist", "multi_video"):
            entries = [e for e in (info.get("entries") or []) if e]
            if not entries:
                raise ResolveError("Danh sách phát trống.")
            info = entries[0]
            if "url" not in info and not info.get("requested_formats"):
                info = ydl.extract_info(info.get("webpage_url") or info["url"], download=False)
        return info, ydl


def resolve(url: str, _depth: int = 0, prefer_muxed: bool = False) -> dict:
    url = normalize_url(url)
    base_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "format": _format_selector(prefer_muxed=prefer_muxed),
        "socket_timeout": 22,
        "js_runtimes": {"deno": {}, "node": {}},
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        },
    }
    cookies_path = config.get_cookies_path()
    if cookies_path:
        base_opts["cookiefile"] = cookies_path

    # Thử cấu hình mặc định trước; với YouTube nếu lỗi client/định dạng thì thử thêm profile dự phòng công khai
    attempts: list[dict] = [dict(base_opts)]
    if _is_youtube(url) and not cookies_path:
        alt1 = dict(base_opts)
        alt1["extractor_args"] = {"youtube": {"player_client": ["android_vr", "tv", "web"]}}
        attempts.append(alt1)
        alt2 = dict(base_opts)
        alt2["extractor_args"] = {"youtube": {"player_client": ["ios", "mweb", "web"]}}
        attempts.append(alt2)

    info = None
    ydl = None
    last_err: Exception | None = None
    for idx, opts in enumerate(attempts):
        try:
            info, ydl = _extract_with_opts(url, opts)
            last_err = None
            break
        except DownloadError as e:
            last_err = e
            # Nếu không phải lỗi bot/định dạng hoặc đã hết phương án thì dừng
            if idx + 1 < len(attempts):
                continue

    if last_err is not None or info is None:
        msg = str(last_err or "Không đọc được link video").replace("ERROR: ", "").strip()
        low = msg.lower()
        if "sign in" in low or "not a bot" in low or "logged-in" in low or "cookies" in low:
            msg = (
                "Nền tảng yêu cầu xác thực đăng nhập hoặc chống bot trên IP máy chủ. "
                "Hãy mở mục «Cấu hình & API» để dán cookies.txt của trình duyệt (1 lần lưu vĩnh viễn). "
                f"(Chi tiết: {msg.splitlines()[0][:200]})"
            )
        elif "geo-restricted" in low or "not available in your country" in low:
            msg = f"Video bị giới hạn vùng địa lý đối với vị trí máy chủ. ({msg.splitlines()[0][:180]})"
        elif "private video" in low or "unavailable" in low:
            msg = f"Video đang để chế độ riêng tư hoặc đã bị gỡ trên nền tảng gốc. ({msg.splitlines()[0][:180]})"
        raise ResolveError(msg) from last_err

    webpage_url = info.get("webpage_url") or url
    formats = info.get("requested_formats") or [info]

    # Nếu trang web thứ 3 nhúng iframe player.bilibili.com / facebook plugins -> giải tiếp URL bên trong
    if _depth < 2 and len(formats) == 1:
        only_url = formats[0].get("url") or ""
        norm_inner = normalize_url(only_url)
        if norm_inner and norm_inner != only_url:
            return resolve(norm_inner, _depth=_depth + 1, prefer_muxed=prefer_muxed)

    streams = []
    for f in formats:
        stream_url = f.get("url")
        if not stream_url:
            continue
        if stream_url.startswith("//"):
            stream_url = "https:" + stream_url
        low_u = stream_url.lower().split("?", 1)[0]
        if low_u.endswith((".html", ".htm", ".php")) and "m3u8" not in (f.get("protocol") or ""):
            norm_u = normalize_url(stream_url)
            if _depth < 2 and norm_u != stream_url:
                return resolve(norm_u, _depth=_depth + 1, prefer_muxed=prefer_muxed)
            raise ResolveError(
                "Trang này nhúng trình phát không đọc trực tiếp được. Hãy mở video gốc trên Bilibili/YouTube/Facebook rồi sao chép link."
            )

        raw_headers = dict(info.get("http_headers") or {})
        raw_headers.update(f.get("http_headers") or {})
        cookie_hdr = _extract_cookie_header(getattr(ydl, "cookiejar", None), stream_url)
        if cookie_hdr and "Cookie" not in raw_headers and "cookie" not in raw_headers:
            raw_headers["Cookie"] = cookie_hdr

        host_u = (urllib.parse.urlparse(stream_url).netloc or "").lower()
        skip_ref = any(h in host_u for h in _NO_FORCE_REFERER_HOSTS)
        if not skip_ref and "Referer" not in raw_headers and "referer" not in raw_headers:
            raw_headers["Referer"] = webpage_url

        vcodec = f.get("vcodec")
        acodec = f.get("acodec")
        has_video = (vcodec or "unknown") != "none"
        has_audio = (acodec or "unknown") != "none"
        if has_video and not has_audio and len(formats) == 1 and "m3u8" in (f.get("protocol") or ""):
            has_audio = True

        streams.append({
            "url": stream_url,
            "headers": raw_headers,
            "has_video": has_video,
            "has_audio": has_audio,
            "vcodec": vcodec or "",
            "acodec": acodec or "",
            "height": f.get("height") or info.get("height") or 0,
            "protocol": f.get("protocol") or "",
        })

    if not streams:
        raise ResolveError("Không tìm thấy luồng video phát được từ đường dẫn này.")

    return {
        "title": info.get("title") or "Video",
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration"),
        "is_live": bool(info.get("is_live")),
        "extractor": info.get("extractor_key") or info.get("extractor") or "Web",
        "uploader": info.get("uploader") or info.get("channel"),
        "webpage_url": webpage_url,
        "resolved_url": url,
        "streams": streams,
    }
