# Qu-SB Remote – handoff notes (updated 2026-12-22, after the scenes, track names and DAW session)

Paste this into a new Claude Code session to continue the work.

## Where the code is
- **GitHub (source of truth):** https://github.com/frnno967/qu-sb-remote (public, branch `main`), owned by the user's personal account **frnno967**.
- **Mac:** `~/qu-sb-remote` is a clone with `origin` set up. `gh` is installed at `~/bin/gh` (not on PATH; no Homebrew) and signed in as frnno967.
- **Ubuntu:** the working copy is a clone at `~/qu-sb-remote` (the old `~/Downloads/qu-sb-remote/` copy is obsolete). The app is run and desk-tested from here: `python3 server.py --mixer 192.168.0.163`.
- **Commit identity:** `frnno967 <73573576+frnno967@users.noreply.github.com>`, set per repo with `git config user.name` / `user.email`. The account blocks pushes that expose the user's real email, so always use the noreply address.

## The project
- A browser-based remote for an Allen & Heath **Qu-SB** mixer. It is **Python only** (standard library, Python 3.8+); the Node version was dropped.
- The app runs on the user's **Ubuntu** computer (Wi-Fi) or on the **Mac**, where it can also control Logic Pro. The user often controls it from an **iPad** in Safari.
- Files:
  - `server.py`: web server, WebSocket bridge and settings
  - `qu_protocol.py`: Qu MIDI protocol
  - `discovery.py`: finds mixers on the network
  - `public/index.html`: the whole UI
  - `mock_mixer.py`: simulated mixer (`--demo`)
  - `daw_midi.py`: MIDI port on a Mac for the DAW transport buttons
  - `qu_link.py`: everything over Qu-Pad's protocol (TCP 51326): stereo links, ducker, FX, Qu-Drive, track sources and names, scenes; also a CLI (`--ip`, `--set 7 on|off`)
  - `qu_probe.py`: read-only test against a real mixer
  - `linux_launcher.py`: Linux app-menu launcher
  - `tools/`: helpers for mapping the protocol (see "How to map a setting" below)
- The app, launcher, auto-exit and network discovery all work.

## The mixer
- Qu-SB at **192.168.0.163**, firmware **1.97**, MIDI channel **1**. It is on an **unmanaged switch**, and the user's **Mac** is wired to the same switch.
- **Inputs 1+2 are stereo-linked on the desk:** their pans mirror and phantom power follows the link.
- It is connected to the Mac by USB (32-in/32-out audio, and a MIDI port called `QU-SB MIDI Out`).
- The MIDI-over-TCP port is **51325**, and the mixer accepts **only one** client there. Close the Qu-SB Remote app before running any probe. Qu-Pad uses its own connection and can run alongside.

## User preferences
- **No confirmation prompts for phantom power.**
- **Testing commands on the real mixer is allowed without asking** (user, 2026-12-21). Snapshot before and after, and put settings back. Scene recalls still need a yes each time.
- **Close Logic before testing the DAW buttons**, or test without pressing them: Logic takes commands from the `--demo` copy too, and a test once started it playing.
- Wants large touch targets on the iPad.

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
   - Server end-to-end check (read-only) reported 1+2 as a desk link; `--demo` falls back to app-only links. The link button itself was later tested on the desk (see "Desk link: status").

5. **Published to GitHub** (2026-12-21): added `.gitignore` (Python cache, `config.json`, probe logs, captures) and pushed to frnno967/qu-sb-remote. `qu_link.py`'s default `--ip` is now the Qu factory default 192.168.1.70; use `--ip 192.168.0.163` for this mixer.

## Desk link: status
1. Done (2026-12-21): the link button was tested on the real desk from Ubuntu, and again on 21+22: link and unlink work, and linked inputs follow each other.
2. Done (2026-12-21): moving a fader on a desk-linked pair made the partner jump, because the app and the desk both moved it. The app now copies changes to the partner only for app-only links (`copyTo()` in `public/index.html`); desk links are left to the mixer.
3. Done (2026-12-21): `mock_mixer.py` simulates the desk link on a second port (hello/UDP heartbeat with the 6 s timeout, state dump with link flags, link/unlink with the echo and F7 notice). Linked inputs follow each other's fader, sends, gain, 48V, trim and mute, and linking copies the left input's settings to the right. `--demo` connects `DeskLink` to it (`desk.port`), with Keys L + Keys R (11+12) linked at start.
4. Unknowns: the Qu-Pad protocol is undocumented and was only checked on Qu-SB firmware 1.97; other models or firmware may differ (the app then falls back to app-only links).

## Processing screens: done (2026-12-21)
The PROC button on a strip opens HPF, gate, PEQ, compressor, delay and (on outputs) GEQ. Every parameter in `PROC` (`qu_protocol.py`) has been mapped against Qu-Pad's display on the real Qu-SB, and all of them are marked `verified: True`, so the app can change them on the real mixer. README and `mock_mixer.py` match.

**Protocol facts** (NRPN: CC 63 = channel, 62 = ID, 06 = value VA, 26 = VX):
- Processing parameters travel with **VX 00** (the app used to send 07, which was fixed). The GEQ uses VX = band. Fader 0x17/0x18 and 0x56 use VX 07.
- Input 3 = MIDI channel 0x22 (inputs start at 0x20). Mix 1–4 = 0x60–0x63, Main LR = 0x67.
- MIDI carries 7-bit values; Qu-Pad sets finer ones and the mixer reports them rounded (Qu-Pad's 200 Hz reads back as raw 0x2A = 196 Hz). Writing a raw value back gives exactly the predicted value in Qu-Pad, but not Qu-Pad's original fine value.

| Section | ID | Scale (raw 0–127 unless noted) |
|---|---|---|
| HPF | 0x14 In, 0x13 Freq | log 20 Hz–2 kHz |
| Polarity | 0x6A | on/off |
| Gate | 0x46 In; 0x44 Threshold; 0x45 Depth; 0x41 Attack; 0x43 Hold; 0x42 Release | lin −72..+18 dB; lin 0..60 dB; log 50 µs..300 ms; log 10 ms..5 s; log 10 ms..1 s |
| PEQ | 0x11 In; LF 01–04, LM 05–07, HM 09–0B, HF 0D–10 (gain, freq, width, type) | gain 64 = 0 dB, ±15; freq log 20 Hz–20 kHz |
| PEQ width | 0x03, 0x07, 0x0B, 0x0F | 25 fixed steps 1.5 … 1/9 oct (`PEQ_WIDTHS`). LM/HM raw = round(i·127/24); LF/HF raw = round((i+1)·127/25) |
| PEQ type | 0x04 (LF), 0x10 (HF) | bell 0; shelf 6 (LF), 7 (HF). In Qu-Pad, shelf is the bottom end of the width slider |
| Compressor | 0x68 In; 0x61 Type; 0x64 Soft Knee; 0x66 Threshold; 0x62 Attack; 0x63 Release; 0x67 Gain | type 0 Manual Peak, 1 Manual RMS, 2 Auto Slow Opto, 3 Auto Punchbag; lin −46..+18 dB; log 0.3..300 ms; log 100 ms..2 s; lin 0..18 dB |
| Comp ratio | 0x65 | 17 fixed steps, raw = round(i·127/16): 1, 1.05, 1.1, 1.2, 1.3, 1.4, 1.6, 1.8, 2, 2.2, 2.6, 3.2, 4, 5, 6, 10, ∞ (`COMP_RATIOS`) |
| Delay | 0x6D In; 0x6C Time | time raw **0–64** = 0–85.0 ms (≈1.33 ms a step). Checked on an input; outputs assumed the same |
| GEQ | 0x71 In; 0x70 band gain, VX = band 0–27 (0 = 31 Hz … 27 = 16 kHz) | 64 = 0 dB, lin ±12 dB (checked from fader positions; Qu-Pad shows no numbers) |

**Tested:**
- Writing with `QuMixer.set_proc` on the desk: PEQ, HPF frequency, gate, compressor and delay. Each time, Qu-Pad updated live and a fresh snapshot matched the "before" snapshot exactly.
- The UI against `--demo` with `tools/headless_check.py`.
- **From the browser on the real desk (2026-12-21):** every knob, switch and menu on the HPF, Gate, Ducker, PEQ, Comp and Delay screens was changed on Input 22, and three GEQ bands, the GEQ switch and Flat on Mtx 3-4. A restarted app read the same values back from the mixer, and nothing else changed in the state dump. Dragging the dots on the EQ, gate and comp graphs wasn't part of this.
- **MIDI rounding:** restoring a value over MIDI lands on the nearest of 128 steps, so it can differ slightly from one set in Qu-Pad. The GEQ has no exact 0 dB: 64 is stored as 0x8018, +0.09 dB, so the app's Flat leaves every band 0.09 dB up (PEQ gain 64 is exact). To restore an input exactly, link it to an identical left neighbour and unlink it: the mixer copies the exact values.

## The official MIDI protocol doc (got it 2026-12-21)
A&H's **Qu MIDI Protocol V1.9+** PDF is the authoritative NRPN reference. It earlier 403'd to curl but downloads with a browser User-Agent, from the Qu-SB resources page:
`https://www.allen-heath.com/hardware/qu/qu-classic/qu-sb/resources/` → `.../content/uploads/2023/06/Qu_MIDI_Protocol_V1.9.pdf`. The firmware zip `QuSBUpdtV1_97_4574.zip` is on the same page (see the firmware section below). The PDF is A&H copyright, so it's **not committed** here.

**It confirms** the whole processing map above (HPF, Polarity, PEQ, Gate, Comp, Delay, GEQ IDs and ranges) and the meter block layout/encoding. Keep the PDF handy as the source of truth.

**Two corrections it forced:**
- **Output delay range.** Input delay is 0–85 ms (raw 00–40), but **mix/main/group/matrix delay is 0–170 ms (raw 00–7F)**. Fixed: the delay Time param now carries a `wide` override and `secDelay` widens the range for output kinds. Input/stereo/FX-ret unchanged. Checked on Mix 1 and Main LR: raw 7F = 170.0 ms.
- **PEQ gain range — RESOLVED ±15 (2026-12-21).** The doc says raw 00–7F = −12…+12 dB, but a desk test settled it: Input 3 HM-band gain written to 0x7F read as **+15.0 dB** in Qu-Pad (restored to 0x40 = 0 dB after). So raw 00–7F = **−15…+15 dB**, 0x40 = 0 dB; the doc's ±12 is simplified. The code's ±15 is correct — no change needed.
- **VX note:** the doc shows processing *value* messages using VX 07 and only the In/Out switches using VX 00. The app sends VX 00 for all and it works on the desk, so the mixer evidently ignores VX for non-indexed params.

## Scenes: names, storing and clearing (2026-12-22)

From a USB capture of Qu-Pad (`scene_cmd.pcap`), then tested on the desk from the browser panel.

- **List:** request `7F 04 02 00 0F 00`; answer `7F 16`, 01 00, then 100 records of 40 bytes: scene from 0 (LE16), 1 if stored, 5 bytes that were always 0 (maybe the recall filters; we send them back as they were), 32-byte zero-padded name. Qu-Pad allows 14 characters.
- **Name:** `7F 17 28 00 <record>`. Naming an empty scene marks it as stored even if no mix was stored in it, so always follow with a store.
- **Store / clear:** `F7 0F 0F <06 | 08> 00 00 00 <scene LE16>`. `0C` picks the "Next" scene shown in Qu-Pad. **Never try other numbers:** Reset Mix Settings is on the same Qu-Pad page and its command is unknown.
- Qu-Pad gets `7F 16`, 00 00 and the new record after each change. We don't, even after identifying (reason unknown), so the app (`DeskLink.scene`) reads the list again to check. Other clients aren't told either: the app reads the list every 20 s and when the menu or panel is opened.
- **Store confirmed by a recall (scene 98, 2026-12-22):** stored with Input 16's pan moved, moved it back, recalled over MIDI: the pan and every other mix setting in the state dump came back as stored, and the app followed over MIDI.
- State dump header bytes 12-43 are the name of the last recalled scene (all FF before the first recall).
- Recall is still sent over MIDI.

## Firmware analysis (2026-12-21)
Full read-only analysis of `QuSBUpdtV1_97_4574.QUU` (unzipped from the firmware zip). It is **unencrypted** but has **no symbols**, so this is strings/tables, not a disassembly. Tools available: `binwalk`, `objdump`, `capstone` (no Ghidra/radare2). The extracted files live **outside the repo** (`/tmp/.../scratchpad/fw/`); nothing from A&H is committed.

**Image structure.** 5.83 MB. Bare-metal **ARM Cortex-M** app loaded at `0x1A000000` (file_offset = virtual − 0x1A000000). Built **2022-02-17**; code copyright 2012–2015. Contains an **embedded ESP32 image** at `0x95F98` (the Wi-Fi coprocessor's own firmware, 1 MB flash), a **CRC32 table**, a **FAT32** driver (USB/QuDrive), and **WAV** audio near the end (sig-gen tones/samples). Visible subsystems: bootloader + external-SPI-flash loader, hard-fault handler, "MIDI over TCP" init, DHCP.

**Model scope.** This `.QUU` is the **Qu-SB build only** — it names just "Qu-SB" and reports BoxID 5. A&H ships a **separate package per model** (`QuSBUpdt…`, `Qu16Updt…`, etc.). But it's the **same release/codebase built per model**: shared release notes, shared MIDI protocol doc covering the whole family, and a tell-tale `CPU ID / Audio ID / Surface ID` probe (the code is surface-aware even though the Qu-SB has no surface). The screened Qu-16/24/32 add touchscreen + motor-fader code in *their* builds; the DSP core, FX library, processing and MIDI protocol are common across the range. So firmware findings apply to all Qu Classic models.

**FX engine tables in the firmware.** ~13 base engines (an ordered model table at offset ~238816: Empty Rack, SMR, Digital Delay, Flanger, Chorus, Doubler, TR3m 310, 2Tap Digital Delay, Symphonic, SHS, Gated Verb, Gated Resonator, Phaser, then internal codes $DT/$DT4/$Mtx/FXV3T/D3 355/5D1y/Null). A separate **86-entry name table** at offset **228014** (`0x37AAE`), 70-byte records (ADT 2Trk Vox, Hall 480, Delay Vocal 2, Plate Gold US…). Full **FX parameter-label** tables follow at ~239281 (Predelay, Decay Time, Diffusion, Size, Shape, Colour, HF/LF Cut, HF/LF Decay, LF XOver, HF Slope, Mod Depth/Speed, Delay Left/Right/Mode/Regen/Width, Echo Time, DlyLink…).

> **Superseded** by "FX presets: mapped and in the app": the firmware names are right, and `0x47` is the effect type.

**CAUTION — the firmware does NOT give the user-facing FX names.** FX preset selection was built on the 228014 table and **reverted** (`feb661f`): a desk read showed FX1 (`0x47`=21) is **"SMR Verb"** in Qu-Pad, but "SMR Verb" appears **nowhere** in the firmware — the names shown in Qu-Pad are generated by the Qu-Pad **app**, not stored in the mixer. So neither the 228014 table nor the model table is the `0x47`→name map, and the index can't be resolved from firmware alone. The write *mechanism* (0x47 is accepted) was never desk-verified either. **Proper FX preset/param control needs the Qu-Pad protocol** (where the names and the 0x47 mapping live) — a capture session like the ducker/link. Known anchors so far: `0x47` = 21→SMR Verb (reverb, 24-param array), 11/53/48 on FX2/3/4 (names not yet read). FX parameter editing (0x48/0x49) has the same names-not-in-firmware problem for labels, though the raw values are real.

**QuDrive (USB recorder).** Full FAT32 multitrack recorder/player: up to **18 tracks** (`Trk01–18.wav`), stereo capture (`QU-ST###.WAV`), playback, soundcheck, under `/AHQu/USBMtk` and `/AHQu/USBRec`. Transport is driven **internally** by `UTH_CMD_USBREC/STREC` commands (StartRecord/StopRecord/SetRecordPath/Pause). **No evidence incoming MMC maps to these** — see the transport-bar section. QuDrive's realtime control most likely lives in the Qu-Pad protocol (TCP 51326), unmapped.

**Confirmed present in the mixer but NOT reachable over MIDI** (so not app-addable without the Qu-Pad protocol): **ducker**, **direct outs** (with follow-fader/mute options) and **inserts**, **signal generator / talkback**, **scene store** and **library/show management**. The DSP chain the firmware implements per channel is HPF, 4-band PEQ, Gate, Compressor, Ducker, Delay (+ GEQ on outputs) — all already in the app except the ducker.

## DAW transport buttons (reworked 2026-12-22)
- The header's **DAW** button opens a small non-blocking window (`#transport`) with Rewind, Stop, Play, Record and Fast forward. Server message `{t:'mmc', cmd}`.
- `daw_midi.py` makes a CoreMIDI virtual source called **Qu-SB Remote** (ctypes, Mac only, fixed unique ID) and sends MIDI Machine Control there: `F0 7F 7F 06 TC F7`, TC = Stop 01 / Play 02 / FF 04 / Rew 05 / Record 06. On other systems `ok` is False and the buttons are greyed out with a note.
- Used by the user with Logic Pro on the same Mac, from the iPad. In Logic: Project Settings, Synchronization, MIDI, listen to MMC input (saved per project). Logic ignores Pause (09), so that button was removed. Nothing comes back, so the buttons can't show play or record.
- **MMC sent to the mixer over the network does nothing useful** (that's how the buttons first worked): it doesn't start Qu-Drive (tested 2026-12-21), and it isn't passed on to USB (2026-12-22: a listener on `QU-SB MIDI Out` saw a pan change from the app at once, but none of the six commands).

## Stopping the app and several devices (2026-12-22)
- ⏻ on a phone or tablet only disconnects that device (`{t:'bye', remote:true}`, page shows Reconnect); on the computer running the app it quits for everyone. The server decides with `is_local()`, and tells each page in the first `hello` (`local`). Confirmed on the user's iPad.
- Closing the last browser window on the computer still stops the app for everyone unless started with `--stay`. Offered to keep it alive while a phone is connected; the user hasn't asked for it.

## Still not mapped
| ID | Where it appears (values) | Known so far |
|---|---|---|
| 0x47 | FX send 0x00–0x03, VX 00 | Effect type (see the FX presets section); presets are recalled over the Qu-Pad protocol |
| 0x48/0x49 | FX send 0x00–0x03, VX = param (14-bit) | FX parameter array (coarse/fine). The app uses the Qu-Pad protocol instead, see "FX settings: mapped and in the app" |
| 0x56 | stereo outputs 0x64–0x6D | **Output Balance** (mapped 2026-12-21 on Mix 5-6): 0 = left, 0x25 = centre, 0x4A = right, like pan. Sent with VX 00 when moved, VX 07 in the sync. In the app as a slider on stereo output masters (write tested on the desk on Mix 5-6 with `QuMixer.set_param`, read back over the Qu-Pad connection). Channel 0x04 also reports 0x56 = 5; meaning unknown |

**Resolved by the protocol doc** (were "not mapped"): **0x6B = Insert In/Out**, **0x40 = DCA Group Assign**, **0x5C = Mute Group Assign**, **0x5E = Group Mode** (Group/Mix, send-only), **0x48/0x49 = FX delay tap time** coarse/fine (VX 05 = Left tap, 07 = Right tap; 0x48 + VX 06 = L/R link).

**On the FX send channels (0x00–0x03), VX 00**: **0x47** (FX preset/model index, 21/11/53/48 on FX1–4) and **0x48/0x49** (14-bit coarse/fine FX parameter array, VX = param). Not resolvable to names from firmware — see the FX preset note below and the "still not mapped" table.

## FX preset selection — BUILT THEN REVERTED (2026-12-21, `bd14589` → reverted in `feb661f`)
> **Superseded** by "FX presets: mapped and in the app": the firmware names are right, and `0x47` is the effect type.

Shipped a per-FX-return dropdown of the firmware's 86-name table, then reverted it after a desk read exposed a wrong mapping: FX1 (`0x47`=21) is **"SMR Verb"** on the desk, which my table called "Delay Vocal 2". "SMR Verb" is **not in the firmware at all** — Qu-Pad generates the user-facing names, so the firmware name tables can't be the `0x47` index. The earlier "confirmation" (matching 0x48/0x49 param counts to engines) was circular and proved nothing (a reverb also has 24 params). The read/write machinery worked, but the names were wrong, so the whole feature came out. **Lesson:** don't trust firmware name tables as the `0x47` map; the real mapping needs the Qu-Pad protocol. The revert restored `0x47` to unmapped (removed from `CH_PARAMS`/`WRITABLE_PARAMS`, `FX_PRESETS` gone, mock seeding gone).

## Routing controls added (2026-12-21)
The send (bus) view now has per-strip **Assign** (NRPN 0x55) and **Pre/Post** (0x50) toggles, and the Main LR view has an **LR assign** (0x18) toggle, for source channels (input/stereo/FX-ret). All use the bus's existing send VX (mixes 00–06, groups 08–0B, FX 10–13). Read-back verified against the real desk (read-only): Input 3 reports assign/pre-post for all mixes/groups/FX and LR assign on VX 07; on this desk the mix sends are pre-fader. Mock mixer simulates and links them. Server messages: `{t:'assign',ch,vx,on}`, `{t:'prepost',ch,vx,pre}`; LR assign goes via `{t:'param',id:0x18}`. State dicts: `asn` and `pp` (keyed by send VX), LR assign in `p[0x18]`. **Routing writes verified on the desk** (snapshot→flip→restore, `tools/route_test.py`): assign/pre-post/LR all round-trip.

## DCA / Mute-group assign added (2026-12-21)
The **DCA & Mute Grp** layer gives each group master an **ASSIGN** button that opens a panel of source channels to toggle membership. DCA = NRPN 0x40, mute group = 0x5C; unlike sends, the **group index and on/off bit are both in VA** (`grp | 0x40` when on), VX = 07. The mixer reports membership as four messages per channel (one per group). State dicts `dca` and `mg` (keyed by group 0-3). Server messages `{t:'dca',ch,grp,on}` / `{t:'mg',...}`, both → `set_group_assign`. **DCA write verified on the desk** (Input 3 into DCA 1, read back, restored). DCA/mute-group membership is kept per-channel (not stereo-linked). Mute-group/DCA *master* mute & level already work via the generic mute/fader on those master strips.

## Mono meter fix (2026-12-21, committed `b679b0a`)
Mono channels (all inputs, mono mixes 1–4) were drawing their single level into **two** identical bars, so they looked stereo. `map_meters` returns `(v, v, …)` for mono blocks; the UI now renders **one** bar for mono and **two** (real L/R) only for true-stereo channels. `STEREO_METER_CHANNELS` in `qu_protocol.py` is derived from `METER_LAYOUT` (`st_in`/`st_mix` kinds = ST 1–3, stereo mixes, Main LR, groups, matrix) and each channel carries a `stereo` flag; `index.html` emits 1 or 2 `.bar` elements accordingly.

## PEQ page UI tweaks (2026-12-21, `6fe58e5`, `475eb5a`)
- **HPF controls on the PEQ page:** channels with an HPF (input/stereo/FX-ret) show a **High-pass filter** group (In toggle + Frequency knob) first in the PEQ controls row, next to the HPF dot already on the EQ graph — no tab switch needed. Output buses (no HPF) unchanged. Guarded by `procSections(c).some(x => x.id === 'hpf')` in `secPeq`.
- **ON/OFF enable buttons:** section enable switches (HPF, Gate, PEQ, Comp, Delay, GEQ) read **ON** when engaged and **OFF** when not, instead of "In". Done in `ptoggle` for params named `In` with no explicit label; labelled toggles (e.g. Polarity "Ø Invert") unchanged.
- **Equal-height boxes:** the PEQ row has class `eqrow` (`align-items: stretch`, inner `.prow` centred), so the PEQ enable box matches the band boxes (all 118 px in demo). Scoped to the PEQ row only.

## Type-in values — added (2026-12-21)
Click any dB / Hz / ms readout to type a value: fader & send levels (`.db`), gain/trim knobs, every numeric processing knob (`pknob` for lin/bip/log/steps scales: PEQ, HPF, gate, comp incl. ratio, delay), and GEQ band values. Generic helper `typeIn(target, {unit, range, get, toRaw, apply})` in `index.html` opens a floating `.typein` input over the readout; Enter commits, Esc cancels, blur commits if valid; a scroll cancels. `parseEntry(str, unit)` accepts optional units/shortcuts (`1.2k`, `kHz`, `0.5s`, `50us`, `1/3`, `4:1`, `inf`, `-inf`/`off`) and rejects a wrong unit for the control. Validation: out of range / unparseable → red shake, nothing sent. Ranges come from the PROC defs (`pEntry`), `gainCtl` min/max, and the fader law (`fromDb`, the new inverse of `toDb`: −∞ or −83.5…+10 dB). Values snap to the nearest 7-bit step (e.g. 3.1 dB → +3.0, 1.2 kHz → 1.18 kHz). Read-only controls aren't clickable. Demo-tested (valid + invalid entries for each kind).

## Input source selector added (2026-12-21)
Each input's gain box has a small button cycling **Local → dSNAKE → USB** (NRPN 0x57 preamp source, 0x12 USB source, both VX 00; added to WRITABLE_PARAMS). The gain control already follows these. **Verified on the desk** (Input 3 preamp-source and USB-source toggles round-trip). dSNAKE pad (0x59) not surfaced (no stage box on this desk to test).

## FX tap tempo — blocked on the FX-type map (not shipped)
> **Superseded** by "FX tap tempo: mapped and in the app".

Probing the desk showed **0x48/0x49 are the whole FX parameter array** (14-bit coarse/fine per VX 0–23), and **0x47 = FX type** (values 21/11/53/48 on the 4 units). The doc's "delay tap = VX 05 (L), 07 (R), link = 06" only applies **when the FX is a delay**; for a reverb those VX are other params, so a blind TAP would corrupt it. We have NOT mapped which 0x47 values are delays, so tap tempo is unsafe to ship. The conversion is known: FX time is logarithmic, 14-bit = round(8753 + 2030·log2(ms/100)), clamped 0–16383 (5 ms→0, 100 ms→8753, 1.36 s→16383); send 0x49 (LSB=val&0x7F) then 0x48 (MSB=val>>7) at VX 05 (and 07). **Still blocked (2026-12-21):** we can't reliably tell which FX are delays, because the firmware→name map is wrong (see the FX preset revert). Worse, a desk read of FX1 (`0x47`=21, "SMR Verb" — a reverb) showed its 0x48/0x49 array has **no VX 06/07 at all** and VX 05 = 17.5 ms, so the doc's "VX 05 = Left tap, 07 = Right tap, 06 = link" does **not** hold for that preset — the tap VX is engine-dependent. To ship tap tempo: on a known delay FX, read the whole 0x48/0x49 array, match each VX's ms to what Qu-Pad shows for Delay Left/Right, and identify the tap VX empirically (and whether the engine even exposes a Right tap). The 228014-table approach to "which FX is a delay" is unreliable — determine the engine from Qu-Pad or the Qu-Pad protocol.

- **Ducker:** confirmed **not in the MIDI protocol** — it appears only as a meter ("Ducker Gain Reduction"), never as an NRPN parameter. Look for it in the Qu-Pad protocol.
- **Only in the Qu-Pad protocol (TCP 51326):** the ducker and FX settings (both in the app), scene names, storing and clearing (in the app), and probably routing and patching.

## RTA spectrum overlay on the Main LR EQ — added (2026-12-21)
A live **31-band (⅓-octave) spectrum** draws behind the PEQ curve on the **Main LR** EQ screen, like the X32's EQ window. **Verified end-to-end on the desk.**

- **Where the data is:** the Qu's RTA (it has an FFT engine) is in the `0x13` meter block's Stereo Monitor block. For Qu-32/Pac/SB the monitor block starts at value **640**; **RTA L at 656, RTA R at 687**, 31 bands each (20 Hz–20 kHz, ISO ⅓-octave). Decoded live and confirmed (`RTA_BASE_L/R`, `RTA_FREQS`, `rta_bands()` in `qu_protocol.py`). Same 16-bit / 7-in-8 format as the level meters.
- **One shared RTA, fed by PAFL.** The Qu has a single RTA on the PAFL/monitor bus — not a per-channel FFT. **Verified:** with nothing soloed, PAFL L/R == Main Post-Fader L/R, so the RTA is the main mix — which is why the **Main LR EQ screen is the side-effect-free place for it** (no soloing). When any channel is soloed the RTA switches to that source, so the overlay **labels itself** "RTA: main mix" vs "RTA: solo source" and dims when a solo is active (checks `p[0x51]`), never silently wrong.
- **Post-EQ — confirmed on the desk.** The RTA is tapped after the LR processing, so the bars move when you change the Main LR EQ (reflects the applied EQ, like the X32's post-EQ RTA). Useful for live EQ.
- **Plumbing:** `qu_protocol` emits an `rta` event; `server.py` folds the 31-band array into the `{t:'m'}` meter pump (`rtaFreqs` in `hello`); `index.html` draws the bars behind the curve in `eqGraph` only for `c.kind==='main'`, updated from the meter stream (`rtaSink`). `mock_mixer.py` appends a synthetic monitor block + RTA so `--demo` shows it.
- **Minor follow-up:** could split L/R instead of sending per-band max.

## Ducker: mapped and in the app (2026-12-21)
The ducker is in the Qu-Pad state dump (TCP 51326, `7F 06`), in each input's 192-byte record. Mapped on Input 3 with `tools/qupad_watch.py` plus iPad mirroring. The set command comes from a USB capture of Qu-Pad (below). The mixer doesn't forward Qu-Pad's ducker changes to other clients, so changes made elsewhere only show up by re-reading the state dump.

| Record byte | Meaning |
|---|---|
| 24-25 | Attack, 20-600 ms (LE16, log) |
| 26-27 | Release, 250 ms-5 s (LE16, log) |
| 28-29 | Hold, 40 ms-10 s (LE16, log) |
| 30-31 | Threshold, -72..+18 dB (LE16, dB = (v - 0x8000) / 256) |
| 32-33 | Depth, 0..60 dB (same scale) |
| 34 | In |
| 35 | Trigger source (table below) |
| 36 | Trigger: 0 Single, 1 Gang. Switching to Gang resets the five level/time values to their defaults; switching back doesn't restore them |
| 38 | Ducker/Insert switch on the channel page: 0 FX (insert), 1 Ducker |

**Set command** (TCP 51326, 9 bytes): `F7 44 44 <param> 00 <input, zero-based> 00 <value LE16>`, value in the same format as the record.

| Param | Sets |
|---|---|
| 06 | In (0/1) |
| 08 | Single/Gang (0/1) |
| 09 | Threshold |
| 0A | Depth |
| 0B | Attack |
| 0C | Hold |
| 0D | Release |
| 0E | Trigger source (0-84) |

The FX/Ducker switch is `F7 47 47 06 00 <input> 00 <0 FX, 1 Ducker> 00`. Only checked for Input 3 (input byte 02).

- **In the app:** a Ducker tab on input channels. `qu_link.py` holds the table (`DUCK_PARAMS`), reads it (`ducker_from_state`) and writes it (`DeskLink.set_duck`); it re-reads the state every 2 s. If any value is out of range the tab is hidden and nothing is written. Server messages: `{t:'duck',ch,id,v}` in, `{t:'duck',v:{ch:{...}}}` out.
- **Tested:** `duck_cmd` reproduces all 161 captured Qu-Pad commands byte for byte. `tools/ducker_test.py` wrote Depth and Attack on Input 3 on the real desk, read them back and restored them. The UI was tested in `--demo`. The Ducker tab was tested from the browser on the desk (Input 22, every control). **Not yet tested:** whether a stereo-linked pair shares ducker settings; stereo channels (ST 1-3).
- Capture: `rvictl -s <iPad UDID>`, then `sudo tcpdump -i rvi0 -s 0 -U -w X.pcap host <mixer>`. **Since 2026-12-22 no password is needed for exactly** `sudo -n /usr/sbin/tcpdump -i rvi0 -s 0 -U -w - host 192.168.0.163` (rule in `/etc/sudoers.d/qu-capture` on the Mac; tested). Save its output to a file, and close the pipe to stop it. Tell the user when a capture starts; a Qu-Pad login during it puts the login code in the file, which must never go into the repo. Apple's tcpdump put a 24-byte pcap header in front of pcapng data, so skip 24 bytes when parsing.
- Times: v = 17877 + 5957.1 * log10(ms). Defaults: attack 275 ms, hold 200 ms, release 800 ms, threshold -36 dB, depth 20 dB.
- Trigger source: 0 none (X), 1-32 CH, 33-38 ST1 L..ST3 R, 39-46 FX1-4 returns L/R, 47-50 Mix 1-4, 51-56 Mix 5-10, 57/58 LR Pre L/R, 59/60 LR L/R, 61 L+R Pre, 62 L+R, 63-70 Grp 1-8, 71-74 MTX 1-4, 83/84 PAFL L/R. 75-82 never seen. Entries between the ones checked on screen are filled in by order.
- `qupad_watch.py` is read-only. `--window N` screenshots the QuickTime mirror window whenever the settings come to rest.

## FX presets: mapped and in the app (2026-12-21)
**This replaces the earlier FX conclusions.** The firmware's preset table was right; what was wrong was reading `0x47` as an index into it. `0x47` only identifies the effect **type**. "SMR Verb" is the name of the reverb unit in Qu-Pad, not a preset.

- **Recall** (TCP 51326): `F7 11 11 09 00 <FX unit 0-3> 00 <preset LE16>`. The preset number is the row in the firmware table that starts with "ADT 2Trk Vox" (70-byte records; offset 228238 in V1.99). Rows 0-82 are in the app (`FX_PRESETS` in `qu_link.py`); 83-85 are a duplicate "Empty Rack" and two SDRAM tests, left out.
- **Read:** the state dump has a 74-byte record per FX unit. The name is at 11574 + 74 * n (20 bytes), with the effect type in the byte before it and the parameters (LE16) after it. The layout matches the firmware records.
- **Checked:** 23 recalls on FX4, covering every type. Name, type and all parameters matched the table each time; FX4 was put back to ADT Classic with the state identical.
- **Types** (type: `0x47` value): 0 empty: 0; 2 classic reverb: 11; 3 hall: 16; 4 EMT: 21; 5 room: 26; 7 flanger: 37; 8 chorus: 42; 9 ADT: 48; 10 delay: 53; 12 symphonic: 64; 14 gated verb: 74; 16 phaser: 85.
- **In the app:** a preset menu on each FX return strip. It asks before loading, since a recall replaces the unit's settings. User library presets aren't listed.
- **Write test on the desk passed:** `DeskLink.recall_fx` loaded Delay Vocal into FX4, then ADT Classic again; settings matched the stock presets, nothing outside FX4 changed, and the final state was identical. The menu in the browser was also tested on the desk.
- **FX1 on this desk is an edited EMT 250** (one parameter differs from the preset): recalling the preset loses that.

## FX tap tempo: mapped and in the app (2026-12-21)
Mapped on FX3 (Delay Vocal). Applies only to effect type 10, the 2-tap delay; the app refuses it for any other type.
- **Set one FX parameter** (TCP 51326): `F7 1A 1A 06 00 <FX unit 0-3> <param> <value LE16>`. In the state dump, parameter i is at name + 20 + 2 * i.
- **Delay parameters:** 4 Scatter, 5 left time, 6 Link, 7 right time. Switches are 0x8000 off, 0x8010 on.
- **Times:** v = 17876.6 + 5957.07 * log10(ms), the same scale as the ducker. Every time on 35 Qu-Pad screenshots matched (234 ms to 1.17 s). The 5-1360 ms limits come from A&H's MIDI document and weren't checked.
- **Qu-Pad** sends the gap since the previous tap, without averaging. With Link on it hides the right time; the stored right value is left alone.
- **In the app:** TAP L / TAP R / L=R on the FX return strip when a delay is loaded. The browser averages up to the last 5 taps, and starts again after a pause of 1.5 s or a clear tempo change.
- **Tested:** the code reproduces the captured tap and link commands byte for byte, and the UI works in `--demo`. **Write test on the desk passed** (`DeskLink.set_tap` / `set_tap_link` on FX3: left 500 ms, right 400 ms, Link on and off, then restored with an identical final state). The TAP L, TAP R and L=R buttons were also tested from the browser on the desk (FX4: 500 ms and 300 ms taps gave 502 and 301 ms).
- The same command sets every other FX setting: see the next section.

## FX settings: mapped and in the app (2026-12-21)
**FX** tab in PROC on the FX returns; controls in `FX_CONTROLS` (`qu_link.py`), written by `DeskLink.set_fx`, read from the 2-second state dump.
- **Slots and limits come from the firmware** (V1.99 `.QUU`): a record of 166 bytes per effect type, first slot at 242650 + 166 * (type - 2), 24 slots of 6 bytes. Byte 0 is a setting number, byte 2 is 1 for settings Qu-Pad hides and mostly 2 for Expert ones. Setting n is described at 240008 + 26 * (n - 1): name (12 characters from byte 1), then lowest and highest raw value (LE16 at 14 and 16). The setting names repeat (four "Level"), so labels were taken from Qu-Pad.
- **Scales:** frequency = 20 Hz * 10^((raw - 10699) / 15307.7); times = the tap tempo's log scale; dB = 256 raw steps per dB (reverb levels: 0x8000 = 0 dB; pan/ADT depth: 0x8000 = -40 dB); other numbers = (raw - 0x8000) / 16, rounded down when shown; buttons are 0x8000 + 16 * option.
- **Not as the firmware names suggest:** the flanger's Ambient/Vintage/Wild is slot 11 ("ModPredelay", 0x8010/20/30). The phaser's Resonant Stages is slot 12 and Phasing Stages slot 13. ModWidth (flanger Stereo Spread, chorus and ADT Wide) has a 0-20 range, but Qu-Pad only shows it as off or on; the presets use 1 for on, and so does the app.
- **Checked:** the main page of all 11 types against Qu-Pad; the reverb Expert pages on Hall 480 (all five), page 1 only on the other three reverbs. All 83 presets are within the limits. From the browser panel on the real desk, each type was loaded into FX4, settings changed and compared with Qu-Pad; the final state was identical.
- **Not checked:** the scale of the flanger's Manual knob (raw / 64 fits its one reading, 0.7), and Expert pages 2-5 on the Hall, EMT and Room reverbs (same slots in the firmware table).

## Qu-Drive (USB recorder): recording and level meters in the app (2026-12-21)
Captured from Qu-Pad while recording and playing back on a real drive. Recording is **two steps**: arm, then start.

**Commands** (TCP 51326, 9 bytes): `F7 46 46 <cmd> 00 <value LE32>`

| Cmd | Section | Value |
|---|---|---|
| 1B | Stereo recorder | 4 arm, 3 start, 2 stop |
| 19 | Stereo playback | 3 play (other values not captured) |
| 15 | Stereo playback | select track, by index from 0 |
| 1A | Stereo playback | go to position, in samples |
| 17 | Stereo playback | sent once with 1 when the track list was opened; meaning unknown |
| 13 | Multitrack | 4 arm, 3 start / play / pause (toggles), 2 stop; 5 had no visible effect |
| 11 | Multitrack | select track, by index from 0 |
| 14 | Multitrack | go to position, in samples |
| 12 | Multitrack | repeat mode: 3 = Repeat Single (0 = Play All). Also byte 21622 of the state dump |

**Replies** (a second client without the identify request didn't get them; whether an identified one does is unknown): `F7 FF 46 <what> 00 <state LE32>`. Seen: 0A = 5 stereo armed, 6 stereo recording, 4 idle; 08 = 8 multitrack armed, 7 multitrack recording, 6 playing, 5 paused, 4 stopped (0A, 08, 09 and 07 are also used for other transitions, not worked out). A finished file is announced as `7F 22` (stereo) or `7F 20` (multitrack) with an index and a name such as `QU-ST001.WAV`.

**Timers:** UDP `7F 27`, about 100 a second. LE32 sample counts at 48 kHz, at these offsets after the 4-byte header: 0 multitrack length, 4 multitrack position, 16 multitrack recording capacity, 20 multitrack recorded, 34 stereo length, 38 stereo position, 57 stereo recorded. Checked against Qu-Pad's screen. The mixer only sends `7F 27`, `28` and `29` to clients that have sent the identify request `7F 04 02 00 00 01` (Qu-Pad's first message after the hello; the reply is `7F 01` with box ID and firmware). Tested read-only from our own connection: the timers then arrive, with no change to the desk's state and no user login. The app sends it when someone first opens the Qu-Drive panel.

- Stopping the multitrack recording took about 8 s on the test drive; Stop was pressed several times meanwhile. The app should show "stopping" and not resend.
- **In the app:** the Qu-Drive button opens a panel with stereo Record/Stop, elapsed time and multitrack status (`DeskLink.record`, `watch_drive`, `drive` in `qu_link.py`). Tested on the desk from the browser panel: it recorded about 5 s, Qu-Pad showed `QU-ST004.WAV` recording, Stop worked, and the state dump was unchanged.
- **No user login is needed.** Our connection gets no `F7 FF 46` replies, so the app goes by the counters: arm, wait 2.2 s (a freshly inserted drive took 2.1 s to arm), start, then check that the recorded count goes up. If it doesn't, it sends Stop and reports an error.
- Offset 53 is the longest stereo recording (14,912 s, 4:08:32, on the test drive) and 61 its sample rate, 0 until the drive has first been armed.
- **Multitrack recording:** its start command (3) is also Play/Pause, so Start is only sent once arming is certain, or a loaded track could play into the PA. Offset **32** (LE16; the stereo length follows at 34) is the selected track's number: arming adds one, cancelling takes it away. The very first track on a drive is number 0, so nothing changes, but then no track is loaded (length 0) and nothing can play. If the playback position moves after Start, the app sends Stop. Offset 28 counts drive errors.
- **The recorded counters stall on a slow drive** (1.3 s for stereo, 5.8 s for multitrack), so the app waits 3 s and 9 s without movement before it calls a recording stopped (`DRIVE_HOLD`). For multitrack, a change of track length also means it has been saved.
- **Level meters** come from the normal MIDI meter block (Qu-Pad's UDP `7F 23` + `7F 24` are the same 790 values): 653/654 = stereo recorder L/R, 647/648 = Main L/R post-fader. With the source set to Insert Sends, a multitrack track fed by an input records it **post-preamp** (block value 0), checked on the desk: with Input 1 muted, Qu-Pad's bar stayed and matched that value.
- **What each track records** is in the state dump: one source id per USB output from offset 21657 (the first 18 are the Qu-Drive tracks). 0 none, 1-32 inputs, 33-38 ST 1-3 L/R, 39-46 FX returns L/R, 47-50 Mix 1-4, 51-56 Mix 5-10, 57/58 LR Pre L/R, 59/60 LR L/R, 61 L+R Pre, 62 L+R, 63-70 groups, 71-74 matrix, 75/76 PAFL. Checked by setting 33, 39, 47, 51, 63 and 71 in Qu-Pad (IOPatch, USB Audio, needs **Apply**); the rest follow the order on that screen.
- **Offset 21721:** "CH/ST/grp source", 0 Insert Sends, 1 Direct Outs. The app picks the meter to match (`TRACK_SOURCES`). Only the inputs' Insert Sends meter and Main LR have been compared with Qu-Pad; the others follow A&H's meter table. Set commands (captured 2026-12-21, sent when Apply is pressed): `F7 15 15 23 00 <track from 0> <source id> 00 00` and `F7 15 15 27 00 <0 Insert Sends, 1 Direct Outs> 00 00 00`. In the app (`DeskLink.set_track_source`, `set_direct_outs`; menus on the track meters in the Qu-Drive panel), refused during a multitrack recording. Tested on the desk from the browser: Qu-Pad followed, and the state was restored exactly. USB outputs 19-32 (computer only) aren't in the app.
- **Playback (in the app, `DeskLink.play`):** `17` = 1 loads the stereo player (offset 52 becomes 1), needed after a drive is inserted; 0 unloads it. Stereo `19`: 3 = play/pause toggle, 2 = stop (back to 0), 5 = next track. Multitrack `13`: 3 = play/pause, 2 = stop. Select (`15`, `11`) and seek (`1A`, `14`, also while paused) work. Offsets 32 and 50 are the selected multitrack and stereo track's index. Selecting a track that isn't there is ignored. Checked on the desk from the browser panel for both players. A slow drive takes over 1 s to start a track, so Stop is always enabled, and Record and a second Play are refused meanwhile.
- **The old, very slow stick** dropped out during a test, 1-2 s after stereo `5` (next) was sent; the mixer then no longer saw it. Cause not proven. Selecting by index does the same job, so `5` isn't needed.
- **A faster drive** recorded 18 tracks without errors and saved within 3 s. The first multitrack recording on an empty drive works.
- **"Unsupported File" (solved as far as we can tell):** a drive that hadn't been formatted for the mixer recorded stereo files that Qu-Pad then refused (length 0); its multitrack files were fine. On a freshly formatted stick, stereo recordings from the app and from Qu-Pad both load with the right length, also right after a multitrack recording. That first drive itself hasn't been formatted and retried.
- **Track lists (names, in the app since 2026-12-21):** request `7F 04 04 00 <1B stereo, 19 multitrack> <how many> <first index LE16>`; Qu-Pad asks for 100 from 0. No identify needed. Answer `7F 22` (stereo) or `7F 20` (multitrack): 01 00, then 16 bytes per track (index LE16, 14-byte name); just 01 00 when there are none. With 00 00 instead, it's one new track, as seen by Qu-Pad. `1A` answers `7F 21` (always empty so far). The earlier attempts failed because `07`, sent just before, only returns the short `7F 0B`. The app (`_ask_names`) reads the lists when the panel connects, after a recording, and every 10 s while nothing is recorded or played. Tested on the desk: choosing by name loaded the right tracks, and a new recording appeared by name. Lists over 100 were only tested in code.
- Desk tests: multitrack recorded from our script (`QU-MT002`) and from the browser panel (`QU-MT003`), tracks and levels as on Qu-Pad, state dump unchanged each time.
- Not tested on the desk: recording with no drive or a full one, and following a recording started from Qu-Pad. Both work or fail cleanly on simulated mixers.
- The ducker, FX and tap commands work without any of this.
- With Qu-Pad and one of our connections identified, the mixer closed another of ours as soon as it sent the identify request. The app sends it on one connection, and if refused it reconnects without it and says so in the panel.

## Spectrum on any channel's EQ: in the app (2026-12-21)
**Spectrum** button on the HPF and PEQ screens of every channel except Main LR (which always shows it). Off by default; it solos the channel, because the Qu's one RTA hears the PAFL bus.
- **The server does the soloing** (`rta_ask`, `rta_stop`, `rta_check` in `server.py`), so it can always undo it. The browser repeats `{t:'rta', ch}` every 2 s while the screen is showing and sends `ch: null` when it isn't; after 6 s of silence, a closed browser or a stopped app the original solos come back.
- If the solos are changed from anywhere else meanwhile, those stand: nothing is restored and the button goes off.
- **How the mixer reports solos (0x51):** the first sync only mentions the ones that are on. Every change is echoed, and with exclusive solo the cancelled channel is reported as 0. A linked pair solos together. Solos aren't in the state dump.
- **Checked on the desk from the browser:** inputs, ST, FX return, mix, group and matrix; stepping through quickly; an earlier solo coming back; a linked pair; someone else's solo; stopping the app while it was on. Only Input 1 had signal. Inputs are also **post-EQ**: switching Input 1's PEQ (+6.9 dB at 6.74 kHz) off and on moved the bars there by 6-7 dB.

## How to map a setting (screen mirroring, the method used so far)
1. **Mirror the iPad.** The iPad is connected to the Mac by USB. Run `osascript -e 'tell application "QuickTime Player" to new movie recording'`, then the user picks **iPad** as the camera with the arrow next to the record button (QuickTime's scripting can't select it). Mirroring only shows the screen: **the user has to move Qu-Pad's controls.**
2. **Find the window number.** Use a few lines of Swift with `CGWindowListCopyWindowInfo` and look for the owner "QuickTime Player" and the window "Movie Recording". It was 446 last time. `screencapture -x -o -l <n> out.png` grabs just that window; Terminal already has Screen Recording permission.
3. **Make sure the MIDI port is free.** The mixer takes only one MIDI client, so close the Ubuntu app first. Qu-Pad can stay connected.
4. **Take a "before" snapshot:** `python3 tools/snapshot_capture.py 192.168.0.163 0 X_before.log` (writes `X_before.log.json`).
5. **Start logging, in the background:**
   - `python3 tools/param_capture.py 192.168.0.163 X.log X.log.stop 3600` logs every change with a timestamp.
   - `python3 tools/mirror_watch.py X.log <window> X_shots` takes a screenshot 0.4 s after each burst of changes.
6. **Give the user steps:** one setting at a time, minimum, maximum and 4–5 values in between, with a **1-second pause** at each stop. For stepped controls, ask them to go one step at a time.
7. **Pair values with the display.** Replay the log up to each screenshot's timestamp to get the raw value at that moment. Crop the value boxes and stack them into one image to read them all at once. Swift with CoreGraphics works for this; the system Python has no PIL.
8. **Finish:** stop the logging with `touch X.log.stop`. Take an "after" snapshot and diff it against "before". **Ask the user** before writing the original raw values back with `QuMixer.set_proc`, then check that a new snapshot matches "before".

The raw captures, screenshots and snapshots are in `~/qu-sb-captures/` on the Mac, outside the repo.

## Driving Qu-Pad from the Mac: blocked
The plan was to have Claude tap Qu-Pad through WebDriverAgent (Apple's XCUITest runner), driven from Python; Appium isn't needed. Checked 2026-12-21:
- The iPad (9th generation) runs **iPadOS 26.4.1**. Xcode 16.4 only fully supports iOS 18, so this needs **Xcode 26**, which needs **macOS 15.6+**. The Mac runs 15.5.
- **Developer Mode is off** on the iPad (`devicectl` reports `developerModeStatus: disabled`, no DDI).
- **No code-signing identity** on the Mac. The user would add an Apple ID in Xcode; with a free account the signature lasts 7 days.
- **No Node or Homebrew** on the Mac, so MCP servers for mobile devices (which use WebDriverAgent anyway) aren't an option. No computer-use or device MCP tools were available in the session either.

Until then, use screen mirroring with the user working Qu-Pad. Sending unknown IDs blind is of little use: Qu-Pad only redraws the screen it's showing, and Claude can't change screens.

## Next steps
Everything asked for so far is in the app and tested on the desk: ducker, FX presets and settings, tap tempo, spectrum, Qu-Drive (recording, playback, track sources and names), scenes, and DAW buttons.
1. **Qu-Drive checks that need the user:** format the faster drive in the mixer and check that a stereo recording loads; record with no drive and with a full one; start a recording from Qu-Pad and see if the app follows; swap drives and see if the track list updates.
2. **Possible features:** USB outputs 19-32 (same command as the track sources; useful because the user records into Logic over USB); scene recall filters and safes.
3. **Small open points:** storing over a used scene can't be confirmed from the list; scenes with filters or safes weren't tested; why the mixer answers scene changes to Qu-Pad but not to us; the scale of the flanger's Manual knob; Expert pages 2-5 on the Hall, EMT and Room reverbs.

4. **User's own to-dos on the desk:** zero the GEQ bands on Mtx 3-4 (+0.09 dB after a test); clear scene 99 (`Test 1`) if not wanted. Input 2 has a real microphone: gain 60 dB and 48V are the user's settings.

**Safety, as before:**
- The user has given standing permission to test commands on the mixer (2026-12-21). They said any channel may be used for tests; Input 3 has been used so far.
- Snapshot before and after, and put everything back.
- No scene recalls, network changes or firmware actions unless asked.
