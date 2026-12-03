#pragma once
#include "pad_e2e.hpp"

// USB 2.0 EP0 transaction host. Expected descriptors match the T19 product
// contract. All observations use the externally resolved Pmod data pins.
template<class Board, class Tick>
void enumerate(Board& board, Tick& tick, bool bulk=false) {
    using namespace pad_e2e;
    Host<Board,Tick> host(board,tick);
    unsigned left=96000000;
    while(!(board.observed & pullup) && left){tick();--left;}
    require(left && host.sample()==1,"USB attach");
    host.line(0,960000);host.idle(120000);
    unsigned addr=0;
    auto token=[&](unsigned pid){
        auto check=crc(addr,11,31,0x14)^31;
        host.packet(pid,{uint8_t(addr),uint8_t(check<<3)});
    };
    auto setup=[&](unsigned type,unsigned request,unsigned value,unsigned length){
        token(13);host.idle(2);
        host.data(3,{uint8_t(type),uint8_t(request),uint8_t(value),uint8_t(value>>8),0,0,uint8_t(length),uint8_t(length>>8)});
        host.receive(2);host.idle(4);
    };
    auto read=[&](unsigned type,unsigned req,unsigned value,const Bytes& expected){
        setup(type,req,value,expected.size());
        Bytes actual;
        unsigned pid=11;
        while(actual.size()<expected.size()){
            token(9);auto part=host.receive(pid);
            require(part.size()==std::min<size_t>(8,expected.size()-actual.size()),"USB control data size");
            actual.insert(actual.end(),part.begin(),part.end());
            host.idle(2);host.packet(2);host.idle(4);pid^=8;
        }
        require(actual==expected,"USB control data mismatch");
        token(1);host.idle(2);host.data(11,{});host.receive(2);host.idle(4);
    };
    auto write=[&](unsigned type,unsigned req,unsigned value){
        setup(type,req,value,0);
        token(9);require(host.receive(11).empty(),"Expected USB status ZLP");
        host.idle(2);host.packet(2);host.idle(4);
    };
    read(0x80,6,0x0100,{18,1,0,2,2,0,0,8,0,0,0,0,0x10,1,0,0,0,1});
    write(0,5,5);addr=5;
    read(0x80,6,0x0200,{9,2,67,0,2,1,0,0x80,0x32,9,4,0,0,1,2,2,1,0,
        5,0x24,0,0x10,1,5,0x24,1,0,1,4,0x24,2,0,5,0x24,6,0,1,
        7,5,0x82,3,8,0,255,9,4,1,0,2,0x0a,0,0,0,7,5,1,2,16,0,0,7,5,0x81,2,16,0,0});
    write(0,9,1);read(0x80,8,0,{1});
    setup(0x21,0x20,0,7);               // SET_LINE_CODING, 115200 8N1.
    token(1);host.idle(2);host.data(11,{0,0xc2,1,0,0,0,8});
    host.receive(2);host.idle(4);token(9);
    require(host.receive(11).empty(),"Expected SET_LINE_CODING status ZLP");
    host.idle(2);host.packet(2);host.idle(4);
    read(0xa1,0x21,0,Bytes(7,0));        // Production device's dummy line coding.
    write(0x21,0x22,3);
    if(bulk){
        auto endpointOne=[&](unsigned pid){
            unsigned word=addr|(1u<<7);
            unsigned check=crc(word,11,31,0x14)^31;
            host.packet(pid,{uint8_t(word),uint8_t((word>>8)|(check<<3))});
        };
        // Include stuffing, a zero and both bit polarities; each echo byte
        // must come back through the CPU's USB RX-pop and TX-data registers.
        const Bytes payload={0xa5,0x00,0xff,0x3e,0xc1,0x58,0x7f};
        endpointOne(1);host.idle(2);host.data(3,payload);host.receive(2);
        host.idle(12000); // 1 ms for firmware and the unrelated app clock.
        Bytes echoed;
        unsigned pid=3;
        while(echoed.size()<payload.size()){
            endpointOne(9);
            auto bytes=host.receive(pid);
            require(!bytes.empty() && bytes.size()+echoed.size()<=payload.size(),"bulk echo length");
            echoed.insert(echoed.end(),bytes.begin(),bytes.end());
            host.idle(2);host.packet(2);host.idle(1200);pid^=8;
        }
        require(echoed==payload,"firmware USB bulk payload mismatch");
        std::cout<<"PASS native USB EP1 echoed a500ff3ec1587f through firmware\n";
    }
    std::cout<<"PASS USB address 5, CDC descriptors, configuration 1, control-line state ACK\n";
}
