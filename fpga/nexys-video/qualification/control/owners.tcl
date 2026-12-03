# Extract the closed primitive cone that owns the live main qualification.
set root_ff core/soc/resetDomains/released_warmMain_r/second_reg
set consumer core/soc/digital/subsystem/mainUp_mainConsumerRelease
set handoff core/soc/resetDomains/released_warmMainHandoff_releasedOnFall_reg
set cold_release core/soc/resetDomains/released_coldMain_r
set owner_queue [list $root_ff]
set visited_owners {}
while {[llength $owner_queue]} {
    set owner [lindex $owner_queue end]
    set owner_queue [lrange $owner_queue 0 end-1]
    if {[dict exists $visited_owners $owner]} {continue}
    dict set visited_owners $owner 1
    node [get_pins $owner/Q]
    set primitive [get_cells $owner]
    set pin_options [list_property $primitive]
    foreach inversion {IS_D_INVERTED IS_CE_INVERTED IS_CLR_INVERTED} {
        # Unset optional properties inherit the zero-valued Artix FDCE default.
        if {$inversion in $pin_options && [get_property $inversion $primitive] ni {{} 0 1'b0 FALSE}} {
            error "Unsupported primitive inversion $inversion at $owner"
        }
    }
    emit INIT $owner/Q [get_property INIT $primitive]
    foreach leg {D CE CLR} {
        wire $owner $leg
        foreach terminal [all_fanin -flat -startpoints_only -to [get_pins $owner/$leg]] {
            set src [get_cells -quiet -of_objects $terminal]
            if {[regexp {^core/soc/(resetDomains/|clocks/(bootstrap/|executor/mainDone_reg$))} $src]} {
                lappend owner_queue $src
            }
        }
    }
}
foreach c [list $handoff $consumer/release_stage_0_reg $consumer/release_stage_1_reg $cold_release/first_reg $cold_release/second_reg] {
    node [get_pins $c/Q]
    foreach leg {D CE CLR} {wire $c $leg}
}
