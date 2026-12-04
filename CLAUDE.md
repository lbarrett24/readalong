# Notes for Claude working in this repo

- **Setting someone up with their own copy:** follow SETUP.md step by step. Only `config.js` and the install command differ between copies. Don't edit the app or converter code to make a fork work.
- **Secrets:** never commit OAuth client secrets, tokens or `config.json`. The Desktop client secret goes only in the install command on the user's Mac.
- **User actions:** the user does Google and GitHub sign-ins, consent screens and agreement checkboxes, or approves them explicitly.
- **Pull requests to the upstream repo:** leave out `config.js` and any personal details (emails, Drive IDs, usernames). Changes must work with `driveAccess: 'full'` and `'app-files'`.
- **Layout:** the app is a single `index.html` (no build step) plus `sw.js`. When app files change, bump the cache version `V` in `sw.js` so installed copies update. The converter is `mac/readalong.py` (EPUB → book file), `mac/worker.py` (Drive Inbox loop) and `mac/install.sh`. Free books that ship with the app live in `books/` (listed in `books/catalog.json`, managed with `mac/catalog.py`); only add books that can be shared, such as public-domain titles.
- **Book format:** an uncompressed zip with `book.json` (chapters → paragraphs → [sentence, start, end] in seconds), `audio.m4a` and `cover.jpg`. The app reads it with byte-range access, so keep entries uncompressed.
