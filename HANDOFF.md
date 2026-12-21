# Qu-SB Remote – handoff notes (updated 2026-12-21)

Paste this into a new Claude Code session to continue the work.

## Where the code is
- **GitHub (source of truth):** https://github.com/frnno967/qu-sb-remote (public, branch `main`), owned by the user's personal account **frnno967**.
- **Mac:** `~/qu-sb-remote` is a clone with `origin` set up. `gh` is installed at `~/bin/gh` (not on PATH; no Homebrew) and signed in as frnno967.
- **Ubuntu:** the app currently runs from `~/Downloads/qu-sb-remote/`, which is an **older copy without the desk-link work**. Replace it with a clone: `git clone https://github.com/frnno967/qu-sb-remote.git`.
- **Commit identity:** `frnno967 <73573576+frnno967@users.noreply.github.com>`, set per repo with `git config user.name` / `user.email`. The account blocks pushes that expose the user's real email, so always use the noreply address.

## The project
- A browser-based remote for an Allen & Heath **Qu-SB** mixer. It is **Python only** (standard library, Python 3.8+); the Node version was dropped.
- The app runs on the user's **Ubuntu** computer, which is on **Wi-Fi**.
- Files:
  - `server.py`: web server, WebSocket bridge and settings
  - `qu_protocol.py`: Qu MIDI protocol
  - `discovery.py`: finds mixers on the network
  - `public/index.html`: the whole UI
  - `mock_mixer.py`: simulated mixer (`--demo`)
  - `qu_link.py`: desk stereo links over Qu-Pad's protocol (TCP 51326); also a CLI (`--ip`, `--set 7 on|off`)
  - `qu_probe.py`: read-only test against a real mixer
  - `linux_launcher.py`: Linux app-menu launcher
- The app, launcher, auto-exit and network discovery all work.

## The mixer
- Qu-SB at **192.168.0.163**, firmware **1.97**, MIDI channel **1**. It is on an **unmanaged switch**, and the user's **Mac** is wired to the same switch.
- **Inputs 1+2 are stereo-linked on the desk:** their pans mirror and phantom power follows the link.
- The MIDI-over-TCP port is **51325**, and the mixer accepts **only one** client there. Close the Qu-SB Remote app before running any probe. Qu-Pad uses its own connection and can run alongside.

## User preferences
- **No confirmation prompts for phantom power.**
- **Ask before sending anything that changes settings on the mixer.** Read-only captures and requests are fine.

## Done so far
1. **Fixed the meter decoding in `qu_protocol.py`.** This was checked against a real capture and then in the app by the user ("meters looked good").
   - Each meter value is a 16-bit **little-endian** number, stored with 7-in-8 packing (MSB-first bit order). dB = (value − 0x8000) / 256, and silence reads −110 dB. The old code read the values as big-endian.
   - Each block holds 790 values. Every channel has 10 meters. A stereo channel sends a **10-value L block followed by a 10-value R block**, not interleaved L/R pairs; the old code assumed interleaved.
   - The block order was already right:

     | Values | Contents |
     |---|---|
     | 0–239 | Inputs 1–24 |
     | 240–299 | ST 1–3 |
     | 300–319 | Two blocks the app doesn't use |
     | 320–399 | Inputs 25–32 |
     | 400–439 | Mixes 1–4 |
     | 440–519 | Mixes 5-6, 7-8, 9-10 and Main LR (LR confirmed at 500) |
     | 520–599 | Groups |
     | 600–639 | Matrix |
     | 640 and up | Outputs, a 31-band RTA and other meters the app doesn't use |

   - `mock_mixer.py` and the README were updated to match. A&H's protocol PDF couldn't be downloaded (HTTP 403), so each meter's exact meaning within a block is inferred from measurements.
2. **Removed the phantom power (48V) confirmation** from `public/index.html` and updated the README.
3. **Showed that the desk link is not in the MIDI protocol.**
   - Toggling the 1+2 link in Qu-Pad makes the mixer re-send channel 2's settings and then its full state, about 2,450 NRPN messages each time.
   - The burst is **byte-for-byte identical for unlink and re-link**.
   - Full state snapshots before and after are identical: no NRPN, note or SysEx message carries the link state.
   - Changing gain on the linked pair is reported as identical messages for both channels (0x20 and 0x21).
   - **Conclusion:** the app's link button (which only copies changes made from the app) can't show or control the desk link over MIDI.

4. **Found Qu-Pad's link message and added real desk-link control to the app** (2026-12-21).
   - Captured Qu-Pad over USB with `rvictl` (needed Xcode 16.4 from developer.apple.com, because the Mac runs macOS 15.5; `rvictl` is at `/Library/Apple/usr/bin/rvictl`, and `com.apple.rpmuxd` had to be loaded with launchctl first). Internet Sharing did not work: Qu-Pad loses the connection behind NAT.
   - Qu-Pad protocol: TCP **51326**. Messages are `7F`, type, length (LE16), payload; the mixer also sends 9-byte `F7 …` messages.
     - Hello `7F 00` + client UDP port (LE16); the mixer replies with its own UDP port (it varies: 49152, 49153).
     - Request `7F 04 <id> 00`; id `02` returns `7F 06`, the full-state dump (25,888 bytes): a 192-byte header, then a 192-byte record per input. **Byte 0 of a record = 1 when that input is linked.**
     - Link: `7F 09 0A 00 <a> <b> <on> 00 00 00 FF FF FF FF` (a, b zero-based, a even). The mixer echoes `00 <b> <on> …`, then sends `F7 22 15 26/10 02 <b> FF <on> 00`.
     - Heartbeat: UDP `7F 25 00 00` to the mixer's UDP port every second, or the mixer closes TCP after ~6 s. The mixer streams meters to the client UDP port (~150 packets/s), which the app leaves unread.
   - Tested on the real desk: linking and unlinking 7+8 worked (user approved). The link state reads back correctly.
   - `qu_link.py` (new): `DeskLink` asyncio class plus a CLI. `server.py` connects it alongside MIDI; the link button uses the desk link (`linkMode: 'desk'`) and falls back to the old app-only link when it can't connect (demo). The app-side copying of fader/gain/mute to the partner stays in place in both modes. README updated.
   - Server end-to-end check (read-only) reported 1+2 as a desk link; `--demo` falls back to app-only links. **Not yet done:** the user clicking the link button in the app against the real desk.

5. **Published to GitHub** (2026-12-21): added `.gitignore` (Python cache, `config.json`, probe logs, captures) and pushed to frnno967/qu-sb-remote. `qu_link.py`'s default `--ip` is now the Qu factory default 192.168.1.70; use `--ip 192.168.0.163` for this mixer.

## Desk link: status
1. Done (2026-12-21): the link button was tested on the real desk from Ubuntu. Link and unlink work, and 1+2 shows as linked.
2. Done (2026-12-21): moving a fader on a desk-linked pair made the partner jump, because the app and the desk both moved it. The app now copies changes to the partner only for app-only links (`copyTo()` in `public/index.html`); desk links are left to the mixer.
3. Done (2026-12-21): `mock_mixer.py` simulates the desk link on a second port (hello/UDP heartbeat with the 6 s timeout, state dump with link flags, link/unlink with the echo and F7 notice). Linked inputs follow each other's fader, sends, gain, 48V, trim and mute, and linking copies the left input's settings to the right. `--demo` connects `DeskLink` to it (`desk.port`), with Keys L + Keys R (11+12) linked at start.
4. Unknowns: the Qu-Pad protocol is undocumented and was only checked on Qu-SB firmware 1.97; other models or firmware may differ (the app then falls back to app-only links).

## Next session: feature parity with Qu-Pad
**Goal (stated by the user):** support as many mixer features as possible in the browser, so it can do what the Qu-Pad iPad app does: delay, EQ, compression and everything else that can be controlled.

**What we have.** The MIDI full-state sync already carries many settings the app ignores. NRPN parameter IDs that aren't mapped yet, with how many times each appeared in one sync:
- `01`–`07`, `09`–`0B`, `0D`–`11`: 15 IDs, ×53 each (one per channel with processing)
- `61`–`68`: ×49 each
- `41`–`46`: ×35 each (inputs + ST)
- `6B`–`6D`: ×57 each
- `48`, `49`: ×66 each
- `70`: ×392; `71`: ×14; `56`: ×11; `5E`, `47`: ×4 each

The counts suggest these are the channel processing (HPF, gate, 4-band PEQ, compressor, delay) and bus settings, but **none of this is confirmed**.

Raw captures are on the Ubuntu computer in `~/qu-sb-captures/` (outside the repo): `qu_probe_log.txt` (probe run, including raw traffic), `link_capture.log.json` (full NRPN snapshots of the whole desk) and `link_capture.py` (the read-only snapshot-and-diff capture script).

**Plan**
1. **Map the settings, read-only.** Change one setting at a time in Qu-Pad (for example PEQ band 1 gain, then its frequency, then compressor threshold) while `link_capture.py` records. Each snapshot diff gives the parameter ID, the VX value, and the value scale (how raw values convert to dB, Hz, ms or ratios). Nothing is sent to the mixer.
2. **Check writing, with the user's OK first.** For each group of settings, send one test change on an unused channel while the user watches the desk.
3. **Build the UI.** Add a channel detail panel, opened from a strip like Qu-Pad's processing screens, with sections for HPF, gate, PEQ (with a frequency-response curve), compressor and delay. Keep the app's existing style and the single `public/index.html`.
4. **Extend the simulated mixer** (`mock_mixer.py`) with the new parameters so `--demo` shows them.
5. **Use the Qu-Pad protocol (TCP 51326) where MIDI stops.** FX settings, the graphic EQ on outputs, routing and patching, and some system settings may only be reachable there. Capture Qu-Pad over USB from the Mac (`rvictl`, as for the desk link) and decode with the same snapshot-and-diff approach.

**Progress (2026-12-21, Ubuntu): UI built first, protocol to be verified later.**
- `qu_protocol.py`: `PROC_SECTIONS` (which channel kinds have HPF, gate, PEQ, comp, delay, GEQ, taken from the real sync) and `PROC` (one entry per parameter: ID, section, band, scale and range, `verified`). `QuMixer.set_proc()` writes; incoming NRPNs for these IDs land in `state[ch]['p'][id]`, GEQ bands (ID 0x70, VX = band) in `state[ch]['geq'][band]`.
- Mapping guesses in `PROC` (all `verified: False`): PEQ 01-11 (LF 01-04, LM 05-07, HM 09-0B, HF 0D-10, 11 in; gain 0x40 = 0 dB; freq log 20 Hz-20 kHz); comp 61 type, 62 attack, 63 release, 64 knee, 65 ratio, 66 threshold, 67 gain, 68 in; gate 41 attack, 42 release, 43 hold, 44 threshold, 45 depth, 46 in; HPF 13 freq, 14 in; 6A polarity; delay 6B in, 6C/6D = 14-bit time in samples at 48 kHz (max 341 ms); GEQ 70 band gain (0x40 = 0 dB), 71 in. Real input 1 defaults decode to PEQ 63 Hz / 196 Hz / 2.53 kHz / 9.86 kHz, HPF 99 Hz.
- Still unknown, not in the UI: 47/48/49 on FX sends 00-03 (FX parameters?), 56 on stereo outputs (VA 0x25 = centre: balance?), 5E on groups.
- `server.py`: sends the table in `hello` (`proc`); `{t: 'proc'}` writes only if the parameter is verified, or in `--demo`, or with the new `--allow-unverified` flag.
- `public/index.html`: PROC button on each strip opens the processing screen (tabs per section, ◀ ▶ channel stepping, PEQ+HPF response curve, compressor transfer curve, delay knob + ms box, 28 GEQ sliders with Flat). Unverified controls are read-only with a notice. Processing is copied to the partner only for app-only links, as for the other controls.
- `mock_mixer.py`: real default values for every channel kind, demo settings on Kick, Snare, Vox 1, Pastor and Main LR's GEQ; desk-linked inputs share processing.
- Tested: demo in headless Chrome (all tabs render, no JS errors), write/re-sync round trip against the simulated mixer, and read-only display against the real desk.
- **Next:** verify on the desk with `param_capture.py` (step list: change one setting at a time in Qu-Pad on Input 3, min/max/middle, ~3 s pauses, noting displayed values), correct `PROC`, set `verified: True`; then a write test per section with the user's OK.

**For that session:** have Qu-Pad handy, and a channel whose settings can be changed for the write tests. Remember the mixer allows only one MIDI client: close the app before running captures.

## Done: PEQ and HPF mapped by screen mirroring (2026-12-21, Mac)
- **Method:** the iPad is mirrored to the Mac with QuickTime (File › New Movie Recording, camera = iPad). Mirroring only shows the screen, so the user moves the controls in Qu-Pad. `tools/param_capture.py` logs the MIDI changes, and `tools/mirror_watch.py` screenshots the QuickTime window 0.4 s after each burst of changes (`screencapture -l <window number>`; Terminal already has Screen Recording permission). Raw values and Qu-Pad's display are then paired by timestamp. Captures are in `~/qu-sb-captures/` on the Mac.
- **Confirmed and marked `verified: True`** (CH3 = MIDI channel 0x22):
  - PEQ In 0x11.
  - Gain 01/05/09/0D: 64 = 0 dB, 0 = −15, 127 = +15.
  - Freq 02/06/0A/0E: log 20 Hz–20 kHz.
  - Width 03/07/0B/0F: 25 fixed steps, 1.5 … 1/9 oct (`PEQ_WIDTHS`). LM/HM: raw = round(i·127/24). LF/HF: raw = round((i+1)·127/25), so 0x05 = 1.5 oct.
  - Type 04 (LF): bell 0, shelf 6. Type 10 (HF): bell 0, shelf 7. In Qu-Pad, shelf is the bottom end of the width slider; the width value is kept.
  - HPF In 0x14, Freq 0x13: log 20 Hz–2 kHz.
- **The formulas are exact.** After the app wrote raw values, Qu-Pad showed exactly the predicted 62.7 Hz, 196 Hz, 2.53 kHz, 9.86 kHz and 98.6 Hz. The mixer keeps finer values than MIDI's 7 bits: Qu-Pad set 63/200/2.50k/10.00k/100 Hz, which the mixer reports as the same raw values. So MIDI can't restore the exact originals; Qu-Pad's Reset can.
- **Bug fixed:** processing parameters travel with **VX 00**, not 07. Every processing ID in the sync uses 00 (fader 0x17/0x18 and 0x56 use 07). `set_proc`, `server.py` and the UI now send 00; the simulated mixer reports processing with 00.
- **First real write test passed:** the 14 original CH3 values were written with `QuMixer.set_proc`; Qu-Pad updated live and a fresh snapshot matched the "before" snapshot exactly. The UI's PEQ controls haven't been clicked against the real desk yet.
- `tools/headless_check.py`: stdlib Chrome DevTools driver to check the UI against `--demo` (run JS, read values and exceptions, screenshot).
- **Gate, verified:** In 0x46; Threshold 0x44 lin −72..+18 dB; Depth 0x45 lin 0..60 dB; Attack 0x41 log 50 µs..300 ms; Hold 0x43 log 10 ms..5 s; Release 0x42 log 10 ms..1 s. The earlier guesses were all right. Qu-Pad's gate screen has no other settings that travel over MIDI.
- **Compressor, verified:** In 0x68; Type 0x61 (0 Manual Peak, 1 Manual RMS, 2 Auto Slow Opto, 3 Auto Punchbag); Soft Knee 0x64; Threshold 0x66 lin −46..+18 dB; Attack 0x62 log 0.3..300 ms; Release 0x63 log 100 ms..2 s; Gain 0x67 lin 0..18 dB. Ratio 0x65 is 17 fixed steps, raw = round(i·127/16): 1, 1.05, 1.1, 1.2, 1.3, 1.4, 1.6, 1.8, 2, 2.2, 2.6, 3.2, 4, 5, 6, 10, ∞ (`COMP_RATIOS`).
- After each section, CH3 was written back over MIDI and a fresh snapshot matched the one before (user approved each write).
- **Delay, verified on an input** (Qu-Pad: CH3 page, Delay box): In is **0x6D**, Time is **0x6C** alone, raw 0–64 = 0–85.0 ms (≈1.33 ms per step; Qu-Pad sets finer times, which the mixer reports rounded). The old guess (0x6B in, 14-bit time in 6C/6D) was wrong. 0x6B is in every delay's sync but never changed: meaning unknown. Output delay is assumed to use the same scale (not checked).
- **Polarity 0x6A, verified** (Qu-Pad: CH3 page, Input Source box).
- **GEQ, verified on Main LR** (Qu-Pad: LR › GEQ): In 0x71; Band 0x70 with VX = band 0–27 (0 = 31 Hz, 15 = 1 kHz, 27 = 16 kHz), raw 64 = 0 dB, linear ±12 dB. Qu-Pad shows no numbers on the GEQ, so the scale was checked from fader positions (0x23 ≈ −5, 0x50 ≈ +3, 0x64 ≈ +7). Qu-Pad's Reset sends all 28 bands at 0x40.
- **Ducker (2026-12-21, user asked for the test):** with Qu-Pad on CH3 › Ducker, 0x40 (03 → 00, 43), 0x5C (03 → 00, 43) and 0x6B (00 → 01) were each written to CH3 and put back. Nothing on the ducker screen changed (screenshot pixel diff), and the end snapshot matched. CH3's sync has no other unmapped IDs, so the **ducker (trigger, input, attack, hold, release, threshold, depth) is probably not in the MIDI protocol**; look for it in the Qu-Pad protocol. 0x40 and 0x5C are still unknown; next, watch the Gate, Compressor and CH3 pages while writing them.
- - **Every entry in `PROC` is now verified.** Not mapped yet: 0x6B (in every delay's sync), 47/48/49 on FX sends, 56 on stereo outputs, 5E on groups. Then the Qu-Pad-only features (FX settings, routing, scenes).
- The UI's processing controls have been tested against `--demo` and the mixer's writes with `QuMixer.set_proc`, but not yet by clicking the app against the real desk.

## Next: Claude on the Mac drives Qu-Pad on the real iPad (planned 2026-12-21)
**Goal:** Claude Code on the Mac taps and drags controls in Qu-Pad on the USB-connected iPad, reads what Qu-Pad displays, and records the mixer's traffic at the same time. That maps settings without the user doing each step by hand.

**How the Mac controls the iPad**
- Use Appium with WebDriverAgent (an Apple XCUITest runner), installed on the Mac with Xcode, over the iPad's USB cable.
- WebDriverAgent must be signed with the user's Apple ID (a free account works, but the signature expires every 7 days). This needs Developer Mode on the iPad, and the user does the signing steps.
- From Python on the Mac, Claude launches Qu-Pad by its app ID, taps, drags and takes screenshots.
- Qu-Pad's on-screen labels may also be readable through the iPad's accessibility system. If not, Claude reads values from the screenshots.
- Fallback if signing is blocked: mirror the iPad's screen with QuickTime and control it by hand or by computer use. That is slower and less precise.

**Capturing at the same time**
- MIDI side: `tools/param_capture.py` (read-only live logger of every NRPN/mute/SysEx change, with timestamps; stops when its stop file appears) and `tools/snapshot_capture.py` (read-only full-state snapshots and diffs). Only one MIDI client is allowed, so the Ubuntu app must be closed.
- Qu-Pad side: capture with `rvictl` and `tcpdump` on `rvi0`, as for the desk link. This finds settings that only travel over the Qu-Pad protocol (port 51326).
- Each scripted step is logged with a timestamp, so changes line up with what Qu-Pad shows.

**What to map, in order**
1. The guessed `PROC` table: HPF, gate, PEQ, compressor, delay and GEQ. For each setting: minimum, maximum and several values in between, reading the displayed value each time to fit the dB, Hz, ms or ratio scale.
2. The settings the app hasn't identified yet: IDs 47/48/49 on the FX sends, 56 on stereo outputs, and 5E on groups.
3. Features that may only exist in Qu-Pad's protocol: FX settings, routing and patching, scenes and other system settings.

**Safety**
- Driving Qu-Pad changes the real mixer, so the user approves each session first, and only a channel or bus they set aside is used.
- Snapshot the full mixer state before and after each session, and put everything back afterwards. Check the restore by comparing the snapshots.
- No scene recalls, network changes or firmware actions unless the user asks for them.

**Output**
- Corrections to the `PROC` table in `qu_protocol.py`, with `verified: True` on each confirmed entry.
- Notes on any Qu-Pad-protocol findings in this file. Raw captures stay outside the repo (`.gitignore` covers `*.pcap`; keep logs in a folder like `~/qu-sb-captures`).

