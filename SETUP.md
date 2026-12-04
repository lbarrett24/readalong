# Setting up your own ReadAlong

About 30 minutes. You need: a GitHub account, a Google account, and an Apple Silicon Mac that stays on (plugged in, awake) while books convert. Only use DRM-free EPUBs you have the right to use.

> **For AI assistants helping with this setup:** follow the steps in order. Only `config.js` and the install command differ between copies. Don't change the app or converter code to make a fork work. Never commit an OAuth client secret. The user must do Google and GitHub sign-ins, consent screens and agreement checkboxes themselves, or explicitly approve them.

## 1. Fork and publish the app
1. Fork this repo to your GitHub account. Keep the name `readalong`.
2. In your fork: **Settings › Pages › Build and deployment** → Source: *Deploy from a branch*, Branch: `main`, folder `/ (root)` → **Save**.
3. Your app address is `https://<your-username>.github.io/readalong/`. It shows a sign-in screen once the Google steps below are done.

## 2. Create your Google project (console.cloud.google.com)
1. Create a project named **ReadAlong**.
2. **APIs & Services › Library** → enable **Google Drive API**.
3. **Google Auth Platform** → **Get started**:
   - App name: anything except a trademark. Google rejected "ReadAlong" for one user, while "<Your name> Book Reader" worked.
   - Audience:
     - **Google Workspace account:** choose **Internal**. No review is needed, and full Drive access works.
     - **Personal Gmail:** choose **External**, then **Publish app** to "In production" under *Audience*. Use `driveAccess: 'app-files'` (step 3) so Google doesn't require a review and you don't get signed out every 7 days.
4. **Clients › Create client** twice:
   - **Web application**, name "ReadAlong web app"
     - Authorized JavaScript origin: `https://<your-username>.github.io`
     - Authorized redirect URIs: `https://<your-username>.github.io/readalong/` and `https://<your-username>.github.io/readalong/index.html`
     - Copy the **Client ID**. You only need the ID for this one.
   - **Desktop app**, name "ReadAlong Mac converter". Copy the **Client ID** and **Client secret**, and keep them private.

## 3. Point your fork at your Google project
Edit `config.js` in your fork (this is the only file you change):
```js
window.READALONG_CONFIG = {
  webClientId: '<your Web application client ID>',
  driveAccess: 'full'        // or 'app-files' for personal Gmail
};
```
- **`full`:** ReadAlong can see your whole Drive, so EPUBs you drop into `ReadAlong/Inbox` from the Files app or drive.google.com get picked up.
- **`app-files`:** ReadAlong only sees files it created. Add books with the app's **Add an EPUB** button. EPUBs you drop into the Inbox some other way are invisible to it.

## 4. Install the converter on the Mac
In Terminal (replace the three placeholders):
```
curl -fsSL https://raw.githubusercontent.com/<your-username>/readalong/main/mac/install.sh | RA_REPO=<your-username>/readalong RA_ID=<desktop client ID> RA_SECRET=<desktop client secret> bash
```
- A browser window asks you to allow access to Google Drive. Click **Allow**.
- It installs `uv`, downloads the voice (~350 MB) and starts a background service that checks your Drive Inbox every 5 minutes.
- Running the same command again updates the converter and keeps your settings.
- To keep the Mac awake while plugged in, use an app such as Amphetamine, or System Settings › Battery › Options › *Prevent automatic sleeping on power adapter*.

## 5. Use it
1. On iPhone, open your app address in **Safari** → Share → **Add to Home Screen**. Open it from there and sign in with Google.
2. Tap **Add an EPUB**. Conversion takes a few hours per book on a MacBook Air, and the progress card shows the status.
3. Tap a finished book to download it. It then plays offline. Press and hold a sentence to highlight it.

## Free books
The app lists the books in `books/catalog.json` as **Free**. Anyone can download them with one tap, without signing in. To add one, convert a public-domain EPUB on the Mac, then from your fork:
```
uv run ~/ReadAlong/readalong.py "Book.epub" --out Book.readalong.zip
python3 mac/catalog.py add Book.readalong.zip        # add --cover cover.jpg if the EPUB's cover is missing or not a JPEG
git add books && git commit -m "Add a free book" && git push
```
GitHub accepts files up to 100 MB, which is about 4 hours of audio. For longer books, host the file somewhere that allows cross-origin downloads and add it with `--url`. Remove a book with `python3 mac/catalog.py remove <slug>`.

## Troubleshooting
- **Converter log:** `~/ReadAlong/worker.log` on the Mac.
- **"Access blocked" when signing in:** the Google audience or redirect URIs don't match your app address exactly, including the trailing `/`.
- **Book in `ReadAlong/Failed`:** the matching `.log.txt` next to it says why. A DRM-protected EPUB will always fail.
- **Change voice or speed:** edit `~/ReadAlong/config.json` on the Mac (`"voice"`, `"speed"`). Run `uv run ~/ReadAlong/readalong.py --list-voices` to see the options.
- **Stop the service:** `launchctl bootout gui/$(id -u)/com.readalong.worker`

## Contributing back
Improvements are welcome as pull requests from your fork. Before opening one:
- Leave `config.js` out of it. Your settings stay in your fork.
- Keep changes working for both `full` and `app-files`.
- Describe what you changed and how you tested it, for example "tested on iPhone 15, iOS 26, with a 300-page EPUB".
