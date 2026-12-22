# Qu-SB Remote

A browser-based remote for the Allen & Heath **Qu-SB** (also works with Qu-Pac, Qu-16/24/32).
Run the Python server on a computer. Control the mixer in a browser on that computer, or on any computer, phone, or tablet on the same network.

![Qu-SB Remote showing Inputs 1–16 on the Main LR view, with gain, 48V, mutes, faders and live meters](docs/screenshot.png)
*The Main LR view of Inputs 1–16, running against the built-in demo mixer (`python3 server.py --demo`).*

**What it does**
- Faders, mutes, **solo** and pan for every channel: Inputs 1–32, ST 1–3, FX returns, Main LR, Mixes, Groups, Matrix, FX sends, DCAs and mute groups
- **Preamp gain** for each input, with a signal light for setting levels. Works with local inputs and dSNAKE stage-box inputs (shown as "DS n"). Channels fed from USB and the ST inputs get a trim control instead.
- **Phantom power (48V)** for each input, switched with one tap
- **Level meters** next to every fader, with peak hold
- **Processing screens** (the **PROC** button on a strip): HPF and polarity, 4-band PEQ with a response curve, gate and compressor with transfer curves, delay, and the 28-band graphic EQ on outputs. Checked against Qu-Pad on a real Qu-SB: see below.
- **Stereo linking** of input pairs (1+2, 3+4, …), shown and set on the desk itself
- **Sends on faders:** pick *Mix 1* (etc.) in the **Faders** row, and the faders set each channel's send to that mix. This works well for musicians' monitor mixes on a phone. Each strip also shows **ON/OFF** (whether it feeds this mix) and **PRE/POST** (send taken before or after the fader); an unassigned channel's send fader is dimmed.
- **Main LR routing:** on the *Main LR* view, each source has a **→ LR** toggle for whether it feeds the main mix.
- **DCA & Mute Groups:** on the *DCA & Mute Grp* layer, each group master has an **ASSIGN** button that opens a panel for choosing which channels belong to that DCA or mute group.
- **Input source:** a small button under each input's gain knob switches the source — **Local** preamp, **dSNAKE** stage box, or **USB** — and the gain control follows (preamp gain or digital trim).
- **Qu-Drive recording:** start and stop stereo and 18-track multitrack recordings on the USB drive plugged into the mixer, with elapsed time and a level meter for every track. Play them back too: pick a track by name, play, pause and seek. Choose what each multitrack track records.
- **Finds your mixer automatically.** Pick it from a list.
- Channel names are read from the mixer. Click a name to rename it (6 characters max).
- **Ducker, FX presets and FX settings**, which the mixer's MIDI protocol doesn't offer
- **Transport buttons for Logic Pro** and other recording software, when the app runs on a Mac
- **Scenes** (1–100) by name: recall, store the current mix, rename and clear (the **⋯** button next to Recall)
- Two-way sync: when someone changes something on the desk or in Qu-Pad, the screen updates
- Any number of phones or tablets can connect to the app at the same time

## Requirements
**Python 3.8 or newer.** Nothing else, because it uses only Python's standard library.
- **Ubuntu / Linux:** already installed.
- **Windows:** install it from https://www.python.org/downloads/ (or the Microsoft Store).
- **Mac:** install it from https://www.python.org/downloads/. You can also run `xcode-select --install`.

## Start it
| System | How |
|---|---|
| Ubuntu / Linux | `python3 server.py` or `./start.sh`. To add **Qu-SB Remote** to the app menu, run `bash install-linux-menu-entry.sh` once. It first removes any older Qu-SB Remote launchers. |
| Windows | Double-click `Start Qu Remote (Windows).bat` |
| Mac | Double-click `Start Qu Remote (Mac).command`. The first time, right-click it and choose Open. |
| Any | `python3 server.py` |

The app opens in your browser and searches the network for mixers. Click yours. The app remembers it and reconnects next time.
To switch mixers later, press **Mixer: …** in the top bar. You can also type an IP address there.

**Phones and tablets:** open the address on the **Remote:** button at the top of the app (click it to copy), which is also printed at startup as "Phones/tablets" (for example `http://192.168.1.20:8080`).
Add it to the home screen to get a full-screen app. On Ubuntu, if phones can't connect and the firewall is on (`sudo ufw status`), run `sudo ufw allow 8080/tcp`.

**Updating:** if you cloned the app with git, run `git pull` in its folder. Otherwise delete the old folder and unzip the new version in its place. Your remembered mixer is kept, because settings are stored outside the app folder
(`~/.config/qu-sb-remote/` on Linux, `%APPDATA%\qu-sb-remote` on Windows, `~/Library/Application Support/qu-sb-remote` on Mac).
On Linux, the app menu entry repairs itself the first time you start the new copy. Or run `bash install-linux-menu-entry.sh` again.
To remove the launcher completely, run `python3 linux_launcher.py --remove`.

**Try it without a mixer:** `python3 server.py --demo` starts a simulated Qu-SB. It also simulates the desk's stereo links (Keys L + Keys R start linked).

## Stopping it
- The app **quits by itself a few seconds after you close its browser window on this computer**. Reloading the page doesn't stop it.
- You can also use the **⏻** button in the top bar on this computer. On a phone or tablet, ⏻ only disconnects that device.
- Phones and tablets don't keep it running and don't stop it: closing the browser on the computer stops the app for everyone.
  If you want the computer to run it **only for phones and tablets**, with no browser open, start it with `--stay`. Then stop it with Ctrl+C, or with ⏻ in a browser on the computer.
- If you start it while it's already running, it just opens the running copy in the browser.

### Options
| Flag | Meaning |
|---|---|
| `--mixer 192.168.1.70` | Connect to this mixer at startup |
| `--port 8080` | Port of the web UI |
| `--bind 127.0.0.1` | Allow only this computer to use the UI (the default `0.0.0.0` allows the whole LAN) |
| `--stay` | Keep running when the browser on this computer is closed |
| `--exit-delay 8` | Seconds to wait after the last local browser window closes |
| `--no-open` | Don't open a browser automatically |
| `--install-menu` / `--uninstall-menu` | Linux: add, repair or remove the app menu entry |
| `--demo` | Use the simulated mixer |
| `--allow-unverified` | Let the processing screens change settings whose protocol mapping hasn't been checked on a real desk yet |

## Using it
- **Drag** a fader. **Tap the track** to jump. **Double-tap** to set it to 0 dB. **Scroll wheel** moves 1 step, and **Shift-drag** gives fine control.
- **Faders** row: *Main LR* sets channel levels. Any other bus makes the faders set sends to it. The strip on the right is always that bus's master.
- Pan sliders appear only where pan applies: Main LR and the stereo mixes and groups. Double-click a pan slider to centre it.
- **Output balance:** the master strips of stereo outputs (Main LR, Mix 5-6 to 9-10, groups and matrix) have the same slider for left/right balance.
- **Qu-Drive:** opens the recorder panel. Starting takes about 3 seconds while the mixer prepares the drive. Recording carries on in the mixer if you close the panel or the app. Click a track's meter to choose what it records (not while recording); the same setting feeds a computer connected by USB. With **Insert Sends**, inputs are recorded straight after the preamp, so mutes, faders and EQ don't affect them; **Direct Outs** takes each channel's direct output instead. Stereo playback comes out on ST 3, and multitrack on the channels whose source is USB. Pick a track by name from the menu; new recordings show up there after a few seconds. Format the drive in the mixer first, or it may refuse to play stereo recordings. Multitrack needs a fast drive: the panel warns you if the drive can't keep up. The **DAW** window is separate and doesn't control this recorder.
- **DAW:** opens a small window with transport buttons for recording software such as Logic Pro (rewind, stop, play, record, fast forward), also from a phone or tablet. This works when the app runs on a Mac, on the same computer as the recording software. The app shows up there as a MIDI input called **Qu-SB Remote**; turn on listening to MIDI Machine Control (MMC) in the recording software.
  In Logic Pro that's in **File → Project Settings → Synchronization → MIDI**, saved with each project. The buttons can't show whether the software is playing or recording.
- **Scenes:** pick one by name at the top and press **Recall** (it asks first). **⋯** opens the list, where you can store the current mix, rename or clear a scene. Names can have up to 14 characters. Changes made in Qu-Pad show up within about 20 seconds. Recall filters and safes can only be set in Qu-Pad. Like the ducker, names and storing use the connection on Qu-Pad's port; without it you can still recall scenes by number.
- Mutes are always the channel's own mute.
- **Gain:** drag the knob up or down. Scroll gives 1 step, and Shift-drag gives fine control. On a trim control, double-click sets 0 dB.
  The light next to the knob shows the input signal: green is good, yellow is hot, and red is close to clipping.
- **Type a value:** click any dB, Hz or ms readout (fader/send level, gain or trim, every processing knob, GEQ bands) and type a number, then press Enter (Esc cancels). Units are optional: `3.1`, `-5`, `1.2k` or `1.2 kHz`, `250 Hz`, `0.5 s`, `50 us`, `1/3` (PEQ width), `4` or `inf` (ratio), `-inf` or `off` (fader). An entry that isn't a number, is out of range or has the wrong unit shakes red and isn't sent. The mixer works in 128 steps, so the value snaps to the nearest one (3.1 dB on a fader becomes +3.0).
- **48V** switches immediately, without asking. Pull the fader down first to avoid a thump.
- **Solo** works like PAFL on the desk. By default the Qu cancels the previous solo when you press a new one, and the app follows whatever the desk does.
- **Link** (the chain button between two strips): linked pairs turn purple. The button shows and sets the **desk's own stereo link**, the same one as on the desk or in Qu-Pad, and it updates when someone changes it there.
  This uses a second connection on Qu-Pad's port (51326), because the MIDI protocol has no link command. It sits alongside Qu-Pad and doesn't use up the single MIDI connection.
  If that connection can't be made (for example with firmware that behaves differently), the button falls back to an **app-only link**: moving the fader, a send, the gain or 48V on one strip moves the other by the same amount, and mute follows too. That only affects changes made from this app, and those links are remembered.

## Processing screens
Press **PROC** on a strip to open its processing: HPF, gate, ducker (inputs), PEQ, compressor, delay and (on outputs) GEQ. ◀ ▶ step through channels, and the dot on each tab shows whether that section is switched in. On the EQ curve, drag a band's dot to set its frequency (left/right) and gain (up/down), and scroll over it to change its width; the grey dot is the HPF frequency. On the gate and compressor curves, drag the dot left/right to set the threshold.

**Spectrum:** the Main LR EQ always shows the live spectrum of the main mix behind the curve. On any other channel, press **Spectrum** on the HPF or PEQ screen. The mixer can only analyse what is soloed, so this **solos the channel while its EQ is open** and changes what you hear in the headphones and monitor output. It's off until you turn it on, and your earlier solos come back when you close the screen, switch tabs or lose the connection.

**FX presets:** each FX return strip (**Stereo & FX Ret** layer) has a menu showing the preset in that FX unit. Pick another factory preset to load it; the app asks first, because loading replaces the unit's settings. Like the ducker, this uses the connection on Qu-Pad's port. Presets saved in the mixer's user library aren't listed.

**FX settings:** press **PROC** on an FX return and open the **FX** tab for the settings of the loaded effect: reverbs (including Qu-Pad's Expert pages), delay, flanger, chorus, symphonic chorus, ADT, gated verb and phaser. To undo changes, load the preset again. Changes made in Qu-Pad show up within a few seconds.

**Delay tap tempo:** when a delay is loaded, its FX return strip also has **TAP L** and **TAP R** buttons. Tap in time, at least twice, to set the delay time; the app averages your last few taps. **L=R** uses one time for both sides.

**Ducker:** it shares the channel's insert slot, so it only works while **Slot** is set to **Ducker**. Switching **Trigger** to **Gang** makes the mixer reset the ducker's levels and times to their defaults. The MIDI protocol doesn't include the ducker, so it uses the same second connection as the stereo links; if that isn't available, the Ducker tab is hidden. Changes made in Qu-Pad show up within a few seconds.

A&H doesn't document which MIDI number is which setting or how values convert to dB, Hz or ms. The app's mapping (the `PROC` table in `qu_protocol.py`) was worked out by changing each setting in Qu-Pad and comparing what Qu-Pad shows with what the mixer reports. Every setting on these screens has been checked that way on a Qu-SB (firmware 1.97). The controls were also tested from the app's screens on the real mixer.
- **Fixed steps, as in Qu-Pad:** PEQ width (25 steps, 1.5 to 1/9 octave, with shelf on the low and high bands) and compressor ratio (17 steps, 1:1 to ∞).
- **MIDI is coarser than Qu-Pad:** the mixer reports each setting in 128 steps, so a value set in Qu-Pad (for example 200 Hz) may show here as the nearest step (196 Hz). Delay goes up to 85 ms in steps of about 1.3 ms. The GEQ's 0 dB is really +0.09 dB, because no step falls exactly on zero.
- **Not available over MIDI:** the ducker, FX settings, Qu-Drive, and scene names and storing (the app uses Qu-Pad's own protocol for those), and anything else not on these screens, such as routing.

A parameter whose entry isn't marked `verified: True` stays read-only on a real mixer unless the app is started with `--allow-unverified`. All current ones are verified. In `--demo` everything works.

## Meters
The meter layout has been checked against a real Qu-SB (firmware 1.97). A&H's document describes it only roughly: values are 16-bit little-endian, and a stereo channel sends a full block for L followed by one for R.
If a meter ever shows the wrong channel on another model or firmware, run `python3 qu_probe.py <mixer-ip>` and make sound on **input 1 only** when it asks.
The log (`qu_probe_log.txt`) shows exactly which meters responded.

## How "Find mixer" works
The app does two things at once and takes about 3 seconds:
- It sends the same UDP "QU Find" broadcast that Qu-Pad uses (port 51320).
- It quickly checks every address on your local subnet (and the Qu factory default 192.168.1.70) for the mixer's control port 51325. It asks each one for its model and firmware.

The search only covers networks this computer is directly on. If the mixer is behind another router, type its IP address instead.
To test the search on its own, run `python3 discovery.py`.

## Things to know
- **The Qu accepts only one MIDI-over-TCP connection at a time.** Close A&H MIDI Control, Companion or QLab connections to the same desk first. Qu-Pad uses its own connection and runs alongside.
- The mixer drops idle connections, so the app sends a keep-alive every second and reconnects automatically if the network blips.
- The dB readouts use A&H's published fader table. They're accurate to about a dB between the table's points.
- Anyone on the network who can open the page can control the mixer. Use `--bind 127.0.0.1` or a closed network if that matters.

## Testing against a mixer: `qu_probe.py`
This script is read-only and never changes anything on the desk. It records exactly what your mixer sends, which helps when adding features or tracking down problems:
```bash
python3 qu_probe.py 192.168.1.70
```
Everything is saved to `qu_probe_log.txt`.

## Files
- `server.py` – the app: web server, WebSocket bridge, settings and Linux menu entry
- `qu_protocol.py` – Qu MIDI protocol: connection, keep-alive, parsing and commands, and the processing parameter table (`PROC`)
- `discovery.py` – network search for mixers
- `public/index.html` – the whole UI (one file)
- `mock_mixer.py` – simulated Qu-SB for `--demo` and testing, including a simulated Qu-Pad port (desk links, ducker, FX, Qu-Drive and scenes)
- `daw_midi.py` – MIDI port for the DAW buttons (Mac only)
- `qu_link.py` – desk stereo links, the ducker, FX, Qu-Drive and scenes over Qu-Pad's protocol (TCP 51326); also a command-line tool: `python3 qu_link.py --ip <mixer-ip>` shows linked pairs, `--set 7 on|off` links or unlinks 7+8
- `qu_probe.py` – read-only mixer test
- `tools/param_capture.py`, `tools/snapshot_capture.py` – read-only capture tools for mapping mixer settings (log every change, or compare full-state snapshots)
- `linux_launcher.py` – creates, repairs or removes the Linux app-menu launcher
- `icon.svg` – app icon
- Launchers: `start.sh`, `install-linux-menu-entry.sh`, `Start Qu Remote (Windows).bat`, `Start Qu Remote (Mac).command`

Protocol reference: Allen & Heath, *Qu Mixer MIDI Protocol – Firmware V1.9+*. Some details (keep-alive, PAFL, 48V, the finer fader dB table) were checked against the
[Bitfocus Companion Qu module](https://github.com/bitfocus/companion-module-allenheath-qu) (MIT licence).
