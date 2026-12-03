"""Electrical test fixture emitted into the simulation output directory."""
FIXTURE = r'''
`timescale 1ps/1ps
module FpgaBoardFixture(input wire reset_n, brownout, wake_button, boot_switch,
    input wire [11:0] inputs, input wire [39:0] external_enable, external_data,
    input wire gpio_bias, output wire [39:0] observed, drive,
    output wire [3:0] led, output wire vadj_en, output wire [1:0] set_vadj,
    output wire package_reset_n, output wire [11:0] package_supply_mv);
    bit sysclk;
    always #5000 sysclk = !sysclk;
    tri [39:0] pins;
    nexys_video_top board(.sysclk(sysclk), .cpu_reset_n(reset_n),
        .brownout_button(brownout), .vadj_en(vadj_en), .set_vadj(set_vadj),
        .led(led), .inputs(inputs[11:3]), .pads(pins));
    for(genvar i=0; i<40; ++i) begin
        assign pins[i] = external_enable[i] ? external_data[i] : 1'bz;
        assign drive[i] = !board.pad[i].io.T;
    end
    // On-board resistors join BTNC and SW0 directly to their package pads.
    assign (pull1,pull0) pins = {1'bz,wake_button,{35{1'bz}},boot_switch,2'bzz};
    assign (weak1,weak0) pins = {4'bzzzz, 1'b0, pins[36], {30{1'bz}}, gpio_bias, 1'bz, gpio_bias, 1'bz};
    assign observed = pins;
    assign package_reset_n = board.core.rst_n;
    assign package_supply_mv = board.core.model_supplyMv;
    // Independent edge counts bind the board clocks to the phase assumptions
    // used in the physical POR and memory checks. Sample after the flops settle.
    integer raw_edges = 0;
    always @(posedge board.raw48)
        if (board.clock_ready) raw_edges <= raw_edges + 1;
        else raw_edges <= 0;
    always @(negedge board.raw48) begin
        if (board.por_ref !== ((raw_edges / 24) % 2 != 0) ||
            board.lf !== ((raw_edges / 732) % 2 != 0) ||
            board.board_up !== (raw_edges >= 1440000))
            $fatal(1, "Board startup or reference edge mismatch at %0d", raw_edges);
    end
    // Fault control isolates the test writer. Functional stores and the
    // external JTAG checker are identical for positive and negative runs.
    initial if ($test$plusargs("bist_block_writes"))
        force board.core.soc.digital._subsystem_sramTest_write = 1'b0;
endmodule
'''
