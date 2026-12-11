# Assignment 13: Neural Texture on the AMD Kria KV260

> Targets Vortex `master` at commit [`8554c4889`](https://github.com/vortexgpgpu/vortex/commit/8554c4889),
> the same commit as Assignment 12. Requires your finished Assignment 12 (Steps 3–7).

## Background

Assignment 12 decoded a neural Mona Lisa on the tensor core and rendered it through the texture
unit, on SimX. This assignment runs **the same code on hardware**: an AMD Kria KV260 board, with
the Vortex GPU in its FPGA.

**The board.** The KV260 Vision AI Starter Kit (about $249) is a complete Linux computer with an
FPGA. Its quad-core Arm Cortex-A53 runs Ubuntu 24.04, so you work on it over `ssh` as on any
Linux machine. The FPGA (an AMD Zynq UltraScale+ K26) holds the GPU. The CPU and the GPU share the
board's 4 GB of DDR4, as in a phone or laptop GPU: the weights and the decoded image never cross
a bus. `xmutil loadapp` swaps the GPU image in seconds, without a reboot.

**The image.** The FPGA image is **`tx8`**: exactly the GPU you simulated in Assignment 12 (one
core, 4 warps of 8 threads, the tensor core, the texture unit without its compressed formats,
4 FPU lanes, one SFU lane), routed at a 200 MHz kernel clock. It uses 83.2 % of the K26's LUTs.

![The tx8 image in Vivado's Device view, each Vortex unit highlighted](expected/a13/tx8_device_view.png)

*The routed `tx8` image in Vivado's Device view, with each Vortex unit's cells highlighted. The
black areas are hard blocks (I/O, DDR, clocking, video codec, transceivers) and idle DSP and
block-RAM columns: 14,595 of the 14,640 logic slices hold cells.*

**What changes and what doesn't.** The kernel binary (`kernel.vxbin`, RISC-V) is the one you
built for SimX. The host program runs on the Arm cores, so you cross-compile it for AArch64.
The runtime talks to the GPU through the `vortex-kria` kernel driver instead of a simulator.
Because SimX models the same RTL, **the images and the instruction counts must be identical**
on the board and on SimX. The cycle counts are not: SimX models the memory system, not the
board's DDR controller and interconnect. How far they differ, and why, is the subject of this
assignment.

**Kernel time on the FPGA.** The test reads the core's cycle counter (`VX_CSR_MCYCLE`) before and
after each kernel, as in Assignment 12. On the board the counter runs at the 200 MHz kernel
clock and advances only while the core is busy, so `cycles / 200 MHz` is the kernel's execution
time on the FPGA, without the host or the driver. The runtime at this commit still reports the
default 400 MHz device clock on the Kria, so the `ms at 400 MHz` it prints is half the real
time: **convert the cycles yourself** (ms = cycles / 200,000).

## Setup

You need:

- **A workstation** (x86_64 Linux) with your Assignment 12 tree: Vortex at `8554c4889`, the
  `a12_neural_tex` patch applied, your solution, `CONFIGS` set to the KV260 configuration.
- **A KV260** with the Kria Ubuntu 24.04 SD-card image, on your network, and its 12 V supply.
- **The `tx8` image.** Your instructor may hand it out; otherwise build it (Step 0).

[Vortex on the AMD Kria KV260](https://github.com/vortexgpgpu/vortex/blob/8554c4889/docs/kria_setup.md)
is the reference for every board step below; this assignment gives the commands for `tx8`.

### Step 0 (optional): Build the `tx8` image

Building the image needs Vivado 2025.2 with the Kria K26 device and the KV260 board files. The
K26 is in Vivado's free Standard edition. The build peaks at about 7 GB of RAM and takes about
40 minutes. From `build32`, with the Assignment 12 `CONFIGS`:

```bash
source /opt/xilinx/2025.2/settings64.sh
make -C hw/syn/xilinx/kria PLATFORM=kv260 TARGET=hw PREFIX=tx8 \
  IMPL_STRATEGY=Performance_ExplorePostRoutePhysOpt CONFIGS="$CONFIGS"
```

It generates the vendor floating-point cores, builds the Zynq block design around the Vortex
GPU, then synthesizes, places, routes and packages the image into
`hw/syn/xilinx/kria/tx8_kv260_hw/bin/`. Timing must be met at 200 MHz; the build stops if it
is not. The image is the three files `vortex_afu.bit.bin`, `vortex_afu.dtsi` (the
device-tree overlay source) and `shell.json`. The per-unit area is in
`utilization_hier_routed.rpt` in the same directory (Question 4).

### Step 1: Prepare the board (once)

Follow §4 of the Kria guide, the path **"Without a reboot"**: it needs no change to the board's
boot configuration. In short:

1. Build `arm_smmu.ko` (`sw/driver/kria/arm-smmu/build.sh`): the Kria Ubuntu kernel lacks the
   SMMUv2 driver the GPU's DMA goes through. Install the board kernel's headers
   (`linux-headers-$(uname -r)`); Step 3 builds `vortex-kria.ko` on the board.
2. After every boot, enable the SMMU with the run-time overlay `sw/driver/kria/smmu_on.dtso` and
   load `arm_smmu.ko`, before loading the image.
3. Let your user open the device: a udev rule
   (`KERNEL=="vortex-kria*", MODE="0660", GROUP="video"`), or `sudo chmod 666 /dev/vortex-kria0`
   after each `insmod`.

### Step 2: Cross-build the host programs

The host programs and the runtime run on the A53s. `ci/kria_sysroot.py` assembles an Ubuntu
24.04 arm64 sysroot (no root needed) and writes the cross-compiler settings. From `build32`, with
`CONFIGS` still set to the KV260 configuration:

```bash
python3 ../ci/kria_sysroot.py $HOME/tools/kria-cross
source $HOME/tools/kria-cross/env.sh
make -s -C sw/kernel
make -C sw/runtime/stub HOST_ARCH=aarch64 CXX="$CXX"
make -C sw/runtime/kria HOST_ARCH=aarch64 TARGET=hw CXX="$CXX"
mkdir -p a13/lib a13/app
cp sw/runtime/aarch64/*.so* a13/lib/
cp hw/syn/xilinx/kria/tx8_kv260_hw/bin/{vortex_afu.bit.bin,shell.json} a13/app/
cp -r ../sw/driver/kria a13/driver
python3 $TUTORIAL/Exercises/tools/kria_compute_overlay.py \
  hw/syn/xilinx/kria/tx8_kv260_hw/bin/vortex_afu.dtsi a13/app/vortex_afu.dtsi
```

The last command prepares the image's device-tree overlay. At this commit the overlay links the
GPU to the board's DisplayPort output, which needs a boot-tree change.
[`tools/kria_compute_overlay.py`](tools/kria_compute_overlay.py) removes that link: this
assignment does not use the display.

Each variant of the test is a host program plus its `kernel.vxbin`. Build every variant of
Assignment 12 into its own directory:

```bash
xbuild() { # xbuild <dir> [VAR=value ...]
  make -C tests/regression/neural_tex clean HOST_ARCH=aarch64 > /dev/null
  env "${@:2}" CXXFLAGS=-ffp-contract=off \
    make -C tests/regression/neural_tex HOST_ARCH=aarch64 CXX="$CXX" || return 1
  mkdir -p a13/$1 && cp tests/regression/neural_tex/{neural_tex-aarch64,kernel.vxbin} a13/$1/
}
xbuild scalar_h16 SCALAR=1
xbuild tcu_h16
xbuild tex_h16    TEX=1
xbuild scalar_h32 SCALAR=1 WEIGHTS=neural_tex_weights_h32.h
xbuild tcu_h32    WEIGHTS=neural_tex_weights_h32.h
xbuild tex_h32    TEX=1 WEIGHTS=neural_tex_weights_h32.h
xbuild fp16_h16   CONFIGS="$CONFIGS -DNEURAL_TEX_FP16"
```

`-ffp-contract=off` matters. The host checks the device against a CPU model of the same network.
On x86-64, GCC has no fused multiply-add by default, so the SimX build's CPU model rounds every
multiply and add. On AArch64, GCC fuses `a * b + c` into one `fmadd` unless told not to, and the
model's results could move by a rounding step. The flag keeps the board's CPU model identical to
the one you checked on SimX.

Copy `a13/` to the board, e.g. `scp -r a13 ubuntu@kv260:`.

### Step 3: Load the image

On the board:

```bash
cd ~/a13
(cd driver && make)                                   # once: builds vortex-kria.ko
dtc -@ -q -I dts -O dtb -o app/vortex_afu.dtbo app/vortex_afu.dtsi
sudo mkdir -p /lib/firmware/xilinx/vortex_tx8
sudo cp app/vortex_afu.bit.bin app/vortex_afu.dtbo app/shell.json /lib/firmware/xilinx/vortex_tx8/
sudo xmutil unloadapp
sudo xmutil loadapp vortex_tx8
sudo insmod driver/vortex-kria.ko                     # creates /dev/vortex-kria0
```

`xmutil loadapp` programs the FPGA and applies the overlay; the driver then binds the GPU behind
the SMMU. If `/dev/vortex-kria0` is missing, see the guide's troubleshooting table.

## Part A: Assignment 12 on the board

Run each variant from its directory (it reads `kernel.vxbin` from the current directory and
writes its images there):

```bash
run() { # run <dir> <args...>
  (cd ~/a13/$1 && LD_LIBRARY_PATH=~/a13/lib VORTEX_DRIVER=kria ./neural_tex-aarch64 "${@:2}")
}
```

### Step 4: The decoder

```bash
run scalar_h16 -w 64 -h 64
run tcu_h16    -w 64 -h 64
run scalar_h32 -w 64 -h 64
run tcu_h32    -w 64 -h 64
run fp16_h16   -w 64 -h 64      # optional, as in Assignment 12 Step 8
```

Each run must print `device vs CPU: max |diff| = 0/255`, the PSNR of Assignment 12 and
`PASSED!`. Record the `PERF: instrs=…, cycles=…` line and the `kernel decode` cycles.

### Step 5: The texture-unit render

```bash
run tex_h16 -w 64 -h 64 -r 256
run tex_h32 -w 64 -h 64 -r 256
```

Each must print `render vs TEX model: 0 of 65536 pixels differ` and `PASSED!`, with a
`kernel decode` and a `kernel render` line.

### Step 6: Compare with SimX

For every run of Steps 4 and 5, put the board's numbers next to your Assignment 12 SimX runs:

1. **Images.** Copy `neural_tex_out.ppm` (and `neural_tex_render.ppm`) back and compare them
   byte for byte with the SimX outputs (`cmp`). They must be identical.
2. **Instructions.** The `instrs=` count must be identical.
3. **Cycles.** Compute `board / SimX − 1` for each kernel, and the tensor core's speedup over
   scalar at H = 16 and H = 32 on both.

## Part B: Decode small or decode everything? (on the board)

Assignment 12's Question 6 asked whether to decode at 64×64 and magnify with the texture unit,
or decode every output pixel on the tensor core. Measure it on the board, at H = 16:

```bash
for r in 64 128 256 512 1024; do run tex_h16 -w 64 -h 64 -r $r; done   # decode 64², render r²
for n in 128 256; do run tcu_h16 -w $n -h $n; done                     # decode n² directly
```

All must pass. The direct decode at 128² and 256² may differ from the CPU model by 1/255
(the threshold is 3). For each size, record the render kernel's cycles, its FPGA time and
cycles per output pixel, and the direct decode's. Plot both costs against the output size.

## Expected results

All numbers below are from a KV260 with the `tx8` image built at Vortex `8554c4889`, running the
reference solution. FPGA kernel time = cycles / 200 MHz.

**Part A.** All runs passed. Every image was byte-identical to SimX's, and every instruction count
was identical.

| Run | H | Instructions (board = SimX) | KV260 cycles | FPGA kernel time | SimX cycles | Board vs SimX |
|---|---|---:|---:|---:|---:|---:|
| Scalar fp32 decode | 16 | 974,455 | 3,437,385 | 17.2 ms | 2,905,051 | +18.3 % |
| TCU bf16 decode | 16 | 878,168 | 2,820,392 | 14.1 ms | 2,642,005 | +6.8 % |
| TCU decode, `TEX=1` build | 16 | 1,238,632 (both kernels) | 2,818,758 | 14.1 ms | 2,683,927 | +5.0 % |
| TEX render 256² | 16 | | 1,742,365 | 8.7 ms | 1,868,768 | −6.8 % |
| Scalar fp32 decode | 32 | 2,465,508 | 8,430,618 | 42.2 ms | 7,023,483 | +20.0 % |
| TCU bf16 decode | 32 | 1,568,833 | 4,622,242 | 23.1 ms | 4,455,746 | +3.7 % |
| TCU decode, `TEX=1` build | 32 | 1,929,297 (both kernels) | 4,642,967 | 23.2 ms | 4,457,574 | +4.2 % |
| TEX render 256² | 32 | | 1,755,848 | 8.8 ms | 1,868,799 | −6.0 % |
| TCU fp16 decode | 16 | 1,814,859 | 5,976,335 | 29.9 ms | 5,795,971 | +3.1 % |

PSNR is 27.91 dB at H = 16 (27.92 dB fp16) and 29.37 dB at H = 32 (29.38 dB scalar), on both.
On the board the tensor core decodes 1.22× faster than scalar at H = 16 and 1.82× at H = 32;
SimX predicts 1.10× and 1.58×.

**Part B.** All runs passed.

| N | TEX render N² cycles | FPGA time | cycles per pixel | 64² decode + render | TCU decode directly at N² | FPGA time | cycles per pixel |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 124,138 | 0.6 ms | 30.3 | 15.0 ms | 2,820,392 | 14.1 ms | 689 |
| 128 | 435,693 | 2.2 ms | 26.6 | 16.4 ms | 11,407,012 | 57.0 ms | 696 |
| 256 | 1,742,365 | 8.7 ms | 26.6 | 22.8 ms | 45,302,434 | 226.5 ms | 691 |
| 512 | 6,902,015 | 34.5 ms | 26.3 | 48.7 ms | | | |
| 1024 | 27,631,156 | 138.2 ms | 26.4 | 152.4 ms | | | |

![FPGA kernel time to produce an N×N image on the KV260: the direct tensor-core decode against a 64×64 decode plus a texture-unit render](expected/a13/sweep.png)

![The board's output: the original 64×64, the tensor-core decode, and its texture-unit render at 128² to 1024²](expected/a13/board_results.png)

The texture unit costs about 26.5 cycles per output pixel, the tensor-core decode about 690. At
256², decoding at 64² and magnifying takes 22.8 ms against 226.5 ms for decoding all 65,536
pixels: 9.9× less.

## Going further

- **A compute-only image.** At this commit the Kria image always contains the display engine,
  which this assignment does not use (2,766 LUTs and 7.5 block RAMs of `tx8`). From Vortex
  commit [`350de0203`](https://github.com/vortexgpgpu/vortex/commit/350de0203) on, the display is
  optional and off by default, and the generated overlay needs no `kria_compute_overlay.py`.
  Rebuild `tx8` there and compare the routed area and timing.
- **Spend the area.** `tx8` fills 83 % of the LUTs. Which unit would you shrink or remove to fit
  a second core, and what would it cost Part A and Part B?

## Questions

Assignment 12's questions still apply. This assignment adds four:

1. The images and the instruction counts match SimX exactly, but the cycles do not. Which parts of
   the machine does SimX model differently from the board? Use the per-run differences: why does
   the scalar decode lose the most on the board (+18 to +20 %), the tensor-core decode less
   (+4 to +7 %), while the texture-unit render runs 6 to 7 % *faster* than SimX predicts?
2. Does the tensor-core speedup over scalar hold on silicon? Explain why it is *larger* on the
   board (1.22× and 1.82×) than on SimX (1.10× and 1.58×).
3. Part B: the texture unit costs a constant ~26.5 cycles per output pixel and the decode ~690.
   When is "decode small, then magnify with the texture unit" the better design, and what does
   it cost in image quality? Compare the board's 256² direct decode with its 256² render.
4. Using `utilization_hier_routed.rpt` from Step 0 (or your instructor's copy): which Vortex
   units take the most LUTs on the K26? The texture unit adds about 7 % of the chip and renders 65,536 pixels in
   8.7 ms; what would the same render cost on the tensor core, and on the scalar cores?

---

*Image: Leonardo da Vinci, Mona Lisa (c. 1503–1519), public domain; reproduction from Wikimedia
Commons ("Mona Lisa, by Leonardo da Vinci, from C2RMF retouched.jpg").*
