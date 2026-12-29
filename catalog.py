"""Read-only OPDS for KOReader."""
import secrets
from settings import LIBRARY
import hashlib
import os
import shutil
from datetime import datetime, timezone
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape, quoteattr

FEED_TYPE = "application/atom+xml;profile=opds-catalog;kind=acquisition;charset=utf-8"
ACQUISITION = "http://opds-spec.org/acquisition/open-access"
TYPES = {
    ".epub": "application/epub+zip",
    ".pdf": "application/pdf",
    ".mobi": "application/x-mobipocket-ebook",
    ".azw": "application/vnd.amazon.ebook",
    ".azw3": "application/vnd.amazon.ebook",
    ".cbz": "application/vnd.comicbook+zip",
    ".cbr": "application/vnd.comicbook-rar",
    ".djvu": "image/vnd.djvu",
    ".fb2": "application/x-fictionbook+xml",
    ".txt": "text/plain",
    ".rtf": "application/rtf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".html": "text/html",
    ".htm": "text/html",
}


def iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def shelf(folder: str = "") -> list[dict]:
    root = LIBRARY / folder if folder else LIBRARY
    items = []
    for directory, subdirs, files in os.walk(root):
        subdirs[:] = [d for d in subdirs if not d.startswith(".")]
        for name in files:
            path = Path(directory) / name
            kind = TYPES.get(path.suffix.lower())
            if name.startswith(".") or not kind or path.is_symlink():
                continue
            info = path.stat()
            author, separator, title = path.stem.partition(" - ")
            relative = path.relative_to(LIBRARY)
            items.append({
                "title": title if separator else path.stem,
                "author": author if separator else "",
                "href": "/files/" + quote(relative.as_posix()),
                "type": kind,
                "size": info.st_size,
                "added": info.st_ctime,
                "category": relative.parts[0] if len(relative.parts) > 1 else "",
            })
    items.sort(key=lambda item: (-item["added"], item["href"]))
    return items


def render(items: list[dict], title: str, path: str) -> bytes:
    newest = items[0]["added"] if items else 0
    entries = []
    for item in items:
        author = f"<author><name>{escape(item['author'])}</name></author>" if item["author"] else ""
        category = (f"<category term={quoteattr(item['category'])} label={quoteattr(item['category'])}/>"
                    if item["category"] else "")
        entries.append(
            f"<entry><title>{escape(item['title'])}</title>"
            f"<id>urn:sha1:{hashlib.sha1(item['href'].encode()).hexdigest()}</id>"
            f"<updated>{iso(item['added'])}</updated>{author}{category}"
            f"<link rel={quoteattr(ACQUISITION)} href={quoteattr(item['href'])} "
            f"type={quoteattr(item['type'])} length=\"{item['size']}\"/></entry>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opds="http://opds-spec.org/2010/catalog">'
        f"<id>urn:kindle-library:{quote(path)}</id><title>{escape(title)}</title>"
        f"<updated>{iso(newest)}</updated>"
        f"<link rel=\"self\" href={quoteattr(path)} type={quoteattr(FEED_TYPE)}/>"
        + "".join(entries) + "</feed>"
    ).encode()


class Handler(BaseHTTPRequestHandler):
    server_version = "KindleOPDS/1.0"
    sys_version = ""

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.respond(send_body=False)

    def do_GET(self):
        self.respond(send_body=True)

    def respond(self, send_body: bool):
        auth = self.headers.get("Authorization", "")
        if not auth.isascii() or not secrets.compare_digest(auth, self.server.auth):
            self.send_error(403)
            return
        path = unquote(urlsplit(self.path).path)
        if path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/opds")
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif path == "/healthz":
            self.send_bytes(b"ok\n", "text/plain", send_body)
        elif path == "/opds" or path.startswith("/opds/"):
            self.send_feed(path.removeprefix("/opds").strip("/"), send_body)
        elif path.startswith("/files/"):
            self.send_library_file(path.removeprefix("/files/"), send_body)
        else:
            self.send_error(404)

    def send_feed(self, folder: str, send_body: bool):
        if folder and (folder.startswith(".") or "/" in folder or (LIBRARY / folder).is_symlink() or not (LIBRARY / folder).is_dir()):
            self.send_error(404)
            return
        items = shelf(folder)
        fingerprint = "\n".join(f"{i['href']}|{i['added']}|{i['size']}" for i in items)
        etag = f'"{hashlib.sha1(fingerprint.encode()).hexdigest()}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        body = render(items, f"Kindle library: {folder}" if folder else "Kindle library",
                      f"/opds/{quote(folder)}" if folder else "/opds")
        self.send_bytes(body, FEED_TYPE, send_body, {"ETag": etag})

    def send_library_file(self, relative: str, send_body: bool):
        target = (LIBRARY / relative).resolve()
        hidden = any(part.startswith(".") for part in Path(relative).parts)
        if (hidden or target != LIBRARY / relative or not target.is_relative_to(LIBRARY) or not target.is_file()
                or target.suffix.lower() not in TYPES):
            self.send_error(404)
            return
        info = target.stat()
        self.send_response(200)
        self.send_header("Content-Type", TYPES[target.suffix.lower()])
        self.send_header("Content-Length", str(info.st_size))
        self.send_header("Last-Modified", formatdate(info.st_mtime, usegmt=True))
        self.end_headers()
        if send_body:
            with target.open("rb") as stream:
                shutil.copyfileobj(stream, self.wfile, 1024 * 256)

    def send_bytes(self, body: bytes, kind: str, send_body: bool, headers: dict | None = None):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if send_body:
            self.wfile.write(body)
