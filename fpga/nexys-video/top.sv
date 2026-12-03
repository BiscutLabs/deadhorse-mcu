// Board clocking, regulator sequencing, and electrical I/O only.
`default_nettype none
module nexys_video_top (
    input wire sysclk, cpu_reset_n, brownout_button,
    output wire vadj_en, output wire [1:0] set_vadj,
    output wire [3:0] led,
    input wire [11:3] inputs,
    inout wire [39:0] pads
);
    wire feedback, feedback_global, mmcm48, raw48, locked;
    MMCME2_BASE #(.CLKIN1_PERIOD(10.0), .CLKFBOUT_MULT_F(48.0),
                  .DIVCLK_DIVIDE(5), .CLKOUT0_DIVIDE_F(20.0)) mmcm
        (.CLKIN1(sysclk), .CLKFBIN(feedback_global), .CLKFBOUT(feedback),
         .CLKOUT0(mmcm48), .LOCKED(locked), .RST(1'b0), .PWRDWN(1'b0));
    BUFG feedback_buf (.I(feedback), .O(feedback_global));
    BUFG raw_buf (.I(mmcm48), .O(raw48));

    // Release all board counters on the same qualified reference edge.
    reg lock_meta = 0, clock_ready = 0;
    always @(posedge raw48 or negedge locked) begin
        if (!locked) begin lock_meta <= 0; clock_ready <= 0; end
        else begin lock_meta <= 1; clock_ready <= lock_meta; end
    end

    // Startup assumptions at 48 MHz: 10 ms each for regulator discharge,
    // selected controls, and settled 3.3 V. Check rail on the actual breakout.
    reg [20:0] startup = 0;
    reg select33 = 0, regulator_on = 0, board_up = 0;
    // Keep the selector stable when loss of lock disables the regulator.
    always @(posedge raw48)
        if (clock_ready && startup == 479999) select33 <= 1;
    always @(posedge raw48 or negedge clock_ready) begin
        if (!clock_ready) begin
            startup <= 0;
            regulator_on <= 0;
            board_up <= 0;
        end else if (!board_up) begin
            startup <= startup + 1'b1;
            if (startup == 959999) regulator_on <= 1;
            if (startup == 1439999) board_up <= 1;
        end
    end
    assign set_vadj = {2{select33}};
    assign vadj_en = regulator_on;
    reg [9:0] lf_count = 0;
    reg [4:0] por_count = 0;
    reg lf_level = 0, por_level = 0;
    always @(posedge raw48) begin
        if (!clock_ready) begin
            lf_count <= 0; por_count <= 0; lf_level <= 0; por_level <= 0;
        end else begin
            if (lf_count == 731) begin lf_count <= 0; lf_level <= ~lf_level; end
            else lf_count <= lf_count + 1'b1;
            if (por_count == 23) begin por_count <= 0; por_level <= ~por_level; end
            else por_count <= por_count + 1'b1;
        end
    end
    wire lf, por_ref, source, tck;
    BUFG lf_buf (.I(lf_level), .O(lf));
    BUFG por_buf (.I(por_level), .O(por_ref));
    BUFG tck_buf (.I(inputs[3]), .O(tck));
    wire [39:0] rx, tx, oe;
    // The external oscillator enable is asynchronous to its raw reference.
    // Initialize enabled (board pull-up); stop only its modeled output.
    reg osc_enable_meta = 1, osc_enable_sync = 1;
    always @(posedge raw48) begin
        osc_enable_meta <= tx[0];
        osc_enable_sync <= osc_enable_meta;
    end
    BUFGCE #(.SIM_DEVICE("7SERIES")) source_gate (.I(raw48), .CE(osc_enable_sync), .O(source));
    for (genvar i=0; i<40; i=i+1) begin : pad
        IOBUF io (.IO(pads[i]), .I(tx[i]), .T(!oe[i] || !board_up), .O(rx[i]));
    end
    // Capture a press even between reference edges, and hold it until the
    // second stage acknowledges it. Publish both controls on the falling
    // edge of the always-running 1 MHz reference. The POR samples on rising
    // edges; the LF rising edge is also separated by at least 12 raw ticks.
    wire [1:0] pressed = {brownout_button, !cpu_reset_n};
    wire [1:0] button_level;
    for (genvar n = 0; n < 2; n = n + 1) begin : button
        reg captured = 0, meta = 0, stable = 0;
        always @(negedge por_ref or posedge pressed[n])
            if (pressed[n]) captured <= 1;
            else if (stable) captured <= 0;
        always @(negedge por_ref) begin
            meta <= captured;
            stable <= meta;
        end
        assign button_level[n] = stable;
    end
    wire [11:0] supply = !board_up ? 12'd0 : button_level[1] ? 12'd3000 : 12'd3300;
    chip_core core (.clk(source), .rst_n(!button_level[0]), .ext_clk_in(1'b0),
        .clk_src_sel(1'b0), .input_in({inputs[11:4], tck, 3'b0}),
        .model_lfClock(lf), .model_porReference(por_ref), .model_supplyMv(supply),
        .input_pu(), .input_pd(), .bidir_in(rx), .bidir_out(tx), .bidir_oe(oe),
        .bidir_cs(), .bidir_sl(), .bidir_ie(), .bidir_pu(), .bidir_pd());
    reg [23:0] heartbeat = 0;
    always @(posedge raw48) heartbeat <= heartbeat + 1'b1;
    assign led = {oe[3] && tx[3], rx[1], heartbeat[23], locked};
endmodule
`default_nettype wire
