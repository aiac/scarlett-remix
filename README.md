# Scarlett ReMix

*by [AIAC](https://aiac.pl)*

**Focusrite has left the first-generation Scarlett behind.** Focusrite Control and Focusrite Control 2 support only the newer generations, so a 1st Gen owner is stuck with Scarlett MixControl: a desktop app that runs only on the computer the interface is plugged into and has not grown in years. The hardware itself is still excellent, with a full matrix mixer, flexible routing and plenty of I/O. Scarlett ReMix gives it the control software it never got: the whole mixer on any phone, tablet or computer, presets one tap away, keyboard and MIDI control, Home Assistant, and a look you can change.

> **Testers wanted: Scarlett 6i6, 8i6, 18i6 and 18i8 (1st Gen).** Scarlett ReMix is built and tested on the 18i20. The other 1st-gen models are supported from the Linux driver's map of them, but nobody has tried them yet. If you own one, please run it and [open an issue](https://github.com/aiac/scarlett-remix/issues) saying what works: routing, mixer, levels, meters, Dim and Mute, and the experimental front-panel option (see [Supported interfaces](#supported-interfaces)).

A modern control panel for the **Focusrite Scarlett 1st Gen** (18i20, plus 18i8, 18i6, 8i6 and 6i6 awaiting testers) on Windows — the mixer, routing and monitor section of Scarlett MixControl, rebuilt as a web app you can use from the desktop or any phone on your network.

It talks to the interface **through Focusrite's own Windows driver**: no Zadig, no WinUSB, no driver swap. Audio and ASIO keep working while you mix.

[![Watch the 36-second tour of Scarlett ReMix](docs/media/tour-poster.jpg)](docs/media/scarlett-remix-tour.mp4)

*A 36-second tour, with sound: [watch the video](docs/media/scarlett-remix-tour.mp4).*

![Mixer on the desktop](docs/screenshots/desktop-mixer.png)

![On a phone: mixer, routing and the audio watcher](docs/screenshots/phone.png)

## Features

**Mixer**
- 4 stereo mixes (the hardware's 8 mono mixes as pairs), each with faders, pan or balance, mute, solo and PFL per channel, a mix master and a “routed to” picker
- any input can feed any of the 18 mixer channels: analogue, S/PDIF, ADAT or DAW playback 1–20
- link neighbouring channels into stereo pairs, rename channels and mixes, colour mixes, copy a mix to another
- live meters for all 18 inputs, all 20 DAW playback channels (ASIO included, measured in the interface) and every mix

**Routing and monitoring**
- every output and every DAW recording input, stereo or split to mono
- the monitor section exactly like MixControl: front-panel knob or software level (with a seamless hand-over both ways), hardware Dim and Mute that light the LEDs, L/R mute, per-output hardware mute
- speaker sets: switch between any combinations of output pairs (main, alt, nearfields…)
- talkback from any input channel, toggle or push-to-talk; mono check

**Everywhere**
- presets with import/export, a full settings backup in one file, save to the device for standalone use
- optional panel password (this computer can stay password-free)
- four themes that change the look and feel, not just the colours (a square grey instrument, a machined night console, a darkroom under a red safelight, moulded keys on warm paper), stored with each preset
- phone friendly, can be added to the home screen; system tray icon, start with Windows
- keyboard shortcuts (volume knobs on a keyboard work out of the box) and MIDI learn for every fader and button
- Home Assistant, two ways: MQTT auto-discovery or a native integration (local push, no broker)
- an **audio watcher** that switches studio monitors on smart plugs when something plays and off after silence, sends levels to WLED strips and HTTP endpoints

![Routing](docs/screenshots/desktop-routing.png)

## Compared with Scarlett MixControl

| | MixControl | Scarlett ReMix |
| --- | --- | --- |
| Where you control it from | the computer the interface is plugged into | that computer, plus every phone, tablet or laptop with a browser on your network; nothing to install on them |
| Phones and tablets | — | a touch layout with large controls; add it to the home screen and it opens like an app |
| Mixer, routing, monitor section | ✓ | ✓ the same registers and behaviour, hardware Dim/Mute LEDs included |
| Presets | open and save dialogs | one tap from any screen (the chip in the top bar), saved with their theme |
| Backup | preset files | every setting, preset and binding in one file, export and import |
| Monitor knob vs software level | a switch | a seamless hand-over both ways, the knob position shown live, automatic takeover when you touch the volume |
| On-screen volume | — | an overlay on the computer's screen whenever the level changes, knob included |
| Speaker switching | Main / Alt | any number of speaker sets, any output pairs |
| Keyboard | — | learn any key or combination (Ctrl, Alt, Shift, Win) for any fader or button; keyboard volume knobs work out of the box |
| MIDI | — | MIDI learn for every fader and button, from any device and channel; absolute, relative (encoders) and toggle controls |
| Look | one fixed look | four themes that change colours, type and shape, a light one included |
| Home Assistant | — | MQTT discovery or a native integration, both ways |
| Smart plugs, WLED, HTTP | — | a built-in audio watcher: speakers on when audio plays, off after silence |
| Access | — | an optional panel password |

## Requirements

- Windows 10 or 11
- Focusrite USB driver 4.x (the one that ships Scarlett MixControl)
- a Scarlett 1st Gen with a mixer, detected automatically (table below)

## Supported interfaces

| Model | USB id | Status | Mixes | Outputs | Monitor section |
| --- | --- | --- | --- | --- | --- |
| Scarlett 18i20 | `1235:800C` | tested | 4 stereo | 10 analogue, S/PDIF, ADAT | front-panel knob, Dim and Mute with LEDs: verified |
| Scarlett 18i8 | `1235:8014` | **needs testers** | 4 stereo | 6 analogue, S/PDIF | software Dim and Mute; knob and LEDs experimental |
| Scarlett 18i6 | `1235:8004` | **needs testers** | 3 stereo | 4 analogue, S/PDIF | software Dim and Mute; knob and LEDs experimental |
| Scarlett 8i6 | `1235:8002` | **needs testers** | 3 stereo | 4 analogue, S/PDIF | software Dim and Mute; knob and LEDs experimental |
| Scarlett 6i6 | `1235:8012` | **needs testers** | 4 stereo | 4 analogue, S/PDIF | software Dim and Mute; knob and LEDs experimental |

All of them speak the same protocol; they differ in how many sources, mixes and outputs they have. Routing, the mixer, output levels and mutes, and the meters use the addresses the Linux `mixer_scarlett.c` driver uses on each model, so they are expected to work.

What is not known on the smaller models is the **front-panel monitor section**: on the 18i20 the Monitor knob, Dim and Mute are digital and Scarlett MixControl drives them through registers recorded on that model only. On the others the knob may well be analogue. So by default Dim, Mute and L/R Mute work in software there (they lower or mute the outputs under monitor control), and *Settings → Monitor → Front-panel monitor control (experimental)* tries the 18i20's registers. If the panel stops answering with it on, turn it off and power-cycle the interface.

What a test report needs: the model, whether routing, mixer faders and meters behave, whether output levels and Mute follow, and, if you dare, what the experimental option does (does the knob position show up, do Dim and Mute light the LEDs). Run `python server.py` from a console so the log is visible, or attach `server.log` from `%APPDATA%\ScarlettReMix`.

To try the interface for a model you do not have: `python server.py --sim --model 8i6`.

## Install

**Download** `ScarlettReMix.exe` from the Releases page and run it. It sits in the system tray; double-click the icon to open the panel. Settings live in `%APPDATA%\ScarlettReMix` (put an empty file named `portable` next to the exe to keep them beside it instead).

**From source** (Python 3.10 or newer, standard library only):

```
python server.py            # with a console
ScarlettReMix.cmd          # in the background, tray icon only
python server.py --sim      # a simulated interface, for trying the UI without hardware (--model 8i6 etc.)
```

Then open `http://localhost:8018/`. The side rail, the tray menu and *Settings → Remote access* show the address for your phone.

> Windows Firewall blocks incoming connections on networks marked *Public*. Mark your home network as *Private*, or allow port 8018 for your local subnet. Without a password anyone on your network can use the panel; set one in *Settings → Security*.

Close Scarlett MixControl while Scarlett ReMix runs; both would write to the mixer. On first start Scarlett ReMix picks up MixControl's last routing and mixer state.

## Home Assistant

- **MQTT**: *Settings → Home Assistant*, enter your broker. The device and its entities appear through discovery: monitor level and volume control, Mute, Dim, L/R Mute, Mono, Talkback, speaker set, mix masters and mutes, output mutes, preset, audio detected, the watcher's ON/OFF buttons, save to device.
- **Native**: copy `homeassistant/custom_components/scarlett_remix` into your HA `config/custom_components`, restart Home Assistant and add the *Scarlett ReMix* integration with this computer's address, port 8018 and the panel password if you set one.

## Audio watcher

![Watcher](docs/screenshots/desktop-watcher.png)

Studio monitors without a standby mode hum all day. The watcher listens to the interface (or any Windows audio device), calls the ON URLs of your smart plugs the moment audio plays and the OFF URLs after a stretch of silence. It also drives WLED strips in realtime (VU and spectrum modes) and can post the level to any URL. It started life as the standalone SoundWatcher tool. Don't need it? Switch it off in *Settings → Features*: nothing is captured and its tab disappears.

## How it works

Scarlett MixControl does not talk USB itself: it calls `FocusritePal64.dll`, which sends every control request to the driver as one IOCTL. Scarlett ReMix sends the same requests the same way (`scarlett1.py`). The register map was recorded from MixControl's own traffic and matches the Linux `mixer_scarlett.c` driver. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

Only requests seen in MixControl's traffic are used. Probing unknown registers can hang the driver's control path until the interface is power-cycled.

## Build the exe

```
py -m pip install pyinstaller
build.cmd
```

The result is `dist\ScarlettReMix.exe`.

## Project layout

| Path | What |
| --- | --- |
| `server.py`, `auth.py` | HTTP + Server-Sent Events server, panel password, tray, startup |
| `scarlett1.py` | transport: the Focusrite driver IOCTL |
| `mixer_engine.py`, `device_model.py` | mixer model → matrix gains, routing and monitor registers; the per-model tables |
| `controls.py`, `midi_in.py`, `tray.py` | keyboard, MIDI, tray icon |
| `watcher.py`, `audio_sources.py` | audio watcher, WASAPI, FFT, WLED |
| `ha.py`, `mqtt_client.py`, `homeassistant/` | Home Assistant |
| `web/` | the interface |
| `docs/` | protocol notes, screenshots, Polish README |

## Thanks

- **Tobias Hoffmann** and **Robin Gareus** reverse-engineered the 1st-gen Scarlett protocol in 2013 for the Linux ALSA driver ([`mixer_scarlett.c`](https://github.com/torvalds/linux/blob/master/sound/usb/mixer_scarlett.c)), and **Chris J Arges** extended it to the whole range. Their register map is the one this app follows.
- Visual system: [Hallmark](https://github.com/Nutlope/hallmark), Ribbon theme (the Midnight colourway); fonts Instrument Sans, Figtree and JetBrains Mono (SIL OFL)

## License

Free for noncommercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE): personal use, home studios, schools, research, charities. For commercial use, contact [AIAC](https://aiac.pl).

Focusrite, Scarlett and MixControl are trademarks of Focusrite Audio Engineering Ltd. This project is not affiliated with or endorsed by Focusrite.
