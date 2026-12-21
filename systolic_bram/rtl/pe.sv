module pe #(
    parameter WIDTH = 8, // int8 operands
    parameter ACC_WIDTH = 32 // int32 accumulate: 16-bit product + 16 bits headroom = 2^16 accumulations
)(
    input logic clk,
    input logic rst,
    input logic clr, // clears only after a final tile, so partial sums carry across tiles

    input logic signed [WIDTH-1:0] a_in,
    input logic signed [WIDTH-1:0] b_in,
    output logic signed [WIDTH-1:0] a_out,
    output logic signed [WIDTH-1:0] b_out,

    output logic signed [ACC_WIDTH-1:0] accumulator
);

always_ff @(posedge clk) begin
    if (rst || clr) begin
        accumulator <= '0;
        a_out <= '0;
        b_out <= '0;
    end
    else begin
        // every operand is signed, so the product sign-extends to ACC_WIDTH before the add.
        // one unsigned operand would make the whole expression unsigned and zero-extend instead
        accumulator <= accumulator + (a_in * b_in);
        a_out <= a_in;
        b_out <= b_in;
    end
end

endmodule
