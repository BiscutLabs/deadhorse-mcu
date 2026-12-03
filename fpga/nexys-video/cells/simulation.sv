`ifdef SIMULATION
`timescale 1ps/1ps
module BUFG(input wire I, output wire O);
    assign O = I;
endmodule

module BUFGCE #(parameter SIM_DEVICE="7SERIES")(input wire I, CE, output wire O);
    bit enabled;
    always_latch if (!I) enabled = CE;
    assign O = I & enabled;
endmodule

module IOBUF(input wire I, T, output wire O, inout wire IO);
    assign IO = T ? 1'bz : I;
    assign O = IO;
endmodule

// This fixture models the single MMCM configuration used by the board.
// Edges use absolute deadlines to avoid accumulated fractional-period error.
module MMCME2_BASE #(
    parameter real CLKIN1_PERIOD=10.0, CLKFBOUT_MULT_F=48.0,
                   CLKOUT0_DIVIDE_F=20.0,
    parameter integer DIVCLK_DIVIDE=5
) (input wire CLKIN1, CLKFBIN, RST, PWRDWN,
   output wire CLKFBOUT, CLKOUT0, LOCKED);
    bit divided;
    integer edges = 0;
    always @(posedge CLKIN1 or posedge RST or posedge PWRDWN)
        if (RST || PWRDWN) edges <= 0;
        else if (edges < 32) edges <= edges + 1;
    assign LOCKED = edges == 32;
    assign CLKFBOUT = CLKIN1;
    initial begin
        if (CLKIN1_PERIOD != 10.0 || CLKFBOUT_MULT_F != 48.0 ||
            CLKOUT0_DIVIDE_F != 20.0 || DIVCLK_DIVIDE != 5) $fatal;
        forever begin
            #10417 divided = ~divided;
            #10416 divided = ~divided;
            #10417 divided = ~divided;
        end
    end
    assign CLKOUT0 = divided && LOCKED;
endmodule
`endif
