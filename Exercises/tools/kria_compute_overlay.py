#!/usr/bin/env python3
"""Compute-only overlay for a Vortex Kria image (Assignment 13).

The Kria build (Vortex 8554c4889) links the AFU to the DisplayPort subsystem in
its device-tree overlay (`bin/vortex_afu.dtsi`). That link needs a change to the
board's boot device tree. For compute, drop it: the AFU node's
`xlnx,disp-bridge` and `port` properties and the `&dpsub_live_in` fragment.
The overlay then applies to the stock Kria Ubuntu device tree, and
vortex-kria.ko binds the GPU without the display (docs/kria_setup.md, section 4,
"Without a reboot").

    python3 kria_compute_overlay.py <image>/bin/vortex_afu.dtsi vortex_afu.dtsi
    dtc -@ -I dts -O dtb -o vortex_afu.dtbo vortex_afu.dtsi
"""
import re
import sys

if len(sys.argv) != 3:
    sys.exit(__doc__)
text = open(sys.argv[1]).read()
edits = (
    r"\n\t\txlnx,disp-bridge = <&zynqmp_dpsub>;\n",
    r"\n\t\tport \{\n\t\t\tvortex_crtc_out: endpoint \{\n"
    r"\t\t\t\tremote-endpoint = <&dpsub_live_in>;\n\t\t\t\};\n\t\t\};\n",
    r"\n&dpsub_live_in \{\n\tremote-endpoint = <&vortex_crtc_out>;\n\};\n",
)
for pattern in edits:
    text, n = re.subn(pattern, "\n", text)
    if n != 1:
        sys.exit(f"{sys.argv[1]}: expected one match of {pattern!r}, found {n}")
if "vortex_crtc_out" in text:
    sys.exit(f"{sys.argv[1]}: the display link is still referenced")
open(sys.argv[2], "w").write(text)
print(f"{sys.argv[2]}: compute-only overlay written")
