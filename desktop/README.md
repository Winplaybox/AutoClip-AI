# AutoClip Desktop

The full AutoClip engine on your own PC: no upload, **no limits** on video length or number of videos.

AutoClip supports optional AI keys (Gemini, OpenAI, Groq, OpenRouter, Anthropic) and runs on Windows, macOS and Linux. See the [desktop licence notices](LICENSE).

## Platform copy

Choose **Platform copy** on an exported or saved clip to copy its YouTube title, description and tags, or its Instagram and Facebook captions. The clip ZIP includes the copy in `clips.json` and as a `platforms.txt` for each clip.

AutoClip uses the clip transcript when available. It can transcribe locally for post copy even if you turn off on-video subtitles. A configured AI provider receives the excerpt and any title or hook; otherwise AutoClip uses local Ollama if available, or generates copy from transcript keywords on your PC. Suggestions are not based on live trends.

## Owner admin and scheduled publishing

Open **http://127.0.0.1:8770/admin** in your browser with Desktop running. The owner tools aren't linked in the editor and don't accept LAN requests. The normal app does not need any of the following settings.

1. **Firebase owner login:** In Firebase project `winplaybox-ce209`, enable **Authentication → Sign-in method → Google** and add **`127.0.0.1`** (no port or scheme) under **Authentication → Settings → Authorized domains**. Under **Project settings → Your apps**, use an existing **Web** app or register one without Firebase Hosting. Copy its Web `apiKey` and `appId` into Admin; the auth domain is `winplaybox-ce209.firebaseapp.com`. If you restrict the browser key, allow the loopback origin and the Firebase auth APIs. Admin stays locked until you configure your verified owner Google email on this PC: set `AUTOCLIP_OWNER_EMAIL` before launching Desktop, or save the email address in `owner-admin/owner.txt` inside the Desktop data directory.
2. **YouTube:** Use Creator-Intelligence's **`GOOGLE_CLIENT_ID`** and **`GOOGLE_CLIENT_SECRET`** from the Cloud Console or your own local settings. Enable YouTube Data API v3 for that client project. A Desktop client uses `http://127.0.0.1:8770/admin/oauth/google/callback`; for an existing Web client, add that exact URI if allowed. Only if the console won't allow it, add `https://winplaybox.github.io/AutoClip-AI/oauth/google.html` and turn on **Use HTTPS relay for Google** in Admin. Grant `youtube.upload` and `youtube.readonly` for confirming the channel. Choose the intended channel or Brand Account during Google consent; the returned grant is channel-bound, not a credential that can upload to arbitrary channels. Allow the publishing Google account on the consent screen if the app is in Testing. Testing grants for these scopes can expire in seven days; production scopes and public scheduled videos may require Google verification or a YouTube API audit. Confirm the existing client project's status before relying on unattended public posts.
3. **Facebook and Instagram:** Reuse Remotion's **`META_APP_ID`**, **`META_APP_SECRET`**, and applicable **`META_LOGIN_CONFIG_ID`** (Creator-Intelligence calls the first two **`META_CLIENT_ID`** and **`META_CLIENT_SECRET`**). In the existing Business app, enable/use **Facebook Login for Business** with a User access token configuration. Add `https://winplaybox.github.io/AutoClip-AI/oauth/meta.html` as an exact **Valid OAuth Redirect URI**; don't remove existing redirects or change the app mode. Configure that login for `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`, `instagram_basic`, and `instagram_content_publish`. Add `publish_video` or `business_management` only if required by the Page/Business setup. Meta may require additional permissions for Business Manager-assigned Page roles and Advanced Access/App Review for assets outside app roles. The signing-in Meta user needs content creation access on the Page; link the Instagram professional account to its Page and complete any required Page Publishing Authorization or two-factor authentication.
4. **Connect and schedule:** Save the OAuth settings in Admin, connect each desired platform, and confirm a channel, Page, or professional account. Select time slots and activate the platforms you want to send. Generate an auto-clip batch, review/edit each clip's copy, select the platforms per clip, then **Queue selected posts**. Slots default to Asia/Kolkata; the daily limit is per platform. Existing queued items keep their original slot and destination if settings or accounts change. Pausing blocks future local dispatch, not posts already accepted by YouTube or Facebook. Those two platforms schedule after an immediate direct upload; Instagram uploads near the slot and needs AutoClip awake and running to publish. If a slot is missed, don't assume the post will go out immediately.

The GitHub Pages relay must be deployed before Meta connect works. The static page forwards the code and state to Desktop, but has no exchange, application logging or storage. Desktop matches the state to a five-minute owner flow, then exchanges the code locally. Keep OAuth client secrets and publishing tokens out of source control. Client secrets and platform tokens are stored in your OS keychain (Windows Credential Manager, macOS Keychain, or Linux Secret Service) rather than plaintext SQLite; non-secret metadata and the queue live in the Desktop data directory under `owner-admin/`. **Disconnect** deletes the local credential and revokes the token at Google or Meta (when no other Meta platform shares the same grant). YouTube refreshes offline tokens during dispatch; Meta uses long-lived Page tokens and requires reconnecting if Meta invalidates them. Videos stay on your PC until you choose to publish a finished clip directly to a connected platform.

## Download and run

Choose an archive from the [desktop-latest release](https://github.com/winplaybox-YT/AutoClip-AI/releases/tag/desktop-latest), then extract the whole folder:

| Platform | Archive | How to start |
| --- | --- | --- |
| Windows (64-bit) | `AutoClipDesktop-win64.zip` | Open `AutoClipDesktop.exe`. |
| macOS (Apple silicon) | `AutoClipDesktop-mac-arm64.zip` | Open `AutoClipDesktop` from the extracted folder. |
| macOS (Intel) | `AutoClipDesktop-mac-x64.zip` | Open `AutoClipDesktop` from the extracted folder. |
| Linux (x86_64, Ubuntu 22.04 or newer) | `AutoClipDesktop-linux-x64.tar.gz` | From the extracted folder, run `./AutoClipDesktop`. |

On macOS, try **right-click → Open** for the unsigned executable. On newer macOS versions, if Gatekeeper still blocks it, see **System Settings → Privacy & Security → Open Anyway**. Only approve software from a source you trust.

The launcher uses an installed FFmpeg and FFprobe if available, or downloads them on first run. The browser opens the local app at `http://127.0.0.1:8770`; leave the launcher running while you work. Paste a supported link or drop a local video. Local speech recognition may also download a model on first use. You do not need an AI key to clip and caption a local video; a key is optional for AI-assisted moment picking and other AI features.

Long videos: Fast mode (default over 10 minutes) downloads only the audio first and renders only the chosen moments.

Live clips use the main **Burn in subtitles** toggle. Turn it off before starting Live to skip captioning; there is no separate Live captions checkbox.

## Update AutoClip

If your existing copy has no update banner or **Restart to update** button, close it and download and extract
the [latest release](https://github.com/winplaybox-YT/AutoClip-AI/releases/tag/desktop-latest) once. Open the new
launcher instead of the old one. Both use the same per-user data directory outside the extracted app folder.

After that, the launcher checks for releases at startup and every four hours. Finish active jobs or stop Live,
then select **Restart to update**. AutoClip downloads and verifies the archive before shutting down. An external
updater swaps the folders, restarts AutoClip, and restores the previous install if the new app cannot start.
Install in a writable folder and keep the executable, updater and application files together. On Windows,
close other programs that have the install folder open if replacement fails. On Mac and Linux the replacement
server runs in the background and writes to `desktop-restart.log` in the per-user AutoClip Desktop directory.

## Phone (Android / iPhone)
Start the launcher with `--phone` (PIN-protected), then open the printed `/m` address on your phone on the same
Wi-Fi. The PC does the work; the phone is the remote. The public download page does not process clips.

## Develop
`pip install -r engine/requirements.txt` then `python autoclip_desktop.py` (needs ffmpeg).
`PYTHONPATH=engine python -m pytest tests`
