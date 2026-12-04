# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = [
#   "kokoro-onnx>=0.4",
#   "ebooklib>=0.18",
#   "beautifulsoup4>=4.12",
#   "lxml>=5",
#   "av>=12",
#   "numpy",
#   "google-auth>=2.29",
#   "google-auth-oauthlib>=1.2",
#   "requests>=2.31",
#   "pillow",
#   "trafilatura>=1.12",
#   "curl_cffi>=0.7",
# ]
# ///
"""
ReadAlong worker - runs on the Mac every few minutes (launchd).

Google Drive layout (created on first run):
    My Drive/ReadAlong/Inbox    <- drop .epub files (or .url article links) here (from phone, Mac, anywhere)
    My Drive/ReadAlong/Library  <- finished .readalong.zip books appear here
    My Drive/ReadAlong/Done     <- EPUBs move here after converting
    My Drive/ReadAlong/Failed   <- EPUBs that could not be converted (+ a .log.txt)
    My Drive/ReadAlong/status.json  <- live progress, shown in the reader app

    uv run worker.py --auth     one-time Google sign-in (opens the browser)
    uv run worker.py            process the Inbox once (what launchd runs)
"""
import base64, fcntl, json, os, sys, time, traceback
from pathlib import Path

import requests

HOME = Path(os.environ.get("READALONG_HOME", Path.home() / "ReadAlong"))
sys.path.insert(0, str(HOME))
CONFIG = HOME / "config.json"
TOKEN = HOME / "token.json"
SCOPE_BY_ACCESS = {"full": "https://www.googleapis.com/auth/drive",
                   "app-files": "https://www.googleapis.com/auth/drive.file"}
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
FOLDER = "application/vnd.google-apps.folder"


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def cfg():
    c = json.loads(CONFIG.read_text())
    c.setdefault("voice", "af_heart"); c.setdefault("speed", 1.0); c.setdefault("drive_access", "full")
    return c


def scopes():
    return [SCOPE_BY_ACCESS.get(cfg()["drive_access"], SCOPE_BY_ACCESS["full"])]


# ---------------------------------------------------------------- auth
def creds(interactive=False):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    c = None
    if TOKEN.exists():
        c = Credentials.from_authorized_user_file(str(TOKEN), scopes())
    if c and c.valid:
        return c
    if c and c.expired and c.refresh_token:
        try:
            c.refresh(Request()); TOKEN.write_text(c.to_json()); return c
        except Exception as e:
            log("Token refresh failed:", e)
    if not interactive:
        raise SystemExit("Not signed in to Google. Run: uv run ~/ReadAlong/worker.py --auth")
    from google_auth_oauthlib.flow import InstalledAppFlow
    conf = cfg()
    flow = InstalledAppFlow.from_client_config({"installed": {
        "client_id": conf["client_id"], "client_secret": conf["client_secret"],
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"]}}, scopes())
    c = flow.run_local_server(port=0, prompt="consent", access_type="offline",
                              success_message="ReadAlong is connected to Google Drive. You can close this tab.")
    TOKEN.write_text(c.to_json()); os.chmod(TOKEN, 0o600)
    return c


class Drive:
    def __init__(self, c):
        self.c = c; self.s = requests.Session()

    def h(self):
        from google.auth.transport.requests import Request
        if not self.c.valid:
            self.c.refresh(Request()); TOKEN.write_text(self.c.to_json())
        return {"Authorization": f"Bearer {self.c.token}"}

    def req(self, method, url, **kw):
        for attempt in range(4):
            r = self.s.request(method, url, headers={**self.h(), **kw.pop("headers", {})}, timeout=120, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt * 3); continue
            r.raise_for_status()
            return r
        r.raise_for_status()

    def find(self, name, parent, mime=None):
        q = f"name = '{name}' and '{parent}' in parents and trashed = false"
        if mime:
            q += f" and mimeType = '{mime}'"
        fs = self.req("GET", f"{API}/files", params={"q": q, "fields": "files(id,name)"}).json()["files"]
        return fs[0]["id"] if fs else None

    def folder(self, name, parent="root"):
        fid = self.find(name, parent, FOLDER)
        if fid:
            return fid
        return self.req("POST", f"{API}/files", json={"name": name, "mimeType": FOLDER, "parents": [parent]}).json()["id"]

    def ls(self, parent):
        out, tok = [], None
        while True:
            r = self.req("GET", f"{API}/files", params={
                "q": f"'{parent}' in parents and trashed = false", "pageToken": tok,
                "fields": "nextPageToken,files(id,name,size,mimeType,modifiedTime)", "pageSize": 200}).json()
            out += r["files"]; tok = r.get("nextPageToken")
            if not tok:
                return out

    def download(self, fid, dest):
        with self.s.get(f"{API}/files/{fid}", params={"alt": "media"}, headers=self.h(), stream=True, timeout=300) as r:
            r.raise_for_status()
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)

    def move(self, fid, new_parent, old_parent):
        self.req("PATCH", f"{API}/files/{fid}", params={"addParents": new_parent, "removeParents": old_parent})

    def put_json(self, name, parent, data, fid=None):
        body = json.dumps(data).encode()
        if fid:
            return self.req("PATCH", f"{UPLOAD}/files/{fid}", params={"uploadType": "media"},
                            headers={"Content-Type": "application/json"}, data=body).json()["id"]
        meta = {"name": name, "parents": [parent], "mimeType": "application/json"}
        files = {"metadata": ("m", json.dumps(meta), "application/json"), "file": ("f", body, "application/json")}
        return self.req("POST", f"{UPLOAD}/files", params={"uploadType": "multipart"}, files=files).json()["id"]

    def upload_big(self, path, name, parent, mime, props=None, thumb=None):
        meta = {"name": name, "parents": [parent], "mimeType": mime}
        if props:
            meta["appProperties"] = props
        if thumb:
            meta["contentHints"] = {"thumbnail": {"image": base64.urlsafe_b64encode(thumb).decode(), "mimeType": "image/jpeg"}}
        size = path.stat().st_size
        r = self.req("POST", f"{UPLOAD}/files", params={"uploadType": "resumable"},
                     headers={"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size)}, json=meta)
        url, CH, pos = r.headers["Location"], 16 << 20, 0
        with open(path, "rb") as f:
            while pos < size:
                f.seek(pos); data = f.read(CH); end = pos + len(data) - 1
                r = self.s.put(url, data=data, timeout=300, headers={
                    **self.h(), "Content-Range": f"bytes {pos}-{end}/{size}"})
                if r.status_code in (200, 201):
                    return r.json()["id"]
                if r.status_code == 308:
                    rng = r.headers.get("Range"); pos = int(rng.split("-")[1]) + 1 if rng else 0
                    continue
                r.raise_for_status()


def small_cover(cover):
    """Drive thumbnails must be < 2 MB; shrink big covers with PyAV-free PIL fallback if available."""
    if not cover or len(cover) < 1_500_000:
        return cover
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(cover)); im.thumbnail((600, 900))
        b = io.BytesIO(); im.convert("RGB").save(b, "JPEG", quality=82); return b.getvalue()
    except Exception:
        return None


# ---------------------------------------------------------------- main loop
BOOK_EXT = (".epub", ".url")  # .url = a link to a web article, sent by the app's Paste text sheet


def run_once():
    lock = open(HOME / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return  # a conversion is already running
    conf = cfg()
    d = Drive(creds())
    root = d.folder("ReadAlong")
    ids = {n: d.folder(n, root) for n in ("Inbox", "Library", "Done", "Failed")}
    status_id = d.find("status.json", root)
    queue = sorted([f for f in d.ls(ids["Inbox"]) if f["name"].lower().endswith(BOOK_EXT)],
                   key=lambda f: f["modifiedTime"])

    def status(**s):
        nonlocal status_id
        s.update(updated=time.time(), queue=[f["name"] for f in queue])
        try:
            status_id = d.put_json("status.json", root, s, status_id)
        except Exception as e:
            log("status update failed:", e)

    if not queue:
        status(state="idle")
        return
    import readalong
    inbox_dir = HOME / "work" / "inbox"; inbox_dir.mkdir(parents=True, exist_ok=True)
    while queue:
        f = queue.pop(0)
        name = f["name"]
        log("Converting", name)
        status(state="converting", file=name, progress=0, message="Starting", eta=None)
        src = inbox_dir / name
        try:
            d.download(f["id"], src)
            last = [0]
            def prog(frac, msg, eta):
                if time.time() - last[0] > 20:
                    last[0] = time.time(); status(state="converting", file=name, progress=round(frac, 3), message=msg, eta=eta)
            out, book, cover, work = readalong.convert(src, HOME / "work" / (Path(name).stem + ".readalong.zip"),
                                                        conf["voice"], conf["speed"], progress=prog, log=log)
            status(state="uploading", file=name, progress=1, message="Uploading to Library")
            final_name = f"{book['title']}.readalong.zip"
            props = {"title": book["title"][:100], "author": (book.get("author") or "")[:100],
                     "duration": str(int(book["duration"])), "readalong": "1"}
            d.upload_big(out, final_name, ids["Library"], "application/zip", props, small_cover(cover))
            d.move(f["id"], ids["Done"], ids["Inbox"])
            out.unlink(missing_ok=True); src.unlink(missing_ok=True)
            import shutil; shutil.rmtree(work, ignore_errors=True)
            log("Finished", final_name)
        except Exception:
            err = traceback.format_exc(); log(err)
            try:
                d.move(f["id"], ids["Failed"], ids["Inbox"])
                d.put_json(name + ".log.txt", ids["Failed"], {"error": err[-4000:]})
            except Exception as e:
                log("could not move failed file:", e)
            status(state="failed", file=name, message=err.strip().splitlines()[-1][:300])
            src.unlink(missing_ok=True)
            continue
        # pick up anything added while converting
        seen = {x["id"] for x in queue}
        queue += [x for x in d.ls(ids["Inbox"]) if x["name"].lower().endswith(BOOK_EXT) and x["id"] not in seen]
    status(state="idle", last=name)


if __name__ == "__main__":
    if "--auth" in sys.argv:
        creds(interactive=True)
        d = Drive(creds()); root = d.folder("ReadAlong")
        for n in ("Inbox", "Library", "Done", "Failed"):
            d.folder(n, root)
        log("Signed in. Drive folders are ready under My Drive/ReadAlong.")
        if "--warm" in sys.argv:
            import readalong; readalong.get_model(); log("Voice model ready.")
    else:
        run_once()
