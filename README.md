# Vektor (beta)

> **Vektor is in beta testing.** It works, but it's still being tested on real rigs, so expect bugs. Keep an emergency stop that cuts power to your drives within reach whenever the rig is armed.

Vektor is a free Windows app for DIY motion simulator rigs. It reads telemetry from your game, turns it into seat motion and sends that to your rig's controller. It runs any rig its visualizer can draw: four-actuator rigs like the SFX-100, rotary and linear 6DOF platforms, desktop servo models, or your own design imported from CAD. You can watch your rig do it on screen before you arm anything.

**Download:** https://anwarokhan.github.io/vektor (Windows 10 and 11, 64-bit)

## What it does

- A true-scale model of your rig follows the game live, with a scaled view that makes small moves easy to see.
- Import a STEP file (.step or .stp) of your rig from Fusion, SolidWorks, Onshape, Inventor or FreeCAD, and Vektor works out the geometry. CAD programs' own files (.SLDASM, .SLDPRT, .f3d, .iam) need exporting to STEP first.
- About twenty motion styles, each fitted to the stroke your rig actually has.
- A setup wizard that walks you through the rig, the controller and which way each axis moves.
- An in-game HUD and a transparent stream view for OBS.
- Recordings you can replay on any rig, a "compare styles" view that runs the same lap through two styles, and a flight recorder that keeps the last 60 seconds whenever you press STOP or something goes wrong.

## Rigs

- **4DOF:** four linear actuators placed wherever they sit under your frame (heave, pitch and roll) on an ESP32 running the SFX4 firmware in `firmware/SFX4`. Its defaults match a stock SFX-100 build: drives at P98 = 20 (100 pulses per mm on a 5 mm ball screw) and the SFX-100 starting speed of 1200 rpm, which is 100 mm/s. Flash firmware 1.0.2 from this repo. Older 1.0.1 firmware stops at 4000 pulses a second, and Vektor tells you if that's what it finds.
- **6DOF:** Stewart platforms with rotary arms swinging in or out, wide-top frames, linear actuators in 6-6, 6-3 or 3-3 layouts, and small desktop servo models. Vektor sends a pose in the open 6-axis serial format read by the open-source rotary controller by [Christopher Knauf](https://github.com/knaufinator/6DOF-Rotary-Stewart-Motion-Simulator), and any controller that reads the same format works too; the axis order and direction are adjustable. The stock rotary firmware has no watchdog, so on STOP it holds its last position.
- **Your own design:** import a STEP file of your rig and Vektor builds it from the model, so whatever it can draw, it can drive.

## Games

| Game | How Vektor gets data | Setup |
|---|---|---|
| Assetto Corsa | shared memory | none |
| Assetto Corsa Competizione | shared memory | none |
| DiRT Rally 2.0 | UDP 20777 | edit `hardware_settings_config.xml` (steps on the Games page) |
| EA SPORTS WRC | UDP 20790 | one click: **Games → Set up WRC** |
| F1 25 | UDP 20777, 2025 format | in-game telemetry settings |
| Ace Combat 7 and 8 | your controller | none |

Ace Combat has no telemetry, and reading game memory can trip anti-cheat, so Vektor turns your stick or pad into motion with a small flight model instead.

## Safety

- Nothing moves until you press **ARM**, and motion fades in.
- **STOP** (Esc, or *Stop motion* in the tray) stops at once and ends any replay or test.
- When the game pauses or data stops, the rig fades to neutral and later disarms on its own.
- Master intensity, a speed limit on every axis and a check for bad numbers sit after all tuning.
- The SFX4 firmware does its own limit checks and stops by itself if frames stop for 250 ms.

None of this replaces a physical emergency stop. AC replays don't move the rig: the game freezes its physics data during a replay.

## Running from source

You need Python 3.10 or newer. Double-click `Vektor.bat` (it installs pywebview the first time so Vektor gets its own window). `Vektor-console.bat` does the same with a console so you can see errors. Settings, rigs and recordings live in `%APPDATA%\Vektor`.

```
python -m unittest discover -s tests          # unit tests
python tools/fake_game.py --game dirt2        # pretend to be a game: a scripted drive
python tools/ui_check.py                      # clicks through every page (needs playwright)
```

The `windows-build.yml` workflow builds `Vektor.exe` with PyInstaller and the installer with Inno Setup, and checks the app's own windows on a real Windows runner. The installer isn't code-signed yet, so Windows SmartScreen asks you to click **More info → Run anyway**.

## Licence

Vektor is free for personal, non-commercial use. You can't sell it, use it in a paid business, or share copies of it; link people to the download page instead. See [LICENSE.txt](LICENSE.txt). The SFX4 firmware in `firmware/` is under the MIT licence, and other parts keep their own licences: see [THIRD_PARTY.md](THIRD_PARTY.md).

Made by Anwar Khan. Game names belong to their owners. Vektor isn't affiliated with or endorsed by any game developer or publisher.
