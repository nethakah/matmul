# matmul

A matrix multiply accelerator in SystemVerilog, built three ways, each one fixing the last one's limitation. All three share the same AXI4-Stream interface and the same cocotb testbench, and I took each one through synthesis and implementation on the ZCU104's FPGA (XCZU7EV) to see what it actually costs.

1. `sequential/`: one multiply-accumulate unit does everything, about N³ cycles.
2. `systolic_reg/`: an NxN grid of processing elements with operands in registers, about 3N cycles.
3. `systolic_bram/`: the same grid with operands in banked memory, generalized to MxN times NxK, about M+N+K cycles.

## How the systolic array works

Matrix A streams in from the left and matrix B from the top. Each processing element multiplies the two values it receives, adds the result to its own running sum, and passes both values on to its neighbors a cycle later. Because every hop costs exactly one cycle, the right values meet at the right element at the right time without any central scheduling. Each element only talks to its neighbors, so the array scales without long wires, and each one ends up holding one entry of the result.

## What I found

- Banked memory beats registers: fewer LUTs, about 30% fewer flip-flops, and a higher clock at every N≥8 (398 MHz at N=8).
- Clock speed drops as the array grows on all three.
- N=64 doesn't fit. Both systolic versions need about 464k LUTs against 230,400 on the chip, so the processing element count is the limit, not storage.
- Vivado builds the 8-bit multipliers out of LUTs instead of DSP blocks.
- Forcing the banks into block RAM loses at these sizes, because each bank is too small to use a block RAM well.

Full numbers are in [docs/results.md](docs/results.md).

## Running it

Needs Icarus Verilog, cocotb and Vivado 2019.2.

Simulate, 100 random tests with backpressure against a Python golden model:

```
cd systolic_bram    # or sequential/ or systolic_reg/
make
```

Synthesize one config, or sweep all of them, from the repo root:

```
vivado -mode batch -source fpga/scripts/run_ooc.tcl -tclargs systolic_bram 8
bash fpga/scripts/sweep.sh
```

## Not done yet

- [ ] Run it on the board with the ARM cores and DMA, and measure real throughput
- [ ] Deeper banks, where block RAM should start to win
- [ ] Edge case tests: identity, all-max values (accumulator width), all-zeros
