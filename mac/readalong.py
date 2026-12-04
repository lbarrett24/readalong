# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = [
#   "kokoro-onnx>=0.4",
#   "ebooklib>=0.18",
#   "beautifulsoup4>=4.12",
#   "lxml>=5",
#   "av>=12",
#   "numpy",
#   "trafilatura>=1.12",
#   "curl_cffi>=0.7",
#   "pillow",
# ]
# ///
"""
ReadAlong converter - turns a DRM-free EPUB, or a web article (a ".url" file), into a ".readalong.zip" book file:
one audio track (AAC) + the book text with sentence timings, for the ReadAlong reader.

Usage (with uv installed):
    uv run readalong.py "Book.epub"                    # whole book
    uv run readalong.py "Book.epub" --chapters 1-2     # just a sample
    uv run readalong.py "Book.epub" --voice am_michael --speed 1.05
    uv run readalong.py --list-voices
    uv run readalong.py "Article.url"                  # a web article: a text file with a URL= line

Progress is cached per chapter, so if it gets interrupted, run the same command again
and it picks up where it left off.
"""
import argparse, hashlib, io, json, os, re, sys, time, urllib.request, warnings, zipfile
from pathlib import Path

import numpy as np

warnings.filterwarnings("ignore")

SR = 24000
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODEL_FILES = ["kokoro-v1.0.onnx", "voices-v1.0.bin"]
CACHE = Path(os.environ.get("READALONG_CACHE", Path.home() / ".cache" / "readalong"))

GAP_SENT, GAP_PARA, GAP_CHAPTER = 0.18, 0.45, 1.4
SKIP_TITLES = re.compile(r"^(cover|title( page)?|copyright( page)?|contents|table of contents|also by\b.*|"
                         r"books by\b.*|praise for\b.*|about the (author|authors|publisher)\b.*|"
                         r"next reads?|what.s next.*|newsletter.*|sign up.*)$", re.I)
BLOCKS = ["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre", "dd", "dt"]


# ---------------------------------------------------------------- EPUB -> text
def find_cover(path, book):
    """Best-effort cover image: EPUB3 cover-image property, OPF <meta name="cover">,
    an image named 'cover', then the first image on the first pages."""
    import ebooklib
    from bs4 import BeautifulSoup
    imgs = [it for it in book.get_items() if it.get_type() in (ebooklib.ITEM_IMAGE, ebooklib.ITEM_COVER)]
    for it in imgs:
        if "cover-image" in (getattr(it, "properties", None) or []):
            return it.get_content()
    try:
        with zipfile.ZipFile(path) as z:
            cont = z.read("META-INF/container.xml").decode("utf-8", "ignore")
            opf = re.search(r'full-path="([^"]+)"', cont).group(1)
            xml = z.read(opf).decode("utf-8", "ignore")
        m = (re.search(r'<meta[^>]*name=["\']cover["\'][^>]*content=["\']([^"\']+)', xml)
             or re.search(r'<meta[^>]*content=["\']([^"\']+)["\'][^>]*name=["\']cover["\']', xml))
        if m:
            it = book.get_item_with_id(m.group(1))
            if it is not None and it.media_type.startswith("image/"):
                return it.get_content()
    except Exception:
        pass
    for it in imgs:
        if it.get_type() == ebooklib.ITEM_COVER or "cover" in it.get_name().lower():
            return it.get_content()
    by_name = {Path(it.get_name()).name: it for it in imgs}
    for idref, _ in book.spine[:3]:
        doc = book.get_item_with_id(idref)
        if doc is None or doc.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        soup = BeautifulSoup(doc.get_content(), "lxml")
        for tag in soup.find_all(["img", "image"]):
            src = tag.get("src") or tag.get("xlink:href") or tag.get("href")
            if src and Path(src).name in by_name:
                return by_name[Path(src).name].get_content()
    return None


def load_epub(path):
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup

    book = epub.read_epub(str(path), options={"ignore_ncx": False})
    meta = lambda k: (book.get_metadata("DC", k) or [[""]])[0][0]
    title, author = meta("title") or Path(path).stem, meta("creator")

    # TOC labels keyed by file name
    toc = {}
    def walk(items):
        for it in items:
            if isinstance(it, tuple):
                sec, kids = it
                if getattr(sec, "href", None):
                    toc.setdefault(sec.href.split("#")[0], sec.title)
                walk(kids)
            elif getattr(it, "href", None):
                toc.setdefault(it.href.split("#")[0], it.title)
    walk(book.toc)
    toc_by_base = {Path(k).name: v for k, v in toc.items()}

    cover = find_cover(path, book)

    chapters = []
    for idref, _ in book.spine:
        item = book.get_item_with_id(idref)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        soup = BeautifulSoup(item.get_content(), "lxml")
        for bad in soup(["script", "style", "nav", "sup"]):
            bad.decompose()
        label = toc_by_base.get(Path(item.get_name()).name)
        if label and SKIP_TITLES.match(label.strip()):
            continue
        paras = []
        for el in soup.find_all(BLOCKS):
            if el.find(BLOCKS):  # only leaf blocks, avoid double text
                continue
            t = re.sub(r"\s+", " ", el.get_text(" ")).strip()
            t = re.sub(r"\s+([,.;:!?’”)])", r"\1", t)
            if t:
                paras.append(t)
        if not paras:
            body = soup.body.get_text("\n") if soup.body else ""
            paras = [re.sub(r"\s+", " ", p).strip() for p in body.split("\n") if p.strip()]
        size = sum(len(p) for p in paras)
        if size < 40 or (not label and size < 300):
            continue
        chapters.append({"title": label or "", "paras": paras})

    # number untitled chapters
    n = 0
    for ch in chapters:
        n += 1
        if not ch["title"]:
            ch["title"] = f"Chapter {n}"
    return title, author, cover, chapters


# ---------------------------------------------------------------- web article -> text
def read_url_file(path):
    """A .url file: "URL=https://..." (Windows/Mac internet shortcut format), optionally "Title=...". """
    text = Path(path).read_text(encoding="utf-8", errors="ignore")
    url = title = None
    for line in text.splitlines():
        k, _, v = line.partition("=")
        if k.strip().lower() == "url" and v.strip():
            url = v.strip()
        elif k.strip().lower() == "title" and v.strip():
            title = v.strip()
    if not url:
        m = re.search(r"https?://\S+", text)
        url = m and m.group(0)
    if not url:
        raise ValueError("No link found in " + Path(path).name)
    return url, title


def clean_md(s):
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)                  # images
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)               # links -> their text
    s = re.sub(r"(\*\*|__|\*|_|`)(?=\S)(.+?)(?<=\S)\1", r"\2", s)  # emphasis
    s = re.sub(r"^(?:[-*+]|>)\s+", "", s)                          # bullets, quotes
    return s.strip()


def text_chapters(text, title):
    """Markdown-ish text -> chapters: lines starting with # begin a new section, other lines are paragraphs."""
    chs, cur = [], None
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        h = re.match(r"^#{1,6}\s+(.+)", line)
        if h:
            cur = {"title": clean_md(h.group(1)), "paras": []}
            chs.append(cur)
            continue
        line = clean_md(line)
        if not line:
            continue
        if cur is None:
            cur = {"title": title, "paras": []}
            chs.append(cur)
        cur["paras"].append(line)
    chs = [c for c in chs if c["paras"]]
    # drop trailing scraps such as "...of independent media." from a donation box
    while chs and chs[-1]["paras"] and len(chs[-1]["paras"][-1]) < 60 and chs[-1]["paras"][-1][:1].islower():
        chs[-1]["paras"].pop()
    return [c for c in chs if c["paras"]]


def fetch(url, timeout=45):
    from curl_cffi import requests as creq
    r = creq.get(url, impersonate="chrome", timeout=timeout, allow_redirects=True)
    return r


def article_from_html(html, url, title=None, get=None):
    """Extract the main text of a web page. Returns (title, author, cover_jpeg, chapters)."""
    import trafilatura
    from urllib.parse import urlparse
    opts = dict(url=url, include_comments=False, include_tables=False, include_formatting=True)
    meta = trafilatura.bare_extraction(html, with_metadata=True, **opts) or {}
    meta = meta if isinstance(meta, dict) else meta.as_dict()
    md = trafilatura.extract(html, output_format="markdown", include_images=False, include_links=False, **opts) or ""
    title = title or meta.get("title") or urlparse(url).netloc
    author = meta.get("author") or meta.get("sitename") or urlparse(url).netloc.removeprefix("www.")
    chs = text_chapters(md, title)
    if sum(len(p) for c in chs for p in c["paras"]) < 400:
        raise ValueError("Couldn't find the article text on that page (it may be behind a paywall or need a login). "
                         "Copy the text in Safari and use Paste text instead.")
    cover = None
    if meta.get("image") and get:
        try:
            from PIL import Image
            r = get(meta["image"])
            if r.status_code == 200:
                im = Image.open(io.BytesIO(r.content)).convert("RGB")
                im.thumbnail((900, 1200))
                b = io.BytesIO(); im.save(b, "JPEG", quality=85); cover = b.getvalue()
        except Exception:
            cover = None
    return title, author, cover or text_cover(title, author), chs


def text_cover(title, source=""):
    """A plain cover with the title, so the reader app doesn't go looking for a book cover online."""
    try:
        from PIL import Image, ImageDraw, ImageFont
        hue = 0
        for ch in title:
            hue = (hue * 31 + ord(ch)) % 360
        import colorsys
        rgb = tuple(int(x * 255) for x in colorsys.hls_to_rgb(hue / 360, 0.30, 0.32))
        im = Image.new("RGB", (600, 900), rgb); d = ImageDraw.Draw(im)
        font = ImageFont.load_default(size=64); small = ImageFont.load_default(size=32)
        lines, line = [], ""
        for w in title.split():
            t = (line + " " + w).strip()
            if d.textlength(t, font=font) > 480 and line:
                lines.append(line); line = w
            else:
                line = t
        lines.append(line)
        for i, l in enumerate(lines[:8]):
            d.text((60, 100 + i * 84), l, fill=(251, 251, 248), font=font)
        if source:
            d.text((60, 790), source[:40], fill=(220, 220, 214), font=small)
        b = io.BytesIO(); im.save(b, "JPEG", quality=88); return b.getvalue()
    except Exception:
        return None


def load_url(path):
    url, title = read_url_file(path)
    from urllib.parse import urlparse
    r = fetch(url)
    blocked = r.status_code in (401, 403, 429, 503) or re.search(
        r"<title>\s*(Just a moment|Attention Required|Access denied|Please verify)", r.text[:5000], re.I)
    if blocked:
        raise ValueError(f"{urlparse(url).netloc} blocked the download (HTTP {r.status_code}). "
                         "Open the article in Safari, copy the text and use Paste text instead.")
    if r.status_code != 200:
        raise ValueError(f"Couldn't download {url} (HTTP {r.status_code})")
    return article_from_html(r.text, str(r.url), title, get=fetch)


_ABBR = r"(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|Mt|No|Vol|Fig|Inc|Ltd|Co)"

def split_sentences(text):
    out, start = [], 0
    for m in re.finditer(r"[.!?…]+[\"'”’)\]]*\s+(?=[\"'“‘(\[]?[A-Z0-9])", text):
        chunk = text[start:m.end()]
        if re.search(r"\b" + _ABBR + r"\.\s*$", chunk) or re.search(r"\b[A-Z]\.\s*$", chunk):
            continue
        out.append(chunk.strip()); start = m.end()
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    # merge tiny fragments, split very long ones on ; or ,
    merged = []
    for s in out:
        if merged and len(s) < 12:
            merged[-1] += " " + s
        else:
            merged.append(s)
    final = []
    for s in merged:
        while len(s) > 400:
            cut = max(s.rfind("; ", 0, 380), s.rfind(", ", 0, 380))
            if cut < 100:
                break
            final.append(s[:cut + 1]); s = s[cut + 2:]
        final.append(s)
    return final


def speakable(s):
    s = s.replace("—", ", ").replace("–", ", ").replace("…", "...")
    s = re.sub(r"[*_#~]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- TTS
def get_model():
    CACHE.mkdir(parents=True, exist_ok=True)
    for f in MODEL_FILES:
        p = CACHE / f
        if not p.exists():
            print(f"Downloading {f} (one time)...", flush=True)
            urllib.request.urlretrieve(MODEL_URL + f, p.with_suffix(".part"))
            p.with_suffix(".part").rename(p)
    from kokoro_onnx import Kokoro
    return Kokoro(str(CACHE / MODEL_FILES[0]), str(CACHE / MODEL_FILES[1]))


def synth(kokoro, text, voice, speed):
    t = speakable(text)
    if not re.search(r"[A-Za-z0-9]", t):
        return np.zeros(int(SR * 0.3), dtype=np.float32)
    samples, sr = kokoro.create(t, voice=voice, speed=speed, lang="en-us")
    assert sr == SR
    return samples.astype(np.float32)


def silence(sec):
    return np.zeros(int(SR * sec), dtype=np.float32)


# ---------------------------------------------------------------- main
def parse_range(r, n):
    if not r:
        return list(range(n))
    idx = set()
    for part in r.split(","):
        a, _, b = part.partition("-")
        a = int(a); b = int(b) if b else a
        idx.update(range(a - 1, min(b, n)))
    return sorted(i for i in idx if 0 <= i < n)


def encode_aac(pcm_iter, out_path, bitrate=56000):
    import av
    c = av.open(str(out_path), "w", format="mp4")
    st = c.add_stream("aac", rate=SR)
    st.bit_rate = bitrate
    st.layout = "mono"
    pts = 0
    for pcm in pcm_iter:
        for i in range(0, len(pcm), SR * 10):
            block = pcm[i:i + SR * 10]
            fr = av.AudioFrame.from_ndarray(block.reshape(1, -1), format="flt", layout="mono")
            fr.sample_rate = SR; fr.pts = pts; pts += len(block)
            for pkt in st.encode(fr):
                c.mux(pkt)
    for pkt in st.encode(None):
        c.mux(pkt)
    c.close()


def convert(src, out=None, voice="af_heart", speed=1.0, chapters=None, progress=None, log=print):
    """Convert an EPUB to a .readalong.zip. progress(fraction, message) is called after each chapter.
    Returns (out_path, book_dict, cover_bytes)."""
    src = Path(src).expanduser()
    title, author, cover, chs = load_url(src) if src.suffix.lower() == ".url" else load_epub(src)
    sel = parse_range(chapters, len(chs))
    chs = [chs[i] for i in sel]
    if not chs:
        raise ValueError("No readable chapters found in this EPUB")
    total_chars = sum(len(p) for c in chs for p in c["paras"])
    log(f"{title} - {author}: {len(chs)} chapters, {total_chars:,} characters, voice {voice}")

    key = hashlib.sha1(f"{src.resolve()}|{src.stat().st_size}|{voice}|{speed}|v1".encode()).hexdigest()[:12]
    work = CACHE / "work" / key
    work.mkdir(parents=True, exist_ok=True)

    kokoro = get_model()
    t0, done_chars, new_chars = time.time(), 0, 0
    for ci, ch in enumerate(chs):
        cid = sel[ci]
        f_pcm, f_js = work / f"ch{cid:04}.f32", work / f"ch{cid:04}.json"
        chars = sum(len(p) for p in ch["paras"])
        if f_pcm.exists() and f_js.exists():
            done_chars += chars
            continue
        pieces, paras, n = [], [], 0
        for p in ch["paras"]:
            row = []
            for s in split_sentences(p):
                audio = synth(kokoro, s, voice, speed)
                row.append([s, n, len(audio)])
                n += len(audio)
                pieces.append(audio)
                gap = silence(GAP_SENT); pieces.append(gap); n += len(gap)
            extra = silence(GAP_PARA - GAP_SENT); pieces.append(extra); n += len(extra)
            paras.append(row)
        tail = silence(GAP_CHAPTER); pieces.append(tail); n += len(tail)
        pcm = np.concatenate(pieces)
        pcm.tofile(f_pcm.with_suffix(".tmp")); f_pcm.with_suffix(".tmp").rename(f_pcm)
        f_js.write_text(json.dumps({"title": ch["title"], "paras": paras, "samples": len(pcm)}))
        done_chars += chars; new_chars += chars
        el = time.time() - t0
        eta = el / new_chars * (total_chars - done_chars) if new_chars else 0
        msg = (f"[{ci + 1}/{len(chs)}] {ch['title'][:40]} - {done_chars / total_chars:.0%} done, "
               f"about {eta / 60:.0f} min left")
        log("  " + msg)
        if progress:
            progress(done_chars / total_chars, msg, eta)

    book = {"format": 1, "title": title, "author": author, "voice": voice, "chapters": []}
    offset = 0
    for cid in sel:
        js = json.loads((work / f"ch{cid:04}.json").read_text())
        ch = {"title": js["title"], "start": round(offset / SR, 3), "paras": []}
        for row in js["paras"]:
            ch["paras"].append([[s, round((offset + st) / SR, 3), round((offset + st + ln) / SR, 3)]
                                for s, st, ln in row])
        book["chapters"].append(ch)
        offset += js["samples"]
    book["duration"] = round(offset / SR, 3)

    out = Path(out).expanduser() if out else src.with_name(
        re.sub(r"[^\w .-]", "", title).strip() + ".readalong.zip")
    m4a = work / "audio.m4a"
    log("Encoding audio...")
    encode_aac((np.fromfile(work / f"ch{cid:04}.f32", dtype=np.float32) for cid in sel), m4a)

    tmp = out.with_name(out.name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        z.writestr("book.json", json.dumps(book, ensure_ascii=False, separators=(",", ":")))
        if cover:
            z.writestr("cover.jpg", cover)
        z.write(m4a, "audio.m4a")
    tmp.rename(out)
    h, m = divmod(int(book["duration"] / 60), 60)
    log(f"Done: {out}  ({h}h {m}m of audio, {out.stat().st_size / 1e6:.0f} MB)")
    return out, book, cover, work


def main():
    ap = argparse.ArgumentParser(description="EPUB -> ReadAlong book file")
    ap.add_argument("epub", nargs="?")
    ap.add_argument("-o", "--out", help="output file (default: next to the EPUB)")
    ap.add_argument("--voice", default="af_heart")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--chapters", help="e.g. 1-3 or 1,4,7 (default: all)")
    ap.add_argument("--list-voices", action="store_true")
    ap.add_argument("--list-chapters", action="store_true")
    a = ap.parse_args()

    if a.list_voices:
        k = get_model()
        print("\n".join(v for v in sorted(k.get_voices()) if v[:2] in ("af", "am", "bf", "bm")))
        return
    if not a.epub:
        ap.error("give an EPUB file")
    if a.list_chapters:
        for i, c in enumerate(load_epub(Path(a.epub).expanduser())[3], 1):
            print(f"{i:3}  {c['title'][:50]:50}  {sum(map(len, c['paras'])):>7} chars")
        return
    convert(a.epub, a.out, a.voice, a.speed, a.chapters)


if __name__ == "__main__":
    main()
