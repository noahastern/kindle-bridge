"""File books, articles, videos and notes for KOReader."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import summaries
from settings import STATE, LIBRARY
WORK = STATE / "work"
INBOX = STATE / "inbox"
LEDGER = STATE / "ledger.json"

UVX = "uvx"
WHISPER = "whisper"
NODE = shutil.which("node")

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"

SUPPORTED = {".epub", ".pdf", ".mobi", ".azw", ".azw3", ".cbz", ".cbr", ".djvu", ".fb2", ".txt",
             ".rtf", ".docx", ".odt", ".html", ".htm"}
CATEGORIES = ("YouTube", "Articles", "Books", "Documents", "Comics")
MAX_DOWNLOAD = 1024 ** 3

MIN_ARTICLE_WORDS = 120
YOUTUBE_RETRY_WAITS = (900, 2700, 5400)  # YouTube's rate limits usually clear on their own.


class NeedsHelp(Exception):
    """A user-facing error while importing an item."""


def emit(status: str, **fields) -> None:
    print(json.dumps({"status": status, **fields}, ensure_ascii=False))


def alert(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


@contextlib.contextmanager
def locked(name: str):
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / f"{name}.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


# Naming and filing ------------------------------------------------------------------------------

def clean_name(text: str, limit: int = 110) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(c for c in text if unicodedata.category(c) not in {"Cc", "Cf", "Cs", "So", "Sk"})
    text = re.sub(r'[/\\:*?"<>|]+', " ", text.replace(":", " -"))
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    return text[:limit].rsplit(" ", 1)[0].strip(" .-_") if len(text) > limit else text


def title_from_filename(name: str) -> str:
    stem = Path(name).stem
    return clean_name(re.sub(r"[_]+|(?<=[a-z0-9])-(?=[a-z0-9])", " ", stem)) or "Untitled"


def shelf_path(category: str, author: str, title: str, suffix: str) -> Path:
    author, title = clean_name(author, 50), clean_name(title) or "Untitled"
    stem = f"{author} - {title}" if author else title
    folder = LIBRARY / category
    candidate, number = folder / f"{stem}{suffix}", 2
    while candidate.exists():
        candidate, number = folder / f"{stem} ({number}){suffix}", number + 1
    return candidate


def place(source: Path, category: str, author: str, title: str, suffix: str) -> Path:
    with locked("shelf"):
        destination = shelf_path(category, author, title, suffix)
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.parent / f".{uuid.uuid4().hex}.partial"
        shutil.copyfile(source, partial)
        os.chmod(partial, 0o600)
        os.replace(partial, destination)
    return destination


def read_ledger() -> dict:
    try:
        return json.loads(LEDGER.read_text())
    except (OSError, ValueError):
        return {}


def already_filed(key: str) -> Path | None:
    entry = read_ledger().get(key)
    path = LIBRARY / entry["path"] if entry else None
    return path if path and path.exists() else None


def remember(key: str, path: Path) -> None:
    with locked("ledger"):
        ledger = read_ledger()
        ledger[key] = {"path": path.relative_to(LIBRARY).as_posix(),
                       "added": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        temporary = LEDGER.with_suffix(".tmp")
        temporary.write_text(json.dumps(ledger, indent=1, ensure_ascii=False))
        os.replace(temporary, LEDGER)


def describe(path: Path) -> str:
    return path.stem


STYLE = """
body { line-height: 1.45; }
h1 { font-size: 1.5em; margin: 0 0 .3em; }
h2 { font-size: 1.15em; margin: 1.6em 0 .5em; }
p { margin: 0 0 .8em; text-indent: 0; }
.section { margin: 1.5em 0 .5em; page-break-after: avoid; }
.byline { margin-bottom: .2em; }
.source { font-size: .8em; margin-bottom: 2em; word-break: break-all; }
"""


def md_to_xhtml(text: str) -> str:
    import markdown
    escaped = text.replace("&", "&amp;").replace("<", "&lt;")
    return markdown.markdown(escaped, extensions=["tables", "sane_lists"], output_format="xhtml")


def write_epub(destination: Path, title: str, author: str, body: str, source: str = "", date: str = "") -> None:
    from ebooklib import epub
    book = epub.EpubBook()
    book.set_identifier("urn:sha1:" + hashlib.sha1(f"{source}|{title}".encode()).hexdigest())
    book.set_title(title)
    book.set_language("en")
    if author:
        book.add_author(author)
    style = epub.EpubItem(uid="style", file_name="style.css", media_type="text/css", content=STYLE)
    book.add_item(style)

    byline = " · ".join(part for part in (author, date) if part)
    front = f"<h1>{html.escape(title)}</h1>"
    if byline:
        front += f'<p class="byline">{html.escape(byline)}</p>'
    if source:
        front += f'<p class="source">{html.escape(source)}</p>'

    text = re.sub(r"<p><strong>([^<]*)</strong></p>", r'<p class="section"><strong>\1</strong></p>', md_to_xhtml(body))
    toc, counter = [], 0

    def anchor(match: re.Match) -> str:
        nonlocal counter
        counter += 1
        label = re.sub(r"<[^>]+>", "", match.group(1))
        toc.append(epub.Link(f"text.xhtml#s{counter}", html.unescape(label), f"s{counter}"))
        return f'<h2 id="s{counter}">{match.group(1)}</h2>'

    text = re.sub(r"<h2>(.*?)</h2>", anchor, text, flags=re.DOTALL)
    chapter = epub.EpubHtml(title=title, file_name="text.xhtml", lang="en")
    chapter.content = f"<html><body>{front}{text}</body></html>"
    chapter.add_item(style)
    book.add_item(chapter)
    spine = [chapter]
    toc = toc or [epub.Link("text.xhtml", title, "start")]

    book.toc = toc
    book.spine = spine
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    epub.write_epub(str(destination), book)


# Files ------------------------------------------------------------------------------------------

def page_url(page: str) -> str:
    """The article's own address from a saved page (canonical link or og:url), if it has one."""
    for pattern in (r'<link[^>]+rel=["\']canonical["\'][^>]*href=["\']([^"\']+)',
                    r'<link[^>]+href=["\']([^"\']+)["\'][^>]*rel=["\']canonical',
                    r'<meta[^>]+property=["\']og:url["\'][^>]*content=["\']([^"\']+)',
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]*property=["\']og:url'):
        if match := re.search(pattern, page, re.I):
            return match.group(1)
    return ""


def add_file(path: Path, original: str, title: str | None, author: str | None, category: str | None, summarize: bool = False) -> dict:
    suffix = path.suffix.lower() or Path(original).suffix.lower()
    if suffix not in SUPPORTED and not (summarize and suffix == ".md"):
        raise NeedsHelp(f"KOReader can't read {suffix or 'this kind of'} files")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    key = ("summary:" if summarize else "") + f"file:{digest}"
    if existing := already_filed(key):
        return {"status": "already", "title": describe(existing), "path": str(existing)}
    if suffix in {".html", ".htm"}:
        # A saved web page (often a share from the phone): keep only the article, like a link.
        page = path.read_text(errors="replace")
        try:
            result = add_article(page, page_url(page), title, author, category, summarize)
        except NeedsHelp:
            if summarize:
                raise
            result = None  # nothing article-like in it; file the page as it is
        if result:
            remember(key, Path(result["path"]))
            return result
    if summarize:
        result = add_text(summaries.file_text(path), title or title_from_filename(original),
                          author or "", "", category or "Documents", True)
        remember(key, Path(result["path"]))
        return result
    default = "Comics" if suffix in {".cbz", ".cbr"} else "Documents"
    destination = place(path, category or default, author or "", title or title_from_filename(original), suffix)
    remember(key, destination)
    return {"status": "added", "title": destination.stem, "path": str(destination)}


# Web pages and linked files ---------------------------------------------------------------------

def download(url: str, folder: Path) -> tuple[Path | None, str, str, str]:
    """Returns (file, original name, html, final URL). Exactly one of file and html is set."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=60) as response:
        final_url = response.geturl()
        kind = response.headers.get_content_type()
        disposition = response.headers.get_filename() or ""
        name = Path(urllib.parse.unquote(urllib.parse.urlsplit(final_url).path)).name
        name = Path(disposition).name or name
        suffix = Path(name).suffix.lower()
        by_type = {"application/pdf": ".pdf", "application/epub+zip": ".epub"}.get(kind)
        if suffix in SUPPORTED - {".html", ".htm"} or by_type:
            if by_type and suffix != by_type:
                name, suffix = f"{name or 'download'}{by_type}", by_type
            target = folder / f"download{suffix}"
            size = 0
            with target.open("wb") as stream:
                while block := response.read(1024 * 256):
                    size += len(block)
                    if size > MAX_DOWNLOAD:
                        raise NeedsHelp("the file is over 1 GB")
                    stream.write(block)
            return target, name, "", final_url
        if kind not in {"text/html", "application/xhtml+xml"}:
            raise NeedsHelp(f"the link returned {kind}, which isn't a page or a supported file")
        raw = response.read(30 * 1024 * 1024)
        charset = response.headers.get_content_charset() or "utf-8"
        return None, name, raw.decode(charset, errors="replace"), final_url


def add_article(page: str, url: str, title: str | None, author: str | None, category: str | None, summarize: bool = False) -> dict:
    import trafilatura
    from trafilatura.metadata import extract_metadata
    body = trafilatura.extract(page, url=url or None, output_format="markdown", include_tables=True,
                               include_images=False, include_links=False, include_formatting=True,
                               include_comments=False, favor_precision=True) or ""
    if len(body.split()) < MIN_ARTICLE_WORDS:
        raise NeedsHelp("the page's text couldn't be extracted, so it may need a browser or be behind a paywall")
    meta = extract_metadata(page, default_url=url)
    host = urllib.parse.urlsplit(url).hostname or ""
    host = re.sub(r"^www\.", "", host)
    site = clean_name(getattr(meta, "sitename", "") or host, 50)
    page_title = title or clean_name(getattr(meta, "title", "") or "") or "Untitled article"
    if summarize:
        return add_text(body, page_title, author or site, url, category or "Articles", True)
    writer = getattr(meta, "author", "") or ""
    date = getattr(meta, "date", "") or ""
    with tempfile.TemporaryDirectory(prefix="kindle-article-") as scratch:
        epub_path = Path(scratch) / "article.epub"
        byline = " · ".join(part for part in (writer, site) if part)
        write_epub(epub_path, page_title, byline, body, source=url, date=date)
        destination = place(epub_path, category or "Articles", author if author is not None else site,
                            page_title, ".epub")
    return {"status": "added", "title": destination.stem, "path": str(destination),
            "words": len(body.split())}


def add_url(url: str, title: str | None, author: str | None, category: str | None, summarize: bool = False) -> dict:
    canonical = urllib.parse.urlsplit(url)._replace(fragment="").geturl()
    key = ("summary:" if summarize else "") + f"url:{canonical}"
    if existing := already_filed(key):
        return {"status": "already", "title": describe(existing), "path": str(existing)}
    with tempfile.TemporaryDirectory(prefix="kindle-download-") as scratch:
        try:
            path, name, page, final_url = download(url, Path(scratch))
        except (OSError, ValueError) as error:
            raise NeedsHelp(f"the link couldn't be opened ({error})") from error
        result = (add_file(path, name, title, author, category, summarize) if path
                  else add_article(page, final_url, title, author, category, summarize))
    if result["status"] == "added":
        remember(key, Path(result["path"]))
    return result


def add_text(body: str, title: str, author: str, source: str, category: str, summarize: bool = False) -> dict:
    if not body.strip():
        raise NeedsHelp("there was no text to save")
    if summarize:
        body = summaries.summarize(body)
        title = "Summary - " + title
        body = "*AI-generated summary. Check important details against the source.*\n\n" + body
    with tempfile.TemporaryDirectory(prefix="kindle-text-") as scratch:
        epub_path = Path(scratch) / "text.epub"
        write_epub(epub_path, title, author, body, source=source)
        destination = place(epub_path, category, author, title, ".epub")
    if source and not summarize and category != "YouTube":
        remember(f"url:{source}", destination)
    return {"status": "added", "title": destination.stem, "path": str(destination),
            "words": len(body.split())}


# YouTube ----------------------------------------------------------------------------------------

def youtube_id(url: str) -> str | None:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.").removeprefix("music.")
    if host == "youtu.be":
        candidate = parts.path.strip("/").split("/")[0]
    elif host in {"youtube.com", "youtube-nocookie.com"}:
        query = urllib.parse.parse_qs(parts.query)
        if "v" in query:
            candidate = query["v"][0]
        else:
            match = re.match(r"/(?:shorts|live|embed|v)/([\w-]+)", parts.path)
            candidate = match.group(1) if match else ""
    else:
        return None
    return candidate if re.fullmatch(r"[\w-]{11}", candidate or "") else None


def is_youtube(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def enqueue_video(url: str, video_id: str, summarize: bool = False) -> dict:
    key = ("summary:" if summarize else "") + f"youtube:{video_id}"
    if existing := already_filed(key):
        return {"status": "already", "title": describe(existing), "path": str(existing)}
    if summarize:
        summaries.config()
    if not all(shutil.which(tool) for tool in (UVX, WHISPER, "node", "ffmpeg")):
        raise NeedsHelp("Video needs uvx, whisper, node and ffmpeg")
    job_id = f"v{video_id}-{uuid.uuid4().hex[:6]}".replace("_", "x")  # Video IDs can start with a dash.
    folder = WORK / job_id
    folder.mkdir(parents=True)
    (folder / "job.json").write_text(json.dumps({"url": f"https://www.youtube.com/watch?v={video_id}", "key": key, "summarize": summarize}))
    python, script = sys.executable, str(Path(__file__).resolve())
    with (folder / "job.log").open("a") as log:
        subprocess.Popen([python, script, "run-job", job_id], start_new_session=True, cwd=folder,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    return {"status": "queued", "job": job_id,
            "message": "Transcribing in the background."}


def media_env():
    return {k: v for k, v in os.environ.items() if not k.startswith("BRIDGE_LLM_")}


def fetch_audio(url: str, folder: Path) -> tuple[Path, dict]:
    command = [UVX, "--from", "yt-dlp[default]@latest", "yt-dlp", "--js-runtimes", f"node:{NODE}", "--no-playlist",
               "--no-progress", "--write-info-json", "--no-write-playlist-metafiles", "-f", "ba/b",
               "-o", "audio.%(ext)s", url]
    for wait in (*YOUTUBE_RETRY_WAITS, None):
        process = subprocess.run(command, cwd=folder, env=media_env(), capture_output=True, text=True, timeout=1800)
        if process.returncode == 0:
            break
        last_line = (process.stderr.strip().splitlines() or ["yt-dlp failed"])[-1][:200]
        if not re.search(r"not a bot|HTTP Error 429|Too Many Requests", process.stderr, re.IGNORECASE):
            raise RuntimeError(last_line)
        if wait is None:
            raise RuntimeError("YouTube kept asking the computer to prove it isn't a bot, even after waiting about 2.5 hours.")
        print(f"YouTube is rate limiting this address. Trying again in {wait // 60} minutes.", flush=True)
        time.sleep(wait)
    audio = next(path for path in folder.glob("audio.*") if not path.name.endswith(".info.json"))
    return audio, json.loads(next(folder.glob("*.info.json")).read_text())


def transcribe(audio: Path, folder: Path, info: dict) -> list[dict]:
    hint = f"{info.get('title', '')}. {info.get('channel') or info.get('uploader') or ''}."[:400]
    with locked("gpu"):
        subprocess.run(
            [WHISPER, str(audio), "--model", os.getenv("BRIDGE_WHISPER", "base"), "--device", os.getenv("BRIDGE_DEVICE", "cpu"), "--language", "en", "--task", "transcribe",
             "--output_format", "json", "--output_dir", str(folder), "--verbose", "False",
             "--condition_on_previous_text", "False", "--initial_prompt", hint],
            check=True, env=media_env(), capture_output=True, text=True, timeout=7200)
    data = json.loads((folder / f"{audio.stem}.json").read_text())
    return [{"start": s["start"], "end": s["end"], "text": s["text"].strip()} for s in data["segments"] if s["text"].strip()]


def run_video_job(job_id: str) -> None:
    folder = WORK / job_id
    job = json.loads((folder / "job.json").read_text())
    url = job["url"]
    title = url
    try:
        started = time.time()
        for old in WORK.iterdir():
            if old != folder and old.is_dir() and time.time() - old.stat().st_mtime > 14 * 86400:
                shutil.rmtree(old, ignore_errors=True)
        print("Downloading audio", flush=True)
        audio, info = fetch_audio(url, folder)
        title = info.get("title") or url
        print(f"Transcribing {title} ({info.get('duration_string', '?')})", flush=True)
        segments = transcribe(audio, folder, info)
        if not segments:
            raise RuntimeError("the transcript came back empty")
        print(f"Transcribed {sum(len(s['text'].split()) for s in segments)} words in {time.time() - started:.0f}s", flush=True)
        paragraphs = [" ".join(item["text"] for item in segments[i:i+8]) for i in range(0, len(segments), 8)]
        result = add_text("\n\n".join(paragraphs), title, info.get("channel") or "", url,
                          "YouTube", job.get("summarize", False))
        remember(job["key"], Path(result["path"]))
        alert(f"Finished processing: {result['title']}")
        shutil.rmtree(folder, ignore_errors=True)
    except Exception as error:
        detail = getattr(error, "stderr", "") or str(error)
        print(f"Job failed: {error}\n{detail}", file=sys.stderr, flush=True)
        short = str(detail).strip().splitlines()[-1][:220] if str(detail).strip() else type(error).__name__
        alert(f"Couldn't put that video on your Kindle: {clean_name(str(title), 100)}. {short} Details are in {folder} on the computer.")
        raise


# Shares from the iPhone -------------------------------------------------------------------------

def mark_share(share: str | None) -> None:
    if share and re.fullmatch(r"[0-9a-f]{32}", share) and (INBOX / share).is_dir():
        (INBOX / share / "handled").touch()


def finish_share(share: str | None, result: dict) -> None:
    mark_share(share)
    if not share:
        return
    if result["status"] == "added":
        alert(f"Finished processing: {result['title']}. It's ready for your Kindle now.")
    elif result["status"] == "already":
        alert(f"Already on your Kindle shelf: {result['title']}. Nothing new to sync.")


def shared_text_title(text: str) -> str:
    """A title for shared text: its first non-empty line, trimmed."""
    first = next((line.strip(" #*>-\t") for line in text.splitlines() if line.strip()), "")
    return clean_name(first, 80) or "Shared text"


def dispatch(share: str) -> None:
    folder = INBOX / share
    meta = json.loads((folder / "meta.json").read_text())
    summarize = meta.get("summarize", False)
    what = meta.get("url") or meta.get("filename") or "the text you shared"
    try:
        if meta.get("url"):
            url = meta["url"]
            if is_youtube(url):
                video = youtube_id(url)
                if not video:
                    raise NeedsHelp("that YouTube link is a channel or playlist, not a single video")
                result = enqueue_video(url, video, summarize)
            else:
                result = add_url(url, None, None, None, summarize)
        elif meta.get("file"):
            result = add_file(folder / meta["file"], meta.get("filename") or meta["file"], None, None, None, summarize)
        elif meta.get("text_file"):
            body = (folder / meta["text_file"]).read_text()
            result = add_text(body, "Shared note" if summarize else shared_text_title(body), "", "", "Documents", summarize)
        else:
            raise NeedsHelp("nothing was shared")
        finish_share(share, result)
    except (NeedsHelp, summaries.SummaryError) as error:
        alert(f"Couldn't put that on your Kindle: {str(what)[:160]}. {str(error)[:1].upper()}{str(error)[1:]}.")
    except Exception as error:  # never let a share fail silently
        alert(f"Couldn't put that on your Kindle: {str(what)[:160]}. Something went wrong on the computer "
              f"({type(error).__name__}).")
        raise
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# Command line -----------------------------------------------------------------------------------

def command_add(args) -> int:
    target = args.target.strip()
    path = Path(target).expanduser()
    if re.match(r"https?://", target, re.IGNORECASE):
        if is_youtube(target):
            video = youtube_id(target)
            if not video:
                raise NeedsHelp("that YouTube link isn't a single video, such as a channel or playlist")
            result = enqueue_video(target, video, args.summarize)
        else:
            result = add_url(target, args.title, args.author, args.category, args.summarize)
    elif path.is_file():
        result = add_file(path, args.original_name or path.name, args.title, args.author, args.category, args.summarize)
    else:
        raise NeedsHelp("that is neither a web link nor a file on the computer")
    finish_share(args.share, result)
    emit(**result)
    return 0


def command_add_text(args) -> int:
    body = Path(args.file).read_text() if args.file else sys.stdin.read()
    result = add_text(body, args.title, args.author or "", args.source or "", args.category or "Documents", args.summarize)
    finish_share(args.share, result)
    emit(**result)
    return 0


def command_list(args) -> int:
    files = [p for p in LIBRARY.rglob("*") if p.is_file() and not p.name.startswith(".")]
    files.sort(key=lambda p: p.stat().st_ctime, reverse=True)
    emit("ok", count=len(files), recent=[p.relative_to(LIBRARY).as_posix() for p in files[:args.n]])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="kindle", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="file a link or local file")
    add.add_argument("target")
    add.add_argument("--title")
    add.add_argument("--author")
    add.add_argument("--category", choices=CATEGORIES)
    add.add_argument("--original-name")
    add.add_argument("--share")
    add.set_defaults(run=command_add)

    text = commands.add_parser("add-text", help="make an EPUB from Markdown on stdin or in a file")
    text.add_argument("--title", required=True)
    text.add_argument("--author")
    text.add_argument("--source")
    text.add_argument("--category", choices=CATEGORIES)
    text.add_argument("--file")
    text.add_argument("--share")
    text.set_defaults(run=command_add_text)

    for command in (add, text):
        command.add_argument("--summarize", action="store_true", help="Save an AI summary instead of the full item")

    recent = commands.add_parser("list", help="show recently added items")
    recent.add_argument("-n", type=int, default=15)
    recent.set_defaults(run=command_list)

    job = commands.add_parser("run-job", help=argparse.SUPPRESS)
    job.add_argument("job")
    job.set_defaults(run=lambda a: run_video_job(a.job) or 0)

    args = parser.parse_args()
    try:
        return args.run(args)
    except (NeedsHelp, summaries.SummaryError) as error:
        emit("needs_help", message=str(error))
        return 2


if __name__ == "__main__":
    sys.exit(main())
