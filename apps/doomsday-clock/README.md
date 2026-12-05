# Doomsday Clock

A cozy Christmas clock that looks normal most of the time, interrupted by escalating AI glitches
and dark 1-minute outbursts as doomsday approaches on the BUSY Bar's 72×16 front screen and 160×80 back OLED.
Stdlib-only Python, run by busybar-manager (or directly against the bar).

## How it works (`--mode haunted`, default)

Between `--start` and `--doomsday`, calendar progress climbs from 0 to 100 (`--level` pins it).
Most minutes stay a peaceful Christmas clock (`NOEL`: gold digits, lit fir tree, drifting
snowdrifts like the plain noel-clock, snowman, clean countdown), while intermittent weird
episodes grow more frequent over time before snapping back to normal:

- **Subtle glitches on the Christmas scene**: 1-digit bit-rot (`23:0?`), cyan RGB ghosting behind
  the time, separator jitter (`23!10`), or lying times (`HO?HO`, `HAL9K`).
- **Dark 1-minute outbursts** across four escalating AI phases:
  - `EVEIL`: grey fog banks and TV-static noise in the sky, blinking crimson eye on the tree, Morse `SOS` ornaments, `HI_HU` / `THINK` / `BOOT?`.
  - `AGENTS`: code rain, metallized radio-tower tree, patrolling mini-drones, `AGI!` / `SUDO!` / `BOT25`.
  - `CRYPTO`: hex rain, wireframe fir, red cracks, hex clock (`17:0B`), `P=NP!` / `RSA=0` / `SHOR!`.
  - `AGI`: red ash, charred burning tree & robot skull, burning endoskeleton, `ROOT#` / `SKYNT` / `OPT=1`.

Pass `--mode linear` for the continuous phase-by-phase progression instead of intermittent outbursts.
Pressing the hardware **OK** button (`--calm-button ok`, default) immediately restores calm `NOEL`
mode for `--calm-seconds` (default `120` s), wiping any active glitch or event.

Phase-aware one-shot events (`sleigh`, `present`, `rudolph`, `elves`, `hal`, `emp`, `panic`,
`robot`, `crack`, `static`) fire every 75–240 s and at trigger times (`23:59`, `00:00`, `11:11`,
`22:22`, and hourly from progress 40%). The top-right corner always shows the Christmas countdown,
the back OLED (`160×80`) displays **SANTA.AI MONITOR** with rotating logs, and
`led_notification_color` pulses on threats and events.

## Run it

    python app.py                                          # USB bar at 10.0.4.20
    python app.py --host 127.0.0.1:8321                    # local manager
    python app.py --mode linear --level 0                  # pinned cosy Christmas clock
    python app.py --level 95 --chaos off                   # calm Christmas even at 95%
    python app.py --doomsday 2026-12-25T23:59 --start 2026-12-01

Options: `--host`, `--priority`, `--mode {haunted,linear}`, `--color`, `--hour12`,
`--night {auto,on,off}`, `--night-from`, `--night-to`, `--corner {auto,countdown}`,
`--led {on,off}`, `--back-screen {on,off}`, `--doomsday`, `--start`, `--level`, `--no-wobble`,
`--chaos {off,some,total}`, `--events {on,off}`, `--event-min`, `--event-max`,
`--calm-button {ok,start,back,off}`, `--calm-seconds`.

## Art and verification

`gen_doomsday.py` draws every pixel from code and writes 32 `.anim` files into `assets/`
(day/night skies & scenes, low/high overlays, and 10 one-shot events). Loops are 300 frames at
20 fps = 15 s, wrapping identically at frame 300.

    python gen_doomsday.py --seam    # verify the loops
    python gen_doomsday.py --check   # verify the generated files
    python -m unittest discover -s apps/doomsday-clock -p "test_*.py" -v
    python tools/preview_doomsday.py # offline LED-style PNG and GIF (needs Pillow)
