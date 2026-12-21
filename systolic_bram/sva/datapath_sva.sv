// checks the AXI4-Stream ports, the tile protocol, the array feed and the requantized output
module datapath_sva #(
    parameter M = 8,
    parameter N = 4,
    parameter K = 6,
    parameter WIDTH = 8,
    parameter ACC_WIDTH = 32,
    parameter RQ_MULT_WIDTH = 16,
    parameter RQ_SHIFT_WIDTH = 5
)(
    input logic clk,
    input logic rst,
    input logic s_axis_tvalid,
    input logic s_axis_tready,
    input logic s_axis_tlast,
    input logic s_axis_tuser,
    input logic [ACC_WIDTH-1:0] m_axis_tdata,
    input logic m_axis_tvalid,
    input logic m_axis_tlast,
    input logic m_axis_tready,
    input logic rq_en,
    input logic [RQ_MULT_WIDTH-1:0] rq_mult,
    input logic [RQ_SHIFT_WIDTH-1:0] rq_shift,
    input logic compute_busy,
    input logic compute_done,
    input logic clear,
    input logic loaded,
    input logic frame_error,
    input logic last_tile,
    input logic [$clog2(M*N + N*K):0] load_cnt,
    input logic [$clog2(M+N+K):0] t,
    input logic [$clog2(M*K):0] out_cnt,
    input logic signed [WIDTH-1:0] a_edge [0:M-1],
    input logic signed [WIDTH-1:0] b_edge [0:K-1],
    input logic signed [ACC_WIDTH-1:0] ab_out [0:M-1][0:K-1],
    input logic signed [ACC_WIDTH-1:0] raw_word,
    input logic signed [ACC_WIDTH-1:0] rq_word
);

default clocking cb_dp @(posedge clk); endclocking

localparam FRAME_BEATS = M*N + N*K; // A tile + B tile
localparam DRAIN = M+N+K-3; // last t value: the bottom-right PE takes its last term here (see D-10)
localparam RESULT_LATENCY = DRAIN + 1; // COMPUTE cycles until the first result or a partial tile's done

logic s_hs; // an input beat is transferred this cycle
logic m_hs; // an output beat is transferred this cycle
assign s_hs = s_axis_tvalid && s_axis_tready;
assign m_hs = m_axis_tvalid && m_axis_tready;

// checker-only model: COMPUTE cycles elapsed, 0 on the first COMPUTE cycle
logic [$clog2(M+N+K)+1:0] compute_cycles;
always_ff @(posedge clk) begin
    if (rst || !compute_busy)
        compute_cycles <= '0;
    else
        compute_cycles <= compute_cycles + 1;
end

////////// reset //////////

// coming out of reset: idle, ready for operands, no stale output or error, default single-tile mode
p_reset_idle: assert property ($fell(rst) |-> s_axis_tready && !compute_busy && !m_axis_tvalid && !frame_error && last_tile)
    else $error("not idle after reset");

////////// input side //////////

// load_cnt moves by exactly one per accepted beat and holds otherwise (clear resets it)
p_load_count_step: assert property (disable iff (rst) s_hs && !clear |=> load_cnt == $past(load_cnt) + 1)
    else $error("load_cnt did not step on an accepted beat");
p_load_count_hold: assert property (disable iff (rst) !s_hs && !clear |=> load_cnt == $past(load_cnt))
    else $error("load_cnt moved without an accepted beat");
p_load_bound: assert property (disable iff (rst) load_cnt <= FRAME_BEATS)
    else $error("load_cnt past the frame: %0d", load_cnt);

// no new operands accepted while the array is using the banks
p_no_load_in_compute: assert property (disable iff (rst) compute_busy |-> !s_axis_tready)
    else $error("s_axis_tready high during COMPUTE");

// the full frame stays counted until COMPUTE ends
p_loaded_in_compute: assert property (disable iff (rst) compute_busy |-> loaded)
    else $error("frame count lost during COMPUTE");

// every operation starts fresh: ready for the next frame right after clear
p_ready_after_clear: assert property (disable iff (rst) clear |=> s_axis_tready && load_cnt == 0)
    else $error("not ready for the next frame after clear");

// frame integrity: a tlast on the wrong beat (or missing on the last one) raises frame_error,
// and only reset can lower it (the D-15 bug was clear wiping it)
p_frame_error_set: assert property (disable iff (rst) s_hs && (s_axis_tlast != (load_cnt == FRAME_BEATS-1)) |=> frame_error)
    else $error("tlast mismatch did not raise frame_error");
p_frame_error_sticky: assert property (disable iff (rst) frame_error |=> frame_error)
    else $error("frame_error dropped without reset");
p_frame_error_cause: assert property (disable iff (rst) $rose(frame_error) |-> $past(s_hs && (s_axis_tlast != (load_cnt == FRAME_BEATS-1))))
    else $error("frame_error raised without a tlast mismatch");

////////// tile protocol //////////

// the tile flag is per operation: it must not change inside a frame
p_tuser_stable: assert property (disable iff (rst) s_hs && load_cnt != 0 |-> s_axis_tuser == last_tile)
    else $error("s_axis_tuser changed mid-frame");

// last_tile takes tuser from the first beat and nothing else moves it, so it can't
// change between the end of loading and the accumulator clear that depends on it
p_last_tile_latch: assert property (disable iff (rst) s_hs && load_cnt == 0 |=> last_tile == $past(s_axis_tuser))
    else $error("last_tile not latched from the first beat");
p_last_tile_frozen: assert property (disable iff (rst) !(s_hs && load_cnt == 0) |=> $stable(last_tile))
    else $error("last_tile changed outside the first beat");

// a partial tile never puts anything on the output stream
p_partial_silent: assert property (disable iff (rst) compute_busy && !last_tile |-> !m_axis_tvalid)
    else $error("partial tile emitted output");

////////// compute timing //////////

p_t_bound: assert property (disable iff (rst) t <= DRAIN)
    else $error("t ran past the drain point: %0d", t);

// exact latency: first result (or a partial tile's done) lands DRAIN+1 COMPUTE cycles in. functional
// tests pass even if this slips, so this is what catches a performance regression
p_result_latency: assert property (disable iff (rst) $rose(m_axis_tvalid) |-> compute_cycles == RESULT_LATENCY)
    else $error("first result after %0d COMPUTE cycles, expected %0d", compute_cycles, RESULT_LATENCY);
p_partial_latency: assert property (disable iff (rst) $rose(compute_done) && !last_tile |-> compute_cycles == RESULT_LATENCY)
    else $error("partial tile done after %0d COMPUTE cycles, expected %0d", compute_cycles, RESULT_LATENCY);

// compute_done only exists inside COMPUTE (clear must reset it)
p_done_in_compute: assert property (disable iff (rst) compute_done |-> compute_busy)
    else $error("compute_done outside COMPUTE");

////////// array feed and sums //////////

// the edges carry zeros unless the previous cycle was COMPUTE (one cycle for the bank read).
// the Phase 2 bug was the array accumulating while operands were still loading
genvar gi, gj;
generate
    for (gi=0; gi<M; gi++) begin : g_a_feed
        p_no_feed_a: assert property (disable iff (rst) !$past(compute_busy) |-> a_edge[gi] == 0)
            else $error("A edge %0d fed outside COMPUTE", gi);
    end
    for (gj=0; gj<K; gj++) begin : g_b_feed
        p_no_feed_b: assert property (disable iff (rst) !$past(compute_busy) |-> b_edge[gj] == 0)
            else $error("B edge %0d fed outside COMPUTE", gj);
    end

    // outside COMPUTE every sum holds still. this is what lets a partial tile's sums survive the
    // next load, and it also proves no stale operand is still in flight when COMPUTE ends
    for (gi=0; gi<M; gi++) begin : g_row
        for (gj=0; gj<K; gj++) begin : g_col
            p_sums_frozen: assert property (disable iff (rst) !compute_busy && !$past(compute_busy) |-> ab_out[gi][gj] == $past(ab_out[gi][gj]))
                else $error("sum [%0d][%0d] changed outside COMPUTE", gi, gj);
        end
    end
endgenerate

////////// output side //////////

// AXI4-Stream rule: once tvalid is up, it can't drop and the beat can't change until tready takes it
p_m_hold: assert property (disable iff (rst) m_axis_tvalid && !m_axis_tready |=> m_axis_tvalid && $stable(m_axis_tdata) && $stable(m_axis_tlast))
    else $error("m_axis beat changed or dropped while stalled");

// results only appear during COMPUTE
p_valid_in_compute: assert property (disable iff (rst) m_axis_tvalid |-> compute_busy)
    else $error("m_axis_tvalid outside COMPUTE");

// framing: tlast marks exactly the M*K-th result (out_cnt leads the beat on the bus by one)
p_tlast_position: assert property (disable iff (rst) m_axis_tvalid |-> m_axis_tlast == (out_cnt == M*K))
    else $error("tlast on result %0d of %0d", out_cnt, M*K);
p_out_bound: assert property (disable iff (rst) out_cnt <= M*K)
    else $error("out_cnt past the result matrix: %0d", out_cnt);

// the last result beat accepted ends the operation
p_tlast_done: assert property (disable iff (rst) m_hs && m_axis_tlast |=> compute_done)
    else $error("last result accepted but compute_done not raised");

////////// requantization //////////

// requant config is quasi-static: software may only change it between operations
p_rq_cfg_stable: assert property (disable iff (rst) compute_busy && $past(compute_busy) |-> $stable({rq_en, rq_mult, rq_shift}))
    else $error("requant config changed during an operation");

// requantized results are int8, sign-extended in the 32-bit lane
p_rq_range: assert property (disable iff (rst) m_axis_tvalid && rq_en |-> $signed(m_axis_tdata) >= -128 && $signed(m_axis_tdata) <= 127)
    else $error("requantized output out of int8 range: %0d", $signed(m_axis_tdata));

// algebra of the requant stage, checked every cycle on whatever result is next in line.
// independent of how the RTL computes it, and of the golden model
logic raw_ok; // raw_word indexes a real result (out_cnt == M*K points past the matrix)
assign raw_ok = out_cnt < M*K;

p_rq_zero: assert property (disable iff (rst) raw_ok && raw_word == 0 |-> rq_word == 0)
    else $error("requant of 0 gave %0d", rq_word);
p_rq_sign: assert property (disable iff (rst) raw_ok && rq_mult != 0 |-> (raw_word <= 0 || rq_word >= 0) && (raw_word >= 0 || rq_word <= 0))
    else $error("requant flipped the sign: %0d -> %0d", raw_word, rq_word);
p_rq_identity: assert property (disable iff (rst) raw_ok && rq_mult == 1 && rq_shift == 0 && raw_word >= -128 && raw_word <= 127 |-> rq_word == raw_word)
    else $error("scale 1 changed an int8 value: %0d -> %0d", raw_word, rq_word);
p_rq_saturate: assert property (disable iff (rst) raw_ok && rq_mult == 1 && rq_shift == 0 |-> (raw_word <= 127 || rq_word == 127) && (raw_word >= -128 || rq_word == -128))
    else $error("scale 1 did not saturate: %0d -> %0d", raw_word, rq_word);

endmodule
