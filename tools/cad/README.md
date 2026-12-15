# Rebuilding the rig model for the visualizer

The rig view uses data made from the Fusion STEP exports.
You only need this if the rig design changes. Needs: `pip install cadquery-ocp fast-simplification numpy`.

```
cd tools/cad
python mesh_dump.py Hexapod_7.25_Planetary_Gearboxes.step hex.pkl 1.5
python mesh_dump.py Upper_Frame_Model_AL_Extursion_4040.step up.pkl 2.0
python build_rig.py -372        # leg data (rig.json): -372 = frame z over the platform centre
then copy the "legs", "platform_centre", "mount_top" and "frame_mount_z" of rig.json into vektor/ui/assets/hex_cad.json
```

`build_rig.py` decimates every part, works out each crank arm's pivot, arm length and rod length from
the model, and writes the leg data the visualizer uses for its inverse kinematics.
The upper frame is placed with its long rails on the platform's angle irons, facing away from the
cable clip side of the base. The number passed to build_rig.py sets where along the frame the
platform sits; -372 puts the platform centre under the middle cross rail.

`text_svg.py` pulled the AKDESIGNS outlines off the engraving on the Kindle dash mount
(vektor/ui/assets/akdesigns.svg).
