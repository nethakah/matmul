A matrix multiply engine for an FPGA (Xilinx ZCU104), written in SystemVerilog. Two matrices stream in, a grid of small multipliers works on them all at once, and their product streams out.

I built it three ways, and each one fixes the last one's problem. `sequential` has one multiplier, so it's tiny but slow. `systolic_reg` is a full grid, but it keeps both matrices in registers. `systolic_bram` moves them into banked memory, and the matrices don't have to be square.

It works in simulation and it's been through Vivado, but it hasn't run on the board yet. Inputs are 8-bit unsigned for now.

![datapath](docs/datapath.png)

1. load takes in one number per cycle, all of A and then all of B.
2. The banks hold one row of A or one column of B each, so the grid can read all of them at once.
3. feed starts each row and column one cycle after the last, so the right numbers meet in the grid.
4. The PE array does the math. A moves right, B moves down, and every PE multiplies the pair it sees and adds it to its total.
5. output streams the totals out, row by row.
6. control is the FSM below.

If `s_axis_tlast` doesn't land on the last number, `frame_error` goes high and stays high until reset.

## Results
`systolic_bram` at 8x8, placed and routed on its own with Vivado 2019.2.

| | |
| :-- | :-- |
| Clock | 398 MHz |
| LUTs | 7,408 (3.2%) |
| Registers | 2,322 (0.5%) |
| Block RAM | 0 (the banks are small enough for LUTs) |
| DSPs | 0 |

All three, as LUTs and clock:

| | sequential | systolic_reg | systolic_bram |
| :-- | :-- | :-- | :-- |
| 8x8 | 710, 328 MHz | 7,547, 351 MHz | 7,408, 398 MHz |
| 16x16 | 1,993, 260 MHz | 29,740, 305 MHz | 28,860, 359 MHz |
| 32x32 | 7,348, 214 MHz | 121,739, 238 MHz | 116,305, 276 MHz |

At 64x64 the grid needs about twice the LUTs the chip has. The summaries are in [fpga/results](fpga/results).

## FSM

![control FSM](docs/control_fsm.png)

- `loaded`: both matrices are in.
- `compute_busy`: runs the grid, then streams the results out.
- `compute_done`: the last result was taken.
- `clear`: resets the counters and totals for the next pair. Unlike reset, it leaves `frame_error` alone.

## Running it
You need Icarus Verilog and cocotb. This runs 100 random pairs back to back against a Python model, with random stalls on the output.
```
cd systolic_bram && make
```

For other sizes, where A is M x N and B is N x K:
```
make clean && make M=2 N=3 K=5
```
M + K has to be at least 4. Below that the output starts too early and the results are wrong.

The Vivado build, for one version and size:
```
vivado -mode batch -source fpga/scripts/run_ooc.tcl -tclargs systolic_bram 8
```

The design choices and bugs are in [docs/log.md](docs/log.md).

## Roadmap
Done:
- [x] One multiplier
- [x] Systolic array
- [x] Banked memory and matrices that aren't square
- [x] AXI4-Stream in and out
- [x] Vivado results for all three, 4x4 to 32x32

Next:
- [ ] Fix 1x1, 1x2 and 2x1 results
- [ ] Signed int8
- [ ] Running on the ZCU104 over AXI-DMA
