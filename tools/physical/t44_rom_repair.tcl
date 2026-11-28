# Scope the approved T44 repair exclusion to one call on one placement.
# Loaded by t44_rom_repair.py ahead of the pinned LibreLane repair script.
proc t44_protected {block} {
    set objects {}
    foreach net [$block getNets] {
        if {[$net isDoNotTouch]} {lappend objects "net:[$net getName]"}
    }
    foreach inst [$block getInsts] {
        if {[$inst isDoNotTouch]} {lappend objects "inst:[$inst getName]"}
    }
    return [lsort $objects]
}

proc t44_check_rom_cone {block target} {
    set prefix i_chip_core.soc.
    set net [$block findNet $target]
    if {$net eq "NULL"} {error "Missing approved ROM net"}
    set pins {}
    foreach terminal [$net getITerms] {
        set inst [$terminal getInst]
        lappend pins "[$inst getName]/[[$terminal getMTerm] getName]"
    }
    if {[lsort $pins] ne [list ${prefix}_201910_/ZN ${prefix}_201913_/A1]} {
        error "Approved ROM driver or load differs: $pins"
    }
    set driver [$block findInst ${prefix}_201910_]
    if {[[$driver getMaster] getName] ne "gf180mcu_fd_sc_mcu7t5v0__oai33_1"} {
        error "Approved ROM driver family differs"
    }
    set queue [list $net]
    set visited {}
    set endpoints {}
    while {[llength $queue]} {
        set n [lindex $queue end]
        set queue [lrange $queue 0 end-1]
        if {[dict exists $visited [$n getName]]} {continue}
        dict set visited [$n getName] 1
        if {[llength [$n getBTerms]]} {error "ROM cone reaches a pad"}
        foreach terminal [$n getITerms] {
            if {[[$terminal getMTerm] getIoType] ne "INPUT"} {continue}
            set inst [$terminal getInst]
            if {![string match gf180mcu_fd_sc_mcu7t5v0__* [[$inst getMaster] getName]]} {
                error "Unexpected macro in ROM cone"
            }
            if {[$inst findITerm CLK] ne "NULL" || [$inst findITerm CLKN] ne "NULL"} {
                lappend endpoints "[$inst getName]/[[$terminal getMTerm] getName]"
                continue
            }
            foreach output [$inst getITerms] {
                if {[[$output getMTerm] getIoType] eq "OUTPUT" && [$output getNet] ne "NULL"} {
                    lappend queue [$output getNet]
                }
            }
        }
    }
    if {$endpoints ne [list ${prefix}_218810_/D] || [dict size $visited] != 8} {
        error "ROM bit 17 cone mismatch: $endpoints"
    }
}

rename repair_design t44_native_repair_design
proc repair_design {args} {
    if {[lindex [exec sha256sum $::env(CURRENT_ODB)] 0] ne "be1f994dec0f3d8ed695bd05cef889894c66c9adc59ba02dd54d88b9bfdc8822"} {
        error "Placement identity mismatch"
    }
    set target i_chip_core.soc._33681_
    set block [ord::get_db_block]
    t44_check_rom_cone $block $target
    set original [t44_protected $block]
    set net [$block findNet $target]
    if {[$net isDoNotTouch]} {error "Target unexpectedly already protected"}
    try {
        set_dont_touch [get_nets -quiet $target]
        if {[t44_protected $block] ne [lsort [concat $original [list net:$target]]]} {
            error "Single-net protection delta mismatch"
        }
        puts "T44: protected $target for repair_design; exclusive endpoint _218810_/D"
        # Diagnostic logging lets the bounded monitor identify any further stall.
        set_debug_level RSZ repair_net 3
        return [uplevel 1 [list t44_native_repair_design {*}$args]]
    } finally {
        set_debug_level RSZ repair_net 0
        unset_dont_touch [get_nets -quiet $target]
        if {[t44_protected $block] ne $original} {error "Protection state not restored"}
        puts "T44: original protection restored before CTS and reporting"
    }
}
