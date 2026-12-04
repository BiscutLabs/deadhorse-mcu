# Read the raw findings and enumerate the actual write pins on this checkpoint.
if {[llength $argv] ni {1 2}} {error "Expected checkpoint and optional main SRAM KiB (16 or 32)"}
set mainRamKiB [expr {[llength $argv] == 2 ? [lindex $argv 1] : 16}]
if {$mainRamKiB ni {16 32}} {error "Unsupported main SRAM size: $mainRamKiB KiB"}
set expectedRams [expr {($mainRamKiB / 4) * 1024 + 512}]
open_checkpoint [lindex $argv 0]
report_cdc -details -file cdc.rpt
set rams [get_cells -hier -filter {REF_NAME == RAMD64E}]
set pins [get_pins -of_objects $rams -filter {REF_PIN_NAME == WE}]
if {[llength $pins] != $expectedRams || [llength $rams] != [llength $pins]} {
    error "Unexpected mapped SRAM write-enable inventory"
}
set out [open write-enables.txt w]
foreach pin $pins {puts $out [get_property NAME $pin]}
close $out
