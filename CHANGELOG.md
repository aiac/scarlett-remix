# Changelog

## Unreleased

### Fixed
- **Exit OFF now works when Windows shuts down, restarts or logs off.** Before, Windows ended the app without running the watcher's *OFF at exit*, so the speakers stayed on. The app now handles the end of the Windows session and sends OFF before it closes. It waits at most 3 seconds, and asks for shutdown notice early, while the network is still up. Going to sleep sends OFF too; the next sound after waking turns the speakers on again. Closing the console window of a source run sends OFF as well.
- The tray tooltip could stop updating after start (it was set before the icon existed).

## 1.0.1 (2026-11-27)

### New
- **On-screen volume position.** *Settings → Monitor → On-screen volume position*: a horizontal bar at the bottom or top of the screen, or a vertical bar at the left or right edge. Changing it shows the bar once in its new place.
- **Volume steps that follow the fader curve.** Volume keys, keyboard volume knobs and MIDI encoders now move the level by the same distance along the fader on every click. At low volume a click covers several dB; near 0 dB it is a fine step, as with the Windows volume. Silence to 0 dB takes 40 clicks instead of 81. To get the old fixed steps back, choose *Settings → Keyboard & knobs → Volume steps → Fixed dB*.
- **Tray icon clicks.** One click pauses the audio watcher, and the icon greys out with a pause badge so you can see it is paused. Another click resumes it. A double click opens the panel. With the watcher switched off in Settings, a single click opens the panel.

### Verified on the Scarlett 18i20
- the on-screen volume display;
- automatic takeover of the volume from the Monitor knob, from the panel and from learned keys;
- learned key combinations with Ctrl, Alt, Shift or Win.

### Documentation
- The README opens with why the project exists and has a fuller comparison with Scarlett MixControl.
- The 36-second tour video plays in the browser (served from GitHub Pages).

## 1.0.0 (2026-11-27)

First public release: the mixer, routing and monitor section of Scarlett MixControl in a web panel for any browser on your network, through Focusrite's own driver. Presets, a full backup in one file, four themes, keyboard and MIDI learn, Home Assistant, an optional panel password and the audio watcher. Tested on the 18i20; the 18i8, 18i6, 8i6 and 6i6 are waiting for testers.
