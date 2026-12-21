// checks one processing element. bound into every pe instance by binds.sv
module pe_sva #(
    parameter WIDTH = 8,
    parameter ACC_WIDTH = 32
)(
    input logic clk,
    input logic rst,
    input logic clr,
    input logic signed [WIDTH-1:0] a_in,
    input logic signed [WIDTH-1:0] b_in,
    input logic signed [WIDTH-1:0] a_out,
    input logic signed [WIDTH-1:0] b_out,
    input logic signed [ACC_WIDTH-1:0] accumulator
);

default clocking cb_pe @(posedge clk); endclocking

// one extra bit: if the true sum needs it, the 32-bit accumulator just wrapped
logic signed [ACC_WIDTH:0] next_sum;
assign next_sum = accumulator + (a_in * b_in);

// rst or clr leaves a clean PE: zero sum, nothing in flight
p_clear_zeroes: assert property ((rst || clr) |=> accumulator == 0 && a_out == 0 && b_out == 0)
    else $error("PE not zeroed after rst/clr");

// operands move exactly one hop per cycle, which is what lines up the systolic skew
p_passthrough: assert property (disable iff (rst || clr) 1'b1 |=> a_out == $past(a_in) && b_out == $past(b_in))
    else $error("PE passthrough is not a one-cycle register");

// the accumulator never wraps, across any number of tiles
p_no_overflow: assert property (disable iff (rst || clr) next_sum[ACC_WIDTH] == next_sum[ACC_WIDTH-1])
    else $error("PE accumulator overflowed: %0d + %0d * %0d", accumulator, a_in, b_in);

endmodule
