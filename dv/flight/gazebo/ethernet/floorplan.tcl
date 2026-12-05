# Bank 13's RX clock pin is in X0Y1. The qualified base leaves almost
# all of X0Y1 and X0Y0 available. Keep new packet logic out of the heavily
# occupied CPU regions during incremental placement. Dedicated I/O and clock
# primitives still use their native sites; only LUT/FF/memory cells are grouped.
set fabric {REF_NAME =~ FD* || REF_NAME =~ LUT* || REF_NAME == CARRY4 || REF_NAME =~ MUXF* || REF_NAME =~ SRL*}
set pb [create_pblock pb_gazebo_ethernet]
resize_pblock $pb -add CLOCKREGION_X0Y0:CLOCKREGION_X0Y1
set cells [get_cells -hier -filter "NAME =~ gazebo_ethernet/* && IS_PRIMITIVE && ($fabric)"]
if {![llength $cells]} {error "no Ethernet fabric cells"}
add_cells_to_pblock $pb $cells
