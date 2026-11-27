# Scarlett 1st Gen control on Windows: protocol notes

How Scarlett ReMix talks to a Scarlett 18i20 1st Gen (USB `1235:800C`) through the stock Focusrite driver (4.x), without replacing it. Everything here was recorded from Scarlett MixControl's own traffic (a `DeviceIoControl` hook) and checked on hardware.

## Transport

MixControl calls `C:\Windows\System32\FocusritePal64.dll`, which talks to the driver's software root device:

```
\\?\ROOT#FOCUSRITEUSBNEW#0000#{ac4d0455-50d7-4498-b3cd-9a41d130b759}\PAL
CreateFile(GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, OPEN_EXISTING, FILE_FLAG_OVERLAPPED)
```

No administrator rights are needed, and several clients (MixControl, Scarlett ReMix, the ASIO driver) can hold it at once.

Every request is IOCTL `0x222008` (METHOD_BUFFERED, completes asynchronously):

```
in:  u64 device handle | u16 category (big-endian) | u16 opcode (little-endian) | u32 0 | payload
out: u32 status (0 = OK) | u32 length | data
```

| Category | Opcode | Meaning | Payload |
| --- | --- | --- | --- |
| `0x0004` | `0x0001` | initialise (MixControl sends it first) | none |
| `0x0004` | `0x0004` | list devices; the device handle is at `out[8:16]` | none |
| `0x0104` | `0x0017` | USB descriptor | `u8 type, u8 index, u16 langid` |
| `0x0104` | `0x0016` | class control transfer to the audio control interface | below |

`0x222000` returns the driver version (16 bytes); `0x22200C` waits for events.

### Control transfer payload (`0x0104` / `0x0016`)

```
u8  direction   0 = write (OUT), 1 = read (IN)
u8  entity      wIndex >> 8 (the driver adds the interface number)
u16 wValue      big-endian
u8  bRequest    0x01 = UAC2 CS_CUR, 0x03 = CS_MEM
..  data        write: the value; read: N placeholder bytes = how many bytes to read
```

## Registers (18i20 1st Gen)

Mux source values: `0–19` DAW playback 1–20, `20–27` analogue 1–8, `28–29` S/PDIF L/R, `30–37` ADAT 1–8, `38–45` mix A–H, `46` off.

### Other 1st Gen models (from the Linux driver, not yet tried on hardware)

Every model numbers its sources in the same order, PCM, analogue, S/PDIF, ADAT, mixes, and the value after the last mix is *off* (46 on the 18i20, exactly what MixControl writes). Matrix nodes, output volume and mute (`0x0a`, output n = channel n + 1) and the meter blocks are addressed the same way.

| Model | PID | PCM | analogue | S/PDIF | ADAT | mixes (mono) | off | outputs | capture |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 18i20 | `800C` | 0–19 | 20–27 | 28–29 | 30–37 | 38–45 (8) | 46 | 20 | 18 |
| 18i8 | `8014` | 0–7 | 8–15 | 16–17 | 18–25 | 26–33 (8) | 34 | 8 | 18 |
| 18i6 | `8004` | 0–5 | 6–13 | 14–15 | 16–23 | 24–29 (6) | 30 | 6 | 18 |
| 8i6 | `8002` | 0–11 | 12–15 | 16–17 | — | 18–23 (6) | 24 | 6 | 8 |
| 6i6 | `8012` | 0–11 | 12–15 | 16–17 | — | 18–25 (8) | 26 | 6 | 6 |

The front-panel registers (`0x3c/0x0004`, `0x0005`, `0x0006`, `0x000a`–`0x000c`) are known on the 18i20 only. On the other models Scarlett ReMix leaves them alone unless the experimental option is on.

| Entity / wValue | Req | Size | Meaning |
| --- | --- | --- | --- |
| `0x32` / `0x0600 + ch` | CUR | u16 | mixer input `ch` (0–17) source |
| `0x33` / `bus` | CUR | u16 | output `bus` (0–19: analogue 1–10, S/PDIF, ADAT 1–8) source |
| `0x34` / `ch` | CUR | u16 | DAW recording input `ch` (0–17) source |
| `0x3c` / `0x0100 + (in << 3 \| mix)` | CUR | s16 | matrix gain, 1/256 dB, `0x8000` = off; readable |
| `0x0a` / `0x0100 + n` | CUR | u16 | hardware mute of analogue output `n` (1–10) |
| `0x0a` / `0x0200 + n` | CUR | s16 | software level of analogue output `n`, 1/256 dB (−128..0) |
| `0x3c` / `0x000a` | MEM | u32 | mask of outputs that follow the front-panel knob; `0` = software level |
| `0x3c` / `0x000b`, `0x000c` | MEM | u32 | masks of outputs under the monitor section (Dim, Mute) |
| `0x3c` / `0x0005` | MEM | u8 | hardware Mute (front-panel LED) |
| `0x3c` / `0x0006` | MEM | u8 | hardware Dim (front-panel LED) |
| `0x3c` / `0x005a` | MEM | u8 `0xa5` | save the current state to the device (standalone) |
| `0x28` / `0x0100` | CUR | u8 | clock source (1 internal, 2 S/PDIF, 3 ADAT); read |
| `0x29` / `0x0100` | CUR | u32 | sample rate; read |
| `0x3c` / `0x0002` | MEM | u8 | clock locked; read |
| `0x3c` / `0x0004` | MEM | 4 B | front panel: bytes 0–1 = knob as attenuation, big-endian, 1/256 dB (`20,154` = −20.6 dB); byte 2 = Mute; byte 3 = Dim |
| `0x3c` / `0x0000` | MEM | 18 × u16 | peak meters, physical inputs |
| `0x3c` / `0x0001` | MEM | 8 × u16 | peak meters, mixes A–H |
| `0x3c` / `0x0003` | MEM | 20 × u16 | peak meters, DAW playback 1–20 (ASIO included) |

The 1st Gen has no output meters; Scarlett ReMix shows each output's routed source level.

### Monitor section sequences (as MixControl does them)

- Knob → software: write the software levels, mask `0x000a = 0`, write the levels again.
- Software → knob: the firmware hands over only when the knob position meets the current level, so first set the software level to the knob position read from `0x0004`, then write the masks `0x000b`, `0x000c`, `0x000a`.
- L/R mute: the hardware mute of the left (or right) outputs under the monitor section.

## Safety

Use only the requests above. Reading registers MixControl never reads can leave a control transfer unanswered; the driver does not time it out, the calling process cannot be killed, and every later request fails until the interface is power-cycled.
