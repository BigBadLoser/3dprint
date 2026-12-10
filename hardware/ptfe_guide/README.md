# PTFE tube guide (SolidCraft test part)

Bolts to a 2020 extrusion with two M5 button-head screws (32 mm apart) and holds a 4 mm PTFE tube
in a 4.3 mm bore, 17 mm above the extrusion face. Prints flat on its base, no supports.

Built with [SolidCraft](https://github.com/tangency-labs/solidcraft) from `ptfe_guide.py`:

```sh
pip install solidcraft        # first run downloads the CLI (135 MB)
python ptfe_guide.py          # rewrites the .sc, .step, .3mf and .png
solidcraft run --in ptfe_guide.sc --param bore_d=6.3 --out bowden6.3mf   # a variant
```

Parameters: `base_l`, `base_w`, `base_t`, `bolt_pitch`, `tab_w`, `tab_t`, `tube_h`, `bore_d`.
