# Third-party notices

Vektor's own code is under the licence in LICENSE.txt. These parts are not, and keep their own licences.

## SFX4 firmware and protocol (MIT)

`firmware/SFX4/` and the SFX4 serial protocol in `vektor/rigs/sfx4_protocol.py` come from SFX4 Motion 1.0.1.
Vektor's copy of the firmware is version 1.0.2: it raises the pulse limit to 10,000 a second and
uses the stock SFX-100 defaults (100 pulses/mm, 100 mm/s). Both are under the MIT licence:

```
Copyright (c) 2026 SFX4 Motion contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

The full text is also in `firmware/LICENSE.txt`.

## 6DOF controller by Christopher Knauf (knaufinator)

Vektor's 6DOF output talks to the open-source rotary Stewart controller by Christopher Knauf
(https://github.com/knaufinator/6DOF-Rotary-Stewart-Motion-Simulator) using that controller's serial
line format. Vektor doesn't include any of its code: `vektor/rigs/hexapod6.py` is a separate
implementation that only sends the format the controller reads. Thank you, Chris, for publishing it.

## Runtime parts in the Windows installer

- **Python** (Python Software Foundation License) runs Vektor.
- **pywebview** (BSD 3-Clause), **pythonnet** and **clr_loader** (MIT) give Vektor its own windows.
- **Microsoft Edge WebView2** draws them. The installer may run Microsoft's WebView2 bootstrapper,
  which is redistributed under Microsoft's WebView2 runtime terms.
- **PyInstaller** packs the program (its bootloader is GPL with an exception that allows this).
- **Inno Setup** builds the installer.

## Game art

See `vektor/ui/assets/games/CREDITS.md`. Only Elite Dangerous art ships with Vektor, under Frontier
Developments' rules for non-commercial fan projects. Every other game's pictures come from your own
launchers and belong to their publishers.
