#pragma once

#include <cstdint>
#include <iostream>
#include <stdexcept>

// Board JTAG peer. TDO is sampled after falling TCK and before rising TCK.
template<class Board, class Wait>
void checkBoardBist(Board& board, Wait wait) {
    const char* step = "initial JTAG activation";
    auto clock = [&](bool tms, bool tdi) {
        board.inputs = (board.inputs & ~(7u << 3)) | (unsigned(tms) << 4) | (unsigned(tdi) << 5);
        wait(48);
        bool tdo = (board.observed >> 8) & 1;
        board.inputs |= 1u << 3;
        wait(48);
        return tdo;
    };
    auto scan = [&](bool ir, unsigned width, uint64_t input) {
        clock(true, false);
        if (ir) clock(true, false);
        clock(false, false);
        clock(false, false);
        uint64_t result = 0;
        for (unsigned i = 0; i < width; ++i) {
            result |= uint64_t(clock(i + 1 == width, (input >> i) & 1)) << i;
        }
        clock(true, false);
        clock(false, false);
        for (unsigned i = 0; i < 16; ++i) clock(false, false);
        return result;
    };
    auto selectDmi = [&] {
        for (unsigned i = 0; i < 6; ++i) clock(true, false);
        clock(false, false);
        scan(true, 5, 0x11);
    };
    auto dmi = [&](unsigned op, unsigned address, uint32_t data = 0) {
        scan(false, 41, (uint64_t(address) << 34) | (uint64_t(data) << 2) | op);
        uint64_t reply = scan(false, 41, 0);
        if (reply & 3) {
            std::cerr << step << ": DMI op=" << op << " address=0x" << std::hex << address
                      << " data=0x" << data << " reply=0x" << reply << std::dec << std::endl;
            throw std::runtime_error("DMI operation failed or busy");
        }
        return uint32_t(reply >> 2);
    };
    auto require = [](bool test, const char* why) {
        if (!test) throw std::runtime_error(why);
    };
    auto status = [&] { return dmi(1, 0x71); };
    auto start = [&] {
        step = "observing service reset acknowledgement";
        dmi(2, 0x10, 3);
        wait(3000000);
        for (unsigned i = 0; !(status() & 16); ++i)
            require(i < 40, "BIST reset acknowledgement timeout");
        dmi(2, 0x70, 0x42535431);
        step = "checking BIST admission";
        require((status() & 3) == 1, "authorized BIST did not start");
    };
    auto sbaComplete = [&] {
        for (unsigned i = 0; i < 40; ++i) {
            auto state = dmi(1, 0x38);
            require(!(state & 0x407000), "SBA reported a bus error");
            if (!(state & 0x200000)) return;
        }
        throw std::runtime_error("SBA remained busy");
    };
    auto readWord = [&](uint32_t address) {
        dmi(2, 0x38, 0x140000);
        dmi(2, 0x39, address);
        sbaComplete();
        return dmi(1, 0x3c);
    };
    auto writeWord = [&](uint32_t address, uint32_t value) {
        dmi(2, 0x38, 0x40000);
        dmi(2, 0x39, address);
        dmi(2, 0x3c, value);
        sbaComplete();
    };

    board.reset_n = 1;
    wait(9500000);
    selectDmi();
    dmi(2, 0x10, 1);
    require((dmi(1, 0x11) & 15) == 2, "ordinary debug identity failed");
    step = "checking rejected command";
    dmi(2, 0x70, 0x42535431);
    require((status() & 9) == 8, "BIST admitted without functional reset");
    writeWord(0x20000000, 0x13579bdf);
    require(readWord(0x20000000) == 0x13579bdf, "functional write before March failed");
    start();
    step = "checking DM deactivation";
    dmi(2, 0x10, 0);
    require((status() & 19) == 17, "DM deactivation released BIST ownership");
    selectDmi();
    step = "checking TAP reset";
    require((status() & 19) == 17, "TAP reset released BIST ownership");
    uint32_t finalStatus;
    step = "polling destructive BIST";
    for (unsigned poll = 0;; ++poll) {
        finalStatus = status();
        if (!(finalStatus & 1)) break;
        require(poll < 700, "destructive BIST timed out");
        wait(96000);
    }
    if (finalStatus & 4) {
        std::cout << "BIST status=0x" << std::hex << finalStatus
                  << " address=0x" << dmi(1, 0x72) << " expected=0x" << dmi(1, 0x73)
                  << " observed=0x" << dmi(1, 0x74) << " phase=" << dmi(1, 0x75)
                  << std::dec << std::endl;
        throw std::runtime_error("destructive BIST reported a write/read mismatch");
    }
    require((finalStatus & 6) == 2 && dmi(1, 0x72) == 0, "BIST did not complete cleanly");
    dmi(2, 0x10, 1);
    wait(3000000);
    step = "checking aborted test epoch";
    constexpr uint32_t early = 0x20000100, late = 0x20003f00;
    require(readWord(early) == 0 && readWord(late) == 0, "final March zero pattern was not retained");
    std::cout << "BIST completed both memories, SBA verified final pattern" << std::endl;

    writeWord(early, 0x13579bdf);
    writeWord(late, 0x89abcdef);
    require(readWord(early) == 0x13579bdf && readWord(late) == 0x89abcdef,
            "functional stores did not reach sentinel words");
    start();
    board.reset_n = 0;
    wait(150000);
    board.reset_n = 1;
    wait(3000000);
    require((status() & 15) == 0, "external reset did not cancel active March test");
    dmi(2, 0x10, 1);
    wait(3000000);
    require((status() & 15) == 0, "aborted March test replayed");
    require(readWord(early) == 0, "interrupted test never wrote its early row");
    require(readWord(late) == 0x89abcdef, "interrupted test changed its untouched row");
    std::cout << "PASS FPGA TAP BIST completed, aborted, retained untouched sentinel" << std::endl;
}
