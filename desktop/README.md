# AutoClip Desktop

The full AutoClip engine on your own PC: no upload, **no limits** on video length or number of videos.

Based on the MIT-licensed [NeonClipping](https://github.com/iamajmeena/neonclipping) by Ajay K Meena
(licence kept in `NEONCLIPPING-LICENSE`), extended with: your-own-AI-key support (Gemini, OpenAI, Groq, OpenRouter,
Anthropic), a hardened local server, and downloadable packages for Windows, macOS and Linux.

## Download and run

Choose an archive from the [desktop-latest release](https://github.com/Winplaybox/AutoClip-AI/releases/tag/desktop-latest), then extract the whole folder:

| Platform | Archive | How to start |
| --- | --- | --- |
| Windows (64-bit) | `AutoClipDesktop-win64.zip` | Open `AutoClipDesktop.exe`. |
| macOS (Apple silicon) | `AutoClipDesktop-mac-arm64.zip` | Open `AutoClipDesktop` from the extracted folder. |
| macOS (Intel) | `AutoClipDesktop-mac-x64.zip` | Open `AutoClipDesktop` from the extracted folder. |
| Linux (x86_64, Ubuntu 24.04 or compatible) | `AutoClipDesktop-linux-x64.tar.gz` | From the extracted folder, run `./AutoClipDesktop`. |

On macOS, try **right-click → Open** for the unsigned executable. On newer macOS versions, if Gatekeeper still blocks it, see **System Settings → Privacy & Security → Open Anyway**. Only approve software from a source you trust.

The launcher uses an installed FFmpeg and FFprobe if available, or downloads them on first run. The browser opens the local app at `http://127.0.0.1:8770`; leave the launcher running while you work. Paste a supported link or drop a local video. Local speech recognition may also download a model on first use. You do not need an AI key to clip and caption a local video; a key is optional for AI-assisted moment picking and other AI features.

Long videos: Fast mode (default over 10 minutes) downloads only the audio first and renders only the chosen moments.

Live clips use the main **Burn in subtitles** toggle. Turn it off before starting Live to skip captioning; there is no separate Live captions checkbox.

## Phone (Android / iPhone)
Start the launcher with `--phone` (PIN-protected), then open the printed `/m` address on your phone on the same
Wi-Fi. The PC does the work; the phone is the remote. Or use the web version and upload from the phone.

## Develop
`pip install -r engine/requirements.txt` then `python autoclip_desktop.py` (needs ffmpeg).
`PYTHONPATH=engine python -m pytest tests`
