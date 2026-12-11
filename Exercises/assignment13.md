# Assignment 13: Neural Texture on the AMD Kria KV260

> Targets Vortex `master` at commit [`5263e9770`](https://github.com/vortexgpgpu/vortex/commit/5263e9770).
> Requires your finished [Assignment 12](assignment12.md) (Steps 3–7); its handout patch applies at this commit.

## 1. Summary

**Assignment 13 is Assignment 12, run on a $249 AMD Kria KV260 board, with the texture unit
added.** The tensor core decodes the neural Mona Lisa exactly as in Assignment 12. A second
kernel then renders it at 256×256 through Vortex's texture unit, which samples the decoded
64×64 image with bilinear filtering. Both units are in one FPGA image, **`tx8`**: Assignment 12's
GPU (1 core × 4 warps × 8 threads, tensor core) plus the texture unit, routed at 200 MHz on the
KV260.

What the board adds to Assignment 12:

- Your code runs on hardware: the decoded image and the rendered image must match SimX pixel
  for pixel, and the instruction counts must match.
- You see a second fixed-function unit next to the tensor core, used from a compute kernel
  through one instruction (`vx_tex`).
- You see where a cycle-level simulator and silicon differ: the cycles, because of the board's
  DDR.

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

![Assignment 13 on the KV260: the host program on the Arm cores, the tx8 image in the programmable logic, the shared DDR4](expected/a13/a13_board.png)

## 3. Walkthrough: from a fresh workstation to the bitstream

The board image is **`tx8`**: Assignment 12's GPU plus the texture unit, so the kernel can decode
the Mona Lisa on the TCU and render it through TEX. This section builds it step by step, with the
numbers of our own build (Vortex `5263e9770`, Vivado 2025.2). If your instructor hands out the
image, skip to §4.

**Step 1: the workstation.** An x86_64 Linux machine (the build peaks at 6.7 GB of RAM, so
16 GB is enough) with Vivado 2025.2, the Kria K26 device and the KV260 board files
(`xilinx.com:kv260_som:part0:1.4`), and `bootgen`, `sdtgen` and `lopper` from the same install.
The K26 is in Vivado's free Standard tier.

**Step 2: Vortex and its toolchain.** Use your Assignment 12 tree, at this commit:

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

**Step 3: choose the GPU.** The configuration is a list of `CONFIGS` flags, the same as in
Assignment 12:

| Flag | Why |
|---|---|
| `-DVX_CFG_NUM_THREADS=8` | Assignment 12's warp width; with 8 threads the TCU tile is 8×8×16 (M×N×K) |
| `-DVX_CFG_EXT_TCU_ENABLE` | the tensor core, for the MLP layers |
| `-DVX_CFG_EXT_TEX_ENABLE` | the texture unit, for the render pass |
| `-DVX_CFG_EXT_TEX_FMT_DISABLE` | drops the compressed and wide texture formats; this assignment needs only RGBA8 |
| `-DVX_CFG_NUM_FPU_LANES=4`, `-DVX_CFG_FDIV_PE_RATIO=4`, `-DVX_CFG_FSQRT_PE_RATIO=4` | half-width FPU, shared divide and square root: the scalar math is not the bottleneck |
| `-DVX_CFG_NUM_SFU_LANES=1` | one special-function lane; TEX requests go through it |

```bash
export BASE="-DVX_CFG_NUM_THREADS=8 -DVX_CFG_NUM_FPU_LANES=4 -DVX_CFG_FDIV_PE_RATIO=4 \
  -DVX_CFG_FSQRT_PE_RATIO=4 -DVX_CFG_NUM_SFU_LANES=1"
export EXT_TCU="-DVX_CFG_EXT_TCU_ENABLE"
export EXT_TEX="-DVX_CFG_EXT_TEX_ENABLE -DVX_CFG_EXT_TEX_FMT_DISABLE"
export CONFIGS="$BASE $EXT_TCU $EXT_TEX"
```

The display engine stays off (the default), as this assignment draws nothing on a monitor.

**Step 4: build the image.**

```bash
make -C hw/syn/xilinx/kria PLATFORM=kv260 TARGET=hw PREFIX=tx8 \
  IMPL_STRATEGY=Performance_ExplorePostRoutePhysOpt CONFIGS="$CONFIGS"
```

The make target runs the whole flow: it generates the vendor floating-point cores, builds the
Zynq block design around the Vortex AFU, then synthesizes, places, routes and writes the
bitstream. The kernel clock is 200 MHz from a Clocking Wizard (`KERNEL_FREQ`); a design that
misses timing stops the build.

| Phase | Elapsed |
|---|---|
| Synthesis | 6 min 24 s |
| Optimization | 18 s |
| Placement | 7 min 19 s |
| Physical optimization | 21 s |
| Routing | 12 min 54 s |
| Bitstream | 37 s |
| **Whole flow, including IP generation and packaging** | **35 min** |

**Step 5: read the results.** Timing is met at 200 MHz (WNS +0.058 ns, WHS +0.010 ns). The reports are in
`hw/syn/xilinx/kria/tx8_kv260_hw/bin/` (`utilization_routed.rpt`, `utilization_hier_routed.rpt`
per unit, `timing_summary_routed.rpt`).

| Resource | Used | Of the K26 |
|---|---:|---:|
| LUTs | 94,055 | 80.3 % |
| Flip-flops | 101,457 | 43.3 % |
| Block RAM (36 Kb) | 68.5 | 47.6 % |
| DSP | 93 | 7.5 % |
| Logic slices holding cells | 14,579 of 14,640 | 99.6 % |

Vivado shows where each Vortex unit landed: open the routed checkpoint, highlight each unit's
cells, and look at the Device view.

![The tx8 image in Vivado's Device view, each Vortex unit highlighted](expected/a13/tx8_device_view.png)

*Vivado 2025.2 Device view of the routed `tx8` checkpoint. Each unit's placed cells are
highlighted with `highlight_objects`, and routing is hidden; the processing system, left of the
programmable logic, is cropped.*

The core pipeline takes 27.8 % of the placed cells, the caches and memory system 19.0 %, the
tensor core 10.2 %, the command processor 10.0 %, the FPU 9.1 % and the texture unit with its
cache 7.1 %; the platform shell (PS interface, interconnect, clocking) is the remaining 16.7 %.

The black areas are not free space. They are hard silicon with no logic slices (the I/O banks,
DDR PHY, clocking and video codec in the middle band, the GTH transceivers at the right edge) and
the idle DSP, block-RAM and UltraRAM columns between the logic columns.

The logic itself is full: 14,579 of the 14,640 slices (99.6 %) hold cells. The LUT count is
80.3 % because the placer spreads logic over every slice for routability, leaving some LUTs in
each slice empty.

Where the 94,055 LUTs go (`report_utilization -hierarchical` on the routed checkpoint):

| Unit | LUTs | Share of the design |
|---|---:|---:|
| Tensor core (with its dispatch) | 13,606 | 14.5 % |
| L1 data cache (2 banks + request crossbar) | 11,616 | 12.4 % |
| Command processor (with its DMA) | 9,585 | 10.2 % |
| Issue: dispatch buffers | 9,536 | 10.1 % |
| FPU (with dispatch and gather) | 8,047 | 8.6 % |
| Texture unit + texture cache | 6,725 | 7.2 % |
| AFU memory adapters (Vortex to the DDR ports) | 5,959 | 6.3 % |
| Issue: operand collector, ibuffer, scoreboard | 5,424 | 5.8 % |
| Load/store unit | 5,116 | 5.4 % |
| Shell: AXI interconnect, PS link, clocking | 4,832 | 5.1 % |
| Local memory | 2,943 | 3.1 % |
| Integer ALU and multiply/divide | 2,723 | 2.9 % |
| SFU (carries the TEX requests) | 2,541 | 2.7 % |
| Fetch, scheduler, commit, core glue | 2,018 | 2.1 % |
| L1 instruction cache | 1,897 | 2.0 % |
| Socket memory arbiter, cluster glue | 1,487 | 1.6 % |
| **Total** | **94,055** | **80.3 % of the chip** |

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
miss handling and, in the data cache, the 1,765-LUT crossbar that sends the banks' requests to
memory. The 8,194 LUTs used as RAM are small queues: the dispatch buffers (2,260), the three AXI
SmartConnects (2,214) and the data cache's queues and tag stores (1,564) are the largest.

**Step 6: the Kria app.** The last step of the make target packages the image for the board's
`xmutil` in `tx8_kv260_hw/bin/`:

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
  the `tx8` app (§3) and the driver sources to the board:

```bash
python3 ../ci/kria_sysroot.py $HOME/tools/kria-cross
source $HOME/tools/kria-cross/env.sh
make -C sw/runtime/stub HOST_ARCH=aarch64 CXX="$CXX"
make -C sw/runtime/kria HOST_ARCH=aarch64 TARGET=hw CXX="$CXX"
mkdir -p a13/lib a13/app && cp sw/runtime/aarch64/*.so* a13/lib/
cp hw/syn/xilinx/kria/tx8_kv260_hw/bin/{vortex_afu.bit.bin,vortex_afu.dtsi,shell.json} a13/app/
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
for h in h16 h32; do w=; [ $h = h32 ] && w=$H32       # Step 9: the extension matrix
  xbuild m_tcu_$h  RENDER=1 CONFIGS="$BASE $EXT_TCU" $w
  xbuild m_tex_$h  RENDER=1 CONFIGS="$BASE $EXT_TEX" $w
  xbuild m_none_$h RENDER=1 CONFIGS="$BASE" $w
done
scp -r a13 ubuntu@kv260:
```

  The runtime is built once, for the `tx8` GPU; each variant's `CONFIGS` only chooses which
  paths its kernel and host program compile (Assignment 12, Setup).

  `-ffp-contract=off` keeps the host's CPU model of the network rounding as on the x86-64
  build you checked in Assignment 12: GCC on AArch64 otherwise fuses `a * b + c` into one
  `fmadd`.
- Load the image, on the board:

```bash
cd ~/a13
(cd driver && make)                                   # vortex-kria.ko, against the board's kernel headers
dtc -@ -q -I dts -O dtb -o app/vortex_afu.dtbo app/vortex_afu.dtsi
sudo mkdir -p /lib/firmware/xilinx/vortex_tx8
sudo cp app/vortex_afu.bit.bin app/vortex_afu.dtbo app/shell.json /lib/firmware/xilinx/vortex_tx8/
sudo xmutil unloadapp
sudo xmutil loadapp vortex_tx8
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
run fp16_h16   -w 64 -h 64      # Step 8 (optional)
```

**Step 7: render through the texture unit** (Assignment 12's texture step). Your binding of the
decode output to texture stage 0 and your `kernel_render` run on the board's texture unit, at
256×256. The test checks every pixel against the software model of the texture unit
(`gfx_sw::tex_sample_sw_layer`), which must match exactly.

```bash
run tex_h16 -w 64 -h 64 -r 256
run tex_h32 -w 64 -h 64 -r 256
```

**Step 9: evaluate the hardware extensions** (Assignment 12's Step 9). The board has one image,
the `tx8` GPU with both units. A variant built without an extension leaves that unit idle: its
kernel decodes with scalar FMAs, or samples with the software sampler on the cores. So the board
measures what each unit buys in time on this chip. What it costs in area comes from Assignment 12's
area table, or from your own image built without it (§3, Step 4). Answer Q11.

```bash
for h in h16 h32; do
  for v in tex_$h m_tcu_$h m_tex_$h m_none_$h; do run $v -w 64 -h 64 -r 256; done
done
```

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

**Board runs:** a KV260 with the `tx8` image of §3 (Vortex `5263e9770`), the `vortex-kria`
driver and the runtime from the same commit, and the reference solution. All 13 runs `PASSED`.
Every image the board produced is byte-identical to SimX's at the same commit, and every
instruction count is identical. The SimX cycles are listed next to the board's for Q9.

| Run | H | Instructions (board = SimX) | KV260 cycles | FPGA kernel time | SimX cycles | Board vs SimX |
|---|---|---:|---:|---:|---:|---:|
| Scalar fp32 decode | 16 | 974,455 | 3,437,766 | 17.2 ms | 2,905,051 | +18.3 % |
| TCU bf16 decode | 16 | 878,168 | 2,862,169 | 14.3 ms | 2,642,005 | +8.3 % |
| TCU decode, `RENDER=1` build | 16 | 1,238,632 (both kernels) | 2,822,141 | 14.1 ms | 2,683,927 | +5.1 % |
| TEX render 256² | 16 |  | 1,737,080 | 8.7 ms | 1,868,790 | −7.0 % |
| Scalar fp32 decode | 32 | 2,465,508 | 8,429,831 | 42.1 ms | 7,023,483 | +20.0 % |
| TCU bf16 decode | 32 | 1,568,833 | 4,611,965 | 23.1 ms | 4,455,746 | +3.5 % |
| TCU decode, `RENDER=1` build | 32 | 1,929,297 (both kernels) | 4,607,010 | 23.0 ms | 4,457,574 | +3.4 % |
| TEX render 256² | 32 |  | 1,743,912 | 8.7 ms | 1,868,821 | −6.7 % |
| TCU fp16 decode (Assignment 12 Step 8) | 16 | 1,814,859 | 5,972,810 | 29.9 ms | 5,795,971 | +3.1 % |

PSNR is 27.91 dB at H = 16 (27.92 dB fp16) and 29.37 dB at H = 32 (29.38 dB scalar), on both.
The decode matched the CPU model exactly (`0/255`) and the render matched the texture-unit model
on every pixel.

On the board the tensor core decodes **1.20× faster than scalar at H = 16 and 1.83× at
H = 32**, more than SimX predicts (1.10× and 1.58×). The scalar path loses the most cycles on the
board (+18 to +20 %), the TCU path less (+3 to +8 %), and the TEX render runs about 7 % faster
than SimX models. Those are Q9's raw data.

### Resolution sweep (on the board)

Step 10 renders at five sizes from one 64² decode, and decodes directly on the tensor core at
three. All passed. At 128² and 256² the direct decode differs from the CPU model by up to 1/255,
within the threshold.

| N | TEX render N² cycles | FPGA time | cycles per pixel | 64² decode + render | TCU decode directly at N² | FPGA time | cycles per pixel |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 111,717 | 0.6 ms | 27.3 | 14.8 ms | 2,862,169 | 14.3 ms | 699 |
| 128 | 446,672 | 2.2 ms | 27.3 | 16.5 ms | 11,362,641 | 56.8 ms | 694 |
| 256 | 1,737,080 | 8.7 ms | 26.5 | 22.8 ms | 45,330,256 | 226.7 ms | 692 |
| 512 | 6,862,084 | 34.3 ms | 26.2 | 48.5 ms | | | |
| 1024 | 27,525,856 | 137.6 ms | 26.3 | 151.8 ms | | | |

![FPGA kernel time vs output size, on the KV260](expected/a13/sweep.png)

![The board's output: the original, the 64×64 TCU decode, and its texture-unit render at 128² to 1024²](expected/a13/board_results.png)

The texture unit costs about 26.5 cycles per output pixel; the tensor-core decode about 690.
At 256², decoding at 64² and magnifying takes 22.8 ms against 226.7 ms for decoding all 65,536
pixels: **9.9× less**. The price is detail: a direct decode at 256² resolves detail the 64²
texture doesn't have (and the network's diagonal artifacts with it), while the magnified texture
above is smoother and softer. That is Q10.

### Extension matrix (on the board)

Step 9 on the `tx8` image, with a 64×64 decode, then a 256×256 render. All 8 runs `PASSED`. Every image is
byte-identical to SimX's, and every instruction count is the same as SimX's (Assignment 12's
matrix). The software sampler renders the same pixels as the texture unit.

| Variant (kernel uses) | Decode H=16 | Render 256² | Frame H=16 | vs neither | Decode H=32 | Render 256² | Frame H=32 | vs neither |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| tensor core + texture unit | 2,890,463 | 1,769,604 | 23.3 ms | **2.71×** | 4,620,666 | 1,745,879 | 31.8 ms | **2.76×** |
| tensor core, software sampler | 2,925,511 | 9,186,262 | 60.6 ms | 1.04× | 4,572,664 | 9,169,253 | 68.7 ms | 1.28× |
| scalar decode, texture unit | 3,435,290 | 1,743,276 | 25.9 ms | 2.44× | 8,413,440 | 1,740,051 | 50.8 ms | 1.73× |
| neither | 3,432,256 | 9,192,146 | 63.1 ms | 1.00× | 8,428,646 | 9,163,695 | 88.0 ms | 1.00× |

On the board the texture unit renders 5.2–5.3× faster than the software sampler (SimX: 4.9×),
and the tensor core decodes 1.17–1.19× faster than scalar at H = 16 and 1.82–1.84× at H = 32.
Both extensions together make the frame 2.7× faster. Assignment 12's SimX machine without the
texture unit decodes on the tensor core 7% faster; here the tensor-core variant without the render
is no faster, because the unit is still on the chip and the data cache still invalidates on every
fence (Q11). Board cycles vary by a few percent from run to run (the
`tx8` decode took 2,822,141 cycles in the table above and 2,890,463 here).

### Questions

Assignment 12's questions 1–5, 7 and 8 apply unchanged; its Question 6 is Q10 here, measured on
the board. This assignment adds three:

- **Q9.** Pixels and instructions match SimX, but cycles don't. Which parts of the machine does
  SimX model differently from the board? Does the tensor-core speedup over scalar hold on
  silicon?
- **Q10.** The render produces 16× more pixels than the decode, for less time. Estimate the cost
  of decoding the 256×256 image directly on the tensor core. When is "decode small, then magnify
  with the texture unit" the better design, and what does it cost in image quality?
- **Q11.** Compare your board matrix (Step 9) with Assignment 12's SimX matrix. On the board,
  a variant without the tensor core or without the texture unit still runs on a chip that has
  both. Which of Assignment 12's results does the board reproduce, and which one can it not show?
  Think of Assignment 12's Question 8: what does the texture unit's presence do to the
  tensor-core decode even when the render never uses it? What would it take to measure that on
  the board, and is the time each unit saves worth its LUTs on the KV260?

---

*Image: Leonardo da Vinci, Mona Lisa (c. 1503–1519), public domain; reproduction from Wikimedia
Commons ("Mona Lisa, by Leonardo da Vinci, from C2RMF retouched.jpg").*
