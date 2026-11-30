# AutoClip AI

Turn long videos into captioned vertical clips on your own computer. AutoClip Desktop downloads links, transcribes
speech, and renders clips and subtitles locally. The hosted site does not accept uploads or submit processing jobs.

**Desktop download and setup:** https://winplaybox.github.io/AutoClip-AI/

Use **Report feedback** on the setup page or in Desktop to create a public GitHub issue. Sending feedback is optional and transmits only the form fields, not your videos. Do not include sensitive information; an optional contact email will appear in the issue.

## Run on your computer

1. Download [AutoClip Desktop](https://github.com/Winplaybox/AutoClip-AI/releases/tag/desktop-latest) for Windows,
   macOS (Apple silicon or Intel), or Linux. Extract the whole archive.
2. Launch the app from the extracted folder. It opens `http://127.0.0.1:8770` in your browser on that computer.
   Keep the launcher running while you work. See the [desktop setup guide](desktop/README.md#download-and-run).
3. Open a local video or paste a supported video link in the desktop app. First run may need internet for FFmpeg
   or the speech model. External AI providers are optional; you can clip local video without an API key.

The hosted page can detect a running desktop app and link to it. If your browser blocks local-network detection,
use **Already installed? Open it** or launch Desktop directly. AutoClip runs on Windows, Mac, and Linux computers.
Already have an older copy? [Install the latest release once](desktop/README.md#update-autoclip) to get the
**Restart to update** button for future releases.

## GitHub Pages

The workflow in `.github/workflows/pages.yml` publishes the static `web/` directory. Its only app connection is a
read-only check of the local Desktop server. It compares the running version to the published release version.
No hosted backend is needed. The desktop ping already permits the
GitHub Pages origin and WinPlayBox domains.

To preview the download page locally:

```bash
cd web && python -m http.server 5500 --bind 127.0.0.1
# open http://127.0.0.1:5500/
```

## Credits

Product idea inspired by [PeakCut](https://github.com/haziqahmedqasmi/PeakCut) (MIT). Code here is original.
