# Assignment 12: Neural Texture on the Tensor Core

> Targets Vortex `master` at commit [`8554c4889`](https://github.com/vortexgpgpu/vortex/commit/8554c4889).
> Step 8 needs the texture unit's current `vx_tex` encoding and its software model
> (`sw/common/gfx_sw.h`); v3.0 has an older `vx_tex` encoding and no `gfx_sw.h`.

## Background

A *neural texture* replaces a stored image with a tiny neural network that, given texture
coordinates `(u, v)`, returns the color at that point. Real GPUs use this to compress material
textures. Decoding a texel becomes a sequence of small matrix multiplications, which is exactly
what a tensor core accelerates.

In this assignment the texture is the Mona Lisa. A 64×64 RGB image (12,288 bytes) is
replaced by a 3-layer MLP:

```
(u, v) ─► 16 Fourier features ─► Linear 16→H + ReLU ─► Linear H→H + ReLU ─► Linear H→3 ─► RGB
```

| Hidden width H | Parameters | At 16 bits each | Compression vs RGB8 | As the test stores them | Compression vs RGB8 |
|---|---:|---:|---:|---:|---:|
| 16 | 595 | 1,190 B | 10.3× | 1,728 B | 7.1× |
| 32 | 1,699 | 3,398 B | 3.6× | 4,416 B | 2.8× |

The test stores the weights in bf16, padded to whole tensor-core tiles (the 3-wide output layer
takes a full 16-wide tile), and the biases in fp32.

The **features** are `2u−1, 2v−1` plus `sin`/`cos` of `u` and `v` at several frequencies
(`nt_make_features` in `neural_tex_math.h`). They let a small network represent detail it could
not learn from raw coordinates.

**Mapping onto the tensor core.** One warp decodes `TILE_M` consecutive pixels at a time. The
pixels are the **M** dimension of the matrix multiplication, the layer input width is **K**, and
the layer output width is **N**:

```
H[TILE_M × N] = ReLU( X[TILE_M × K] · W[K × N] + b[N] )
```

Each layer is a loop over `tileN`-wide column blocks of the output and `tileK`-deep slices of
the input, using the WMMA-style API in
[`vx_tensor.h`](https://github.com/vortexgpgpu/vortex/blob/8554c4889/sw/kernel/include/vx_tensor.h#L217)
(`wmma_context`, `load_matrix_sync`, `mma_sync`, `store_matrix_sync`). Activations and weights are
**bf16**, accumulation is **fp32**. Two tricks keep the kernel short:

- **Bias via the accumulator.** Load the bias into the accumulator fragment *before* the first
  `mma_sync`, with `ldm = 0`: a leading dimension of zero makes every one of the `TILE_M` rows read
  the same bias row.
- **Local-memory staging.** The accumulator tile is stored to local memory (fp32), then every
  lane applies ReLU and converts its share of the elements back to 16-bit for the next layer's
  `A` operand.

[`tests/regression/sgemm_tcu`](https://github.com/vortexgpgpu/vortex/blob/8554c4889/tests/regression/sgemm_tcu)
shows the same API on a plain matrix multiplication.

**Rendering through the texture unit.** The decoded 64×64 image is an ordinary texture. The
GPU's **texture unit (TEX)** can sample it like any other: a kernel thread passes `(u, v)` to
`vx_tex` ([`vx_graphics.h`](https://github.com/vortexgpgpu/vortex/blob/8554c4889/sw/kernel/include/vx_graphics.h)),
and the unit fetches the neighboring texels through its own cache, filters them and returns one
RGBA8 texel. The host describes the texture (address, size, format, wrap mode, filter) in the
unit's device configuration registers (DCRs). In Step 8 the texture unit renders the decoded
image at 256×256 with bilinear filtering. The tensor core decodes 4,096 pixels; the texture unit
then produces 65,536 from them.

## Setup

The texture-unit step needs `master` at commit `8554c4889`. Check it out, apply the test
app from the Vortex root, and build it out of tree:

```bash
git clone --recursive https://github.com/vortexgpgpu/vortex.git && cd vortex
git checkout 8554c4889 && git submodule update --init --recursive
export VORTEX_HOME=$PWD                  # the Vortex root, used by the commands below
git apply $TUTORIAL/Exercises/patches/a12_neural_tex.patch
mkdir build32 && cd build32
../configure --xlen=32 --tooldir=$HOME/tools
./ci/toolchain_install.sh --all          # this commit pins a newer toolchain than v3.0
```

`$TUTORIAL` is your checkout of this tutorial repository. All other commands run from
`build32/` unless they `cd` elsewhere. Build the simulator and the runtime after you export
`CONFIGS` below.

The patch adds `tests/regression/neural_tex`:

| File | Provided | You write |
|---|---|---|
| `train_mlp.py` | trainer (numpy), writes the weight headers and reference images | — |
| `assets/monalisa.png` | the source image (public domain) | — |
| `neural_tex_weights.h`, `neural_tex_weights_h32.h` | trained weights for H = 16 and 32 | — |
| `neural_tex_math.h`, `neural_tex_fp16.h` | features, 16-bit packing | — |
| `main.cpp` | host: upload weights, launch, check against a CPU model, PSNR, image out; the render launch and its check against the TEX software model (`RENDER=1`) | `lmem_size`, the TEX binding |
| `kernel.cpp` | features, output packing, the scalar decode, the software sampler | `layer_tcu`, local-memory layout, the `vx_tex` sample, `kernel_render` |

All runs below use the GPU of the Vortex image for the **AMD Kria KV260** board, the
configuration that fits that board's FPGA: one core, 4 warps of 8 threads, the tensor core,
the texture unit without its block-compressed-format extension, 4 FPU lanes with shared
divide/square-root units, and one SFU lane. With 8 threads per warp the bf16 tile is
M×N×K = 8×8×16. (Assignment 13 runs this same test on the board.)

```bash
export BASE="-DVX_CFG_NUM_THREADS=8 -DVX_CFG_NUM_FPU_LANES=4 -DVX_CFG_FDIV_PE_RATIO=4 \
  -DVX_CFG_FSQRT_PE_RATIO=4 -DVX_CFG_NUM_SFU_LANES=1"
export EXT_TCU="-DVX_CFG_EXT_TCU_ENABLE"
export EXT_TEX="-DVX_CFG_EXT_TEX_ENABLE -DVX_CFG_EXT_TEX_FMT_DISABLE"
export CONFIGS="$BASE $EXT_TCU $EXT_TEX"        # the KV260 GPU
make -s third_party && make -s -C sw/kernel
make -s -C sim/simx && make -s -C sw/runtime/stub && make -s -C sw/runtime/simx
```

Only SimX is needed here, so build these targets rather than a full `make -s`. `blackbox.sh`
rebuilds the simulator itself when `CONFIGS` changes.

**The hardware picks the code.** The test is one source for every Vortex machine. It reads the
GPU's extensions from the configuration and compiles the matching path:

| Extension in `CONFIGS` | Present | Absent |
|---|---|---|
| tensor core, `$EXT_TCU` | the decode runs on the tensor core (`#if VX_CFG_EXT_TCU_ENABLED`) | the decode runs on plain fp32 FMAs, one pixel per thread |
| texture unit, `$EXT_TEX` | the render samples through the unit (`vx_tex`) | the render samples in software on the cores (`gfx_sw`, the unit's own filter math) |

So the scalar baseline is the same GPU without its tensor core, and Step 9 measures what each
extension buys by removing it.

> `WEIGHTS` and `RENDER` select variants of the test. Pass them, and a `CONFIGS` that differs
> from the exported one, as **environment variables** (as below), not as `make` arguments:
> `blackbox.sh` rebuilds the app when `--perf` is on, and only the environment survives that
> rebuild.

## Part A: The tensor-core decoder

### Step 1: Run the scalar baseline

The scalar path evaluates the network with the same quantized weights but fp32 activations, with plain fp32 FMAs, one pixel per thread.
It is what the test compiles for a GPU without a tensor core, so run it on the KV260 GPU with the
tensor core removed (`blackbox.sh` rebuilds SimX for it):

```bash
CONFIGS="$BASE $EXT_TEX" make -C tests/regression/neural_tex
CONFIGS="$BASE $EXT_TEX" ./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64"
```

It prints the device-vs-CPU check, the PSNR against the original image, and `PERF:` counters, and
writes `tests/regression/neural_tex/neural_tex_out.ppm` and `neural_tex_ref.ppm`. Keep the
`PERF:` output: it is your baseline.

### Step 2: Run the handout tensor-core path

```bash
make -C tests/regression/neural_tex clean
make -C tests/regression/neural_tex
./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64"
```

It builds and runs, and fails (`FAILED!`, PSNR ≈ 6 dB): `layer_tcu` does nothing yet and the kernel
has no local memory.

### Step 3: Lay out local memory

In `kernel_main` (`kernel.cpp`), carve four buffers out of `__local_mem()`, one block per warp:

| Buffer | Type | Size | Holds |
|---|---|---|---|
| `bufX` | 16-bit | `TILE_M × NT_L0_K` | input features (A of layer 0) |
| `bufH` | 16-bit | `TILE_M × NT_L0_N` | layer 0 output (A of layer 1) |
| `bufH2` | 16-bit | `TILE_M × NT_L1_N` | layer 1 output (A of layer 2) |
| `stage` | fp32 | `TILE_M × max(N)` | accumulator tile, reused by every layer |

Then set `li.lmem_size` in `main.cpp` to the total. For H = 16 and `TILE_M` = 8 it is 1,280 bytes;
the host prints `lmem/block=…` at launch.

### Step 4: Write `layer_tcu`

Implement `layer_tcu<K, N, RELU>(in, wt, bias, stage, out)` following the comment in the
handout and the mapping in the Background:

1. For each column block `j` (step `ctx::tileN`): load the bias into the accumulator fragment with
   `ldm = 0`; for each `k` (step `ctx::tileK`), load the `A` fragment from `in` (row-major, `ldm =
   K`) and the `B` fragment from `wt` and call `mma_sync`; store the tile to `stage + j` (`ldm = N`).
   `wt` holds **Bᵀ** (`[N][K]`, row-major), which is a column-major `B`: use
   `load_matrix_sync<vt::col_major>`.
2. `vx_fence()`: the store must be visible before the lanes read `stage`.
3. If `out` is not null, apply ReLU (when `RELU`) and convert to 16-bit with `nt_pack()`. Spread the
   `TILE_M × N` elements over the lanes (`vx_thread_id()`, stride `VX_CFG_NUM_THREADS`), then
   `vx_fence()` again before the next layer reads `out`.

### Step 5: Verify

```bash
make -C tests/regression/neural_tex clean && make -C tests/regression/neural_tex
./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64"
```

The device output must match the CPU model of the same quantized network exactly
(`max |diff| = 0/255`) and reach the PSNR in the table below. Render the reference and your output
side by side:

```bash
cd tests/regression/neural_tex
python3 $VORTEX_HOME/tests/regression/neural_tex/train_mlp.py --compare neural_tex_ref.ppm neural_tex_out.ppm side.png
```

### Step 6: Widen the network

Run the H = 32 network with both paths and compare quality and speed:

```bash
make -C tests/regression/neural_tex clean
WEIGHTS=neural_tex_weights_h32.h make -C tests/regression/neural_tex
WEIGHTS=neural_tex_weights_h32.h ./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64"
# and the same without the tensor core: CONFIGS="$BASE $EXT_TEX" WEIGHTS=neural_tex_weights_h32.h
```

### Step 7 (optional): fp16 activations

`-DNEURAL_TEX_FP16` switches the activations from bf16 to fp16 (H = 16, tensor-core path).
Rebuild, run, and explain the result (Question 3):

```bash
export CONFIGS="$CONFIGS -DNEURAL_TEX_FP16"
make -C tests/regression/neural_tex clean && make -C tests/regression/neural_tex
./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64"
export CONFIGS="${CONFIGS% -DNEURAL_TEX_FP16}"   # back to bf16
```

## Part B: Render through the texture unit

### Step 8: Render through the texture unit

`RENDER=1` adds a second pass. After the decode, the host binds the decoded 64×64 image to TEX
stage 0 and launches `kernel_render` on a 256×256 grid, one thread per output pixel. Every
thread samples the texture at its pixel center with `vx_tex` (through `sample()`); the texture
unit filters bilinearly between the four nearest texels. The host then samples the same texture
with the unit's software model (`gfx_sw::tex_sample_sw_layer`) and compares every rendered pixel.
The match must be exact. This step needs your decoder from Steps 3–5: the texture unit samples
whatever the decode wrote. (On a GPU without the unit, `sample()` runs that same software model
on the cores instead; Step 9 uses it.)

Build and run the handout render pass:

```bash
make -C tests/regression/neural_tex clean
RENDER=1 make -C tests/regression/neural_tex
RENDER=1 ./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64 -r 256"
```

The decode still passes, but the run ends in `FAILED!` with `render vs TEX model: 65536 of 65536
pixels differ`: `kernel_render` writes nothing yet, so every device pixel reads `0xbaadf00d`,
SimX's fill pattern for memory nobody wrote. Fill in the TODOs:

1. **The TEX binding** in `main.cpp`. Write the stage-0 registers with
   `vx_enqueue_dcr_write`: select the stage (`VX_DCR_TEX_STAGE`), then the size (`DIM`,
   `width | height << 16`), the format (`VX_TEX_FORMAT_A8R8G8B8`: the decode's one 32-bit word
   per pixel), clamp wrapping in `u` and `v`, the bilinear filter, the base address
   (`kernel_arg.dst_addr` in 64-byte units), a zero border color and layer stride, and every
   mip offset `VX_DCR_TEX_MIPOFF(0 … VX_TEX_LOD_MAX)` (one level, so all 0). The texture unit
   reads the decode output in place: there is no copy and no format conversion.
2. **The sample** in `kernel.cpp`: the texture-unit branch of `sample()` returns
   `vortex::graphics::vx_tex(0, u, v, 0)` (stage 0, level 0). The other branch, for a GPU
   without the unit, is given.
3. **`kernel_render`** in `kernel.cpp`. Find the thread's output pixel `(gx, gy)` in the 2D
   grid and return if it is outside `out_width × out_height`. Texture coordinates are fixed
   point, with `TEX_FXD_FRAC` fraction bits; `deltaX` and `deltaY` are one output pixel's step.
   The pixel center is `u = deltaX/2 + deltaX·gx` (the same for `v`). Sample it with
   `sample(arg, u, v)` and store the texel to `out_addr`.

If the render still reads `0xbaadf00d` everywhere once `kernel_render` is written, the binding is
missing: an unbound stage samples address 0, which nothing has written.

Rebuild and run with H = 16 and H = 32:

```bash
make -C tests/regression/neural_tex clean && RENDER=1 make -C tests/regression/neural_tex
RENDER=1 ./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64 -r 256"
make -C tests/regression/neural_tex clean
RENDER=1 WEIGHTS=neural_tex_weights_h32.h make -C tests/regression/neural_tex
RENDER=1 WEIGHTS=neural_tex_weights_h32.h ./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 --args="-w 64 -h 64 -r 256"
```

Each run must print `render vs TEX model: 0 of 65536 pixels differ` and `PASSED!`, and writes
the 256×256 image to `tests/regression/neural_tex/neural_tex_render.ppm`. The `PERF:` counters
cover both passes. The host also prints each kernel's own cost:

```
kernel decode 64x64: <cycles> cycles ...
kernel render 256x256: <cycles> cycles ...
```

The host reads each core's cycle counter (`VX_CSR_MCYCLE`, through `vx_device_mpm_query`) before
and after each launch. A counter advances only while its core is busy, so the difference is that
kernel's device cycles; with several cores, the busiest one's. Every run prints the decode line;
`RENDER=1` runs also print the render line. This assignment measures cycles only: the line's
time is for real hardware (Assignment 13).

The render pass accepts only power-of-two texture sizes, so keep `-w`/`-h` at powers of two;
`-r` can be any size.

## Part C: Hardware-extension ablation (TCU on/off × TEX on/off)

### Step 9: Turn each extension on and off

The tensor core and the texture unit cost area. Measure what each one buys with an ablation: the
same source on all four combinations of the two units.

| | TEX on | TEX off |
|---|---|---|
| **TCU on** | the KV260 GPU: tensor-core decode, texture-unit render | tensor-core decode, software sampler on the cores |
| **TCU off** | scalar decode, texture-unit render | scalar decode, software sampler on the cores |

The cores, warps, threads, FPU and SFU stay the same. Each run decodes 64×64, then renders
256×256, so it exercises both units at once. `blackbox.sh` rebuilds SimX for each machine:

```bash
for m in "tcu_tex|$BASE $EXT_TCU $EXT_TEX" "tcu|$BASE $EXT_TCU" "tex|$BASE $EXT_TEX" "none|$BASE"; do
  export CONFIGS="${m#*|}"
  make -C tests/regression/neural_tex clean
  RENDER=1 make -C tests/regression/neural_tex
  RENDER=1 ./ci/blackbox.sh --driver=simx --app=neural_tex --threads=8 --perf=1 \
    --args="-w 64 -h 64 -r 256" > matrix_${m%%|*}.log 2>&1
  grep -E '^(decode|render):|^kernel |PASSED|FAILED' matrix_${m%%|*}.log
done
export CONFIGS="$BASE $EXT_TCU $EXT_TEX"   # back to the KV260 GPU
```

Then do the same at H = 32 (`WEIGHTS=neural_tex_weights_h32.h`). Every run must pass, and on
every machine the render must match the TEX software model exactly. Fill in the 2×2 matrix for
each H: the decode and render cycles, the frame's cycles (both kernels), and the speedup over the
machine with neither unit. Use the area table under *Expected results* to weigh each speedup
against what the unit costs (Questions 7 and 8).

## Retraining (optional)

The weight headers are generated by `train_mlp.py` (numpy and Pillow; about 10–20 s of CPU):

```bash
cd $VORTEX_HOME/tests/regression/neural_tex
OMP_NUM_THREADS=1 python3 train_mlp.py --hidden 16 --out neural_tex_weights.h
OMP_NUM_THREADS=1 python3 train_mlp.py --hidden 32 --out neural_tex_weights_h32.h
```

`--image` takes any picture (`--hidden` must be a multiple of 16, the tile padding). Re-run
`make` after retraining: the headers are compiled into both the kernel and the host.

## Expected results

![Source, 64×64 destination, and the Vortex output at H = 16 and H = 32](expected/a12/monalisa_results.png)

From left to right: the source image (512×512 crop), the 64×64 destination the network is trained
to reproduce, and the image decoded **on Vortex** with H = 16 and H = 32. At H = 16 the network
only hints at a face; at H = 32 the face appears.

All cycle numbers below are SimX cycles at Vortex `8554c4889`, with the configuration of the Setup
(1 core × 4 warps × 8 threads). Each kernel's cycles come from the `kernel …` lines.

![Every evaluation point of this assignment in one figure: the decode paths and the TCU × TEX ablation as decode + render cycles, and the magnification sweep](expected/a12/evaluation.png)

Every run of Parts A–C. Left: each run's cycles, the decode kernel in blue and the render kernel
in orange, with the speedup over scalar (Part A) or over the GPU with neither unit (Part C).
Right: Part B's sweep, decoding 64×64 and magnifying with the texture unit against decoding
every output pixel on the tensor core. The tables below hold the same numbers.

### Part A: decode

64×64 pixels. These runs have one kernel, so its cycles are the run's cycles:

| Path | H | Instructions | Cycles | IPC | PSNR | Device vs CPU | Cycles vs scalar |
|---|---|---:|---:|---:|---:|---|---|
| scalar fp32 | 16 | 974,455 | 2,905,051 | 0.335 | 27.91 dB | 0/255 | 1.00× |
| **TCU bf16** | 16 | 878,168 | 2,642,005 | 0.332 | 27.91 dB | 0/255 | **1.10× faster** |
| TCU fp16 | 16 | 1,814,859 | 5,795,971 | 0.313 | 27.92 dB | 0/255 | 2.00× slower |
| scalar fp32 | 32 | 2,465,508 | 7,023,483 | 0.351 | 29.38 dB | 0/255 | 1.00× |
| **TCU bf16** | 32 | 1,568,833 | 4,455,746 | 0.352 | 29.37 dB | 0/255 | **1.58× faster** |

### Part B: render through the texture unit

A 64×64 TCU bf16 decode, then a 256×256 render (`RENDER=1`):

| H | Instructions (both kernels) | Cycles (both kernels) | Decode kernel cycles | Render kernel cycles | Render vs TEX model |
|---|---:|---:|---:|---:|---|
| 16 | 1,238,632 | 4,552,695 | 2,683,927 | 1,868,768 | 0 of 65,536 pixels differ |
| 32 | 1,929,297 | 6,326,373 | 4,457,574 | 1,868,799 | 0 of 65,536 pixels differ |

The render adds 360,464 instructions at both widths: it does not depend on the network. The
render kernel makes 16× the decode's pixels in fewer cycles, about 28.5 cycles per pixel against
655 for the H = 16 decode. The decode kernel is the same code in both builds, but with `RENDER=1` it
is 1.6% slower at H = 16 (2,683,927 vs 2,642,005 cycles). The `RENDER=1` binary also holds
`kernel_render`, so the decode's constants and code sit at other addresses and map to other
cache sets.

![The 64×64 decode, enlarged 4× with nearest-neighbor, next to the 256×256 render of the texture unit, for H = 16 and H = 32](expected/a12/tex_render.png)

From left to right: the 64×64 decode at H = 16 (each texel drawn as a 4×4 block), the texture
unit's 256×256 bilinear render of it, and the same pair at H = 32.

**Magnify with TEX or decode at full size** (H = 16). The TEX rows decode 64×64 and render at
R×R. The direct rows run the decoder alone at the output size (`-w N -h N`, no `RENDER`); at
128×128 and 256×256 its device-vs-CPU check passes with a largest difference of 1/255.
Render-kernel cycles are the total minus the 2,683,927-cycle decode, which is the same in every
`RENDER=1` run.

| Output | TEX path: total cycles | Render kernel | Direct TCU decode: cycles | Direct / TEX |
|---|---:|---:|---:|---:|
| 64×64 | 2,792,606 | 108,679 | 2,642,005 | 0.95× |
| 128×128 | 3,151,863 | 467,936 | 10,627,537 | 3.37× |
| 256×256 | 4,552,695 | 1,868,768 | 42,346,926 | 9.30× |
| 512×512 | 10,156,023 | 7,472,096 | — | — |
| 1024×1024 | 32,569,335 | 29,885,408 | — | — |

### Part C: hardware-extension ablation

Frame cycles (64×64 decode + 256×256 render), and the speedup over the GPU with neither unit:

| H = 16 | TEX on | TEX off |
|---|---:|---:|
| **TCU on** | 4,552,695 (**2.66×**) | 11,631,133 (1.04×) |
| **TCU off** | 4,774,381 (2.53×) | 12,089,230 (1.00×) |

| H = 32 | TEX on | TEX off |
|---|---:|---:|
| **TCU on** | 6,326,373 (**2.56×**) | 13,331,196 (1.22×) |
| **TCU off** | 8,892,836 (1.82×) | 16,208,173 (1.00×) |

Every render matches the TEX model exactly (0 of 65,536 pixels differ), with the unit and with the
software sampler. The PSNR is the same on all four machines at H = 16 (27.91 dB); at H = 32 the
two tensor-core machines give 29.37 dB and the two scalar ones 29.38 dB (bf16 vs fp32
activations). Per kernel:

| TCU | TEX | Decode path | Render path | Decode H=16 | Render 256², H=16 | Decode H=32 | Render 256², H=32 |
|---|---|---|---|---:|---:|---:|---:|
| on | on | tensor core | texture unit | 2,683,927 | 1,868,768 | 4,457,574 | 1,868,799 |
| on | off | tensor core | `gfx_sw` on the cores | 2,457,829 | 9,173,304 | 4,147,395 | 9,183,801 |
| off | on | scalar fp32 | texture unit | 2,905,589 | 1,868,792 | 7,024,028 | 1,868,808 |
| off | off | scalar fp32 | `gfx_sw` on the cores | 2,906,116 | 9,183,114 | 7,023,407 | 9,184,766 |

The texture unit renders 4.9× faster than the software sampler on the cores; the render does not
change with H. The tensor core speeds up the decode 1.08× at H = 16 and 1.58× at H = 32 with the
texture unit present, and 1.18× and 1.69× without it (Question 8).

What each unit costs, from Beacon's estimate of the Vortex block for the KV260 (`xck26`) at
Vortex `5263e9770`. Beacon estimates the Vortex block alone; in the routed KV260 image, Vivado counts 0.87× of Beacon's LUTs for the same block (73,679 vs 84,930):

| TCU | TEX | LUTs | BRAM (36 Kb) | DSPs | Deepest path (logic levels) |
|---|---|---:|---:|---:|---:|
| on | on | 84,930 | 59.5 | 97 | 17 |
| on | off | 73,863 | 50.5 | 73 | 17 |
| off | on | 69,979 | 59.5 | 65 | 13 |
| off | off | 58,916 | 50.5 | 41 | 13 |

The tensor core costs about 14,950 LUTs and 32 DSPs; the texture unit about 11,065 LUTs, 24 DSPs
and 9 BRAMs. Together they add 44% to the block.

Plot your own runs with `python3 $TUTORIAL/Exercises/tools/plot_perf.py label=run.log … -o out.png`.

## Going further

- Give the network more Fourier octaves instead of more hidden units: `NFREQ`/`features()` in
  `train_mlp.py` and `NT_NFEAT`/`nt_make_features()` in `neural_tex_math.h` must change together,
  and the feature count must stay a multiple of `tileK`. Which buys more PSNR per cycle?
- Decode the texture where it is used: in Assignment 11's ray-casting scene, evaluate the network
  at each hit point's `(u, v)` on a sphere instead of reading a stored texture. Compare the cost
  with decoding once and sampling the result through the texture unit, as in Step 8.
- Minify instead of magnify: render at `-r 16`, where a single level-0 bilinear sample skips
  most texels. Build the decoded texture's mip chain, point each `VX_DCR_TEX_MIPOFF(lod)` at its
  level, and pick the level in `kernel_render` (`<vx_tex_lod.h>`). Extend the host check to
  sample the same level.

## Questions

1. The tensor core removes almost all of the matmul instructions, yet at H = 16 the kernel is only
   1.10× faster than scalar. Use `--perf=1`'s instruction mix to find where the remaining time
   goes (features, local-memory round trip, packing). Why does the speedup grow to 1.58× at H = 32?
2. Why does loading the bias with `ldm = 0` work, and what would it cost to add the bias with the
   lanes after `store_matrix_sync` instead?
3. fp16 activations give the same quality (27.92 vs 27.91 dB; pixels differ from bf16 by at
   most 2/255) but are 2.00× *slower* than scalar. Look at `nt_pack()` in
   `neural_tex_math.h` for both formats: what does each conversion cost on a core without a
   hardware fp32→fp16 instruction?
4. Doubling H from 16 to 32 costs 1.69× the cycles on the tensor core and 2.42× on the scalar path.
   Explain the difference from how each path scales with the layer width.
5. The network stores 1,728 bytes instead of 12,288 (1,190 at 16 bits per parameter, unpadded). At what image size, network size and decode
   cost would a neural texture beat a block-compressed texture (e.g. 4 bits per texel) on memory
   traffic and on quality?
6. **Decode small, magnify with TEX.** In Step 8 the texture unit makes 16× the decode's pixels in
   fewer cycles than the decode. Run the decoder directly at the render size (`-w 256 -h 256`,
   no `RENDER`) and compare its kernel cycles with the 64×64 decode plus the 256×256 render. When is
   decoding small and magnifying with the texture unit the better design, and when is decoding
   every output pixel worth its cost? Think about how each cost grows with the output size, and
   about a texture seen at many sizes in one frame. What does magnification cost in image quality?
   Compare the direct 256×256 decode (`neural_tex_out.ppm`) with the render
   (`neural_tex_render.ppm`), and consider what the network computes between the 64×64 samples it
   was trained on.
7. **What each extension is worth.** From your Step 9 matrix and the area table, compute each
   unit's speedup per thousand LUTs for this workload, at H = 16 and at H = 32. The software
   sampler runs the texture unit's own filter math: count its instructions per pixel and say which
   parts of the unit (address generation, texel fetch, filtering) the cores have to replace. If
   you could afford only one unit, which would you build for this application, and for an
   application that decodes every output pixel (Question 6)?
8. **The tensor core is faster without the texture unit.** The decode is the same binary on the
   TCU + TEX and the TCU-only machines, yet it takes 7% fewer cycles without the texture unit
   (decode alone: 2,459,946 vs 2,642,005 cycles). Run both with `--perf=4` (dcache) and `--perf=7`
   (memory) and compare the dcache read hit rate and the memory requests. `layer_tcu` calls
   `vx_fence()` around its local-memory staging. The texture unit reads memory through its own
   cache, so with it the dcache is no longer the point of coherence
   (`DCACHE_SHARED_LLC` in `sim/simx/constants.h`). What does a fence then have to do to the
   dcache? Propose a change, in the kernel or in the hardware, that would recover the 7%.

---

*Image: Leonardo da Vinci, Mona Lisa (c. 1503–1519), public domain; reproduction from Wikimedia
Commons ("Mona Lisa, by Leonardo da Vinci, from C2RMF retouched.jpg").*
