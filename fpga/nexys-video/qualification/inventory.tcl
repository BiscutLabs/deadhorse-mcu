# Read the raw findings and enumerate the actual write pins on this checkpoint.
open_checkpoint [lindex $argv 0]
report_cdc -details -file cdc.rpt
set rams [get_cells -hier -filter {REF_NAME == RAMD64E}]
set pins [get_pins -of_objects $rams -filter {REF_PIN_NAME == WE}]
if {[llength $pins] != 4608 || [llength $rams] != [llength $pins]} {
    error "Unexpected mapped SRAM write-enable inventory"
}
set out [open write-enables.txt w]
foreach pin $pins {puts $out [get_property NAME $pin]}
close $out
