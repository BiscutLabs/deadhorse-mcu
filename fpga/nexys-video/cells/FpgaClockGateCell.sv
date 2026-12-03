module FpgaClockGateCell(input wire I, CE, output wire O);
    BUFGCE #(.SIM_DEVICE("7SERIES")) gate (.I(I), .CE(CE), .O(O));
endmodule
