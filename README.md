# ReadAlong

Listen to and read your own DRM-free EPUBs, and switch between the two at any point. The current sentence is highlighted as it's read, your place, highlights and book lists sync across devices, and books play offline.

- **Reader app** (repo root, served by GitHub Pages): a web app you add to your iPhone Home Screen. It signs in with Google and reads books from your Google Drive.
- **Mac converter** (`mac/`): a background service on an Apple Silicon Mac. It turns EPUBs dropped into Google Drive › ReadAlong › Inbox into read-along books, using the open-source [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) text-to-speech voice.

- **Reviews** (optional): readers rate and review books, and can share reviews publicly with everyone using the app. Stored in your own Firebase project; see SETUP.md.
- **Paste text or a link**: paste an article link, transcript or notes, give it a title, and your Mac turns it into read-along audio like a book.
- **Free books** (`books/`): public-domain books that come with the app. Anyone who opens it can download them without signing in. `books/catalog.json` lists them, and `python3 mac/catalog.py add Book.readalong.zip` adds one.

No personal books, Drive data, reading positions or credentials live in this repository.

**Want your own copy?** Fork it and follow [SETUP.md](SETUP.md). It's written so you can hand it to Claude (or another AI assistant) and have it walk you through the setup.

**Want to contribute an improvement?** Open a pull request from your fork. Keep your own settings (`config.js`) out of it.

License: MIT
