# matmul

A matrix multiply accelerator in SystemVerilog, built three ways, each one fixing the last one's limitation. All three use AXI4-Stream and are tested in cocotb against a Python golden model, and I took each one through synthesis and implementation on the ZCU104's FPGA (XCZU7EV) to see what it actually costs.

1. `sequential/`: one multiply-accumulate unit does everything, about N³ cycles.
2. `systolic_reg/`: an NxN grid of processing elements with operands in registers, about 3N cycles.
3. `systolic_bram/`: the same grid with operands in banked memory, generalized to MxN times NxK, about M+N+K cycles.

## How the systolic array works

Matrix A streams in from the left and matrix B from the top. Each processing element multiplies the two values it receives, adds the result to its own running sum, and passes both values on to its neighbors a cycle later. Because every hop costs exactly one cycle, the right values meet at the right element at the right time without any central scheduling. Each element only talks to its neighbors, so the array scales without long wires, and each one ends up holding one entry of the result.

## int8 inference mode

`systolic_bram` now works the way inference accelerators do:

- Inputs are signed int8 and sums are int32, the standard format for quantized models.
- Matrices bigger than the array get split into tiles. A flag on the input stream (`tuser`) marks the last tile, so partial sums stay in the array and only the finished result comes out. The tests run a 16x16 multiply on a 4x4 array this way.
- Results can be scaled back down to int8 on the way out (multiply, shift, round, saturate) so they can feed the next layer.

40 SVAs cover the stream protocol, bad frames, the tile flag, what reaches the array, exact latency, overflow and the requant math. I broke the design on purpose 38 different ways. Every bug got caught, every assertion fired on at least one of them, and 8 of the bugs pass every functional test so only an assertion catches them. Design notes are in [docs/log.md](docs/log.md).

## What I found

Measured on the original unsigned design, before int8 mode:

- Banked memory beats registers: fewer LUTs, about 30% fewer flip-flops, and a higher clock at every N≥8 (398 MHz at N=8).
- Clock speed drops as the array grows on all three.
- N=64 doesn't fit. Both systolic versions need about 464k LUTs against 230,400 on the chip, so the processing element count is the limit, not storage.
- Vivado builds the 8-bit multipliers out of LUTs instead of DSP blocks.
- Forcing the banks into block RAM loses at these sizes, because each bank is too small to use a block RAM well.

Full numbers are in [docs/results.md](docs/results.md).

## Running it

Needs Icarus Verilog 13, cocotb 2, Verilator 5 for the assertions, and Vivado 2019.2.

Simulate (random tests with backpressure against the golden model):

```
cd systolic_bram    # or sequential/ or systolic_reg/
make                # Icarus
make SIM=verilator  # same tests with the SVAs on (systolic_bram only)
```

Synthesize one config, or sweep all of them, from the repo root:

```
vivado -mode batch -source fpga/scripts/run_ooc.tcl -tclargs systolic_bram 8
bash fpga/scripts/sweep.sh
```

## Not done yet

- [x] Edge case tests: identity, all-max values, all-zeros
- [x] Signed int8 with int32 accumulators, tiling, and int8 requantization
- [ ] Re-run synthesis on the int8 version and map the multipliers onto DSP blocks
- [ ] Pack four int8 results per output beat
- [ ] Formally prove the control and stream assertions instead of only simulating them
- [ ] Run it on the board with the ARM cores and DMA, and measure real throughput
- [ ] Deeper banks, where block RAM should start to win
