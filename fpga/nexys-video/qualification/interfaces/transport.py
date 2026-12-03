"""Check the asynchronous JTAG, USB, bridge and SRAM self-test contracts."""

from inventory import require

SOC = "core/soc/"
MOD = SOC + "digital/subsystem/"
MAIN = MOD + "mainUp_mainConsumerRelease/release_stage_1_reg/Q"
AON = SOC + "resetDomains/released_consumerAon_aonConsumerRelease/release_stage_1_reg/Q"
COLD_MAIN = MOD + "debugMainUp_coldMainConsumerRelease/release_stage_1_reg/Q"
COLD_AON = MOD + "coldUp_coldAonConsumerRelease/release_stage_1_reg/Q"
POR = SOC + "por/released_reg/Q"
TCK = MOD + "debugger_domainReset_scan_debugScanConsumerRelease/release_stage_1_reg/Q"
PERIOD = {"mmcm48": 20.833, "main8": 125.0, "aon": 30500.0, "tck": 1000.0}


def level(graph, name, clock, reset, valid, signals, expected, remote, rule="CDC-1"):
    a, b = name + "/metastable_reg", name + "/stable_reg"
    graph.pair(a, b, clock, reset)
    graph.check(a + "/D", signals, expected)
    graph.check(b + "/D", [a + "/Q", *valid], lambda *v: all(v))
    graph.cover(a + "/D", rule, remote, clock)


def release(graph, name, clock, permit, clocks, rule, report):
    first, second = name + "/first_reg", name + "/second_reg"
    graph.pair(first, second, clock, None)
    graph.check(first + "/D", [], lambda: 1)
    graph.check(second + "/D", [first + "/Q"], lambda q: q)
    inputs = list(permit)
    expected = tuple(permit.values())
    bound = 0
    for cell in (first, second):
        graph.check(cell + "/CLR", inputs, lambda *bits: bits != expected)
        for source in inputs:
            for edge in ("rise", "fall"):
                arc = (source[:-1] + "C", cell + "/CLR", edge)
                bound = max(bound, graph.reset_arcs[arc])
    # Positive local setup slack additionally accounts for clock path skew,
    # uncertainty and stage delay; it is smaller than the nominal period.
    adjacent_slack = graph.timing[first + "/C", second + "/D", "max"][1]
    require(bound < min(PERIOD[clock], adjacent_slack), f"Reset overlap not bounded at {name}")
    report.append(f"{name}: {len(inputs)} registered causes, slow-corner delay <= {bound:.3f} ns; "
                  f"adjacent-stage setup slack {adjacent_slack:.3f} ns")
    graph.cover(first + "/CLR", rule, clocks, clock)


def fence(graph, name, clk_a, clk_b, reset_a, reset_b, permit, extra_clocks, tck, report):
    for branch, clock, remote in (("ar", clk_a, clk_b), ("br", clk_b, clk_a)):
        rule = "CDC-12" if tck and branch == "ar" else "CDC-10"
        release(graph, name + "/" + branch, clock, permit, [remote, *extra_clocks], rule, report)
    for branch, clock, other_clock, reset, local, peer in (
        ("ab", clk_b, clk_a, reset_b, "br", "ar"), ("ba", clk_a, clk_b, reset_a, "ar", "br")
    ):
        own = name + "/" + local + "/second_reg/Q"
        other = name + "/" + peer + "/second_reg/Q"
        level(graph, name + "/" + branch, clock, reset, [own], [own, other], lambda x,y: x and y,
              [other_clock])


def check_transport(graph, report):
    target = MOD + "debugger/transport"
    fence(graph, target + "/fence", "tck", "main8", TCK, COLD_MAIN,
          {POR: 1, COLD_MAIN: 1, TCK: 1, target + "/epoch_reg/Q": 1}, ["por"], True, report)
    level(graph, MOD + "debugWake_q", "aon", COLD_AON, [],
          [TCK, target + "/fence/ar/second_reg/Q", target + "/fence/ba/stable_reg/Q",
           target + "/waiting_reg/Q", target + "/req/writer/work_reg/Q"],
          lambda up, local, peer, waiting, work: up and (not (local and peer) or waiting or work),
          ["tck"], "CDC-10")

    button = [q for q in graph.leaves(graph.wires[MOD + "usbAppUp_r/first_reg/CLR"])
              if q.startswith("button") and q.endswith("/Q")]
    require(len(button) == 1, "Expected one board reset button register")
    button_kind, button_properties = graph.nodes[button[0]]
    require(button_kind == "REG" and button_properties == ["FDRE", "por", "1", "1'b1"],
            "Board reset must launch on the falling edge of the POR reference")
    usb = {button[0]: 0, SOC + "clocks/bootstrap/stable_reg/Q": 1,
           SOC + "clocks/executor/usbDone_reg/Q": 1, MOD + "bist/hold_reg/Q": 0,
           MOD + "channels_1/channel/held_reg/Q": 0,
           MOD + "debugger/dm/i_dm_csrs/dmcontrol_q_reg[ndmreset]/Q": 0,
           POR: 1, SOC + "resetDomains/pin/br/second_reg/Q": 1}
    for instance, clock in (("usbAppUp_r","main8"), ("usbSlotUp_r","main8"),
                            ("usb/appRoot_r","main8"), ("usb/usbUp_r","mmcm48"), ("usb/aonUp_r","aon")):
        causes = usb.copy()
        if clock == "aon":
            del causes[SOC + "clocks/executor/usbDone_reg/Q"]
        release(graph, MOD + instance, clock, causes,
                ["main8" if clock == "aon" else "aon", "por"], "CDC-10", report)
    for name, ca, cb, ra, rb in (("toAon","main8","aon",MAIN,AON), ("leaf","aon","main8",AON,MAIN)):
        fence(graph, MOD + name + "/transport", ca, cb, ra, rb,
              {MAIN: 1, AON: 1, MOD + name + "/producer/abortState_reg/Q": 0}, [], False, report)

    bist = MOD + "bist/"
    main_open = bist + "mainOpen_release/second_reg/Q"
    aon_open = [SOC + "resetDomains/pin/ab/stable_reg/Q", SOC + "resetDomains/pin/br/second_reg/Q",
                SOC + "resetDomains/released_coldAon_r/second_reg/Q"]
    states = [bist + f"a/state_reg[{i}]/Q" for i in range(3)]
    level(graph, bist + "remoteBusy_s", "main8", COLD_MAIN, [main_open], states + [main_open],
          lambda x,y,z,valid: (x or y or z) and valid, ["aon"])
    level(graph, bist + "remoteReset_s", "main8", COLD_MAIN, [main_open], [AON,main_open],
          lambda up,valid: not up and valid, ["aon"])
    level(graph, bist + "remoteRun_s", "aon", COLD_AON, aon_open,
          [main_open, bist + "state_reg[0]/Q", bist + "state_reg[1]/Q", *aon_open],
          lambda opened,low,high,*gates: opened and low and not high and all(gates), ["main8"])
