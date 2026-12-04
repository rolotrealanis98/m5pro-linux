# audio-jack

Read-only checker and plug test plan for the 3.5 mm jack (`audio.jack`, `desktop.audio-ui`). Does not touch speakerguardd, speakersafetyd or any speaker file.

**State today (2026-11-24, no plug):**
- Codec `cs42l84` rev 36 on card `AppleJ716`; ALSA jack switches `Headphone Jack` and `Headset Mic Jack` (iface CARD) are `off`; input device "MacBook Pro J716 Headphone Jack" (event3).
- WirePlumber: `/usr/share/wireplumber/wireplumber.conf.d/99-asahi-j716-jack.conf` (history on, headset source priority 2500); ACP card `alsa_card.platform-sound` is profile `off`, with port `Headphones` and `Headset Microphone` both "not available". The default sink is the speaker chain `sgv2.voicing.j716` (speakerguardd).
- No impedance or high-impedance control exists in ALSA: the driver does not expose them (ledger gap, unchanged).

**Expected on plug (hypothesis, this is the test):** `Headphone Jack` goes on; the HiFi profile becomes available and WirePlumber selects it; a Headphones sink appears and becomes default (priority 1000 over the speaker chain 850); unplug returns the default to `sgv2.voicing.j716`. A 4-pole headset also turns `Headset Mic Jack` on and makes the headset source default.

| | |
|---|---|
| Scope | j716s |
| Installed | `/usr/local/bin/m5pro-jack-check` |
| Install | `sudo contrib/omarchy-mac/install-item.sh audio-jack` |
| Undo | `sudo contrib/omarchy-mac/install-item.sh --remove audio-jack` |
| Upstream | aurora-silicon/linux cs42l84 (impedance sensing, high-impedance mode) after the plug test |

Use `m5pro-jack-check` for one report, `m5pro-jack-check --watch` while plugging. Keep the volume low: the first plug needs no sound.

## Finding 2026-11-24: IEMs detected but sound thin/muffled (parked)
- Plugging 3-pole IEMs: `Headphone Jack` on, `Headset Mic Jack` off, PipeWire switches to `HiFi__Headphones__sink` with
  no speaker DSP in the path; stream S24_LE 48 kHz; `Jack DACA/DACB Select` = ASP RX CH1/CH2 (correct).
- Owner reports: no bass, no rhythm, thin and muffled at once.
- Suspects, in order:
  1. Ground: `cs42l84_detect_hs()` leaves `HS_SWITCH_CTL` in the CTIA/HSBIAS layout (GNDHS on HS3 only, HSB on HS4) after
     detecting a bare headphone and never applies the both-grounded layout `cs42l84_revert_hs()` uses ("TODO: should
     likely be subject of detection"). Would give L−R ("karaoke": centre bass/kick vanish).
  2. Output impedance: multi-driver IEMs lose bass and clarity on a high output-impedance HP stage; macOS measures the load
     and sets the amp, the Linux driver doesn't.
- Pending: owner's tone test (L, R, in-phase, out-of-phase at 440 Hz, `/tmp/ptest.wav` on the MacBook): in-phase weak
  vs out-of-phase loud means suspect 1.
