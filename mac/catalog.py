#!/usr/bin/env python3
"""
Add a converted book to the app's free-books list (books/catalog.json), so everyone who
opens the app can download it without signing in. Only add books you may share, such as
public-domain titles.

Usage (from the repo root, no extra packages needed):
    python3 mac/catalog.py add "Book.readalong.zip"                 # copies it into books/
    python3 mac/catalog.py add "Book.readalong.zip" --cover art.jpg # also replaces its cover
    python3 mac/catalog.py add "Book.readalong.zip" --url https://example.com/Book.readalong.zip
    python3 mac/catalog.py remove <slug>
    python3 mac/catalog.py list

GitHub refuses files over 100 MB, which is about 4 hours of audio. For longer books, upload the
file somewhere that allows cross-origin downloads and pass its address with --url.
"""
import argparse, json, re, shutil, sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKS = ROOT / "books"
CATALOG = BOOKS / "catalog.json"
GITHUB_LIMIT = 100_000_000


def load():
    return json.loads(CATALOG.read_text()) if CATALOG.exists() else {"books": []}


def save(cat):
    BOOKS.mkdir(exist_ok=True)
    CATALOG.write_text(json.dumps(cat, indent=2, ensure_ascii=False) + "\n")


def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "book"


def replace_cover(src, cover, dst):
    """Rewrite the book file with a new cover.jpg. Entries stay uncompressed (the app reads them by byte range)."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as zout:
        for name in ("book.json", "cover.jpg", "audio.m4a"):
            if name == "cover.jpg":
                zout.write(cover, "cover.jpg")
            elif name in zin.namelist():
                with zin.open(name) as f, zout.open(name, "w", force_zip64=True) as g:
                    shutil.copyfileobj(f, g, 1 << 20)


def add(a):
    src = Path(a.book).expanduser()
    with zipfile.ZipFile(src) as z:
        if any(i.compress_type != zipfile.ZIP_STORED for i in z.infolist()):
            sys.exit("That book file is compressed. Re-run the converter to make it again.")
        book = json.loads(z.read("book.json"))
    slug = a.slug or slugify(book["title"])
    BOOKS.mkdir(exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        if a.cover:
            fixed = Path(tmp) / src.name
            replace_cover(src, Path(a.cover).expanduser(), fixed)
            src = fixed
        with zipfile.ZipFile(src) as z:
            cover = z.read("cover.jpg") if "cover.jpg" in z.namelist() else None
        size = src.stat().st_size
        if a.url:
            file = a.url
            print(f"Upload {src} to {a.url} (the host must allow cross-origin downloads).")
            if a.cover:
                keep = Path(a.book).with_name(slug + ".readalong.zip")
                shutil.copy(src, keep)
                print(f"The copy with the new cover is {keep}.")
        else:
            if size >= GITHUB_LIMIT:
                sys.exit(f"{size / 1e6:.0f} MB is over GitHub's 100 MB limit. Host it elsewhere and use --url.")
            file = slug + ".readalong.zip"
            shutil.copy(src, BOOKS / file)

    entry = {"title": book["title"], "author": book.get("author", ""), "duration": book["duration"],
             "size": size, "file": file}
    if cover and cover[:2] == b"\xff\xd8":
        (BOOKS / (slug + ".jpg")).write_bytes(cover)
        entry["cover"] = slug + ".jpg"
    elif cover:
        print("The cover inside this book isn't a JPEG, so the app can't show it. Pass --cover with a .jpg.")

    cat = load()
    cat["books"] = [b for b in cat["books"] if b.get("file") != file and b.get("title") != book["title"]] + [entry]
    save(cat)
    h, m = divmod(int(book["duration"] // 60), 60)
    print(f"Added {book['title']} ({h}h {m}m, {size / 1e6:.0f} MB) as {slug}.")
    print("Commit books/ and push. The app shows it under Library as 'Free'.")


def remove(a):
    cat = load()
    keep = [b for b in cat["books"] if Path(b["file"]).name != a.slug + ".readalong.zip"]
    if len(keep) == len(cat["books"]):
        sys.exit(f"No book with slug {a.slug}. Run 'list' to see them.")
    for p in (BOOKS / (a.slug + ".readalong.zip"), BOOKS / (a.slug + ".jpg")):
        p.unlink(missing_ok=True)
    cat["books"] = keep
    save(cat)
    print(f"Removed {a.slug}.")


def main():
    ap = argparse.ArgumentParser(description="Manage the app's free-books list (books/catalog.json).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="add or update a book")
    p.add_argument("book", help="a .readalong.zip made by readalong.py")
    p.add_argument("--cover", help="JPEG to use as the cover")
    p.add_argument("--url", help="where the book file is hosted, if not in this repo")
    p.add_argument("--slug", help="short file name (default: from the title)")
    p.set_defaults(fn=add)
    p = sub.add_parser("remove", help="remove a book by slug")
    p.add_argument("slug")
    p.set_defaults(fn=remove)
    sub.add_parser("list", help="show the list").set_defaults(fn=lambda a: [
        print(f"{Path(b['file']).name.removesuffix('.readalong.zip'):40} {b['title']} - {b.get('author', '')}")
        for b in load()["books"]])
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
