# VDI-CAR-HQC: Visual Dynamics Quantification for Product Form Design

A Python toolkit that quantifies "visual dynamics" in product form directly from SVG line-art, and supports component-level diagnosis to guide form redesign. The framework is described in the manuscript:

> *VDI–CAR–HQC: A Visual Dynamics Quantification Framework for Product Form Diagnosis — With Cross-Category Validation, SD Perceptual Experiment, and Application to Heavy Vibratory Screening Equipment*

## Overview

Visual dynamics is the sense of motion and directional tension conveyed by a static product form. This toolkit computes three complementary geometric indicators from a simplified side-elevation line-art (SVG), requiring no specialised hardware and no training data:

| Indicator | Meaning | Range |
|-----------|---------|-------|
| **VDI** | Visual Dynamics Intensity — the share of slant (non-horizontal/vertical) straight lines | [0, 1] |
| **CAR** | Curvature Arc Ratio — arc-length-weighted bending of curved contours | [1, ∞) |
| **HQC** | Quadratic Curvature Entropy — orderliness of curvature variation (Ujiie et al. 2012) | [0, 1] |

Two scripts are provided:

- `calc_vdi.py` — **diagnostic**: outputs whole-product VDI / CAR / HQC.
- `calc_vdm.py` — **methodological**: decomposes VDI by component, maps design constraints, and predicts where and how much each component can be improved.

## Requirements

- Python 3.8+
- `numpy`
- `svgpathtools`

## Installation

```bash
pip install -r requirements.txt
```

## Quick start

### Diagnostic mode (`calc_vdi.py`)

```bash
# single file
python calc_vdi.py your_line_art.svg

# detailed output (segment counts, angle range, slant count)
python calc_vdi.py your_line_art.svg -v

# batch over all SVG files
python calc_vdi.py *.svg
```

### Methodology mode (`calc_vdm.py`)

The methodology script reads SVG groups (`<g id="...">`) that label each morphological component, then reports component-level VDI contribution and prioritised redesign suggestions.

```bash
python calc_vdm.py your_grouped_line_art.svg -c config/dvse_z.json
```

Example output:

```
Product: DVSE-Z (Z-type distribution vibratory screening equipment)
Whole product  VDI=0.1239  CAR=1.0000  HQC=0.0000

Component decomposition (by SVG <g> groups):
Component    Label     Straight    Slant  CompVDI  VDI_contrib     Constraint
------------------------------------------------------------------------------
leg          Leg          200.0      0.0    0.000        0.000 semi-flex(8°-15°)
side_panel   Side panel   140.0      0.0    0.000        0.000   free(5°-12°)
dust_cover   Dust cover    70.0      0.0    0.000        0.000    free(3°-8°)
discharge    Discharge    100.0      0.0    0.000        0.000  rigid (fixed)

Predicted improvements (modifiable components, upper-bound estimate):
Component    Label     Angle  Modifiable   VDI_gain
----------------------------------------------------------
leg          Leg        11.5       200.0     +0.344
side_panel   Side panel  8.5       140.0     +0.241
dust_cover   Dust cover  5.5        70.0     +0.120

Recommended modifications (ranked by VDI gain):
  1. Leg re-angle to 12° (200.0px modifiable) → VDI +0.344 → new VDI ≈ 0.467
  2. Side panel re-angle to 8° (140.0px modifiable) → VDI +0.241 → new VDI ≈ 0.364
  3. Dust cover re-angle to 6° (70.0px modifiable) → VDI +0.120 → new VDI ≈ 0.244
```

## Component grouping convention

For `calc_vdm.py` to decompose VDI by component, the SVG line-art must group each morphological component under a named `<g>` tag:

```xml
<g id="leg">
  <line x1="50" y1="50" x2="50" y2="150"/>
</g>
<g id="side_panel">
  <path d="..."/>
</g>
```

In Adobe Illustrator, this means putting each component's paths on a layer (or in a group) named with the component id. The constraint configuration (`config/*.json`) maps each id to a constraint level:

| Constraint | Meaning |
|------------|---------|
| `rigid` | functional interface, cannot be modified |
| `free` | purely aesthetic, modifiable across `slant_min`–`slant_max` |
| `semi_flexible` | modifiable under engineering limits |
| `exhausted` | already has sufficient slant lines |

## Repository structure

```
.
├── calc_vdi.py            # diagnostic script (whole-product VDI/CAR/HQC)
├── calc_vdm.py            # methodology script (component decomposition + redesign suggestions)
├── requirements.txt       # dependencies
├── config/
│   └── dvse_z.json        # example constraint config (Z-type screening equipment)
└── README.md
```

## Citation

If you use this toolkit, please cite the associated manuscript. A DOI will be added once the paper is published.

## License

MIT
