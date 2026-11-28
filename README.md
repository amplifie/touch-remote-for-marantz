# Touch Remote for Marantz

🇩🇪 [Deutsche Version](README.de.md)

**🐧 Linux only** – not for Windows, macOS, Android or iOS.

A touch remote for Marantz AV receivers (built and tested with the **SR7010**) –
as a lightweight Linux app (Python + GTK3).
Originally made for a Microsoft Surface 3 running Linux Mint XFCE, but it runs on any Linux with GTK3.

> Unofficial hobby project – not affiliated with Marantz / Sound United.
> “Marantz” is a trademark of its respective owner.
>
> Built and tested with the SR7010 only; other models may work only partly.
> It changes volume and sound settings on your receiver – **use at your own risk**.

![Control](docs/en-control.png)

## Features

- **Control:** power, volume as a matte black metal dial (its ring glows while you turn it), mute;
  the receiver model is detected automatically
- **Room view:** the dial sits in a floor plan with all 13 possible speaker positions.
  Connected speakers are drawn, the ones playing right now glow gold (with sound waves), missing
  ones are only faint outlines. The active layout (e.g. “5.1.4”) is shown under the volume.
  The data comes straight from the receiver (speaker setup, active channels, input signal)
- **Tap a speaker:** a small popup with its channel level (−3 / −0.5 / +0.5 / +3 dB)
- **Input & Sound:** two large buttons below the room. “Sound” opens a sheet from the bottom:
  first the sound mode (Movie / Music / Game / Pure), then the surround mode (Dolby Digital,
  Dolby Surround / Atmos, Neural:X, A-DSX, Multi Ch Stereo, Stereo, Virtual, Auto, Direct, Pure Direct) –
  each with the layout it plays; modes not possible with the current signal are greyed out.
  Upmix modes are reached in one jump within the active group, like the official app
- **Quick switches:** “Center +” (center channel +3 dB, tap again to undo), “Night”
  (Dynamic Volume) and “Bass” (subwoofer level in 0.5 dB steps)
- **Customizable (✎):** three scene buttons with your own names – input, surround mode and volume
  via “Use current settings” – and up to 5 favourite inputs (“Input” button).
  All receiver inputs are also available from the header.
  Stored in `~/.config/marantz/config.json`
- **Volume strip** on the right, within thumb reach: tap or hold “+” and “−”,
  or swipe vertically; fill level and number stay in sync with the dial
- **Volume safety:** maximum 90, soft stop with a warning at 80;
  swiping on the strip already stops at 60, above that it only goes step by step with “+”
- **Sound & Levels:** Audyssey MultEQ, Dynamic EQ + reference level, Dynamic Volume, Cinema EQ,
  subwoofer level, channel levels of all speakers (±0.5 / ±3 dB)
- **EQ:** bass/treble and a **9-band graphic EQ** per speaker group
- **Keyboard shortcuts** and mouse wheel, with an in-app help (`F1`)
- **Library:** browses a UPnP media server (e.g. Plex) and plays directly on the receiver;
  with several servers, pick one with the “Server” button. Used daily with Plex; browsing also checked with
  MiniDLNA, Gerbera and Rygel in a test setup (without playback on the receiver). The voice command to play
  an artist works with Plex only –
  with cover art, seeking, queue and gapless playback (keeps playing in the background service);
  shows format, bitrate, bit depth and sample rate of the track (e.g. FLAC · Ø 2900 kbit/s · 24 Bit / 96 kHz;
  Ø = average for variable bitrate)
- **Setup menu on the TV** via an on-screen D-pad
- **English and German** – chosen automatically from the system language
- Receiver and media server are **found automatically** on the home network (SSDP / ARP)
- Optional **offline voice control** (German) with [Vosk](https://alphacephei.com/vosk/)

| EQ | Sound & Levels |
|---|---|
| ![EQ](docs/en-eq.png) | ![Sound & Levels](docs/en-sound.png) |

## Requirements and controls

- Linux with Python 3, GTK 3 and systemd (for the background service). Tested on
  Linux Mint 22.3 XFCE (Surface 3) only; other distributions and package names may differ.
- Works with **touch screen, mouse or keyboard**
- Mouse wheel over the dial or the volume strip: volume up / down (same soft stop at 80)

### Keyboard shortcuts

Press `F1` or `?` in the app (or menu ☰ → “Keyboard shortcuts”) to see this list.

| Key | Action |
|---|---|
| `+` `-` `↑` `↓` | Volume (soft stop at 80, maximum 90) |
| `M` | Mute |
| `Space` | Play / pause |
| `←` `→` | 10 seconds back / forward |
| `N` `B` `S` | Next / previous track / stop |
| `1` – `4` | Control, Sound & Levels, EQ, Library |
| `I`, then a digit | Choose input |
| `K` | Choose sound (sound mode and surround mode) |
| `Ctrl` + `1` – `3` | Start a scene |
| `P` twice | Receiver on / off |
| `Esc` | One step back (popup, editor, folder) – does not quit |
| `Ctrl` + `M` | Minimize |
| `Ctrl` + `Q` | Quit |
| `F11` | Full screen on / off |

While typing in a text field the shortcuts are off.

#### Selecting with the keyboard

| Key | Action |
|---|---|
| `Tab` / `Shift` + `Tab` | Move a golden highlight to the next / previous button or slider |
| `Enter` | Press the highlighted button, open a folder, play a track |
| `↑` `↓` | Library: select a track · highlighted slider (EQ): ±0.5 dB |
| `↑` `↓` `←` `→` | Popups: move the highlight · TV setup menu: control the menu |
| `Backspace` | Library: one folder back · TV setup menu: back |
| `Esc` | Remove the highlight, then one step back |

A touch or mouse click removes the highlight. Volume always works with `+` and `-`.

## Download

**[⬇ Download the latest release](https://github.com/amplifie/touch-remote-for-marantz/releases/latest/download/touch-remote-for-marantz.tar.gz)** (Linux only) –
all versions are listed under [Releases](https://github.com/amplifie/touch-remote-for-marantz/releases).

```bash
tar xzf touch-remote-for-marantz.tar.gz
cd touch-remote-for-marantz
./install.sh
```

## Installation

```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0   # if not installed yet
./install.sh
```

Then start **“Touch Remote for Marantz”** from the menu. The script installs for the current user only
(to `~/.local/share/marantz-fernbedienung`) and sets up the background service
`marantz-web` (systemd user service). Remove with `./uninstall.sh`.

**Language:** automatic (German if the system is set to German, otherwise English).
To change it, tap the 🌐 globe at the top right (Auto · Deutsch · English) – or set `"language"` in `~/.config/marantz/config.json`.

**Voice control (optional, German only for now):** put the Vosk library into
`~/.local/share/marantz-voice/lib` and the model `vosk-model-small-de-0.15` into
`~/.local/share/marantz-voice/model` – then the 🎤 button appears.
`mic-fix.sh` enables the built-in digital microphone of the Surface 3 (rt5645).

## How it works

| File | Purpose |
|---|---|
| `marantz.py` | Receiver control (HTTP commands, status XML, telnet queries, graphic EQ via the setup web page), command whitelist |
| `upnp.py` | Media server (UPnP ContentDirectory) and the receiver as a renderer (AVTransport) |
| `server.py` | Background service (local only): JSON API for the app, playback queue |
| `app.py` | GTK3 touch interface |
| `i18n.py` | English / German translations |
| `voice.py`, `sprachbefehle.py` | Offline speech recognition and command parsing (German) |

Python standard library + GTK/Cairo only – no other dependencies.
Only commands from a fixed list are ever sent to the receiver.

## License

MIT – see [LICENSE](LICENSE).
