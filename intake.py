import json
import re
import secrets
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
import summaries
from kindle import INBOX, MAX_DOWNLOAD as MAX_UPLOAD, dispatch

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
worker = ThreadPoolExecutor(max_workers=1)


@app.get("/")
def home():
    return FileResponse(Path(__file__).with_name("send.html"))


@app.post("/api/kindle/share", status_code=202)
async def share(
    url: str | None = Form(default=None),
    text: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    summarize: bool = Form(default=False),
    key: str = Form(default=""),
    authorization: str = Header(default=""),
):
    supplied = authorization.removeprefix("Bearer ") if authorization else key
    if not supplied.isascii() or not secrets.compare_digest(supplied, app.state.sender):
        raise HTTPException(status_code=403, detail="Check your sender key")
    url, text = (url or "").strip(), (text or "").strip()
    if not url and re.fullmatch(r"https?://\S+", text):
        url, text = text, ""
    if url and not re.fullmatch(r"https?://\S+", url):
        text, url = f"{url}\n{text}".strip(), ""
    has_file = bool(file and file.filename)
    if has_file and (url or text):
        raise HTTPException(status_code=422, detail="Send a file or text separately")
    if not (url or text or has_file):
        raise HTTPException(status_code=422, detail="Nothing was shared")

    if summarize:
        try:
            summaries.config()
        except summaries.SummaryError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from None

    share_id = uuid.uuid4().hex
    folder = INBOX / share_id
    folder.mkdir(parents=True)
    meta: dict = {"summarize": summarize}
    try:
        if url:
            meta["url"] = url
        if text:
            (folder / "shared-text.txt").write_text(text)
            meta["text_file"] = "shared-text.txt"
        if has_file:
            original = Path(file.filename.replace("\\", "/")).name[:200] or "shared-file"
            suffix = re.sub(r"[^A-Za-z0-9.]", "", Path(original).suffix)[:12]
            stored = f"shared-file{suffix}"
            size = 0
            with (folder / stored).open("wb") as stream:
                while block := await file.read(1024 * 256):
                    size += len(block)
                    if size > MAX_UPLOAD:
                        raise HTTPException(status_code=413, detail="That file is over 1 GB")
                    stream.write(block)
            meta["file"], meta["filename"] = stored, original
        (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False))
        worker.submit(dispatch, share_id)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"ok": True, "share": share_id}
