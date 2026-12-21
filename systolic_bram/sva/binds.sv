// attaches the checkers to the design without touching the RTL files. .* wires every port
// to the same-named signal inside the target, including internal ones like load_cnt and last_tile
bind pe pe_sva #(.WIDTH(WIDTH), .ACC_WIDTH(ACC_WIDTH)) u_pe_sva (.*);
bind control control_sva u_control_sva (.*);
bind datapath datapath_sva #(.M(M), .N(N), .K(K), .WIDTH(WIDTH), .ACC_WIDTH(ACC_WIDTH), .RQ_MULT_WIDTH(RQ_MULT_WIDTH), .RQ_SHIFT_WIDTH(RQ_SHIFT_WIDTH)) u_datapath_sva (.*);
