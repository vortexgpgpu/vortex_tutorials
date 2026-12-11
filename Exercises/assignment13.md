# Assignment 13: Neural Texture on the AMD Kria KV260

> Targets Vortex `master` at commit [`5263e9770`](https://github.com/vortexgpgpu/vortex/commit/5263e9770).
> Requires your finished [Assignment 12](assignment12.md) (Steps 3–5 and 8; Step 7 is optional); its handout patch applies at this commit.

## 1. Summary

**Assignment 13 is Assignment 12, run on a $249 AMD Kria KV260 board, with the texture unit
added.** The tensor core decodes the neural Mona Lisa exactly as in Assignment 12. A second
kernel then renders it at 256×256 through Vortex's texture unit, which samples the decoded
64×64 image with bilinear filtering. Both units are in one FPGA image, **`w8t8`**: Assignment 12's
GPU (tensor core and texture unit, 8 threads per warp) with 8 warps instead of 4, routed at
200 MHz on the KV260. Three more images, without the tensor core, without the texture unit and
without both, measure what each unit buys on silicon.

What the board adds to Assignment 12:

- Your code runs on hardware: the decoded image and the rendered image must match SimX pixel
  for pixel, and the instruction counts must match.
- You see a second fixed-function unit next to the tensor core, used from a compute kernel
  through one instruction (`vx_tex`).
- You see where a cycle-level simulator and silicon differ: the cycles, mostly in the memory
  system (the board's DDR and interconnect).
- You measure each hardware extension the way an architect does: build the GPU with and without
  it, and compare area from Vivado with time on the board.

## 2. Background: a whole GPU lab for $249

<a href="https://www.amd.com/en/products/system-on-modules/kria/k26/kv260-vision-starter-kit.html"><img src="expected/a13/kv260.jpg" alt="The AMD Kria KV260: the K26 SOM under its fan sink, on the carrier card (links to the AMD product page)" width="260" align="right"></a>

The AMD Kria KV260 Vision AI Starter Kit (part SK-KV260-G, $249 MSRP; the 12 V supply is in the
$59 accessory pack) is a complete Linux computer with an FPGA: a quad-core Arm Cortex-A53 runs
Ubuntu 24.04, so you use `ssh`, `gcc` and Python as on a PC, with no host machine, PCIe slot or
JTAG cable. Its programmable logic has 117,120 LUTs, 234,240 flip-flops, 144 block RAMs, 64
UltraRAMs and 1,248 DSP slices, enough for a Vortex core with a tensor core and a texture unit at
200 MHz (§3). The CPU and the GPU share the same 4 GB of DDR4, as in a laptop or phone GPU, so the
weights and the decoded image never cross a bus, and `xmutil loadapp` swaps the GPU image in
seconds without a reboot. The part is in Vivado's free Standard tier, so you can rebuild an image
yourself ([UG973](https://docs.amd.com/r/2025.2-English/ug973-vivado-release-notes-install-license/Supported-Devices)).
The kit is sold by AMD and by distributors such as
[DigiKey](https://www.digikey.com/en/products/detail/amd/SK-KV260-G/13985269) and
[Avnet](https://www.avnet.com/shop/us/products/xilinx/sk-kv260-g-3074457345645974711), with lead
times from in stock to several months, so a course should order a semester ahead. It is already
used for teaching, for example in TUM's computer-engineering lab
([TUM](https://www.bgd.ed.tum.de/blog/2023/07/12/a-new-vision-kit-for-our-lab.html)) and AMD's
university HLS course ([XUP](https://xilinx.github.io/xup_high_level_synthesis_design_flow/pbl.html)),
and in research, where most recent KV260 papers are edge-LLM accelerators built on matrix
multiplication, the operation of Assignment 12's layers; one decodes LLaMA2-7B at about 5
tokens/s, limited by memory bandwidth ([DATE'25](https://doi.org/10.23919/DATE64628.2025.10993087)). *(Image: the K26 SOM under its fan sink, on the carrier card; © AMD, from the
[AMD product page](https://www.amd.com/en/products/system-on-modules/kria/k26/kv260-vision-starter-kit.html),
which a click on it opens.)*

<br clear="right">

![Assignment 13 on the KV260: the host program on the Arm cores, the w8t8 image in the programmable logic, the shared DDR4](expected/a13/a13_board.png)

## 3. Walkthrough: from a fresh workstation to the bitstream

The board image is **`w8t8`**: Assignment 12's GPU (one core, 8 threads per warp, the tensor
core and the texture unit) with **8 warps instead of 4**. Assignment 12's 4-warp GPU fills only 80 %
of the K26's LUTs; the extra warps use the rest to hide memory latency, and on the board they make
the decode 1.5–1.9× faster. This section builds it step by step, with the numbers of our own
build (Vortex `5263e9770`, Vivado 2025.2). If your instructor hands out the image, skip to §4.

**Why 8 warps.** We built four GPUs of the same family at 200 MHz and ran this assignment on each
one that met timing:

| Image | Cores × warps × threads | LUTs | Timing at 200 MHz | 64² decode + 256² render, H = 16 (board) |
|---|---|---:|---|---:|
| `tx8` (Assignment 12's GPU) | 1 × 4 × 8 | 94,055 (80.3 %) | met, WNS +0.058 ns | 22.8 ms |
| `c2t4` | 2 × 4 × 4 | 106,227 (90.7 %) | met, WNS +0.009 ns | 19.8 ms |
| **`w8t8`** | **1 × 8 × 8** | **99,197 (84.7 %)** | **met, WNS +0.061 ns** | **16.7 ms** |
| `w16t8` | 1 × 16 × 8 | 108,744 (92.9 %, placed) | missed, WNS −0.143 ns | — |

The three times are from one board session. `w8t8` is the fastest image that closes timing with margin. Two cores of 4 threads (`c2t4`) execute
twice the instructions for the same pixels, and 16 warps (`w16t8`) fill 99.96 % of the logic
slices and miss timing in the data cache.

**3.1 the workstation.** An x86_64 Linux machine (the build peaks at 6.7 GB of RAM, so
16 GB is enough) with Vivado 2025.2, the Kria K26 device and the KV260 board files
(`xilinx.com:kv260_som:part0:1.4`), and `bootgen`, `sdtgen` and `lopper` from the same install.
The K26 is in Vivado's free Standard tier.

**3.2 Vortex and its toolchain.** Use your Assignment 12 tree, at this commit:

```bash
git clone --recursive https://github.com/vortexgpgpu/vortex.git && cd vortex
git checkout 5263e9770 && git submodule update --init --recursive
export VORTEX_HOME=$PWD
git apply $TUTORIAL/Exercises/patches/a12_neural_tex.patch    # then your Assignment 12 solution
mkdir build32 && cd build32
../configure --xlen=32 --tooldir=$HOME/tools
./ci/toolchain_install.sh --all
source /opt/xilinx/2025.2/settings64.sh
```

**3.3 choose the GPU.** The configuration is a list of `CONFIGS` flags, the same as in
Assignment 12:

| Flag | Why |
|---|---|
| `-DVX_CFG_NUM_THREADS=8` | Assignment 12's warp width; with 8 threads the TCU tile is 8×8×16 (M×N×K) |
| `-DVX_CFG_NUM_WARPS=8` | 8 warps instead of the default 4: more warps to switch to while one waits on memory |
| `-DVX_CFG_EXT_TCU_ENABLE` | the tensor core, for the MLP layers |
| `-DVX_CFG_EXT_TEX_ENABLE` | the texture unit, for the render pass |
| `-DVX_CFG_EXT_TEX_FMT_DISABLE` | drops the compressed and wide texture formats; this assignment needs only RGBA8 |
| `-DVX_CFG_NUM_FPU_LANES=4`, `-DVX_CFG_FDIV_PE_RATIO=4`, `-DVX_CFG_FSQRT_PE_RATIO=4` | half-width FPU, shared divide and square root: the scalar math is not the bottleneck |
| `-DVX_CFG_NUM_SFU_LANES=1` | one special-function lane; TEX requests go through it |

```bash
export BASE="-DVX_CFG_NUM_THREADS=8 -DVX_CFG_NUM_WARPS=8 -DVX_CFG_NUM_FPU_LANES=4 \
  -DVX_CFG_FDIV_PE_RATIO=4 -DVX_CFG_FSQRT_PE_RATIO=4 -DVX_CFG_NUM_SFU_LANES=1"
export EXT_TCU="-DVX_CFG_EXT_TCU_ENABLE"
export EXT_TEX="-DVX_CFG_EXT_TEX_ENABLE -DVX_CFG_EXT_TEX_FMT_DISABLE"
export CONFIGS="$BASE $EXT_TCU $EXT_TEX"
```

The display engine stays off (the default), as this assignment draws nothing on a monitor.

**3.4 build the image.**

```bash
make -C hw/syn/xilinx/kria PLATFORM=kv260 TARGET=hw PREFIX=w8t8 \
  IMPL_STRATEGY=Performance_ExplorePostRoutePhysOpt CONFIGS="$CONFIGS"
```

The make target runs the whole flow: it generates the vendor floating-point cores, builds the
Zynq block design around the Vortex AFU, then synthesizes, places, routes and writes the
bitstream. The kernel clock is 200 MHz from a Clocking Wizard (`KERNEL_FREQ`); a design that
misses timing stops the build.

| Phase | Elapsed |
|---|---|
| Synthesis | 6 min 42 s |
| Optimization | 17 s |
| Placement | 7 min 45 s |
| Physical optimization | 24 s |
| Routing | 21 min 55 s |
| Bitstream | 39 s |
| **Whole flow, including IP generation and packaging** | **45 min** (with a second image building on the same machine) |

**3.5 read the results.** Timing is met at 200 MHz (WNS +0.061 ns, WHS +0.009 ns). The reports are in
`hw/syn/xilinx/kria/w8t8_kv260_hw/bin/` (`utilization_routed.rpt`, `utilization_hier_routed.rpt`
per unit, `timing_summary_routed.rpt`).

| Resource | Used | Of the K26 |
|---|---:|---:|
| LUTs | 99,197 | 84.7 % |
| Flip-flops | 104,403 | 44.6 % |
| Block RAM (36 Kb) | 68.5 | 47.6 % |
| DSP | 93 | 7.5 % |
| Logic slices holding cells | 14,599 of 14,640 | 99.7 % |

Vivado shows where each Vortex unit landed: open the routed checkpoint, highlight each unit's
cells, and look at the Device view.

![The w8t8 image in Vivado's Device view, each Vortex unit highlighted](expected/a13/w8t8_device_view.png)

*Vivado 2025.2 Device view of the routed `w8t8` checkpoint. Each unit's placed cells are
highlighted with `highlight_objects`, and routing is hidden; the processing system, left of the
programmable logic, is cropped.*

The core pipeline takes 30.4 % of the placed cells, the caches and memory system 18.3 %, the
tensor core 9.9 %, the command processor 9.7 %, the FPU 8.8 % and the texture unit with its
cache 6.9 %; the remaining 16.1 % are the AFU memory adapters, the platform shell (PS interface,
interconnect, clocking) and the other cells outside those units.

The black areas are not free space. They are hard silicon with no logic slices (the I/O banks,
DDR PHY, clocking and video codec in the middle band, the GTH transceivers at the right edge) and
the idle DSP, block-RAM and UltraRAM columns between the logic columns.

The logic itself is full: 14,599 of the 14,640 slices (99.7 %) hold cells. The LUT count is
84.7 % because the placer spreads logic over every slice for routability, leaving some LUTs in
each slice empty.

Where the 99,197 LUTs go (`report_utilization -hierarchical` on the routed checkpoint):

| Unit | LUTs | Share of the design |
|---|---:|---:|
| Tensor core (with its dispatch) | 13,589 | 13.7 % |
| L1 data cache (2 banks + request crossbar) | 11,654 | 11.7 % |
| Command processor (with its DMA) | 9,559 | 9.6 % |
| Issue: dispatch buffers | 9,519 | 9.6 % |
| FPU (with dispatch and gather) | 8,060 | 8.1 % |
| Issue: operand collector, ibuffer, scoreboard | 7,980 | 8.0 % |
| Texture unit + texture cache | 6,797 | 6.9 % |
| AFU memory adapters (Vortex to the DDR ports) | 5,975 | 6.0 % |
| Load/store unit | 5,679 | 5.7 % |
| Shell: AXI interconnect, PS link, clocking | 4,861 | 4.9 % |
| Fetch, scheduler, commit, core glue | 3,903 | 3.9 % |
| Local memory | 2,934 | 3.0 % |
| Integer ALU and multiply/divide | 2,831 | 2.9 % |
| SFU (carries the TEX requests) | 2,414 | 2.4 % |
| L1 instruction cache | 1,905 | 1.9 % |
| Socket memory arbiter, cluster glue | 1,537 | 1.5 % |
| **Total** | **99,197** | **84.7 % of the chip** |

The second set of warps costs 5,142 LUTs over Assignment 12's 4-warp GPU, almost all of it per-warp
state: the scoreboard, instruction buffers and operand collector (+2,556), the warp scheduler and
core glue (+1,885), and the load/store unit (+563). The register file stays in the same 16 block RAMs, now twice as full.

Where the 68.5 block RAMs go (in 36 Kb blocks; a RAMB18 counts as ½):

| Memory | Block RAMs |
|---|---:|
| L1 data cache: data, dirty bytes, tags | 22 |
| Register file | 16 |
| L1 instruction cache | 10 |
| Texture cache | 9 |
| Command processor DMA buffer | 7.5 |
| Local memory | 4 |
| **Total** | **68.5 of 144** |

Every cache's data array is in block RAM. A cache's LUTs are its control: the bank pipelines, the
miss handling and, in the data cache, the 1,764-LUT crossbar that sends the banks' requests to
memory. The 8,560 LUTs used as RAM are small queues: the dispatch buffers (2,266), three of the four AXI
SmartConnects (2,214) and the data cache's queues and tag stores (1,564) are the largest.

**3.6 the Kria app.** The last step of the make target packages the image for the board's
`xmutil` in `w8t8_kv260_hw/bin/`:

| File | What |
|---|---|
| `vortex_afu.bit.bin` | the bitstream in the FPGA manager's format |
| `vortex_afu.dtsi`, `vortex_afu.dtbo` | the device-tree overlay: the GPU node (registers, interrupt, SMMU stream IDs, kernel clock) and the PL clocks |
| `shell.json` | the Kria app descriptor |
| `vortex_afu.xsa`, `vortex_afu.bit` | the hardware handoff and the raw bitstream |

`vortex_afu.bit.bin`, `vortex_afu.dtsi` and `shell.json` are what §4 copies to the board.

## 4. The assignment

**Setup (once per board).** The board steps follow
[Vortex on the AMD Kria KV260](https://github.com/vortexgpgpu/vortex/blob/5263e9770/docs/kria_setup.md),
§4–§6; none of them changes the board's boot configuration.

- Flash the Kria Ubuntu 24.04 image on the board's SD card.
- Enable the SMMU after each boot: the run-time overlay `sw/driver/kria/smmu_on.dtso` and
  `arm_smmu.ko` (`sw/driver/kria/arm-smmu/build.sh`), §4 "Without a reboot" of the guide.
- Cross-build the runtime and every variant of Assignment 12 on the workstation, and copy them,
  the `w8t8` app (§3) and the driver sources to the board:

```bash
python3 ../ci/kria_sysroot.py $HOME/tools/kria-cross
source $HOME/tools/kria-cross/env.sh
make -C sw/runtime/stub HOST_ARCH=aarch64 CXX="$CXX"
make -C sw/runtime/kria HOST_ARCH=aarch64 TARGET=hw CXX="$CXX"
mkdir -p a13/lib a13/app && cp sw/runtime/aarch64/*.so* a13/lib/
cp hw/syn/xilinx/kria/w8t8_kv260_hw/bin/{vortex_afu.bit.bin,vortex_afu.dtsi,shell.json} a13/app/
cp -r ../sw/driver/kria a13/driver
xbuild() { # xbuild <dir> [VAR=value ...]: one variant, host program + kernel.vxbin
  make -C tests/regression/neural_tex clean HOST_ARCH=aarch64 > /dev/null
  env "${@:2}" CXXFLAGS=-ffp-contract=off \
    make -C tests/regression/neural_tex HOST_ARCH=aarch64 CXX="$CXX" || return 1
  mkdir -p a13/$1 && cp tests/regression/neural_tex/{neural_tex-aarch64,kernel.vxbin} a13/$1/
}
H32=WEIGHTS=neural_tex_weights_h32.h
xbuild scalar_h16 CONFIGS="$BASE $EXT_TEX"         # no tensor core: the scalar decode
xbuild tcu_h16
xbuild tex_h16    RENDER=1
xbuild scalar_h32 CONFIGS="$BASE $EXT_TEX" $H32
xbuild tcu_h32    $H32
xbuild tex_h32    RENDER=1 $H32
xbuild fp16_h16   CONFIGS="$CONFIGS -DNEURAL_TEX_FP16"
for h in h16 h32; do w=; [ $h = h32 ] && w=$H32       # Step 9: the same kernels, one unit idle
  xbuild m_tcu_$h  RENDER=1 CONFIGS="$BASE $EXT_TCU" $w
  xbuild m_tex_$h  RENDER=1 CONFIGS="$BASE $EXT_TEX" $w
  xbuild m_none_$h RENDER=1 CONFIGS="$BASE" $w
done
scp -r a13 ubuntu@kv260:
```

  The runtime is built once, for the `w8t8` GPU; each variant's `CONFIGS` only chooses which
  paths its kernel and host program compile (Assignment 12, Setup).

  `-ffp-contract=off` keeps the host's CPU model of the network rounding as on the x86-64
  build you checked in Assignment 12: GCC on AArch64 otherwise fuses `a * b + c` into one
  `fmadd`.
- Load the image, on the board:

```bash
cd ~/a13
(cd driver && make)                                   # vortex-kria.ko, against the board's kernel headers
dtc -@ -q -I dts -O dtb -o app/vortex_afu.dtbo app/vortex_afu.dtsi
sudo mkdir -p /lib/firmware/xilinx/vortex_w8t8
sudo cp app/vortex_afu.bit.bin app/vortex_afu.dtbo app/shell.json /lib/firmware/xilinx/vortex_w8t8/
sudo xmutil unloadapp
sudo xmutil loadapp vortex_w8t8
sudo insmod driver/vortex-kria.ko && sudo chmod 666 /dev/vortex-kria0
run() { (cd ~/a13/$1 && LD_LIBRARY_PATH=~/a13/lib VORTEX_DRIVER=kria ./neural_tex-aarch64 "${@:2}"); }
```

**Every step is Assignment 12's, unchanged**; this assignment runs them on the board, and each
step also runs once on SimX to compare:

```bash
run scalar_h16 -w 64 -h 64      # Step 1 (the kernel leaves the tensor core idle)
run tcu_h16    -w 64 -h 64      # Steps 2-5, your layer_tcu
run scalar_h32 -w 64 -h 64      # Step 6
run tcu_h32    -w 64 -h 64
run fp16_h16   -w 64 -h 64      # Step 7 (optional)
```

**Step 8: render through the texture unit** (Assignment 12's Part B). Your binding of the
decode output to texture stage 0 and your `kernel_render` run on the board's texture unit, at
256×256. The test checks every pixel against the software model of the texture unit
(`gfx_sw::tex_sample_sw_layer`), which must match exactly.

```bash
run tex_h16 -w 64 -h 64 -r 256
run tex_h32 -w 64 -h 64 -r 256
```

**Step 9: the hardware-extension ablation** (Assignment 12's Part C, on silicon). Assignment 12
removed each unit from a simulated GPU. Here you remove it from the hardware: build three more
images, the `w8t8` GPU without the texture unit, without the tensor core and without both. Each
builds like the `w8t8` image (§3.4) and fits the K26 more easily:

```bash
ABLATION=("w8t8_tcu|$BASE $EXT_TCU" "w8t8_tex|$BASE $EXT_TEX" "w8t8_none|$BASE")
for a in "${ABLATION[@]}"; do
  make -C hw/syn/xilinx/kria PLATFORM=kv260 TARGET=hw PREFIX=${a%%|*} \
    IMPL_STRATEGY=Performance_ExplorePostRoutePhysOpt CONFIGS="${a#*|}"
done
```

Each image gets its own runtime and the decode + render variants built for it:

```bash
for a in "${ABLATION[@]}"; do n=${a%%|*}; export CONFIGS="${a#*|}"
  for r in stub kria; do make -C sw/runtime/$r clean HOST_ARCH=aarch64 TARGET=hw > /dev/null
    make -C sw/runtime/$r HOST_ARCH=aarch64 TARGET=hw CXX="$CXX"; done
  mkdir -p a13/$n/lib a13/$n/app && cp sw/runtime/aarch64/*.so* a13/$n/lib/
  cp hw/syn/xilinx/kria/${n}_kv260_hw/bin/{vortex_afu.bit.bin,vortex_afu.dtsi,shell.json} a13/$n/app/
  xbuild $n/h16 RENDER=1; xbuild $n/h32 RENDER=1 $H32
done
export CONFIGS="$BASE $EXT_TCU $EXT_TEX"   # back to w8t8 (its runtime is already in a13/lib)
scp -r a13 ubuntu@kv260:
```

On the board, swap the images with `xmutil` (seconds, no reboot) and run each one:

```bash
load() { # load <image>: <image> = w8t8 (app in ~/a13/app) or an ablation image (~/a13/<image>/app)
  local d=~/a13/app; [ $1 != w8t8 ] && d=~/a13/$1/app
  dtc -@ -q -I dts -O dtb -o $d/vortex_afu.dtbo $d/vortex_afu.dtsi
  sudo mkdir -p /lib/firmware/xilinx/vortex_$1 && sudo cp $d/{vortex_afu.bit.bin,vortex_afu.dtbo,shell.json} /lib/firmware/xilinx/vortex_$1/
  sudo rmmod vortex_kria; sudo xmutil unloadapp; sudo xmutil loadapp vortex_$1
  sudo insmod ~/a13/driver/vortex-kria.ko && sudo chmod 666 /dev/vortex-kria0
}
for n in w8t8_tcu w8t8_tex w8t8_none; do load $n
  for h in h16 h32; do (cd ~/a13/$n/$h && LD_LIBRARY_PATH=~/a13/$n/lib VORTEX_DRIVER=kria ./neural_tex-aarch64 -w 64 -h 64 -r 256); done
done
load w8t8
for h in h16 h32; do                       # the same kernels on w8t8, with the unit present but idle
  for v in tex_$h m_tcu_$h m_tex_$h m_none_$h; do run $v -w 64 -h 64 -r 256; done
done
```

Compare the ablation images with `w8t8`: area from each image's `utilization_routed.rpt`, time from
the board. Then compare each ablation image with the same kernel on `w8t8`, where the unit is
present but idle: that difference is what the unit costs by being on the chip. Answer Q11.

**Step 10 (this assignment only): board vs SimX, and resolution.** Run the render at
`-r 64, 128, 256, 512, 1024` and the decode directly at `-w/-h 64, 128, 256`, on the board and on
SimX; record each kernel's cycles and FPGA kernel time, and answer Q9 and Q10.

```bash
for r in 64 128 256 512 1024; do run tex_h16 -w 64 -h 64 -r $r; done
for n in 128 256; do run tcu_h16 -w $n -h $n; done
```

**Pass criteria:**

- Decode: `max |diff| = 0/255` against the CPU model (up to 1/255 for the direct decodes at 128²
  and 256²), and the same PSNR and instruction count as SimX.
- Render: `0 of 65536 pixels differ` against the texture-unit model.
- Each kernel's cycles and FPGA kernel time are reported, not checked.

### Results on the KV260

**What is measured.** Each kernel's FPGA execution time: the GPU core's cycle counter
(`VX_CSR_MCYCLE`), read before and after the kernel, at the image's 200 MHz kernel clock. The
counter only advances while the core is busy, so host and driver time are excluded. The test
prints, per kernel, `kernel decode 64x64: N cycles = T ms at 200 MHz`; the runtime reads the
clock from the image.

![Every evaluation point of this assignment in one figure: the decode paths and the TCU × TEX hardware ablation as decode + render time on the board, with SimX's prediction, and the magnification sweep](expected/a13/evaluation.png)

Every evaluation point of this assignment except Step 9's idle-unit runs. Left: each run's FPGA kernel time, the decode kernel in blue
and the render kernel in orange; the black tick is SimX's prediction (its cycles at 200 MHz). The
note is the speedup over scalar (Steps 1–7) or over the image with neither unit (the ablation, one
image per row). Right: Step 10's sweep, decoding 64×64 and magnifying with the texture unit
against decoding every output pixel on the tensor core. The tables below hold the same numbers.

**Board runs:** a KV260 with the `w8t8` image of §3 (Vortex `5263e9770`), the `vortex-kria`
driver and the runtime from the same commit, and the reference solution. All runs `PASSED`.
Every image the board produced is byte-identical to SimX's at the same commit, and every
instruction count is identical. The SimX cycles (SimX configured as `w8t8`; the scalar rows as
`w8t8` without the tensor core, Assignment 12's Step 1 machine) are listed next to the board's for
Q9. An idle tensor core does not change the scalar decode on the board (see the ablation below).

| Run | H | Instructions (board = SimX) | KV260 cycles | FPGA kernel time | SimX cycles | Board vs SimX |
|---|---|---:|---:|---:|---:|---:|
| Scalar fp32 decode | 16 | 974,471 | 1,809,409 | 9.0 ms | 1,579,132 | +14.6 % |
| TCU bf16 decode | 16 | 878,184 | 1,756,337 | 8.8 ms | 1,602,016 | +9.6 % |
| TCU decode, `RENDER=1` build | 16 | 1,238,664 (both kernels) | 1,717,333 | 8.6 ms | 1,610,592 | +6.6 % |
| TEX render 256² | 16 |  | 1,604,397 | 8.0 ms | 1,869,605 | −14.2 % |
| Scalar fp32 decode | 32 | 2,465,524 | 4,429,008 | 22.1 ms | 3,855,484 | +14.9 % |
| TCU bf16 decode | 32 | 1,568,845 | 3,021,867 | 15.1 ms | 2,863,712 | +5.5 % |
| TCU decode, `RENDER=1` build | 32 | 1,929,325 (both kernels) | 2,967,245 | 14.8 ms | 2,840,977 | +4.4 % |
| TEX render 256² | 32 |  | 1,607,808 | 8.0 ms | 1,869,618 | −14.0 % |
| TCU fp16 decode (Assignment 12 Step 7) | 16 | 1,814,875 | 3,432,743 | 17.2 ms | 3,307,117 | +3.8 % |

PSNR is 27.91 dB at H = 16 (27.92 dB fp16) and 29.37 dB at H = 32 (29.38 dB scalar), on both.
The decode matched the CPU model exactly (`0/255`) and the render matched the texture-unit model
on every pixel. The instruction counts are 12–32 higher than in Assignment 12: the kernels start
8 warps instead of 4.

On the board the tensor core decodes **1.03× faster than scalar at H = 16 and 1.47× at
H = 32** (SimX: 0.99× and 1.35×). With 8 warps the scalar decode hides much more of its memory
latency than with 4, so the tensor core's lead shrinks: on the 4-warp `tx8` image the board
measured 1.20× and 1.83× (Assignment 12's SimX: 1.10× and 1.58×). The board loses cycles against SimX in the decodes (+4 to +15 %, most in the
scalar path) and gains them in the TEX render, which runs 14 % faster than SimX models. Those are
Q9's raw data.

### Resolution sweep (on the board)

Step 10 renders at five sizes from one 64² decode, and decodes directly on the tensor core at
three. All passed. At 128² and 256² the direct decode differs from the CPU model by up to 1/255,
within the threshold.

| N | TEX render N² cycles | FPGA time | cycles per pixel | 64² decode + render | TCU decode directly at N² | FPGA time | cycles per pixel |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 104,367 | 0.5 ms | 25.5 | 9.2 ms | 1,756,337 | 8.8 ms | 429 |
| 128 | 411,007 | 2.1 ms | 25.1 | 10.7 ms | 6,888,735 | 34.4 ms | 420 |
| 256 | 1,604,397 | 8.0 ms | 24.5 | 16.6 ms | 27,492,156 | 137.5 ms | 419 |
| 512 | 6,385,761 | 31.9 ms | 24.4 | 40.6 ms | | | |
| 1024 | 25,486,664 | 127.4 ms | 24.3 | 136.2 ms | | | |

![The board's output: the original, the 64×64 TCU decode, and its texture-unit render at 128² to 1024²](expected/a13/board_results.png)

The texture unit costs about 24.5 cycles per output pixel; the tensor-core decode about 420.
At 256², decoding at 64² and magnifying takes 16.6 ms against 137.5 ms for decoding all 65,536
pixels: **8.3× less**. The price is detail: a direct decode at 256² resolves detail the 64²
texture doesn't have (and the network's diagonal artifacts with it), while the magnified texture
above is smoother and softer. That is Q10.

### Hardware ablation (on the board)

Step 9: four images, the `w8t8` GPU with and without each unit, all routed at 200 MHz. Each runs a
64×64 decode, then a 256×256 render. All runs `PASSED`; every image is byte-identical to SimX's
(SimX configured as each image), and so is every instruction count.

FPGA time per frame (both kernels), and the speedup over the image with neither unit:

| H = 16 | TEX on | TEX off |
|---|---:|---:|
| **TCU on** | 16.6 ms (2.30×) | 35.9 ms (1.06×) |
| **TCU off** | 17.0 ms (2.24×) | 38.1 ms (1.00×) |

| H = 32 | TEX on | TEX off |
|---|---:|---:|
| **TCU on** | 22.9 ms (2.24×) | 41.9 ms (1.22×) |
| **TCU off** | 30.1 ms (1.70×) | 51.3 ms (1.00×) |

| Image | TCU | TEX | Decode H=16 | Render 256², H=16 | Decode H=32 | Render 256², H=32 |
|---|---|---|---:|---:|---:|---:|
| `w8t8` | on | on | 1,717,333 | 1,604,397 | 2,967,245 | 1,607,808 |
| `w8t8_tcu` | on | off | 1,363,081 | 5,823,042 | 2,552,035 | 5,821,411 |
| `w8t8_tex` | off | on | 1,809,785 | 1,597,833 | 4,427,703 | 1,599,131 |
| `w8t8_none` | off | off | 1,808,987 | 5,820,321 | 4,428,355 | 5,827,844 |

What each unit costs, from each image's routed `utilization_routed.rpt` (the whole image, shell
included):

| Image | TCU | TEX | LUTs | Block RAM | DSP | WNS at 200 MHz |
|---|---|---|---:|---:|---:|---:|
| `w8t8` | on | on | 99,197 (84.7 %) | 68.5 | 93 | +0.061 ns |
| `w8t8_tcu` | on | off | 91,132 (77.8 %) | 59.5 | 72 | +0.033 ns |
| `w8t8_tex` | off | on | 84,594 (72.2 %) | 68.5 | 61 | +0.094 ns |
| `w8t8_none` | off | off | 76,481 (65.3 %) | 59.5 | 40 | +0.074 ns |

The tensor core costs about 14,600 LUTs and 32 DSPs; the texture unit about 8,100 LUTs, 21 DSPs
and 9 block RAMs (its cache). Together they add 30 % to the image.

The texture unit renders 3.6× faster than the software sampler on the cores, at either H. The
tensor core's gain depends on the other unit. Without the texture unit, it decodes 1.33× faster
than scalar at H = 16 and 1.74× at H = 32. With the texture unit on the chip, only 1.05× and 1.49×:
the full kernel's tensor-core decode takes 1,717,333 cycles on `w8t8`, against 1,363,081 on
`w8t8_tcu` (a different binary, with the software render). To rule out the binary, compare the
same kernel binary on both chips: Step 9's `m_tcu_h16` (tensor-core decode,
software render) decodes in 1,748,374 cycles on `w8t8`, where the texture unit sits idle, and in
1,363,081 on `w8t8_tcu`: **1.28× slower only because the texture unit is on the chip** (1.17× at
H = 32: 2,990,193 vs 2,552,035). Removing the tensor core, by
contrast, costs nothing elsewhere: the scalar decode and the TEX render take the same cycles on
`w8t8_tex` as on `w8t8` (1,809,785 vs 1,808,845 and 1,597,833 vs 1,598,676). That is Q11.

### Questions

Assignment 12's questions 1–5, 7 and 8 apply, answered with this board's numbers; its Question 6 is Q10 here, measured on
the board. This assignment adds three:

- **Q9.** Pixels and instructions match SimX, but cycles don't. Which parts of the machine does
  SimX model differently from the board? Does the tensor-core speedup over scalar hold on
  silicon?
- **Q10.** The render produces 16× more pixels than the decode, for less time. Estimate the cost
  of decoding the 256×256 image directly on the tensor core. When is "decode small, then magnify
  with the texture unit" the better design, and what does it cost in image quality?
- **Q11.** From your Step 9 ablation, give each unit's cost in area (LUTs, DSPs and block RAMs,
  from Vivado) and what it saves per frame on the board, at H = 16 and H = 32. Which unit buys
  more time per LUT for this application, and does the answer match Assignment 12's SimX
  ablation? Then compare each ablation image with the same kernel on `w8t8`, where the unit is
  on the chip but idle. Where does a unit cost time just by being there? Use Assignment 12's
  Question 8 to explain it, and propose a fix.

---

*Image: Leonardo da Vinci, Mona Lisa (c. 1503–1519), public domain; reproduction from Wikimedia
Commons ("Mona Lisa, by Leonardo da Vinci, from C2RMF retouched.jpg").*
