// Digital board peer for the production GPIO and full-speed USB package pins.
#pragma once
#include <array>
#include <cstdint>
#include <iostream>
#include <iomanip>
#include <stdexcept>
#include <vector>

namespace pad_e2e {
using Bytes = std::vector<uint8_t>;
constexpr uint64_t dp = UINT64_C(1) << 34;
constexpr uint64_t dn = UINT64_C(1) << 35;
constexpr uint64_t pullup = UINT64_C(1) << 36;
constexpr unsigned ticksPerBit = 8;  // One tester tick per nominal 48 MHz half period.

inline void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

// LSB-first USB reflected polynomials as in UsbWireHost. The host owns the
// serialized packets; it has no access to the endpoint or PHY internals.
inline unsigned crc(unsigned value, unsigned bits, unsigned remainder, unsigned polynomial) {
    for (unsigned i = 0; i < bits; ++i) {
        const bool invert = (value ^ remainder) & 1;
        remainder >>= 1;
        if (invert) remainder ^= polynomial;
        value >>= 1;
    }
    return remainder;
}

inline unsigned dataCrc(const Bytes& data) {
    unsigned remainder = 0xffff;
    for (auto byte : data) remainder = crc(byte, 8, remainder, 0xa001);
    return remainder ^ 0xffff;
}

template<class Board, class Tick>
class Host {
public:
    Host(Board& board, Tick& tick) : board(board), tick(tick) {}
    void wait(unsigned ticks) { while (ticks--) tick(); }
    void idle(unsigned bits) {
        board.external_enable &= ~(dp | dn);
        wait(bits * ticksPerBit);
    }
    void line(unsigned state, unsigned ticks) {
        board.external_enable |= dp | dn;
        board.external_data = (board.external_data & ~(dp | dn)) | (uint64_t(state) << 34);
        wait(ticks);
    }
    unsigned sample() const { return (board.observed >> 34) & 3; }
    void packet(unsigned pid, const Bytes& payload = {}) {
        Bytes bytes{uint8_t(pid | ((pid ^ 15) << 4))};
        bytes.insert(bytes.end(), payload.begin(), payload.end());
        bool j = true;
        auto emit = [&](bool bit) {
            if (!bit) j = !j;
            line(j ? 1 : 2, ticksPerBit);
        };
        for (unsigned i = 0; i < 8; ++i) emit(i == 7);
        unsigned ones = 0;
        for (auto byte : bytes) for (unsigned i = 0; i < 8; ++i) {
            bool bit = (byte >> i) & 1;
            emit(bit);
            ones = bit ? ones + 1 : 0;
            if (ones == 6) { emit(false); ones = 0; }
        }
        line(0, 2 * ticksPerBit);
        line(1, ticksPerBit);
        board.external_enable &= ~(dp | dn);
    }
    void token(unsigned pid) {
        // All descriptor traffic uses device address zero, endpoint zero.
        packet(pid, {0, uint8_t((crc(0, 11, 31, 0x14) ^ 31) << 3)});
    }
    void data(unsigned pid, Bytes bytes) {
        unsigned checksum = dataCrc(bytes);
        bytes.push_back(checksum & 255);
        bytes.push_back(checksum >> 8);
        packet(pid, bytes);
    }
    Bytes receive(unsigned expectedPid) {
        // Synchronize to the first externally visible K, then sample at mid-bit.
        unsigned timeout = 8000;
        while (sample() != 2 && timeout) { tick(); --timeout; }
        require(timeout, "USB response timeout at D+/D-");
        wait(ticksPerBit / 2);
        Bytes bytes;
        unsigned ones = 0, bitCount = 0, sync = 0, byte = 0;
        bool lastJ = true;
        for (unsigned symbols = 0; sample() != 0; ++symbols) {
            require(symbols < 1200 && sample() != 3, "USB packet length or illegal SE1");
            const bool j = sample() == 1, bit = j == lastJ;
            lastJ = j;
            if (symbols < 8) {
                sync |= unsigned(bit) << symbols;
            } else if (ones == 6) {
                require(!bit, "USB bit stuffing");
                ones = 0;
            } else {
                ones = bit ? ones + 1 : 0;
                byte |= unsigned(bit) << bitCount;
                if (++bitCount == 8) { bytes.push_back(byte); bitCount = byte = 0; }
            }
            wait(ticksPerBit);
        }
        require(sync == 0x80 && !bitCount && !bytes.empty(), "USB framing");
        wait(ticksPerBit);
        require(sample() == 0, "USB short EOP");
        wait(ticksPerBit);
        require(sample() == 1, "USB EOP did not return to J");
        require(bytes[0] == (expectedPid | ((expectedPid ^ 15) << 4)), "USB response PID");
        bytes.erase(bytes.begin());
        if (expectedPid == 2) {
            require(bytes.empty(), "USB handshake payload");
        } else {
            require(bytes.size() >= 2, "USB short DATA response");
            unsigned checksum = (unsigned(bytes.back()) << 8) | bytes[bytes.size()-2];
            bytes.resize(bytes.size()-2);
            require(dataCrc(bytes) == checksum, "USB data CRC");
        }
        return bytes;
    }
private:
    Board& board;
    Tick& tick;
};
} // namespace pad_e2e

template<class Board, class Tick>
void runPadApplication(Board& board, Tick& tick, unsigned selection, unsigned epoch) {
    using namespace pad_e2e;
    Host<Board, Tick> host(board, tick);
    unsigned remaining = 96000000; // Same tester deadline as the pad recovery peer.
    while (!(board.observed & pullup) && remaining) { tick(); --remaining; }
    require(remaining, "Firmware did not attach USB");
    require(host.sample() == 1, "Attached, released USB pair must resolve to J");
    constexpr uint64_t gpio0 = UINT64_C(1) << 1;
    constexpr uint64_t gpio2 = UINT64_C(1) << 3;
    require(!(board.external_enable & (gpio0 | gpio2)), "Tester must release the GPIOs at boot");
    auto checkDirections = [&]() {
        require((board.drive & (gpio0 | gpio2)) == gpio2, "GPIO0 input or GPIO2 output enable mismatch");
    };
    checkDirections();
    board.external_enable |= gpio0;
    for (unsigned level : {1, 0, 0, 1, 1, 0, 1}) {
        board.gpio_bias = !level;  // A released echo output would resolve to the wrong level.
        board.external_data = level ? (board.external_data | gpio0) : (board.external_data & ~gpio0);
        for (unsigned elapsed = 0; elapsed < 3072; ++elapsed) {
            tick();
            checkDirections();
        }
        for (unsigned hold = 0; hold < 48; ++hold) { // Four nominal main cycles.
            tick();
            checkDirections();
            require(bool(board.observed & gpio2) == bool(level), "GPIO0 to GPIO2 pad echo mismatch");
        }
        std::cout << "WIRE epoch=" << epoch << " gpio0=" << bool(board.observed & gpio0)
                  << " gpio2=" << bool(board.observed & gpio2) << "\n";
    }
    // 10 ms full-speed bus reset, then release the bus to the board pulls.
    host.line(0, 960000);
    host.idle(120000);
    host.token(13); host.idle(2);
    host.data(3, {0x80, 6, 0, 1, 0, 0, 18, 0});
    host.receive(2); host.idle(4);
    Bytes descriptor;
    for (auto pid : {11, 3, 11}) {
        host.token(9);
        auto bytes = host.receive(pid);
        require(bytes.size() == (descriptor.size() == 16 ? 2 : 8), "USB descriptor packet length");
        descriptor.insert(descriptor.end(), bytes.begin(), bytes.end());
        host.idle(2); host.packet(2); host.idle(4);
    }
    std::cout << "WIRE epoch=" << epoch << " descriptor=";
    for (auto byte : descriptor) std::cout << std::hex << std::setw(2) << std::setfill('0') << unsigned(byte);
    std::cout << std::dec << " crc16=valid\n";
    require(descriptor == Bytes({18,1,0,2,2,0,0,8,0,0,0,0,0x10,1,0,0,0,1}),
            "USB device descriptor mismatch");
    host.token(1); host.idle(2); host.data(11, {}); host.receive(2);
    std::cout << "WIRE epoch=" << epoch << " status=ACK\n";
    // Start another SETUP so unplug occurs while the device is driving K.
    host.idle(4); host.token(13); host.idle(2);
    host.data(3, {0x80, 6, 0, 1, 0, 0, 18, 0});
    for (remaining = 8000; remaining && host.sample() != 2; --remaining) tick();
    require(remaining && (board.drive & (dp | dn)) == (dp | dn) &&
            !(board.external_enable & (dp | dn)), "Expected device drive before VBUS loss");
    board.inputs &= ~(1U << 11); // VBUS falls at the package pin with both HF pads static.
    auto* simulation = board.contextp();
    const auto deadline = simulation->time() + 20000; // 20 ns digital pad settling window.
    board.eval();
    while (board.eventsPending() && board.nextTimeSlot() <= deadline) {
        simulation->time(board.nextTimeSlot());
        board.eval();
    }
    simulation->time(deadline);
    board.eval();
    require(!(board.drive & (dp | dn)) && !(board.observed & pullup) && host.sample() == 0,
            "VBUS loss did not release the USB wires and disconnect the pull-up with HF stopped");
    std::cout << "PASS package GPIO echo, USB descriptor, status and clock-stopped VBUS loss clock_select="
              << selection << "\n";
}
