"""Check the package feedback mux, capture stages, boot strap and MISO cones."""

from inventory import require
from transport import AON, MAIN, MOD


def check_pads(graph, report):
    for i, event in enumerate(("c", "c_1", "c_2")):
        module = MOD + "aonGpio/" + event
        pad = MOD + f"p/pads_{i}/"
        oe, pwm_oe = pad + "otherEnable_reg/Q", pad + "pwmEnable_reg/Q"
        out, pwm_out = pad + "otherValue_reg/Q", pad + "pwmValue_reg/Q"
        owner = MOD + f"aonGpio/active_reg[{i}]/Q"
        ack = MOD + f"ownerAck_ack_{i}_reg/Q"
        regs = MOD + "aonGpio/regs/readFields_"
        value = regs + f"stored_reg[{i}]/Q"
        enable = regs + f"stored_1_reg[{i}]/Q"
        capture = regs + f"stored_2_reg[{i}]/Q"
        falling = regs + f"stored_3_reg[{i}]/Q"
        clear = regs + f"pulse_reg[{i}]/Q"
        spi = MOD + "aonGpio/spi_reg/Q"
        spi_enable = MOD + "aonSpi/pinsEnable_REG_reg/Q"
        external = f"pad[{i+1}].io/IBUF/O"
        ready = module + "/ready_reg/Q"
        flag = module + "/captured_reg"
        inputs = [oe, pwm_oe, out, pwm_out, owner, ack, value, enable, spi, external]
        if i < 2:
            serial = MOD + "aonSpi/" + ("cp" if i == 0 else "dp") + "_reg/Q"
            inputs.extend([spi_enable, serial])

        def feedback(v):
            owned = v[owner]
            aon_oe = v[enable] & ~v[spi]
            aon_value = v[value] & ~v[spi]
            if i < 2:
                spi_drives = v[spi] & v[spi_enable]
                aon_oe |= spi_drives
                aon_value |= spi_drives & v[serial]
            main_drives = (v[oe] | v[pwm_oe]) & ~owned & ~v[ack]
            drives = (aon_oe & owned) | main_drives
            data = (aon_value & owned) | ((v[out] | v[pwm_out]) & ~owned)
            return (drives & data) | (~drives & v[external])

        def sample(prefix, index, clock, reset, computation, extra, rule, launches):
            first = prefix + "/metastable_reg" + index
            second = prefix + "/stable_reg" + index
            graph.pair(first, second, clock, reset)
            graph.check(second + "/D", [first + "/Q"], lambda x: x)
            graph.check_vector(first + "/D", inputs + extra, computation)
            graph.cover(first + "/D", rule, launches, clock)

        graph.check_vector(flag + "/PRE", inputs + [AON, ready, capture, falling],
                           lambda v: ~v[AON] | (v[ready] & v[capture] & (feedback(v) ^ v[falling])))
        require(graph.stages[flag] == ["FDPE", "aon"], f"Missing asynchronous-set capture {flag}")
        graph.check(flag + "/CE", [], lambda: 1)
        graph.check(flag + "/D", [flag + "/Q", ready, capture, clear, module + "/sync/stable_reg/Q"],
                    lambda held, armed, enabled, clearing, visible:
                        held and armed and enabled and not (clearing and visible))
        require(graph.fanout[flag + "/Q"] == {flag + "/D", module + "/sync/metastable_reg/D"},
                f"Capture flag bypasses its local synchronizer at {flag}")
        graph.cover(flag + "/PRE", "CDC-7", ["main8"], "aon")
        first, second = module + "/sync/metastable_reg", module + "/sync/stable_reg"
        graph.pair(first, second, "aon", AON)
        graph.check(first + "/D", [flag + "/Q"], lambda x: x)
        graph.check(second + "/D", [first + "/Q"], lambda x: x)
        sample(module + "/level", "", "aon", AON, lambda v: feedback(v) ^ v[falling],
               [falling], "CDC-10", ["main8"])
        sample(MOD + "aonGpio/inputs", f"[{i}]", "aon", AON, feedback, [], "CDC-10", ["main8"])
        sample(MOD + "gpio/w/inputSync", f"[{i}]", "aon", AON, lambda v: feedback(v) & ~v[owner],
               [], "CDC-10", ["main8"])
        sample(MOD + "gpio/sync", f"[{i}]", "main8", MAIN, lambda v: feedback(v) & ~v[owner],
               [], "CDC-10", ["aon"])

        md = MOD + "aonGpio/mainDrive"
        first, second = md + f"/metastable_reg[{i}]", md + f"/stable_reg[{i}]"
        graph.pair(first, second, "aon", AON)
        graph.check(first + "/D", [oe,pwm_oe], lambda x,y: x or y)
        graph.check(second + "/D", [first + "/Q"], lambda x: x)
        graph.cover(first + "/D", "CDC-10", ["main8"], "aon")
        graph.check(ack[:-1] + "CE", [], lambda: 1)
        graph.check(ack[:-1] + "D", [oe,pwm_oe,ack,MOD + f"ownerSync/stable_reg[{i}]/Q"],
                    lambda other,pwm,current,request: current if other or pwm else request)

        if i == 1:
            strap = MOD + "bootStrap/sampled_reg"
            frozen = MOD + "bootStrap/locked_reg/Q"
            require(graph.stages[strap] == ["FDRE","aon"], "Missing boot mode sampling flop")
            graph.check(strap + "/CE", [], lambda: 1)
            graph.check_vector(strap + "/D", inputs + [frozen, strap + "/Q"],
                               lambda v: (v[frozen] & v[strap + "/Q"]) | (~v[frozen] & feedback(v)))
            graph.cover(strap + "/D", "CDC-1", ["main8"], "aon")
        if i == 2:
            sample(MOD + "aonSpi/input_0", "", "aon", AON, feedback, [], "CDC-10", ["main8"])
        report.append(f"GPIO{i}: checked full package feedback, ordinary and AON owners, "
                      "asynchronous capture polarity, clear/disarm, and first-stage isolation")
