# OpenPawPi 3D-Printed Robot Dog Tail

A custom 3D-printed robot dog tail designed by **Andy** for **OpenPawPi** (Hiwonder PuppyPi). The current revision features a lightning-bolt/zigzag tail silhouette with a rotated triangular cutout at the mounting end.

- **Designer / Portfolio**: Andy — [andy.openpawpi.com](https://andy.openpawpi.com/)
- **Original Source Filename**: `rotatedtriangle taildog.3mf` (embedded mesh: `rotatedtriangle taildog.stl`)
- **Approximate Dimensions**: `46.2 mm (X) × 32.2 mm (Y) × 25.0 mm (Z)` (`76` triangular faces)

## Preview

| Isometric Plate Preview | Top-Down Silhouette |
| :---: | :---: |
| ![Isometric preview of rotatedtriangle-taildog.3mf](images/rotatedtriangle-taildog-plate-preview.png) | ![Top-down view of rotatedtriangle-taildog.3mf](images/rotatedtriangle-taildog-top-view.png) |

## Files

```text
hardware/tail/
├── README.md
├── 3mf/
│   └── rotatedtriangle-taildog.3mf          # Bambu Studio 3MF project (renamed from "rotatedtriangle taildog.3mf")
├── images/
│   ├── rotatedtriangle-taildog-plate-preview.png  # Extracted isometric plate preview (512×512)
│   └── rotatedtriangle-taildog-top-view.png       # Extracted top-down build-plate view (512×512)
└── stl/                                     # (Planned) Raw STL exports for non-Bambu slicers
```

> **Note on `stl/`**: No standalone `.stl` files are committed yet. Future raw mesh exports will live under `hardware/tail/stl/` alongside updated `.3mf` print profiles in `hardware/tail/3mf/`.

## Print Settings

The settings below were extracted from the Bambu Studio project metadata (`Metadata/project_settings.config`) inside `3mf/rotatedtriangle-taildog.3mf`:

| Setting | Value |
| --- | --- |
| **Slicer** | Bambu Studio `02.09.02.65` |
| **Printer** | Bambu Lab A1 (`0.4 mm` nozzle) |
| **Print Profile** | `0.20mm Standard @BBL A1` |
| **Build Plate** | Textured PEI Plate (`65 °C`) |
| **Filament** | Bambu Lab PLA (`Bambu PLA Pure @BBL A1`, Black `#000000`) |
| **Nozzle Temperature** | `220 °C` (initial & regular layers) |
| **Layer Height** | `0.20 mm` (initial layer `0.20 mm`) |
| **Walls / Shells** | `2` wall loops · `5` top shell layers · `3` bottom shell layers |
| **Infill** | `15%` (`grid`) |
| **Supports** | Disabled (`enable_support = 0`) |
| **Brim** | Auto (`auto_brim`) |
| **Estimated Print Time** | *TBD — Andy to record after slicing/printing* |
| **Actual Filament Used (g)** | *TBD — Andy to weigh/record* |
| **Fit / Tolerance Notes** | *TBD — Andy to update after test-fit on PuppyPi* |

## Mounting & Safety Notes

### Printing Safety
- **Ventilation**: Always print in a well-ventilated room (open a window or run an exhaust/HEPA + carbon air filter). Even PLA emits ultrafine particles and VOCs while melting.
- **Hot Surfaces**: Never touch the nozzle (`220 °C`) or heated bed (`65 °C`) during or immediately after a print; wait for the build plate to cool before removing the part.
- **Supervision & Post-Processing**: Use adult supervision when operating the printer or trimming any brim/sharp edges with flush cutters or a deburring tool.

### Mounting on OpenPawPi (PuppyPi)
- **Attachment Method**: *TBD — Andy to document fasteners, servo horn/bracket, or snap-fit mounting details.*
- **Clearance & Weight Check**: Confirm the tail does not block rear cooling vents, power switches, battery leads, or leg servo travel before powering on the robot.
- **Balance & IMU**: Verify the tail's mass does not throw off PuppyPi's center of gravity or trigger false IMU fall-guard events during walking and sitting motions.
- **Edge Check**: Lightly sand or deburr any sharp printed corners before handling around kids and pets.
