// Optional passive observer of retired instructions, DMA and external PWM.
struct BenchObserver {
    std::ofstream log;
    uint32_t control_pc=0, return_pc=0, stack_top=0, stack_bottom=0, min_sp=0;
    uint64_t arrival=0, request_tick=0, ctrl_begin=0, ctrl_end=0, apply=0, next_poll=0;
    uint64_t status_entry=0, poll_max=0, last_read_tick=0;
    std::array<uint64_t,9> rise{}, first_begin{}, first_end{}, second_begin{}, second_end{};
    std::array<unsigned,9> previous{};
    bool stack_initialized=false;

    BenchObserver(int argc, char **argv) {
        if (argc!=9) return;
        log.open(argv[5]);
        check(bool(log),"cannot open benchmark output");
        control_pc=std::stoul(argv[6],nullptr,16);
        stack_top=std::stoul(argv[7],nullptr,16);
        stack_bottom=std::stoul(argv[8],nullptr,16);
        min_sp=stack_top;
        log<<"seq,arrival_to_request,request_to_dma,dma_to_control,control_call,control_return_to_apply,"
              "arrival_to_apply,request_to_apply,apply_to_next_poll,max_idle_poll,stack_peak_bytes,"
              "request_to_first_matching_rise_ticks,request_to_all_widths_ticks,changed_lanes\n";
    }

    void begin(uint64_t cycle) {
        arrival=cycle; ctrl_begin=ctrl_end=apply=next_poll=0; poll_max=0;
        first_end.fill(0); second_end.fill(0); rise.fill(0);
    }
    void command(unsigned address, uint64_t entry) {
        if (address==0x83) {
            if (status_entry) poll_max=std::max(poll_max,entry-status_entry);
            status_entry=entry;
        } else {
            status_entry=0;
            if (address==0x8c) request_tick=last_read_tick;
        }
    }
    void instruction(const VFlightIoProbe &d, uint64_t tick, uint64_t cycle, unsigned read_pc) {
        const auto pc=d.rvfi_pc_rdata;
        if (d.rvfi_rd_addr==2 && pc>=0x20000000 && pc<0x20007800 &&
            (stack_initialized || d.rvfi_rd_wdata==stack_top)) {
            stack_initialized=true;
            check(d.rvfi_rd_wdata>=stack_bottom && d.rvfi_rd_wdata<=stack_top,"app stack exceeded reservation");
            min_sp=std::min(min_sp,d.rvfi_rd_wdata);
        }
        if (pc==read_pc) {
            last_read_tick=tick;
            if (apply && !next_poll) next_poll=cycle;
        }
        if (d.rvfi_pc_wdata==control_pc && d.rvfi_rd_addr==1) return_pc=d.rvfi_rd_wdata;
        if (pc==control_pc) ctrl_begin=cycle;
        if (return_pc && pc==return_pc && !ctrl_end) ctrl_end=cycle;
    }
    void pins(uint64_t tick, unsigned value, unsigned previous_value) {
        for (unsigned ch=0;ch<9;++ch) {
            unsigned mask=1u<<ch;
            if ((value&mask) && !(previous_value&mask)) rise[ch]=tick;
            if (rise[ch] && !(value&mask) && (previous_value&mask)) {
                if (!first_end[ch]) {first_begin[ch]=rise[ch]; first_end[ch]=tick;}
                else if (!second_end[ch]) {second_begin[ch]=rise[ch]; second_end[ch]=tick;}
                rise[ch]=0;
            }
        }
    }
    void finish(unsigned seq, uint64_t request, unsigned dma, const std::array<unsigned,9> &widths) {
        check(arrival<=request && request+dma<=ctrl_begin && ctrl_begin<ctrl_end &&
              ctrl_end<=apply && apply<next_poll && min_sp<stack_top && poll_max>0,
              "incomplete timing or stack markers");
        unsigned changed=0;
        uint64_t earliest_rise=UINT64_MAX, all_done=0;
        for (unsigned ch=0;ch<9;++ch) {
            uint64_t begin=first_begin[ch], end=first_end[ch];
            if (end-begin!=ticks_per_us*widths[ch]) {begin=second_begin[ch];end=second_end[ch];}
            check(end && begin>=request_tick && end-begin==ticks_per_us*widths[ch],"new pulse not observed");
            earliest_rise=std::min(earliest_rise,begin);
            all_done=std::max(all_done,end);
            if (widths[ch]!=previous[ch]) ++changed;
        }
        previous=widths;
        log<<seq<<','<<request-arrival<<','<<dma<<','<<ctrl_begin-request-dma<<','<<ctrl_end-ctrl_begin
           <<','<<apply-ctrl_end<<','<<apply-arrival<<','<<apply-request<<','<<next_poll-apply
           <<','<<poll_max<<','<<stack_top-min_sp<<','<<earliest_rise-request_tick
           <<','<<all_done-request_tick<<','<<changed<<'\n';
    }
};
