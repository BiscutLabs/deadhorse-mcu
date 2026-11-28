// Board-driven retained GPIO wake through the package and production ROM.
#include "VPadBootTest.h"
#include "nor.hpp"
#include "verilated.h"
#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>

namespace {
constexpr uint64_t oscEn = 1, gpio0 = 1u << 1, gpio1 = 1u << 2, gpio2 = 1u << 3;
constexpr uint64_t marker = gpio0 | gpio2;
constexpr uint64_t halfPeriodPs = 10417, aonTicksPerPeriod = 3000;
void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}
}

int main(int argc, char **argv) {
    try {
        require(argc == 3, "Expected clock selection and flash image");
        const bool backup = std::stoi(argv[1]) != 0;
        std::ifstream stream(argv[2], std::ios::binary);
        std::vector<uint8_t> flash((std::istreambuf_iterator<char>(stream)), {});
        require(!flash.empty(), "Missing flash image");
        Nor nor(std::move(flash));
        VerilatedContext context;
        VPadBootTest dut(&context);
        dut.clk = dut.backup = dut.wall_clock = 0;
        dut.select_backup = backup;
        dut.reset_n = dut.model_lfClock = dut.model_porReference = dut.model_supplyMv = 0;
        dut.inputs = (1 << 4) | (7 << 6) | (1 << 9);
        // GPIO1, also BOOT_MODE, starts low. GPIO0/2 are always tester-released.
        dut.external_enable = gpio1 | (3u << 16) | (1u << 20);
        dut.external_data = (3u << 16) | (1u << 20);
        uint64_t ticks = 0, sourceEdges = 0, enableAge = 0;
        bool selected = false, other = false;
        auto settle = [&]() {
            dut.eval();
            unsigned dq = nor.update((dut.observed >> 23) & 1, (dut.observed >> 18) & 1,
                                     (dut.observed >> 19) & 15, (dut.drive >> 19) & 15);
            dut.external_data = (dut.external_data & ~(1u << 20)) | ((dq & 2u) << 19);
            dut.eval();
        };
        auto tick = [&]() {
            ++ticks;
            dut.wall_clock = !dut.wall_clock;
            // Model a two-AON-period oscillator startup. Its edges entirely stop
            // while the *observed board enable pad* is low. The other input continues.
            if (dut.observed & oscEn) {
                if (++enableAge > 2 * aonTicksPerPeriod) {
                    selected = !selected;
                    ++sourceEdges;
                }
            } else {
                enableAge = 0;
            }
            if (ticks % 3 == 0) other = !other;
            dut.clk = backup ? other : selected;
            dut.backup = backup ? selected : other;
            if (ticks % (aonTicksPerPeriod / 2) == 0) {
                dut.model_lfClock = !dut.model_lfClock;
                dut.inputs ^= 1;
            }
            if (ticks % 48 == 0) dut.model_porReference = !dut.model_porReference;
            const uint64_t end = context.time() + halfPeriodPs;
            settle();
            while (context.time() < end) {
                context.time(dut.eventsPending() ? std::min(end, uint64_t(dut.nextTimeSlot())) : end);
                settle();
            }
        };
        auto wait = [&](uint64_t n) { while (n--) tick(); };
        auto until = [&](auto predicate, uint64_t budget, const char *message) {
            while (!predicate() && budget) { tick(); --budget; }
            require(predicate(), message);
        };
        auto markerIs = [&](uint64_t values) {
            return (dut.drive & marker) == marker && (dut.observed & marker) == values;
        };
        dut.eval();
        while (dut.eventsPending() && dut.nextTimeSlot() <= 20000) {
            context.time(dut.nextTimeSlot());
            dut.eval();
        }
        context.time(20000);
        dut.eval();
        require((dut.drive & dut.observed & oscEn) != 0, "OSC_EN reset pad not driven high");
        dut.model_supplyMv = 3300;
        wait(100000);
        dut.reset_n = 1;
        until([&] { return markerIs(marker); }, 96000000, "Normal boot did not drive the running marker");
        until([&] { return !(dut.observed & oscEn); }, 60000000, "Firmware did not reach oscillator standby");
        const uint64_t off = ticks, offEdges = sourceEdges, coldReads = nor.reads;
        require(coldReads && (dut.drive & oscEn), "Missing ROM flash access or OSC_EN pad drive");
        require((dut.status & 0x62) == 0x62, "Main not retained, in WFI and released");
        for (unsigned n = 0; n < 40 * aonTicksPerPeriod; ++n) {
            tick();
            require(!(dut.observed & oscEn) && !(dut.status & 4) && markerIs(marker),
                    "Unexpected wake, main edge or changed GPIO marker in standby");
            require(selected == bool(dut.selected_clock), "Unselected source reached standby root");
        }
        require(sourceEdges == offEdges && !(dut.drive & gpio1), "Standby clock toggled or GPIO1 driven by chip");
        const uint64_t wake = ticks;
        dut.external_data |= gpio1;
        until([&] { return (dut.observed & oscEn) != 0; }, 16 * aonTicksPerPeriod,
              "External GPIO1 edge did not enable oscillator");
        const uint64_t restart = ticks;
        until([&] { return markerIs(gpio0); }, 2000 * aonTicksPerPeriod,
              "Retained firmware did not drive the GPIO success marker");
        require(nor.reads == coldReads && !nor.selected, "ROM read flash again across retained wake");
        require(sourceEdges > offEdges && (dut.status & 0x2a) == 0x2a,
                "Selected source did not resume and requalify main");
        const uint64_t resumed = ticks;
        // With POR_BYPASS low, an external reset pin assertion is warm.
        // Keep analog supply valid and return the BOOT_MODE pad to normal.
        dut.external_data &= ~gpio1;
        wait(2 * aonTicksPerPeriod);
        dut.reset_n = 0;
        wait(100000);
        require(!(dut.drive & marker) && (dut.observed & oscEn),
                "External reset did not release GPIO drivers and enable oscillator");
        dut.reset_n = 1;
        until([&] { return markerIs(marker); }, 96000000,
              "Normal ROM warm boot did not execute the GPIO application again");
        require(nor.reads > coldReads, "Warm boot did not consult the valid bundle");
        const uint64_t warm = ticks;
        until([&] { return !(dut.observed & oscEn); }, 60000000,
              "Warm restarted application did not re-enter standby");
        std::cout << "PASS source=" << unsigned(backup) << " standby_tick=" << off
                  << " external_gpio_tick=" << wake << " osc_en_rise_tick=" << restart
                  << " retained_marker_tick=" << resumed << " cold_nor_reads=" << coldReads
                  << " wake_nor_reads=0 standby_selected_edges=0 warm_boot_marker_tick=" << warm
                  << " warm_standby_tick=" << ticks << " warm_nor_reads=" << nor.reads - coldReads << "\n";
        dut.final();
        return 0;
    } catch (const std::exception &e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
