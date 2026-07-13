# Third-party software

Organelle Trace Core does not bundle Fiji, TrackMate, ilastik, Bio-Formats, or
Cellpose. Users install optional backends separately.

| Software | Role | License/citation |
| --- | --- | --- |
| Cellpose | Optional cell segmentation backend | BSD-3-Clause; Stringer et al., 2021, DOI: 10.1038/s41592-020-01018-x |
| TrackMate | Optional external tracking/review workflow | GPL-3.0; Tinevez et al., 2017, DOI: 10.1016/j.ymeth.2016.09.016 |
| Fiji | Optional external conversion/review workflow | GPL bundle with component-specific exceptions |
| Bio-Formats | Optional external metadata adapter | GPL-2.0-or-later |
| ilastik | Optional probability-map producer | GPL-2.0-or-later with documented plugin exceptions |

Before redistributing a bundled application, re-check the exact versions and
licenses of every included component and model weight.

