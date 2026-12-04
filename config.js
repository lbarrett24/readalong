// ReadAlong settings - the ONLY file a fork needs to change. Pull requests should not touch it.
window.READALONG_CONFIG = {
  // OAuth "Web application" client ID from your own Google Cloud project
  webClientId: '901150137220-tfu5jngguvdbnvpipc3honjkg0sisekl.apps.googleusercontent.com',
  // 'full'      = can see anything in your Drive (needs an Internal Google Workspace app; personal Gmail gets weekly sign-outs)
  // 'app-files' = only sees files ReadAlong itself created (works for personal Gmail with no Google review)
  driveAccess: 'full',
  // Optional public reviews: your Firebase web app's settings, e.g. { apiKey: 'AIza...', projectId: 'readalong-123' }.
  // Leave null to turn reviews off. See SETUP.md, "Optional: book reviews".
  firebase: null
};
