// checks the LOAD/COMPUTE sequencer
module control_sva (
    input logic clk,
    input logic rst,
    input logic loaded,
    input logic compute_done,
    input logic compute_busy,
    input logic clear
);

default clocking cb_ctrl @(posedge clk); endclocking

// clear ends COMPUTE: the very next cycle is LOAD. clear only comes from COMPUTE and LOAD never
// drives it, so this also makes clear a one-cycle pulse without a separate check
p_clear_ends_compute: assert property (disable iff (rst) clear |=> !compute_busy)
    else $error("still in COMPUTE after clear");

// clear only ends a COMPUTE phase, and only once the datapath says it's done
p_clear_after_done: assert property (disable iff (rst) clear |-> compute_busy && compute_done)
    else $error("clear without a finished compute phase");

// once computing, stay computing until done (no early exit)
p_compute_holds: assert property (disable iff (rst) compute_busy && !compute_done |=> compute_busy)
    else $error("left COMPUTE before compute_done");

// no early start: stay in LOAD until the whole frame is in
p_wait_for_load: assert property (disable iff (rst) !compute_busy && !loaded |=> !compute_busy)
    else $error("COMPUTE started before the frame was loaded");

// loading finished starts a compute phase on the next cycle
p_loaded_starts: assert property (disable iff (rst) loaded && !compute_busy |=> compute_busy)
    else $error("loaded but COMPUTE did not start");

endmodule
