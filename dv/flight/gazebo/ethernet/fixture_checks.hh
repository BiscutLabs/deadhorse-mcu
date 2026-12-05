// Extra public members of the full-geometry reload test, enabled only for the UDP profile.
Bytes datagram;
std::vector<Bytes> replies;
bool ethernetTest = false;

void sampleNetwork() {
    if (!ethernetTest) return;
    top.ethernet_tx_ready = cycles % 7 != 0;
    top.crsfSense = top.crsfTx;
    top.eval();
    if (top.ethernet_tx_valid && top.ethernet_tx_ready) {
        datagram.push_back(top.ethernet_tx_bits_data);
        if (top.ethernet_tx_bits_last) {
            need(datagram.size() >= 12 && datagram[0]=='D' && datagram[1]=='2', "UDP output framing");
            need(datagram.size() == size_t(datagram[3])+12, "UDP output length");
            need(linkCrc(datagram,2,datagram.size()-2) == little(datagram,datagram.size()-2,2), "UDP output CRC");
            replies.push_back(datagram);
            datagram.clear();
        }
    }
}

Bytes packet(unsigned epoch, unsigned kind, unsigned sequence, const Bytes &payload={}) {
    Bytes result{'D','2',uint8_t(kind),uint8_t(payload.size())};
    append(result,epoch,2);
    append(result,sequence,4);
    result.insert(result.end(),payload.begin(),payload.end());
    append(result,linkCrc(result,2,result.size()),2);
    return result;
}

void deliver(const Bytes &bytes) {
    for (size_t i=0;i<bytes.size();++i) {
        top.ethernet_rx_valid=1;
        top.ethernet_rx_bits_data=bytes[i];
        top.ethernet_rx_bits_last=i+1==bytes.size();
        run(1);
    }
    top.ethernet_rx_valid=0;
    run(170);
}

void checkNetwork() {
    ethernetTest=true;
    const unsigned epoch=session+1;
    auto start=packet(epoch,1,1);
    deliver(packet(epoch+1,1,1));
    auto corrupt=start;
    corrupt.back()^=1;
    deliver(corrupt);
    deliver(Bytes(start.begin(),start.begin()+6));
    deliver(Bytes(start.begin()+6,start.end()));
    need(replies.empty(),"foreign epoch, bad CRC or split datagram acquired the fixture");
    deliver(start);
    need(replies.size()==1 && replies.back()[2]==0x81 && little(replies.back(),4,2)==epoch,
         "missing Ethernet START status for authorized epoch");
    deliver(packet(epoch,Begin,4));
    need(!holding() && replies.size()==1,"Ethernet entered the flash loader");
    deliver(packet(epoch,5,1,Bytes(20,0)));
    deliver(packet(epoch,5,1,Bytes(20,0)));
    deliver(packet(epoch,4,52));
    need(little(replies.back(),10+8,2)==1,"duplicate IMU sample entered the queue");
    // The actual radio waveform is looped back above. Match its observed bytes.
    const Bytes radio{0xc8,0x18,0x16,0xe0,0x03,0x1f,0x2b,0xc0,0xc7,0x0a,0x70,0x83,0xaf,
                      0xb4,0xbd,0xbc,0x58,0,0,0x08,0x40,0,0x02,0x30,0,0xa8};
    deliver(packet(epoch,6,2,radio));
    deliver(packet(epoch,6,1,radio));
    deliver(packet(epoch,6,2,radio));
    run(150000);
    need(replies.size()==3 && replies.back()[2]==0x84 && little(replies.back(),6,4)==2 &&
         Bytes(replies.back().begin()+14,replies.back().end()-2)==radio,"reordered or corrupt UART1 waveform");
    deliver(packet(epoch,2,2));
    need((little(replies.back(),20,2)&1)==1,"could not start Ethernet sensor stream");
    deliver(packet(epoch,3,3));
    need((little(replies.back(),20,2)&1)==0,"STOP left flight active");
    size_t stopped=replies.size();
    deliver(start);
    deliver(packet(epoch,5,3,Bytes(20,0)));
    deliver(packet(epoch,2,2));
    deliver(packet(epoch,6,3,radio));
    run(150000);
    need(replies.size()==stopped && !holding(),"delayed packets restarted the stopped epoch");
    ethernetTest=false;
    top.crsfSense=1;
    std::puts("PASS UDP epoch binding, framing, backpressure, flash isolation, IMU/RC replay and STOP");
}
