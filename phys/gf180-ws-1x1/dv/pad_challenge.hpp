// Test-only package stimulus. Successful QSPI reads and the GPIO response
// provide independent observations that both images were read and executed.
#pragma once
#include <cstdlib>
#include <set>
#include <string>

struct PackageFlashReads {
    std::set<unsigned> addresses;

    void observe(bool deselected, const Nor& nor) {
        if (deselected && nor.selected && nor.opcode == 3 && nor.bits >= 40) {
            for (unsigned j = 0; j < (nor.bits - 32) / 8; ++j)
                addresses.insert(nor.address + j);
        }
    }

    void requireBothImages() const {
        for (const std::string name : {"PERF", "LITE"}) {
            const auto start = std::stoul(std::getenv((name + "_ADDR").c_str()));
            const auto length = std::stoul(std::getenv((name + "_LEN").c_str()));
            if (!length) throw std::runtime_error("Empty image extent");
            for (unsigned j = 0; j < length; ++j)
                if (!addresses.count(start + j)) throw std::runtime_error("Missing actual QSPI payload read");
        }
        std::cout << "PACKAGE QSPI complete_payloads=2\n" << std::flush;
    }
};
template<class Board,class Tick>
void challengePackage(Board& board, Tick& tick, bool backup) {
    const uint64_t data=2,strobe=4,response=8;
    const uint32_t nonce=std::stoul(std::getenv("PLAN06_NONCE"),nullptr,16);
    if(!nonce) throw std::runtime_error("Empty challenge");
    const uint32_t expected=((nonce<<7)|(nonce>>25))^(backup?0x156c0bc6u:0xae2387d1u);
    auto delay=[&](unsigned n){while(n--)tick();};
    auto await=[&](uint64_t pad,bool bit,unsigned n,const char* why){
        while(n-- && ((board.observed&pad)!=0)!=bit)tick();
        if(((board.observed&pad)!=0)!=bit) throw std::runtime_error(why);
    };
    std::cout<<"NONCE BOOT_START source="<<backup<<'\n'<<std::flush;
    board.gpio_bias=0;await(response,true,96000000,"No firmware challenge-ready GPIO2 marker");
    board.external_enable|=data;
    for(unsigned i=0;i<32;i++) {
        const bool phase=!(i%2);
        board.external_data=(board.external_data&~data)|(((nonce>>i)&1)*data);
        delay(96);
        board.external_data=(board.external_data&~strobe)|(phase*strobe);
        board.gpio_bias=phase;
        await(response,!phase,800000,"Missing challenge-bit acknowledgment");
        delay(96);
    }
    board.external_enable&=~data;board.gpio_bias=0;delay(96);
    uint32_t received=0;
    for(unsigned i=0;i<32;i++) {
        const bool phase=!(i%2);
        board.gpio_bias=!phase;board.external_data=(board.external_data&~strobe)|(phase*strobe);delay(96);
        await(data,phase,1600000,"Missing lite response acknowledgement");
        board.gpio_bias=!((expected>>i)&1);delay(96);
        if((board.drive&(data|response))!=(data|response))throw std::runtime_error("Reply GPIO0 or GPIO2 is undriven");
        received|=uint32_t(bool(board.observed&response))<<i;
    }
    std::cout<<"DUAL NONCE source="<<backup<<" challenge="<<std::hex<<nonce<<" response="<<received<<" expected="<<expected<<std::dec<<'\n'<<std::flush;
    if(received!=expected) throw std::runtime_error("Lite challenge mismatch, valid flash read alone cannot pass");
    board.external_data|=strobe;delay(960);
    board.external_enable|=data;board.external_data&=~(data|strobe);
    for(unsigned level:{1,0,0,1,1,0,1}) {
        board.gpio_bias=!level;board.external_data=(board.external_data&~data)|(level*data);delay(3072);
        for(unsigned i=0;i<48;i++){tick();if(bool(board.observed&response)!=level)throw std::runtime_error("T46 echo after lite challenge");}
    }
}
