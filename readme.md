# 📥 Download Any Videos From YouTube

**⚡️ High-Quality YouTube Video, Playlist & Channel Downloader 🎥**

![Demo. Download any YouTube videos and YouTube playlists](promo-assets/demo-download-youtube-videos-script.gif)

> [!Note]
> Download any YouTube video, playlist, or entire channel just by pasting a URL. Videos are saved in high quality — no account needed.

> [!Important]
> Minimum Python version: **3.10+**. Older versions can be stuck on outdated `yt-dlp` builds and may fail with YouTube `403` errors.

| | |
|---|---|
| 🎮 | **Native Desktop Executable (`.exe`)** with embedded live terminal & game-style UI |
| 📁 | **Custom Output Location** with native folder browser (`Browse...`) & 1-click open |
| 💻 | **Real-Time Terminal Streaming** in both the in-app console and terminal window |
| 🎥 | Download any YouTube video as **MP4** (up to 4K 2160p) |
| 🎵 | Download audio-only as **MP3** — great for music and podcasts |
| 📋 | Download entire **playlists**, each saved in its own numbered folder |
| 📺 | Download a whole **YouTube channel** |
| ⚡ | High-speed multi-threaded fragment downloads & concurrency |

---

- [🚀 Quick Start](#-quick-start)
- [🎮 Native Desktop Studio GUI](#-native-desktop-studio-gui-recommended)
- [🖥️ Web Studio & Appsmith Options](#️-web-studio--appsmith-options)
- [🪄 CLI Usage](#-cli-usage)
- [🎵 Playlist Downloads](#-playlist-downloads)
- [📺 Channel Downloads](#-channel-downloads)
- [🧹 Clean Up Incomplete Downloads](#-optional-clean-up-incomplete-downloads)
- [📦 Full Setup (for developers)](#-full-setup-for-developers)
- [🛠️ Advanced Options](#-advanced-options)
- [👨‍🍳 Who made this?](#-who-made-this)
- [🤝 Contributing](#-contributing)
- [⚖️ License](#-license)

## 🚀 Quick Start

> New here? Follow these steps and you'll be downloading videos in a few minutes.

### Step 1 — Install Python (3.10+ required)

[Download Python 3.10 or newer](https://www.python.org/downloads/) and install it. Python 3.13 is recommended for best compatibility with the latest `yt-dlp` releases.

> **Windows users:** during installation, tick the **"Add Python to PATH"** checkbox at the bottom of the first screen — easy to miss!

### Step 2 — Install FFmpeg and Deno

FFmpeg handles video/audio merging. Deno is a JavaScript runtime that `yt-dlp` needs to solve YouTube's download challenges — without it, videos may download in low quality (240p/360p).

- **macOS** — open Terminal and run:
  ```bash
  brew install ffmpeg deno
  ```
  > Don't have Homebrew? [Install it here](https://brew.sh) first (one command, takes about a minute).

- **Windows** — [download FFmpeg here](https://ffmpeg.org/download.html), unzip it, and add it to your PATH. ([step-by-step guide](https://www.geeksforgeeks.org/how-to-install-ffmpeg-on-windows/))
  Then install Deno:
  ```powershell
  irm https://deno.land/install.ps1 | iex
  ```

- **Linux (Ubuntu/Debian)** — open a terminal and run:
  ```bash
  sudo apt-get install ffmpeg
  curl -fsSL https://deno.land/install.sh | sh
  ```

### Step 3 — Download this project

Click the green **Code** button at the top of this page → **Download ZIP**. Unzip it anywhere you like (your Desktop is fine).

### Step 4 — Open a terminal inside the project folder

- **macOS:** right-click the unzipped folder → **New Terminal at Folder**
- **Windows:** open the folder, click the address bar at the top, type `cmd`, press Enter
- **Linux:** right-click the folder → **Open Terminal**

### Step 5 — Set up a sandbox and install libraries

From Python 3.11 onwards, many macOS and Linux systems restrict global `pip install` in system-managed environments ([PEP 668](https://peps.python.org/pep-0668/)). Use a **virtual environment** to install dependencies in an isolated project sandbox.

Run these three commands in order:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

> **Windows:** use `venv\Scripts\activate` instead of `source venv/bin/activate`.

---

## 🎮 Native Desktop Studio GUI (Recommended)

Run the downloader as a standalone native desktop application with an **embedded real-time terminal console**:

### 1-Click Launch Options:
- **Direct Standalone Executable:** Double-click `UniversalVideoDownloader.exe` right inside this folder!
- **Batch Launcher:** Double-click `Launch_Downloader.bat` (opens the application while keeping the Windows command prompt terminal active side-by-side).
- **From Command Line:**
  ```bash
  python gui.py
  ```

### Key Desktop Features:
* 🎮 **Game-Style Dark Interface:** High-contrast cyber/game dashboard with glowing action buttons and responsive layout.
* 💻 **Live Terminal Streaming:** Watch real-time `yt-dlp` logs, download speeds, fragment percentages, and ffmpeg progress in the **embedded in-app console** AND the native terminal.
* 📁 **Original Location Controls:** Enter any download destination path, click `📁 Browse...` to pick a folder via native dialog, or click `📂 Open` to jump straight to the folder in Windows Explorer.
* 🎬 **All Original Features Included:**
  * Single videos, comma-separated lists, and multi-line batches
  * MP4 Video vs MP3 Audio with quality selector (4K, 2K, 1080p, 720p, 480p, Best)
  * Playlist & Channel auto-detection and subfolder structuring
  * Concurrent worker slider (1–5)
  * `🔍 Inspect Formats` button (equivalent to `--list-formats`)
  * `🧹 Clean Temp Files` button (equivalent to `cleanup_downloads.py`)

---

## 🖥️ Web Studio & Appsmith Options

### Web Studio (Browser Interface)
- **1-Click Launch:** Double-click `Launch_Web_Studio.bat`!
- **From Command Line:**
  ```bash
  python server.py
  ```
Opens **`http://localhost:8000`** with the bespoke Console-themed web dashboard, real-time execution logs, in-browser media preview player, series detector, format inspector, and REST API.

### Appsmith Low-Code Studio
1. Start Appsmith: `docker compose up -d`
2. Open `http://localhost:8080` $\rightarrow$ Import `appsmith_downloader_app.json`.

---

## 🪄 CLI Usage

> **Make sure your virtual environment is active:** `source venv/bin/activate` (macOS/Linux) or `venv\Scripts\activate` (Windows).

In your terminal, run:

```bash
python download.py
```

You'll be asked for a YouTube URL:

```
Enter YouTube URL(s): https://www.youtube.com/watch?v=Hhb8ghB8lMg
```

Your video will be saved in the `downloads/` folder.

### Download multiple videos at once

Paste multiple URLs separated by commas:

```
Enter YouTube URL(s): https://youtu.be/abc123, https://youtu.be/def456, https://youtu.be/ghi789
```

Or press Enter on an empty prompt to switch to one-URL-per-line mode:

```
Enter YouTube URL(s): [press Enter]
📝 Multi-line mode activated!
   URL 1: https://youtu.be/abc123
   URL 2: https://youtu.be/def456
   URL 3: [press Enter again to finish]
```

You can freely mix videos, playlists, and channel URLs in the same command.

> **If one URL fails, the rest keep downloading.** A dead link or private video won't stop your other downloads.

### Download audio only (MP3) 🎵

When the script asks for a format, choose option `2`:

```
Choose format:
  1. MP4 Video (default)
  2. MP3 Audio only
Enter choice (1-2, default=1): 2
```

## 🎵 Playlist Downloads

Paste a playlist URL and every video in it will be downloaded and saved in its own folder:

```
Enter YouTube URL(s): https://www.youtube.com/playlist?list=PLxxxxxxx
```

**📁 Example result:**
```
downloads/
├── My Awesome Playlist/
│   ├── 01-First Video.mp4
│   ├── 02-Second Video.mp4
│   └── 03-Third Video.mp4
├── Another Great Playlist/
│   ├── 01-Another Video.mp4
│   └── 02-Last Video.mp4
└── Individual Video.mp4
```

## 📺 Channel Downloads

Paste any YouTube channel URL to download all its videos:

```
Enter YouTube URL(s): https://www.youtube.com/@channelname
```

Videos are saved in a folder named after the channel, sorted by upload date.

**📁 Channel file structure example:**
```
downloads/
├── TechChannel/
│   ├── 20240815-Latest Tech Review.mp4
│   ├── 20240810-Programming Tutorial.mp4
│   └── 20240805-Tech News Update.mp4
└── Individual Video.mp4
```

## 🧹 Optional: Clean Up Incomplete Downloads

If a download was interrupted, run:

```bash
python3 cleanup_downloads.py
```

This only deletes incomplete files (`.part`, `.ytdl`, temp fragments).

---

## 📦 Full Setup (for developers)

```bash
git clone https://github.com/pH-7/Download-Simply-Videos-From-YouTube.git
cd Download-Simply-Videos-From-YouTube
python3 -m venv venv
source venv/bin/activate    # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

---

## 🛠️ Advanced Options

### List available formats for a video

```bash
python download.py --list-formats
```

### Control how many downloads run at the same time

```
Number of concurrent downloads (1-5, default=3): 5
```

## 👨‍🍳 Who made this?

[![Pierre-Henry Soria](https://s.gravatar.com/avatar/a210fe61253c43c869d71eaed0e90149?s=200)](https://PH7.me 'Pierre-Henry Soria personal website')

**[Pierre-Henry Soria](https://ph7.me)** — sr software AI engineer, extremely passionate about everything related to automation, content creation, and building simple yet efficient tools that save time 🚀

☕️ **[Buy me a coffee](https://ko-fi.com/phenry)** if this saved you some time!

[![@phenrysay][x-icon]](https://x.com/phenrysay "Follow Me on X") [![pH-7][github-icon]](https://github.com/pH-7 "Follow Me on GitHub") [![YouTube Tech Videos][youtube-icon]](https://www.youtube.com/@pH7Programming "My YouTube Tech Channel") [![BlueSky][bsky-icon]](https://bsky.app/profile/ph7.me "Follow Me on BlueSky")

## 🤝 Contributing

Fork the repo and submit a pull request.

## ⚖️ License

[MIT License](https://opensource.org/licenses/MIT)

## ⚠️ Disclaimer

This script is for educational purposes only. Before using this script, please **ensure you have the right to download the content and that you comply with YouTube's terms of service**.

<!-- GitHub's Markdown reference links -->
[x-icon]: https://img.shields.io/badge/x-000000?style=for-the-badge&logo=x
[bsky-icon]: https://img.shields.io/badge/BlueSky-00A8E8?style=for-the-badge&logo=bluesky&logoColor=white
[github-icon]: https://img.shields.io/badge/GitHub-100000?style=for-the-badge&logo=github&logoColor=white
[youtube-icon]: https://img.shields.io/badge/YouTube-FF0000?style=for-the-badge&logo=youtube&logoColor=white
