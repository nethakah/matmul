## Goal

Build a matrix-multiply accelerator in SystemVerilog, implemented at three points on
the area/throughput curve, verified in simulation and characterized on real silicon.
The progression is the deliverable: each version addresses a concrete limitation of
the previous one.

---

## Phase 1 — Sequential baseline

Single MAC unit, N^3 cycles, matrices held in register arrays. AXI4-Stream slave for
loading, AXI4-Stream master for results.

**D-01: Stream results as computed rather than buffering the output matrix.** The
sequential design produces C elements serially in row-major order, which is already
the output order, so no output buffer is needed.

**D-02: Counter width needs an overflow bit.** `load_cnt` sized
`[$clog2(2*N*N)-1:0]` wraps at 2N^2-1 and never reaches the terminal count.
Corrected to `[$clog2(2*N*N):0]`. Applied to every terminal-count comparison
thereafter.

**Verification.** cocotb + Icarus with a Python golden model, 100 randomized trials.
Randomized per-cycle backpressure on the output stream: the collected result must be
bit-identical regardless of stall pattern.

**Learned: testbench edge discipline.** Drive inputs before the clock edge (the DUT
samples at the edge), read outputs after (they reflect that edge). Both must
reference the same edge or the handshake check describes two different cycles. This
is the testbench-side shadow of non-blocking read-old/write-new.

---

## Phase 2 — Systolic array (register storage)

N x N grid of output-stationary processing elements. Each PE owns one output element
and performs one MAC per cycle; A flows left-to-right, B flows top-to-bottom.

**D-03: Register the PE passthroughs rather than wiring them combinationally.** The
one-cycle-per-hop delay *is* the skew that makes matching operands rendezvous at the
correct PE. Correct global timing emerges from a purely local rule, with no central
scheduler — which is why the architecture scales.

**D-04: Skew schedule.** `a_edge[i] = A[i][t-i]` when `0 <= t-i < N`, else 0;
`b_edge[j] = B[t-j][j]` likewise. Row i delayed i cycles, column j delayed j.
Padding cycles feed zero, so the accumulator is unaffected.

**BUG: unsigned subtraction wraparound.** The naive window check
`t-i >= 0 && t-i < N` is broken for unsigned counters — the first condition is always
true and `t-i` wraps to a large value when `i > t`. Fixed by testing `t >= i` first,
which guards the subtraction.

**BUG: array accumulated during the load phase.** The combinational feed was live
whenever `t` was valid, including while matrices were streaming in, so PE(0,0)
summed extra terms. Fixed by gating the feed on `compute_busy`.

**BUG: registered output skewed the stream.** Back-to-back streaming exposed a
one-cycle lag between the registered `tdata`/`tvalid` and the counter driving them,
producing a duplicated first beat and a shifted result. The sequential version never
hit this because it produced results with gaps.

**D-05: Keep the output registered and fix the advance logic** rather than driving it
combinationally. Registered outputs give a clean timing boundary for closure. The
pattern: `tvalid` doubles as a slot-full flag; the register loads the next element
only when the current beat is accepted, and holds otherwise. `out_cnt` consequently
means "next element to load" and leads by one.

**D-06: Detect completion via `tlast` transferring**, not by counting, tying
end-of-operation to the protocol's own last-beat marker.

**Learned: latency is ~3N.** PE(i,j) takes its last term at cycle `i + j + (N-1)`;
the bottom-right corner dominates at `3(N-1)`. Three ~N contributions: skew ramp-in,
propagation to the far corner, accumulation.

---

## Phase 3 — Banked memory

Operand storage moved from flip-flops into a banked memory array so the design scales
beyond what register arrays permit.

**D-07: Infer memory via a synchronous read** (`rdata <= mem[raddr]` inside
`always_ff`). A combinational read infers a different primitive. The memory array is
deliberately not reset — resetting it defeats block-RAM inference, and it is
unnecessary because memory is write-before-read.

**D-08: Bank by access pattern.** One memory has one read port and yields one value
per cycle, but the systolic feed needs N per cycle. Storage is split into
independently addressed banks — A by row, B by column — read in parallel. The
required bandwidth dictates the banking.

**D-09: Pipeline the feed around the one-cycle read latency.** Three blocks: present
addresses per the skew schedule; register a valid flag so it arrives with the late
data; mask out-of-window reads to zero.

**BUG: prefetching with `t+1` dropped the first diagonal.** Its address would have
needed presenting at `t = -1`. Fixed by presenting diagonal `t`'s address at cycle
`t`; the array consumes it at `t+1`, shifting the whole timeline one cycle later,
absorbed by the drain threshold.

---

## Phase 4 — Generalization to MxN * NxK

**D-10: Generalize only the banked version.** The other two remain square as
documented baselines; generalizing a non-scaling design adds nothing.

Three independent parameters: M = grid rows, K = grid columns, N = contraction length
(MACs per PE). The PE is unchanged. Drain becomes `M+K+N-3`, derived from
`i+j+(N-1)` at the bottom-right PE.

**Dimension traps:** the feed window length is always N (the contraction), not the
grid size; the output stride is K, not N; B is banked over K where A is over N.
Square case M=N=K retained as a regression guard.

---

## Phase 5 — Deployment preparation

**D-11: Remove the `ops_val`/`ops_rdy`/`res_val`/`res_rdy` sideband.** It was a
non-standard bolt-on with no driver on a DMA-fed system — AXI DMA drives only
`tdata`/`tvalid`/`tready`/`tlast`. All three versions are now pure AXI4-Stream
blocks: push M*N + N*K bytes in, receive M*K results out framed by `tlast`.

**D-12: Add a per-operation `clear` distinct from `rst`.** The design was
single-shot: PE accumulators, `load_cnt`, and `compute_done` persisted across
operations, so operation two accumulated on top of operation one. Reset is
infrastructure (asserted once at bringup); clear is functional (asserted between
operations). Control emits a one-cycle Mealy pulse on the COMPUTE -> LOAD transition;
the datapath reinitializes its counters and the pulse is threaded down to every PE.

Memory contents are deliberately not cleared — write-before-read means the next
operation overwrites everything it will read.

**D-13: Self-sequencing control.** Two states. LOAD advances to COMPUTE on `loaded`;
COMPUTE returns to LOAD on `compute_done`, pulsing `clear`. No external start signal,
so the block runs continuously under DMA.

**Verification change: reset once, then run 100 back-to-back operations.** The
previous per-trial reset masked all of the above — it is not a condition the board
can reproduce.

**Repo restructured** into `<version>/rtl/` and `<version>/tb/`, plus a shared
`fpga/` for constraints, scripts, and results.

---

## Phase 6 — FPGA characterization

Out-of-context synthesis and implementation on Xilinx Zynq UltraScale+ (XCZU7EV-2),
Vivado 2019.2, scripted in TCL and swept across three architectures at N = 4…64.

**D-14: Out-of-context synthesis.** The accelerator is intended as a DMA-fed block,
not a pinned-out top-level design, so OOC is the right methodology — it skips I/O
buffer insertion and pin assignment rather than inventing an arbitrary pin mapping
that would distort boundary timing. Fmax is derived from worst negative slack against
an aggressive 500 MHz constraint, so one run per configuration suffices instead of
binary-searching the clock period.

**D-15: Consume `s_axis_tlast` as a frame-integrity check.** Loading completion is
counter-driven, so `tlast` was declared but unused — Vivado flagged the unconnected
port. Cross-checking it against the expected final beat latches `frame_error` when
the sender's frame boundary disagrees with the internal count, turning a dropped or
extra beat from silent data corruption into a visible flag.

The check immediately caught a testbench bug: `tlast` was asserted at the end of
*each matrix* rather than at the end of the frame (A followed by B). The RTL was
correct; the stimulus was not — exactly the class of silent protocol mismatch the
check exists to expose.

A second bug followed: `frame_error` was initially cleared in the per-operation
`clear` branch rather than in `rst`, leaving it undefined from power-on and wiping
any error at the start of the next operation. Corrected to reset only on `rst`. This
reinforces the reset/clear split from D-12 — `clear` reinitializes per-operation
state, `rst` initializes everything, and sticky error flags belong only to the latter.

**D-16: Measured, then rejected, forced block-RAM inference.** Synthesis maps the
operand banks to LUTRAM by default. Overriding with `ram_style = "block"` confirms
the banking architecture maps cleanly onto real memory primitives (BRAM count is
exactly 2N, one per bank) but costs 24–89 MHz at every size and *increases* LUT count
at N<=8. A bank holds only N words of 8 bits against an 18 kbit RAMB18, so the blocks
are under 1% utilized and the fabric savings never materialize, while the fixed
column placement of block RAM lengthens the operand path and adds read setup delay.
Kept the default mapping; retained both datasets since the comparison is itself the
result.

**Findings.** systolic_bram dominates systolic_reg on both area and frequency at
N>=8. Fmax degrades monotonically with N across all three architectures. Both
systolic variants exceed device capacity at N=64, requiring ~464k LUTs against
230,400 available; synthesis completes but placement fails DRC on over-utilization.
That both fail identically shows the design is compute-bound rather than
storage-bound — the N^2 PE count dominates area, so banking improves efficiency
without moving the capacity ceiling. No DSP inference at WIDTH=8.

---

## Phase 7 - int8 inference mode

Turned `systolic_bram` into the kind of engine quantized models run on: signed int8
in, int32 accumulate, tiling for matrices bigger than the array, and an int8 output
path so results can feed the next layer. `sequential/` and `systolic_reg/` stay as
the unsigned baselines.

**D-17: Signed int8 operands, fixed 32-bit accumulators.** Quantized weights and
activations are signed, so the PE ports are `signed`. The old accumulator width,
`2*WIDTH+$clog2(N)`, was sized for exactly N products, which stops being true once
sums carry across tiles. 32 bits is the standard: a signed 8x8 product needs 16 bits
(largest is -128 x -128 = 16,384), leaving 16 bits of headroom, so 2^16 products
before overflow. `N` is gone from the PE since it only sized the accumulator.

**Learned: one unsigned operand makes the whole expression unsigned.** In
`accumulator + (a_in * b_in)` every operand has to be signed or the 8-bit values get
zero-extended to 32 bits and -1 becomes 255. It compiles cleanly and is only wrong on
negative inputs. Verified by dropping `signed` from `b_in`: every test fails.

**Learned: unpacked array ports need identical element types, signedness included.**
Icarus rejected connecting the datapath's unsigned `a_edge` to the array's signed
port. Packed ports would just copy bits; unpacked arrays don't.

**D-18: Tiling along the shared dimension, flagged by `s_axis_tuser`.** The array
holds N of the shared dimension, so a longer reduction runs as several operations
and the PEs keep their sums between them. `tuser` is sampled on the first beat and
latched as `last_tile`. A partial tile (`tuser=0`) computes, emits nothing and
returns to LOAD with the sums intact. The last tile (`tuser=1`) streams the result
and is the only thing that clears the accumulators. This splits D-12's `clear` in
two: the counters still reinitialize every operation, the accumulators only after a
last tile (`acc_clr = clear && last_tile`). With `tuser` tied high the block behaves
exactly like before. Bigger outputs are handled by the driver: the tests run a 16x16
by 16x16 multiply on a 4x4 array as 16 output tiles, each reduced over 4 tiles.

Passthrough registers are deliberately not cleared between partial tiles. Every
co-located (a, b) pair in an output-stationary array is a matching pair, all of
those land before compute ends, and the load phase (M*N + N*K cycles) outlasts the
K-1 or M-1 cycles stale operands need to drain out the edges.

**Open decision: where `tuser` comes from on the board.** D-11 removed sideband
because AXI DMA only drives `tdata`/`tvalid`/`tready`/`tlast`. The RTL is the same
whether `tuser` comes from the DMA or from a CSR wired to that input, so this gets
decided at deployment.

**D-19: Requantize int32 to int8 on the output path.** `out = saturate(round(acc *
rq_mult / 2^rq_shift))` to [-128, 127], selected by `rq_en`. Round half up: add half
the divisor, then arithmetic shift. `rq_mult` is 16-bit unsigned so it fits the
DSP48E2's 18-bit port after zero extension; `rq_shift` is 5 bits since 31 is enough
to scale down any 32-bit sum. Config is quasi-static (only changed between
operations) and is plain ports for now, a CSR later. Results go out sign-extended in
the same 32-bit lane, which wastes 3/4 of the output bandwidth in requant mode.

**Learned: `>>>` is only arithmetic on a signed operand.** `>>` always shifts in
zeros. Swapping in `>>` breaks requantization of every negative result.

**D-20: SVAs bound in, run under Verilator.** Icarus doesn't support concurrent
assertions, so the checkers live in `sva/` as separate modules attached with `bind`
and `.*`, and only compile under `make SIM=verilator`. The RTL files stay untouched.
Started with 16 properties (expanded to 40 in D-21): AXI4-Stream hold rule on the output, no loading during compute,
partial tiles stay silent, `tuser` constant within a frame, counter bounds, `tlast`
ends the operation, requant output inside int8, requant config stable during an
operation, PE clear/passthrough/no-overflow, and the LOAD/COMPUTE handshake.
`disable iff (rst)` is written into each property instead of a `default disable iff`,
which older Verilator versions reject.

The first Verilator run caught a testbench bug, not an RTL one: the test wrote the
next requant config as soon as the last result beat was accepted, but the engine
stays in COMPUTE for a couple more cycles. Harmless here, but a real driver has to
wait for idle (`s_axis_tready` back high) before touching config. Same class of
mismatch D-15 caught.

**Verification.** cocotb against the Python golden model, now seven tests: random
single tiles, int8 corner cases (all -128, -128 x 127, all zeros, identity,
alternating signs), tiled reductions of 2..8 tiles including worst-case magnitude,
the 16x16x16 tiled multiply, requantization (calibrated scales, forced saturation,
random scales, exact .5 ties), bad frames (early and missing `tlast`), and a random
mix with no reset in between. Random gaps on the input stream and random
backpressure on the output. The requant golden model uses exact fractions instead
of add-and-shift so it can't share a rounding bug with the RTL. Passes on Icarus and
on Verilator with every assertion live, at 4x4x4, 8x4x6, 3x5x2, 6x8x4, 1x4x4, 4x4x1
and 2x2x2. Bug-injection results are in D-21.

**D-21: An assertion for every behavior that can actually fail, and nothing that can't.**
Audited the first 16: none was a tautology, but whole behaviors had no checker. Added
25 and dropped one, 40 properties total (the edge and PE checks are generated per
edge and per PE):

- Reset leaves the engine idle, ready, error-free and in single-tile mode.
- `load_cnt` steps exactly once per accepted beat and holds otherwise; ready again
  right after `clear`; the frame count holds through COMPUTE.
- `frame_error` rises exactly on a `tlast` mismatch, for no other reason, and only
  reset lowers it. The D-15 bug had no checker and no test ever sent a bad frame.
- `last_tile` comes from the first beat and nothing else moves it.
- Output only during COMPUTE, `tlast` on exactly the M*K-th beat, `compute_done` only
  inside COMPUTE.
- Array edges carry zeros unless the previous cycle was COMPUTE (the Phase 2 bug), and
  every sum holds still outside COMPUTE. The second one checks what D-18 only argued:
  partial sums survive the next load and nothing stale is still in flight.
- Exact latency: first result, or a partial tile's done, lands M+N+K-2 COMPUTE cycles
  in. Functional tests pass if this slips, so this is the performance regression check.
- Requant algebra on every result in line, independent of the golden model: 0 maps to
  0, the sign never flips, scale 1 leaves int8 values alone and saturates the rest.
- No early start: LOAD holds until the frame is in.

Dropped `p_clear_pulse` (clear lasts one cycle). `clear` is set in the same branch
that moves the FSM to LOAD, and LOAD never drives it, so it can only stay high if
that transition breaks. Replaced it with `clear |=> !compute_busy`, which checks the
transition directly and implies the pulse. It was also the only assertion no injected
bug could fire.

New stimulus so the new checks aren't vacuous: a bad-frame test, random gaps on the
input stream (the hold side of `load_cnt` never ran before), and reset held for three
edges. The one-edge reset was a testbench bug the assertions found: the clock's first
edge lands at time 0, so reset only covered the edge where everything initializes,
and `p_last_tile_frozen` saw `last_tile` move.

**Learned: an assertion that never sees its trigger proves nothing.** The `frame_error`
checks would have passed forever without a bad-frame test. Bug injection is how you
know: if no bug can make an assertion fire, either the stimulus never reaches it or it
can't fail.

**Learned: Verilator stops at the first failed assertion.** Running with
`PLUSARGS=+verilator+error+limit+100000` reports every assertion a bug trips instead of
just the first, which is how an assertion that always loses the race to another one
can still be shown to fire.

Broke it on purpose 38 ways, each run with assertions on. Every bug was caught, and
every one of the 40 assertions fired on at least one bug.

| Injected bug | Tests | Assertions |
|---|---|---|
| `b_in` unsigned | 7/7 fail | none, data-only |
| accumulators cleared after every tile | tiled tests fail | none, data-only |
| no rounding in requant | requant tests fail | none, data-only |
| `>>` instead of `>>>` | requant tests fail | `p_rq_sign` |
| no positive saturation | requant tests fail | `p_rq_range`, `p_rq_saturate` |
| 16-bit accumulator | 7/7 fail | `p_no_overflow` |
| output ignores `tready` | 7/7 fail | `p_m_hold` |
| PE passes the wrong operand | 7/7 fail | `p_passthrough` |
| clear keeps the sum | 7/7 fail | `p_clear_zeroes` |
| partial tile emits | fail | `p_partial_silent` |
| `tready` high during compute, or always | 7/7 fail | `p_no_load_in_compute`, `p_load_bound`, `p_load_count_step` |
| `clear` pulsed in LOAD | fail | `p_clear_after_done` |
| COMPUTE exits before done | 7/7 fail | `p_compute_holds`, `p_clear_after_done`, `p_sums_frozen` |
| `clear` without the move to LOAD | 7/7 fail | `p_clear_ends_compute` |
| COMPUTE starts early / never starts | 7/7 fail | `p_wait_for_load` / `p_loaded_starts` |
| no `compute_done` after `tlast` | 7/7 fail | `p_tlast_done`, `p_out_bound` |
| `tlast` never sent / one beat early | 7/7 fail | `p_tlast_position`, `p_out_bound` |
| `tvalid` left high into LOAD | 7/7 fail | `p_valid_in_compute` |
| `compute_done` not cleared | 7/7 fail | `p_done_in_compute`, `p_sums_frozen` |
| `load_cnt` steps by 2 | 7/7 fail | `p_load_count_step` |
| `load_cnt` counts without `tvalid` | 7/7 fail | `p_load_count_hold`, `p_frame_error_cause` |
| `load_cnt` not reset by clear | 7/7 fail | `p_ready_after_clear` |
| `load_cnt` lost during COMPUTE | fail | `p_loaded_in_compute` |
| `last_tile` inverted | 7/7 fail | `p_last_tile_latch` |
| `frame_error` cleared by clear / never set / inverted | bad-frame test fails | `p_frame_error_sticky` / `_set` / `_cause` |
| `tuser` changes mid-frame | **pass** | `p_tuser_stable` |
| config written before idle | **pass** | `p_rq_cfg_stable` |
| `last_tile` set by clear | **pass** | `p_last_tile_frozen` |
| one extra COMPUTE cycle | **pass** | `p_result_latency`, `p_partial_latency`, `p_t_bound` |
| A edge fed during load | **pass** | `p_no_feed_a` |
| B edge fed during load | **pass** | `p_no_feed_b` |
| requant adds 1 at shift 0 | **pass** | `p_rq_identity`, `p_rq_zero` |
| `last_tile` resets low | **pass** | `p_reset_idle` |

8 bugs pass every functional test and only an assertion catches them. The edge-feed
ones are the Phase 2 bug half put back: one side leaks into the array during load but
only ever meets zeros from the other, so no result changes. Latent, invisible to the
golden model, caught by `p_no_feed_a`/`p_no_feed_b`. The 3 caught only by tests are
pure data-value bugs, which is the golden model's job.

**Known limit (pre-existing): shapes with M+N+K <= 4 fail.** The drain threshold
`M+N+K-3` gets to the result read before the last product lands. The original design
fails the same way at 1x1x1, so it predates this phase.

**Learned: Icarus 12 drops 2D unpacked array ports to X.** Ubuntu's Icarus 12 failed
the unchanged original design (`m_axis_tdata` all X) because `ab_out` crosses a port
as `[0:M-1][0:K-1]`. Icarus 13 handles it. Worth knowing before trusting a failure on
another machine.

---

## Open

- Re-run synthesis on the int8 version. The numbers in `docs/results.md` are from the
  unsigned design; the wider accumulators and the requant multiply change area and
  likely Fmax. The requant multiply is combinational on the output path and is the
  first candidate for a pipeline stage.
- Map the PE multipliers to DSP48E2 blocks and compare against the LUT mapping.
- Pack four int8 results per output beat in requant mode.
- Formal: prove the control, stream and tile properties for all inputs with
  SymbiYosys on a shrunk config (2x2x2, 4-bit). The input rules (`tuser` stable,
  config only between operations) become `assume`s there.
- Deploy to hardware: package as IP, build a block design with the Zynq PS and AXI
  DMA, and measure end-to-end throughput. Requant config and the tile flag become
  AXI-Lite CSRs there. Currently blocked on board access.
- Explore deeper banks (larger WIDTH or tiled operands) where block RAM would become
  the better mapping.
