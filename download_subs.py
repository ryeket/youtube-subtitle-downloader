"""
YouTube 频道字幕批量下载器
===========================
下载指定 YouTube 频道所有视频的字幕，转为纯文本（去掉时间戳）。
支持断点续传：重复运行自动跳过已下载的视频，只下载新增的。

用法:
    python download_subs.py <频道URL>
    python download_subs.py <频道URL> --langs en ja
    python download_subs.py <频道URL> --max-videos 50

示例:
    python download_subs.py https://www.youtube.com/@某博主
    python download_subs.py https://www.youtube.com/@某博主 --langs en zh-Hans
"""

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

# Force UTF-8 on Windows
if sys.platform == "win32":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import yt_dlp


# ── 命令行参数 ──────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        description="下载 YouTube 频道所有视频的字幕，转为纯文本 txt 文件",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  %(prog)s https://www.youtube.com/@channelname
  %(prog)s https://www.youtube.com/@channelname --langs en zh-Hans
  %(prog)s https://www.youtube.com/@channelname --max-videos 100
  %(prog)s https://www.youtube.com/@channelname --cookiefrom-browser chrome
        """,
    )
    parser.add_argument("channel", nargs="?", help="YouTube 频道 URL 或 @handle")
    parser.add_argument("--langs", nargs="+", default=["zh-Hans", "zh", "en"],
                        help="字幕语言代码（默认: zh-Hans zh en）")
    parser.add_argument("--output", "-o", default="./yt_subs",
                        help="输出目录（默认: ./yt_subs）")
    parser.add_argument("--max-videos", type=int, default=0,
                        help="最多处理多少视频（0=全部）")
    parser.add_argument("--cookiefrom-browser",
                        help="从浏览器读 cookie: chrome / edge / firefox")
    parser.add_argument("--delay", type=float, default=60.0,
                        help="视频间延迟秒数（默认 60，太小容易限流）")
    parser.add_argument("--auto-only", action="store_true",
                        help="只下载自动生成字幕")
    parser.add_argument("--manual-only", action="store_true",
                        help="只下载手动上传字幕")
    parser.add_argument("--cache-only", action="store_true",
                        help=argparse.SUPPRESS)  # 仅供 run_parallel.py 预热用
    return parser.parse_args()


# ── 频道信息 ────────────────────────────────────────

def _is_section_entry(entry):
    section_titles = {"videos", "live", "shorts", "streams", "playlists", "podcasts"}
    return (entry.get("title") or "").lower().strip() in section_titles


def _ensure_videos_tab(url):
    url = url.rstrip("/")
    if url.endswith("/videos"):
        return url
    for tab in ("/featured", "/playlists", "/streams", "/shorts", "/live", "/podcasts"):
        if url.endswith(tab):
            url = url[:-len(tab)]
            break
    return url + "/videos"


def get_channel_info(channel_url, cookiefile=None):
    ydl_opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
                "force_generic_extractor": False}
    if cookiefile:
        ydl_opts["cookiefile"] = cookiefile

    videos_url = _ensure_videos_tab(channel_url)
    print(f"正在获取频道视频列表: {videos_url}")

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(videos_url, download=False)
    except Exception as e:
        print(f"获取频道信息失败: {e}")
        print("请检查 URL 是否正确，例如:")
        print("  https://www.youtube.com/@channelname")
        sys.exit(1)

    if info is None:
        print("无法获取频道信息（返回为空）")
        sys.exit(1)

    channel_name = (info.get("uploader") or info.get("channel")
                    or info.get("playlist_title") or info.get("title", "UnknownChannel"))

    entries = info.get("entries") or []
    if entries and _is_section_entry(entries[0]):
        print("  检测到频道分区，正在展开...")
        all_videos = []
        for section in entries:
            section_url = section.get("url") or section.get("webpage_url")
            if section_url:
                _, vlist = get_channel_info(section_url, cookiefile)
                all_videos.extend(vlist)
        return channel_name, all_videos

    if not entries:
        if "id" in info and info.get("title"):
            return channel_name, [(info["id"], info.get("title", "unknown"))]
        print("该频道没有找到任何视频。")
        sys.exit(1)

    videos = [(entry["id"], entry.get("title") or entry["id"])
              for entry in entries if entry.get("id")]
    print(f"共找到 {len(videos)} 个视频")
    return channel_name, videos


# ── 字幕处理 ────────────────────────────────────────

def strip_subtitle_to_text(filepath):
    """SRT/VTT → 纯文本（去时间戳、序号、HTML 标签）"""
    content = filepath.read_text(encoding="utf-8-sig", errors="replace")
    text_lines = []
    prev_line = None
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped or stripped == "WEBVTT" or stripped.isdigit():
            continue
        if "-->" in stripped:
            continue
        if stripped.startswith(("NOTE ", "STYLE", "Kind:", "Language:")):
            continue
        stripped = re.sub(r"<[^>]+>", "", stripped)
        stripped = stripped.replace("&nbsp;", " ").strip()
        if stripped and stripped != prev_line:
            text_lines.append(stripped)
            prev_line = stripped
    return "\n".join(text_lines)


def _sanitize_filename(name, max_len=80):
    name = re.sub(r'[<>:"/\\|?*]', "_", name).strip(". ")
    return name[:max_len].rstrip() if len(name) > max_len else name


def _extract_video_id_from_txt(txt_path: Path):
    try:
        with open(txt_path, encoding="utf-8") as f:
            for i, line in enumerate(f):
                if i >= 10:
                    break
                if line.startswith("VIDEO_ID:"):
                    vid = line.split(":", 1)[1].strip()
                    if vid and vid != "N/A":
                        return vid
    except Exception:
        pass
    return None


def _extract_warning(stderr):
    for line in stderr.splitlines():
        line = line.strip()
        if not line:
            continue
        clean = re.sub(r"^WARNING:\s*", "", line)
        if "HTTP Error" in clean and "429" in clean:
            return "限流"
        if "Unable to download video subtitles" in clean:
            parts = clean.split(":", 2)
            return parts[-1].strip()[:80] if len(parts) >= 3 else clean[:80]
        return clean[:80]
    return stderr[:80]


def download_subtitles(video_id, title, channel_dir, langs,
                       auto_only=False, manual_only=False,
                       cookiefile=None, cookiefrom_browser=None,
                       max_retries=3, delay=60.0):
    """下载单个视频字幕 → 纯文本 .txt"""
    video_url = f"https://www.youtube.com/watch?v={video_id}"
    tmp_dir = channel_dir / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # 快速检查是否有字幕
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(video_url, download=False, process=False)
    except Exception as e:
        return False, str(e)[:120]

    if info is None:
        return False, "无法获取视频信息"

    if not (info.get("subtitles") or info.get("automatic_captions")):
        return False, "无字幕"

    upload_date = info.get("upload_date", "00000000")
    date_str = f"{upload_date[:4]}-{upload_date[4:6]}-{upload_date[6:8]}"
    video_title = info.get("title", title) or title
    channel_name = info.get("channel") or info.get("uploader") or channel_dir.name

    out_tmpl = str(tmp_dir / f"{video_id}.%(language_code)s.%(ext)s")
    sorted_langs = sorted(langs, key=lambda l: (0 if l.startswith("en") else 1, l))
    inner_delay = max(15, delay / 2)

    converted = []
    last_error = ""
    for lang in sorted_langs:
        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--skip-download",
            "--write-subs" if not auto_only else "--no-write-subs",
            "--write-auto-subs" if not manual_only else "--no-write-auto-subs",
            "--sub-langs", lang,
            "--sub-format", "vtt",
            "--ignore-errors",
            "--quiet",
            "--sleep-requests", str(inner_delay),
            "--sleep-interval", str(inner_delay),
            "--max-sleep-interval", str(delay),
            "-o", out_tmpl,
            video_url,
        ]
        if cookiefrom_browser:
            cmd += ["--cookies-from-browser", cookiefrom_browser]
        elif cookiefile:
            cmd += ["--cookies", cookiefile]

        for attempt in range(1, max_retries + 1):
            try:
                result = subprocess.run(cmd, capture_output=True, text=True,
                                        timeout=60 + delay * 10)
                stderr = (result.stderr or "").strip()
                if "429" in stderr and attempt < max_retries:
                    wait = delay * (2 ** attempt) + random.uniform(0, 1)
                    print(f"    [{lang}] 限流，{wait:.0f}s 后重试 ({attempt}/{max_retries})")
                    time.sleep(wait)
                    continue
                if ("Sign in" in stderr or "not a bot" in stderr) and attempt < max_retries:
                    wait = 120 * (2 ** attempt) + random.uniform(0, 30)
                    print(f"    [{lang}] 机器人检测，{wait:.0f}s 后重试 ({attempt}/{max_retries})")
                    time.sleep(wait)
                    continue
                if stderr:
                    last_error = _extract_warning(stderr)
                break
            except subprocess.TimeoutExpired:
                if attempt < max_retries:
                    time.sleep(delay)
                    continue
                break
            except FileNotFoundError:
                return False, "未找到 yt-dlp，请运行 pip install yt-dlp"
            except Exception as e:
                return False, str(e)[:120]

        if lang != sorted_langs[-1]:
            time.sleep(delay)

    # 处理下载的字幕文件
    for sub_file in sorted(tmp_dir.glob(f"{video_id}.*")):
        if sub_file.suffix not in (".srt", ".vtt"):
            sub_file.unlink(missing_ok=True)
            continue
        lang = sub_file.stem.split(".", 1)[1] if "." in sub_file.stem else "unknown"
        lang = re.sub(r"^(a|na)\.", "", lang, flags=re.IGNORECASE)
        text = strip_subtitle_to_text(sub_file)
        if not text.strip():
            sub_file.unlink(missing_ok=True)
            continue

        safe_title = _sanitize_filename(video_title)
        safe_channel = _sanitize_filename(channel_name)
        txt_name = f"{date_str} - {safe_title} - {safe_channel} [{lang}].txt"
        txt_path = channel_dir / txt_name
        txt_path.write_text(
            f"VIDEO_ID: {video_id}\nTITLE: {video_title}\n\n{txt_name}\n\n{text}\n",
            encoding="utf-8")
        converted.append(txt_name)
        sub_file.unlink(missing_ok=True)

    try:
        tmp_dir.rmdir()
    except OSError:
        pass

    return (True, converted) if converted else (False, last_error or "无字幕")


# ── 元数据（断点续传用）────────────────────────────

def save_metadata(video_id, title, video_url, channel_dir, status, detail):
    """保存单视频下载结果，相同 video_id 更新而非追加。"""
    meta_path = channel_dir / "_metadata.json"
    records = []
    if meta_path.exists():
        try:
            records = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(records, list):
                records = []
        except (json.JSONDecodeError, OSError):
            records = _recover_metadata_from_disk(channel_dir)

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    new_entry = {"id": video_id, "title": str(title), "url": video_url,
                 "status": status,
                 "detail": detail if isinstance(detail, str) else list(detail),
                 "downloaded_at": now, "attempts": 1}

    existing_idx = None
    for i, r in enumerate(records):
        if r.get("id") == video_id:
            existing_idx = i
            break

    if existing_idx is not None:
        old = records[existing_idx]
        new_entry["attempts"] = old.get("attempts", 1) + 1
        if status == "success" and old.get("status") != "success":
            new_entry["first_downloaded_at"] = now
        elif old.get("first_downloaded_at"):
            new_entry["first_downloaded_at"] = old["first_downloaded_at"]
        records[existing_idx] = new_entry
    else:
        records.append(new_entry)

    tmp_path = meta_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(meta_path)
    return records[existing_idx if existing_idx is not None else -1]


def _recover_metadata_from_disk(channel_dir):
    records = []
    for txt in sorted(channel_dir.glob("*.txt")):
        vid = _extract_video_id_from_txt(txt)
        records.append({
            "id": vid if vid else f"legacy:{txt.name}", "title": txt.stem,
            "url": "", "status": "success", "detail": txt.name,
            "downloaded_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                           time.localtime(txt.stat().st_mtime)),
        })
    return records


def _load_done_set(channel_dir):
    meta_path = channel_dir / "_metadata.json"
    if not meta_path.exists():
        return set()
    try:
        records = json.loads(meta_path.read_text(encoding="utf-8"))
        return {r["id"] for r in records if r.get("status") == "success"}
    except (json.JSONDecodeError, OSError):
        recovered = _recover_metadata_from_disk(channel_dir)
        if recovered:
            tmp_path = meta_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(recovered, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_path.replace(meta_path)
        return {r["id"] for r in recovered if r.get("status") == "success"}


def _scan_disk_for_video_ids(channel_dir):
    ids = set()
    for txt in channel_dir.glob("*.txt"):
        vid = _extract_video_id_from_txt(txt)
        if vid:
            ids.add(vid)
    return ids


def _build_disk_title_map(channel_dir):
    """从文件名提取标题→路径映射，处理无 VIDEO_ID 的旧文件"""
    title_map = {}
    for txt in channel_dir.glob("*.txt"):
        stem = txt.stem
        if len(stem) > 11 and stem[4] == "-" and stem[7] == "-":
            stem = stem[11:]
            if stem.startswith("- "):
                stem = stem[2:]
            elif stem.startswith(" - "):
                stem = stem[3:]
        bracket = stem.rfind(" [")
        if bracket > 0:
            stem = stem[:bracket]
        last_dash = stem.rfind(" - ")
        if last_dash > 0:
            stem = stem[:last_dash]
        title = stem.strip().lower()
        if title and title not in title_map:
            title_map[title] = txt
    return title_map


def _backfill_video_id(txt_path, video_id):
    try:
        content = txt_path.read_text(encoding="utf-8")
        if content.startswith("VIDEO_ID:"):
            return False
        txt_path.write_text(f"VIDEO_ID: {video_id}\n{content}", encoding="utf-8")
        return True
    except Exception:
        return False


def _load_perma_fail_set(channel_dir):
    meta_path = channel_dir / "_metadata.json"
    if not meta_path.exists():
        return set()
    try:
        records = json.loads(meta_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return set()
    bot_keywords = ("not a bot", "sign in", "challenge")
    fail_counts = {}
    has_success = set()
    for r in records:
        vid = r.get("id", "")
        if not vid:
            continue
        if r.get("status") == "success":
            has_success.add(vid)
            continue
        detail = r.get("detail", "")
        if isinstance(detail, list):
            detail = " ".join(detail)
        if any(kw in str(detail).lower() for kw in bot_keywords):
            fail_counts[vid] = fail_counts.get(vid, 0) + 1
    return {vid for vid, cnt in fail_counts.items()
            if cnt >= 3 and vid not in has_success}


# ── 主流程 ──────────────────────────────────────────

def main():
    args = parse_args()

    # 交互模式：没给 URL 就提示输入
    channel_url = args.channel
    if not channel_url:
        print("=" * 55)
        print("  YouTube 频道字幕下载器")
        print("=" * 55)
        channel_url = input("\n请输入 YouTube 频道 URL 或 @handle:\n> ").strip()
        if not channel_url:
            print("未输入 URL，退出。")
            sys.exit(0)
        # 询问语言
        lang_input = input("\n字幕语言（默认: zh-Hans zh en，直接回车使用默认）:\n> ").strip()
        if lang_input:
            args.langs = lang_input.split()
        # 询问数量限制
        max_input = input("\n最多下载多少个视频？（直接回车=全部）:\n> ").strip()
        if max_input and max_input.isdigit():
            args.max_videos = int(max_input)
        print()

    if args.auto_only and args.manual_only:
        print("错误: --auto-only 和 --manual-only 不能同时使用")
        sys.exit(1)

    # 视频列表缓存
    root_dir = Path(args.output)
    cache_dir = root_dir / ".video_cache"
    cache_key = hashlib.md5(channel_url.encode()).hexdigest()[:12]
    cache_file = cache_dir / f"{cache_key}.json"

    channel_name, videos = None, None
    if cache_file.exists():
        age_h = (time.time() - cache_file.stat().st_mtime) / 3600
        if age_h < 24:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                channel_name, videos = cached["channel_name"], cached["videos"]
                print(f"使用缓存视频列表: {channel_name} ({len(videos)} 个视频, {age_h:.0f}h 前)")
            except Exception:
                pass

    if channel_name is None:
        channel_name, videos = get_channel_info(channel_url, cookiefile=args.cookiefile)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({
            "channel_name": channel_name, "videos": videos,
            "cached_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False), encoding="utf-8")

    # --cache-only: 仅供 run_parallel.py 预热用
    if args.cache_only:
        print(f"缓存完成: {channel_name} ({len(videos)} 个视频)")
        return

    if args.max_videos > 0:
        videos = videos[:args.max_videos]

    safe_channel = _sanitize_filename(channel_name)
    channel_dir = root_dir / safe_channel
    channel_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*55}")
    print(f"  频道: {channel_name}")
    print(f"  视频总数: {len(videos)}")
    print(f"  目标语言: {', '.join(args.langs)}")
    print(f"  输出目录: {channel_dir}")
    print(f"{'='*55}\n")

    if not videos:
        print("频道中没有找到任何视频。")
        return

    total = len(videos)
    success_count = skip_count = fail_count = no_sub_count = 0
    results = []

    print(f"开始处理 {total} 个视频...\n")

    # 断点续传：加载已下载列表
    done_set = _load_done_set(channel_dir)
    disk_ids = _scan_disk_for_video_ids(channel_dir)
    done_set |= disk_ids
    disk_title_map = _build_disk_title_map(channel_dir)
    if done_set:
        print(f"已下载: {len(done_set)} 个，本次需处理约 {total - len(done_set)} 个\n")

    _perma_fail_set = _load_perma_fail_set(channel_dir)
    BOT_CIRCUIT_BREAKER = 5
    bot_fail_streak = 0

    for idx, (video_id, title) in enumerate(videos, 1):
        safe_title_display = _sanitize_filename(title)[:50]

        # 旧文件标题匹配
        safe_title_lower = _sanitize_filename(title).lower()
        if (video_id not in done_set and video_id not in _perma_fail_set
                and safe_title_lower in disk_title_map):
            existing_txt = disk_title_map[safe_title_lower]
            _backfill_video_id(existing_txt, video_id)
            done_set.add(video_id)
            skip_count += 1
            print(f"[{idx:4d}/{total}] ~ {safe_title_display:50s} [已下载]")
            continue

        # 已下载 / 永久失败
        if video_id in done_set or video_id in _perma_fail_set:
            skip_count += 1
            print(f"[{idx:4d}/{total}] ~ {safe_title_display:50s} [已下载]")
            continue

        # Bot 熔断
        if bot_fail_streak >= BOT_CIRCUIT_BREAKER:
            skip_count += 1
            print(f"[{idx:4d}/{total}] ~ {safe_title_display:50s} [跳过]")
            continue

        # 请求间隔
        if idx > 1 and args.delay > 0:
            time.sleep(random.uniform(0.5, 1.5) * args.delay)

        success, detail = download_subtitles(
            video_id, title, channel_dir, args.langs,
            auto_only=args.auto_only, manual_only=args.manual_only,
            cookiefile=args.cookiefile,
            cookiefrom_browser=args.cookiefrom_browser,
            delay=args.delay,
        )

        video_url = f"https://www.youtube.com/watch?v={video_id}"
        save_metadata(video_id, title, video_url, channel_dir,
                      "success" if success else "failed", detail)

        if success:
            success_count += 1
            bot_fail_streak = 0
            file_list = detail if isinstance(detail, list) else []
            langs_str = ", ".join(
                f.rsplit("[", 1)[-1].replace("].txt", "")
                for f in file_list[:3] if "[" in f)
            print(f"[{idx:4d}/{total}] + {safe_title_display:50s} [{langs_str}]")
        else:
            detail_str = detail if isinstance(detail, str) else str(detail)
            if detail_str == "无字幕":
                no_sub_count += 1
                bot_fail_streak = 0
                print(f"[{idx:4d}/{total}] ~ {safe_title_display:50s} [无字幕]")
            else:
                fail_count += 1
                if any(kw in detail_str.lower()
                       for kw in ("not a bot", "sign in", "challenge")):
                    bot_fail_streak += 1
                    if bot_fail_streak >= BOT_CIRCUIT_BREAKER:
                        remaining = total - idx
                        print(f"[{idx:4d}/{total}] x {safe_title_display:50s} "
                              f"[跳过剩余{remaining}个]")
                    else:
                        print(f"[{idx:4d}/{total}] x {safe_title_display:50s} "
                              f"[失败({bot_fail_streak}/{BOT_CIRCUIT_BREAKER})]")
                else:
                    bot_fail_streak = 0
                    print(f"[{idx:4d}/{total}] x {safe_title_display:50s} "
                          f"[{detail_str[:40]}]")

    # 汇总
    print(f"\n{'='*55}")
    print(f"  下载完成！")
    print(f"  成功: {success_count}  |  无字幕: {no_sub_count}")
    print(f"  失败: {fail_count}  |  已跳过: {skip_count}")
    print(f"  输出目录: {channel_dir}")
    print(f"{'='*55}\n")

    if success_count == 0 and skip_count < total:
        sys.exit(1)


if __name__ == "__main__":
    main()
