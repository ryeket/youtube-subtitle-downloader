"""
并行字幕下载器 — 同时下载多个频道，充分利用带宽。

用法:
    python run_parallel.py                     # 默认 3 并发
    python run_parallel.py --parallel 5        # 5 个频道同时跑
    python run_parallel.py --parallel 3 --max-videos 100
    python run_parallel.py --no-cookies        # 不用浏览器 cookie
    python run_parallel.py --force             # 强制全扫（即使已标记完成）

频道配置文件: channels.txt
  每行一个频道 URL，前面加 # 注释写频道名称。
  程序会自动标记 [OK]/[FAIL]，已完成的不重复跑。
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DOWNLOADER = SCRIPT_DIR / "download_subs.py"
CHANNELS_FILE = SCRIPT_DIR / "channels.txt"
LOG_DIR = SCRIPT_DIR / "logs"
SUBS_ROOT = SCRIPT_DIR / "yt_subs"

_active_downloads: dict[str, str] = {}
_active_lock = threading.Lock()


def log(msg: str):
    timestamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{timestamp}] {msg}", flush=True)


# ── 频道配置解析 ──────────────────────────────────

def parse_channels(force: bool = False) -> list[dict]:
    """解析 channels.txt，返回待下载频道列表。"""
    if not CHANNELS_FILE.exists():
        print(f"错误: 找不到 {CHANNELS_FILE}")
        print("请创建 channels.txt，每行一个 YouTube 频道 URL。")
        print("示例:")
        print("  # 频道名称（可选注释）")
        print("  https://www.youtube.com/@channelname")
        sys.exit(1)

    lines = CHANNELS_FILE.read_text(encoding="utf-8").splitlines()
    channels = []

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Skip non-URL lines
        if not (stripped.startswith("http") or stripped.startswith("@")):
            continue
        # Skip done channels
        if not force and ("# [OK]" in stripped):
            continue

        # Find name from comment above
        name = stripped
        for j in range(i - 1, -1, -1):
            prev = lines[j].strip()
            if prev.startswith("#"):
                raw = prev.lstrip("#").strip()
                # Strip status and progress
                raw = re.sub(r'\s*\[(OK|FAIL)\]\s*', '', raw)
                raw = re.sub(r':\s*\d+/\d+.*$', '', raw).strip()
                if raw:
                    name = raw
                break

        # Split URL and extra args
        clean = re.sub(r"\s*#\s*\[(OK|FAIL)\]\s*.*$", "", stripped).strip()
        parts = clean.split()
        url = parts[0] if parts else clean
        extra = parts[1:] if len(parts) > 1 else []
        channels.append({"name": name, "url": url, "extra": extra, "line_no": i, "lines": lines})

    return channels


# ── 字幕计数 ──────────────────────────────────────

def _sanitize(name):
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip(". ")


def count_existing_subs(channel_name: str) -> int:
    """统计某频道已下载的 .txt 字幕文件数。"""
    if not SUBS_ROOT.is_dir():
        return 0
    safe = _sanitize(channel_name)
    for d in SUBS_ROOT.iterdir():
        if not d.is_dir():
            continue
        if d.name == channel_name or _sanitize(d.name) == safe:
            return len([f for f in d.iterdir() if f.suffix == ".txt"])
    for d in SUBS_ROOT.iterdir():
        if d.is_dir() and len(channel_name) >= 3 and channel_name in d.name:
            return len([f for f in d.iterdir() if f.suffix == ".txt"])
    return 0


def _get_video_cache_total(url: str) -> int:
    """从 .video_cache 读取频道视频总数。"""
    cache_key = hashlib.md5(url.encode()).hexdigest()[:12]
    cache_file = SUBS_ROOT / ".video_cache" / f"{cache_key}.json"
    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            return len(data.get("videos", []))
        except Exception:
            pass
    return 0


# ── 频道状态标记 ─────────────────────────────────

def mark_status(line_no: int, success: bool, channel_url: str):
    """在 channels.txt 中标记 [OK] 或 [FAIL]。"""
    lines = CHANNELS_FILE.read_text(encoding="utf-8").splitlines()
    original = lines[line_no]
    cleaned = re.sub(r"\s*#\s*\[(OK|FAIL)\]\s*.*$", "", original).strip()
    today = datetime.now().strftime("%Y-%m-%d")
    if success:
        lines[line_no] = f"{cleaned}  # [OK] {today}"
    else:
        lines[line_no] = f"{cleaned}  # [FAIL] {today}"

    # Update comment line with progress
    update_progress_comment(line_no)

    CHANNELS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def update_progress_comment(line_no: int):
    """更新注释行的进度（如 # 频道名: 50/200 (25%)）。"""
    lines = CHANNELS_FILE.read_text(encoding="utf-8").splitlines()
    target = line_no - 1
    if target < 0:
        return
    prev = lines[target].strip()
    if not prev.startswith("#"):
        return

    ch_name = re.sub(r'^#\s*(?:\[OK\]|\[FAIL\])?\s*', '', prev).split(':')[0].strip()
    cmd_line = lines[line_no].strip()
    url = re.sub(r"\s*#\s*\[(OK|FAIL)\]\s*.*$", "", cmd_line).strip()
    url = url.split()[0] if url else url  # 只取 URL，去掉 --langs 等参数
    total = _get_video_cache_total(url)
    actual = count_existing_subs(ch_name)
    pct = min(int(actual / total * 100), 100) if total > 0 else 0

    if prev.startswith("# [OK]"):
        prefix = "# [OK] "
    elif prev.startswith("# [FAIL]"):
        prefix = "# [FAIL] "
    else:
        prefix = "# "

    new_comment = f"{prefix}{ch_name}: {actual}/{total} ({pct}%)"
    if new_comment != prev:
        lines[target] = new_comment
        CHANNELS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ── 进度监控线程 ──────────────────────────────────

def progress_monitor(stop_event: threading.Event):
    """后台线程：每 5 秒显示各频道进度。"""
    while not stop_event.is_set():
        stop_event.wait(5)
        with _active_lock:
            if not _active_downloads:
                continue
            parts = []
            for name, log_path in list(_active_downloads.items()):
                try:
                    with open(log_path, "rb") as f:
                        f.seek(0, 2)
                        size = f.tell()
                        if size < 80:
                            parts.append(f"{name}: 获取列表...")
                            continue
                        f.seek(max(0, size - 400))
                        tail = f.read().decode("utf-8", errors="replace")
                    m = re.search(r'\[\s*(\d+)/(\d+)\]', tail)
                    if m:
                        cur, tot = int(m.group(1)), int(m.group(2))
                        pct = int(cur / tot * 100) if tot > 0 else 0
                        parts.append(f"{name}: {cur}/{tot}({pct}%)")
                    elif "视频总数:" in tail or "频道:" in tail:
                        parts.append(f"{name}: 获取列表完成")
                    else:
                        parts.append(f"{name}: ...")
                except Exception:
                    parts.append(f"{name}: ...")
            sys.stdout.write(f"\r{'  |  '.join(parts)}\033[K")
            sys.stdout.flush()


# ── 频道排序 ──────────────────────────────────────

def _completion_pct(ch: dict) -> float:
    done = count_existing_subs(ch["name"])
    total = _get_video_cache_total(ch["url"])
    return done / total if total > 0 else 0.0


# ── 下载单个频道 ─────────────────────────────────

def download_channel(ch: dict, extra_args: list[str],
                     cookies_from_browser: str = "") -> bool:
    """启动子进程下载单个频道，返回是否真正有新增字幕。"""
    name = ch["name"]
    url = ch["url"]

    cmd = [sys.executable, str(DOWNLOADER), url]
    cmd += ch.get("extra", [])  # channel-specific args (e.g. --langs)
    cmd += extra_args
    if cookies_from_browser:
        cmd += ["--cookiefrom-browser", cookies_from_browser]

    log_file = LOG_DIR / f"{name[:40].replace(' ', '_')}.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)

    with _active_lock:
        _active_downloads[name] = str(log_file)

    start = time.time()
    subs_before = count_existing_subs(name)
    update_progress_comment(ch["line_no"])
    log(f"[START] {name} (已有 {subs_before} 个)")

    try:
        with open(log_file, "w", encoding="utf-8") as lf:
            result = subprocess.run(
                cmd, cwd=str(SCRIPT_DIR),
                stdout=lf, stderr=subprocess.STDOUT,
                timeout=86400,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
            )
        elapsed = time.time() - start
        subs_after = count_existing_subs(name)
        new_subs = max(0, subs_after - subs_before)

        if result.returncode == 0:
            if new_subs > 0:
                log(f"[OK] {name} +{new_subs} (共 {subs_after}, {elapsed / 60:.0f}min)")
                mark_status(ch["line_no"], True, url)
                return True
            else:
                log(f"[无新增] {name} (共 {subs_after}, {elapsed / 60:.0f}min)")
                update_progress_comment(ch["line_no"])
                return False
        else:
            log(f"[FAIL] {name} (exit {result.returncode}, {elapsed / 60:.0f}min)")
            mark_status(ch["line_no"], False, url)
            return False
    except subprocess.TimeoutExpired:
        log(f"[TIMEOUT] {name}")
        mark_status(ch["line_no"], False, url)
        return False
    except Exception as e:
        log(f"[FAIL] {name}: {e}")
        mark_status(ch["line_no"], False, url)
        return False
    finally:
        with _active_lock:
            _active_downloads.pop(name, None)


# ── 每日摘要 ──────────────────────────────────────

def _daily_summary(start_time: float, channels: list[dict],
                   results: dict[str, bool],
                   before_counts: dict[str, int]) -> str:
    elapsed = (time.time() - start_time) / 60
    new_total = 0
    lines = []
    details = []

    for ch in channels:
        name = ch["name"]
        before = before_counts.get(name, 0)
        after = count_existing_subs(name)
        new = max(0, after - before)
        new_total += new
        status = "[OK]" if results.get(name, False) else "[FAIL]"
        if new > 0:
            details.append((name, status, new, after))

    details.sort(key=lambda x: x[2], reverse=True)
    today = datetime.now().strftime("%Y-%m-%d")

    lines.append(f"字幕下载日报  {today}")
    lines.append(f"耗时: {elapsed:.0f}min  |  频道: {len(results)}  |  新增: {new_total} 个")
    lines.append("")
    if details:
        lines.append("活跃频道 (按增量):")
        for name, status, new, total in details[:20]:
            lines.append(f"  {status} {name[:35]:35s} +{new:4d}  (共{total})")
    else:
        lines.append("今日无新增字幕。")

    failed = [ch["name"] for ch in channels if not results.get(ch["name"], False)]
    if failed:
        lines.append("")
        lines.append(f"失败: {len(failed)} 个频道")
        for f in failed:
            lines.append(f"  [FAIL] {f}")

    summary = "\n".join(lines)
    summary_path = LOG_DIR / f"summary_{today.replace('-', '')}.txt"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(summary + "\n", encoding="utf-8")
    return summary


# ── 预取缓存 ──────────────────────────────────────

def _prefetch_caches(channels: list[dict], cookies: str):
    """逐个获取未缓存的频道视频列表（避免并发限流）。"""
    log(f"预热: 逐个获取视频列表（{len(channels)} 个频道）...")
    ok = skip = 0
    for i, ch in enumerate(channels):
        if _get_video_cache_total(ch["url"]) > 0:
            ok += 1; skip += 1
            sys.stdout.write(f"\r  缓存:{i+1}/{len(channels)} (成功 {ok}, 跳过 {skip})")
            sys.stdout.flush()
            continue
        cmd = [sys.executable, str(DOWNLOADER), ch["url"], "--cache-only"]
        if cookies:
            cmd += ["--cookiefrom-browser", cookies]
        try:
            subprocess.run(cmd, check=False, cwd=str(SCRIPT_DIR),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=120)
            ok += 1
        except Exception:
            pass
        sys.stdout.write(f"\r  缓存:{i+1}/{len(channels)} (成功 {ok})")
        sys.stdout.flush()
    sys.stdout.write("\n")
    log(f"预热完成: {ok}/{len(channels)} 个频道列表已缓存 ({skip} 跳过)")


# ── 主入口 ────────────────────────────────────────

def main():
    start_time = time.time()
    parser = argparse.ArgumentParser(description="并行字幕下载器 — 多频道同时下载")
    parser.add_argument("--parallel", "-p", type=int, default=3,
                        help="并发频道数 (default: 3)")
    parser.add_argument("--max-videos", type=int, default=0,
                        help="每频道最多下载视频数 (0=不限)")
    parser.add_argument("--delay", type=float, default=60,
                        help="视频间延迟秒数 (default: 60)")
    parser.add_argument("--cookiefrom-browser", default="",
                        help="从浏览器读取 cookie (chrome/edge/firefox)")
    parser.add_argument("--no-cookies", action="store_true",
                        help="不使用浏览器 cookie")
    parser.add_argument("--stagger", type=int, default=30,
                        help="线程错开启动间隔秒数 (default: 30)")
    parser.add_argument("--force", "-f", action="store_true",
                        help="强制全扫（即使已标记 [OK]）")
    args = parser.parse_args()

    channels = parse_channels(force=args.force)

    # 统计总数
    all_lines = CHANNELS_FILE.read_text(encoding="utf-8").splitlines()
    total_channels = sum(1 for l in all_lines
                         if l.strip().startswith("http") or l.strip().startswith("@"))

    if not channels:
        if total_channels > 0:
            answer = input(f"\n全部 {total_channels} 个频道已标记完成，是否强制全扫？[y/N]: ").strip().lower()
            if answer == 'y':
                channels = parse_channels(force=True)
            else:
                print("已取消。"); return
        else:
            print("channels.txt 为空，请添加频道 URL。"); return
    elif len(channels) < total_channels and len(channels) <= 3:
        answer = input(
            f"\n待处理: {len(channels)} 个，已完成: {total_channels - len(channels)} 个"
            f"（共 {total_channels} 个）\n是否强制全扫？[y/N]: ").strip().lower()
        if answer == 'y':
            channels = parse_channels(force=True)
            log(f"强制全扫模式：{len(channels)} 个频道")

    if not channels:
        print("所有频道已完成！"); return

    # 按完成度排序
    channels.sort(key=_completion_pct, reverse=True)
    log("频道按完成度排序 (高→低):")
    for ch in channels[:5]:
        pct = _completion_pct(ch)
        log(f"  {pct:.0%}  {ch['name'][:40]}")

    extra_args = ["--delay", str(args.delay)]
    if args.max_videos > 0:
        extra_args += ["--max-videos", str(args.max_videos)]

    cookies = "" if args.no_cookies else args.cookiefrom_browser

    # 记录下载前状态
    before_counts = {}
    for ch in channels:
        before_counts[ch["name"]] = count_existing_subs(ch["name"])

    log(f"待下载: {len(channels)} 个频道，并发 {args.parallel}")
    if cookies:
        log(f"Cookie: {cookies}")
    log("=" * 50)

    # 预取缓存
    _prefetch_caches(channels, cookies)
    log("=" * 50)

    # 启动进度监控
    stop_monitor = threading.Event()
    monitor_thread = threading.Thread(target=progress_monitor, args=(stop_monitor,), daemon=True)
    monitor_thread.start()

    # 线程池下载
    from concurrent.futures import ThreadPoolExecutor, as_completed

    with ThreadPoolExecutor(max_workers=args.parallel) as executor:
        futures = {}
        for i, ch in enumerate(channels):
            futures[executor.submit(download_channel, ch, extra_args, cookies)] = ch
            if i < len(channels) - 1 and args.stagger > 0:
                time.sleep(args.stagger)

        done = failed = 0
        channel_results: dict[str, bool] = {}
        for future in as_completed(futures):
            ch = futures[future]
            try:
                ok = future.result()
                channel_results[ch["name"]] = ok
                if ok: done += 1
                else: failed += 1
            except Exception:
                channel_results[ch["name"]] = False
                failed += 1
            log(f"进度: {done + failed}/{len(channels)} (OK{done} FAIL{failed})")

    stop_monitor.set()
    monitor_thread.join(timeout=2)
    sys.stdout.write("\n")
    sys.stdout.flush()

    log(f"\n完成: OK{done} FAIL{failed}")
    if failed > 0:
        log("失败频道已标记 [FAIL]，修复后重新运行即可自动重试。")

    # 每日摘要
    summary = _daily_summary(start_time, channels, channel_results, before_counts)
    log("\n" + summary)


if __name__ == "__main__":
    main()
