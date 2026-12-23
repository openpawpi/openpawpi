# OpenPawPi 3D-Printed Robot Dog Tail

Custom 3D-printed robot dog tails designed by **Andy** for **OpenPawPi** (Hiwonder PuppyPi). This directory tracks both iterations of the tail hardware:

1. **Movable / Articulated Tail — Triangular Connector Redesign** *(Latest)*: A 5-part print-in-place articulated tail (`3mf/puppypi_tail_black_triangle_connector.3mf`) that replaces the earlier fragile `0.96 mm` overhanging snap-clip with a sturdy triangular-socket mount matching the corrected `rotatedtriangle-taildog.3mf` orientation.
2. **Fixed Lightning-Bolt Tail** *(v1 / Reference)*: A rigid zigzag silhouette tail (`3mf/rotatedtriangle-taildog.3mf`) with the verified rotated triangular cutout orientation (apex forward, base rearward).

- **Designer / Portfolio**: Andy — [andy.openpawpi.com](https://andy.openpawpi.com/)
- **Movable Tail Project Page**: [Movable Tail — Triangular Connector Redesign](https://andy.openpawpi.com/projects/movable-tail-triangle-connector.html)

---

## Iteration 2 (Latest): Articulated Movable Tail (`puppypi_tail_black_triangle_connector.3mf`)

The redesigned movable tail replaces the fragile `0.96 mm` overhanging snap-clip ("扣子") with a solid **35° triangular-socket mounting base** that matches the corrected `rotatedtriangle-taildog.3mf` orientation (**apex forward / toward PuppyPi head, base rearward / toward tail**) and reuses Andy's already-printed triangular plug ("小塞子").

- **No Need to Reprint the Plug**: The primary Bambu Studio project (`3mf/puppypi_tail_black_triangle_connector.3mf`) intentionally **omits the triangular plug** and places only the 5-part print-in-place articulated tail (`Mount`, `Link 1`, `Link 2`, `Link 3`, `Tip`) flat on `Z = 0` so you do not have to reprint the existing plug.
- **Drop-In Fit with Existing Plug**: Reuses Andy's existing printed triangular plug (`7.950 × 4.952 mm` cross-section, `8.0 mm` peg) with **`0.200 mm` uniform per-face clearance** (`8.784 × 5.471 mm` socket) plus a **`0.45 mm` entry chamfer**.
- **Strong, Support-Free Geometry**: **`>= 2.71 mm` walls** (`2.71 mm` front, `5.61 mm` side, `4.02 mm` rear deck wall) and **`<= 35°` maximum overhang** for clean printing with **zero supports and zero brim**.
- **Articulated Hinges Verified**: All 4 print-in-place joints (`±20° / ±25° / ±30° / ±30°`) are preserved with **`0.000 mm³` collision / overlap** across every hinge and clear of the PuppyPi deck (`4.64–33.03 mm` clearance).

### Verification Renders

| Multi-Angle Print & Installed Overview | Triangle Orientation Comparison |
| :---: | :---: |
| ![Multi-angle overview of redesigned movable tail](images/redesigned_tail_overview.png) | ![Mounting interface and triangle orientation comparison](images/triangle_orientation_comparison.png) |

![Virtual assembly verification with existing triangular plug and 1.0 mm PuppyPi deck](images/virtual_assembly_with_existing_plug.png)

### Key Dimensions & Verified Clearances

| Feature | Reference / Existing | Redesigned Movable Tail | Notes |
| --- | --- | --- | --- |
| **Triangle Orientation** | `rotatedtriangle-taildog.3mf`: apex **FORWARD**, `8 mm` base **REARWARD** | Apex **FORWARD**, base **REARWARD** | 100% matched to PR #3 & PuppyPi rear deck hole |
| **Existing Plug** | `7.950 × 4.952 mm` (`6.350 mm` legs), `8.0 mm` peg | Reused directly (omitted from primary `.3mf`) | Backing plate `12.85 × 19.85 × 1.60 mm` |
| **Socket Cross-Section** | Nominal deck / v1 hole: `8.000 × 4.996 mm` (`6.400 mm` legs) | **`8.784 × 5.471 mm`** (`7.016 mm` legs) | **`0.200 mm` uniform per-face clearance** + `0.45 mm` entry chamfer |
| **Socket Engagement Depth** | `5.855 mm` (`rotatedtriangle-taildog.3mf`) | **`6.79 mm` (apex) to `10.62 mm` (base)** | Fully engages `7.0 mm` peg protruding above `1.0 mm` PuppyPi deck |
| **Mounting Base Footprint** | `15.06 × 25.0 mm` (v1) / `12.85 × 19.85 mm` (plug) | **`12.2 × 20.0 mm`** at **35°** pitch | `>= 2.71 mm` walls (`2.71 mm` front, `5.61 mm` sides, `4.02 mm` rear) |
| **Max Overhang** | Old clip had fragile overhanging `0.96 mm` barb | **`<= 35.0°` max** | Zero supports, zero brim, flat `Z = 0` bed contact |
| **Articulated Hinges** | 4 print-in-place joints (`±20° / ±25° / ±30° / ±30°`) | Preserved (`0.000 mm³` collision) | `Link 1..4` sit `4.64–33.03 mm` above PuppyPi deck |

---

## Iteration 1 (Fixed Tail): `rotatedtriangle-taildog.3mf`

The first revision features a fixed lightning-bolt/zigzag tail silhouette with the corrected rotated triangular cutout at the mounting end.

- **Original Source Filename**: `rotatedtriangle taildog.3mf` (embedded mesh: `rotatedtriangle taildog.stl`)
- **Approximate Dimensions**: `46.2 mm (X) × 32.2 mm (Y) × 25.0 mm (Z)` (`76` triangular faces)

| Isometric Plate Preview | Top-Down Silhouette |
| :---: | :---: |
| ![Isometric preview of rotatedtriangle-taildog.3mf](images/rotatedtriangle-taildog-plate-preview.png) | ![Top-down view of rotatedtriangle-taildog.3mf](images/rotatedtriangle-taildog-top-view.png) |

---

## Files

```text
hardware/tail/
├── README.md
├── 3mf/
│   ├── puppypi_tail_black_triangle_connector.3mf      # (Latest) Bambu Studio 3MF — 5-part movable tail only (omits existing plug)
│   └── rotatedtriangle-taildog.3mf                    # (v1) Bambu Studio 3MF — fixed lightning-bolt tail
├── stl/
│   ├── puppypi_tail_triangle_connector.stl            # Combined 5-part movable tail STL
│   ├── puppypi_tail_mount_triangle_socket.stl         # Standalone redesigned Part 0 (Mount) STL
│   └── spare_existing_triangle_plug_reference.stl     # Optional spare reference ONLY — existing plug oriented flat on Z = 0 (not on primary 3MF plate)
└── images/
    ├── redesigned_tail_overview.png                   # Movable tail multi-angle print & installed 35° pose
    ├── triangle_orientation_comparison.png            # Side-by-side orientation check vs. old clip, backwards STL & v1
    ├── virtual_assembly_with_existing_plug.png        # Virtual assembly, Y = 0 cross-section & Z = +2.0 mm clearance slice
    ├── rotatedtriangle-taildog-plate-preview.png      # v1 extracted isometric plate preview (512×512)
    └── rotatedtriangle-taildog-top-view.png           # v1 extracted top-down build-plate view (512×512)
```

---

## Print Settings

The settings below were extracted from the Bambu Studio project metadata (`Metadata/project_settings.config`) inside each `.3mf` file:

| Setting | Movable Tail (`puppypi_tail_black_triangle_connector.3mf`) | Fixed Tail (`rotatedtriangle-taildog.3mf`) |
| --- | --- | --- |
| **Slicer** | Bambu Studio `02.09.02.65` | Bambu Studio `02.09.02.65` |
| **Printer** | Bambu Lab A1 (`0.4 mm` nozzle) | Bambu Lab A1 (`0.4 mm` nozzle) |
| **Print Profile** | `0.20mm Standard @BBL A1` | `0.20mm Standard @BBL A1` |
| **Build Plate** | Textured PEI Plate (`65 °C`) | Textured PEI Plate (`65 °C`) |
| **Filament** | Bambu Lab PLA (`Bambu PLA Pure @BBL A1`, Black `#000000`) | Bambu Lab PLA (`Bambu PLA Pure @BBL A1`, Black `#000000`) |
| **Nozzle Temperature** | `220 °C` (initial & regular layers) | `220 °C` (initial & regular layers) |
| **Layer Height** | `0.20 mm` (initial layer `0.20 mm`) | `0.20 mm` (initial layer `0.20 mm`) |
| **Walls / Shells** | `3` wall loops · `5` top shell layers · `3` bottom shell layers | `2` wall loops · `5` top shell layers · `3` bottom shell layers |
| **Infill** | `15%` (`grid`) | `15%` (`grid`) |
| **Supports** | Disabled (`enable_support = 0`) | Disabled (`enable_support = 0`) |
| **Brim** | Disabled (`no_brim`) | Auto (`auto_brim`) |
| **Estimated Print Time** | *TBD — Andy to record after slicing/printing* | *TBD — Andy to record after slicing/printing* |
| **Actual Filament Used (g)** | *TBD — Andy to weigh/record* | *TBD — Andy to weigh/record* |
| **Fit / Tolerance Notes** | Designed for `0.200 mm` uniform clearance over existing plug (*Andy to confirm after test-fit*) | *TBD — Andy to update after test-fit on PuppyPi* |

---

## Mounting & Safety Notes

### Printing Safety
- **Ventilation**: Always print in a well-ventilated room (open a window or run an exhaust/HEPA + carbon air filter). Even PLA emits ultrafine particles and VOCs while melting.
- **Hot Surfaces**: Never touch the nozzle (`220 °C`) or heated bed (`65 °C`) during or immediately after a print; wait for the build plate to cool before removing the part.
- **Supervision & Post-Processing**: Use adult supervision when operating the printer or trimming any sharp edges with flush cutters or a deburring tool.

### Mounting on OpenPawPi (PuppyPi)
- **Attachment Method**: Insert Andy's existing printed triangular plug up through the rear PuppyPi deck hole (apex pointing forward toward the head, flat `8 mm` base facing rearward), then slide the tail's chamfered triangular socket down onto the protruding `7.0 mm` peg.
- **Hinge Check**: Gently flex all 4 print-in-place joints of the movable tail after cooling to verify smooth, free articulation before mounting.
- **Clearance & Weight Check**: Confirm the tail does not block rear cooling vents, power switches, battery leads, or leg servo travel before powering on the robot.
- **Balance & IMU**: Verify the tail's mass does not throw off PuppyPi's center of gravity or trigger false IMU fall-guard events during walking and sitting motions.
- **Edge Check**: Lightly sand or deburr any sharp printed corners before handling around kids and pets.
