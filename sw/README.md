# Running your own Deadhorse software

Once the Nexys Video has the reloadable FPGA configuration, a 64 KiB boot-flash image is the only application input to the J13 uploader. A firmware change takes a serial transfer and a cold boot. Keep the qualified configuration's `gazebo-hil.json` from the initial Vivado deployment. Its fixture ID identifies the FPGA design on the board. The application may use any supported peripheral or instruction and can leave the lite core held. The fixture determines which peripheral pins reach the workstation or the board connectors.

## Try a non-flight application

From the repository root, build these two small C applications with the pinned RISC-V GCC. Supply a new build directory each time.

```powershell
py tools/env/run.py run -- python3 -B sw/examples/pwm-marker/build.py --output build/pwm-demo
```

The examples start from the production ROM and generate different pulses on all nine timer outputs. Image A generates 1,000 µs on channel 0, increasing by 5 µs per channel to 1,040 µs. Image B starts at 1,080 µs and ends at 1,120 µs. Both use a 4,000 µs period. These bench marker pulses begin immediately at boot. Observe them on the bench fixture with the actuator headers unloaded. The programs use the generated SoC, timer and pinmux headers. [Example source](examples/pwm-marker/marker.c)

On the Windows workstation, the uploader uses Python, pyserial for device enumeration and the installed FTDI D2XX driver for J13. Gazebo and Vivado are only needed for their respective simulation and FPGA configuration tasks. Set `$bench` to the qualified release used to configure the board. Run either command to install its image.

```powershell
$bench = 'build/path-to-your-reloadable-release/gazebo-hil.json'
py -B sw/host/upload_fpga.py --bench-release $bench --firmware build/pwm-demo/A/marker.flash
py -B sw/host/upload_fpga.py --bench-release $bench --firmware build/pwm-demo/B/marker.flash
```

The uploader defaults to COM3. Use `--port COMn` to select the Nexys J13 FT232R. Each upload verifies the fixture ID, reads back all 65,536 backed bytes, checks their SHA-256 and requests a cold boot. Matching, previously installed bytes can skip the write. Use `--verify-only` to check an idle fixture's installed image without rebooting. `--force-stop` stops an active simulation on the selected port before checking its fixture ID. The command prints its receipt path under `build/firmware-uploads/`. The receipt includes the supplied file's length and SHA-256, and the SHA-256 of the backed bytes. Source code, an ELF, a sidecar manifest and Vivado are unnecessary at upload time.

The emulated flash is volatile. Reconfiguration or loss of FPGA power requires restoring the reloadable bitstream and reloading the application. For real-time Gazebo tests, pass the same `--bench-release` and `--firmware` to `dv/flight/gazebo/realtime.py`. Its sensor, receiver, failsafe and actuator checks evaluate what the application does. The marker programs demonstrate general upload and timer output; they deliberately do not implement the Gazebo flight workload.

## Package your application

1. Link a freestanding RV32IMC application at `0x20000000` using the pinned `riscv64-unknown-elf-gcc`. The 32 KiB FPGA provides `0x20000000..0x200077ff` (30 KiB) for the image, BSS, heap and stack. The top 2 KiB belongs to the ROM. Initialize the stack and writable state at entry. Programs using the F extension must also enable floating-point state. [Boot contract and register ABI](../docs/spec/boot-rom-proposal.md)
2. Convert the linked, SRAM-resident initialized sections into one flat binary. Compute `entry_offset = ELF entry address - 0x20000000`. For an entry at the first byte, the offset is zero. Account for any additional XIP or externally stored assets separately.
3. Package the flat binary. The command below assumes the artifact paths already exist and the entry offset is zero.

```powershell
py tools/env/run.py run -- riscv64-unknown-elf-objcopy -O binary build/my-app/app.elf build/my-app/app.bin
py tools/env/run.py run -- python3 -B sw/host/package_app.py --bin build/my-app/app.bin --entry-offset 0 --output build/my-app/app.flash
py -B sw/host/upload_fpga.py --bench-release $bench --firmware build/my-app/app.flash
```

The packager uses the existing ABI3 bundle builder and chooses the first layout that fits. Both have a 4 KiB directory sector and one committed bundle. Each bundle needs a 256-byte header area plus the padded performance image, lite image and optional configuration. These capacities follow from the ROM's header and geometry rules. [Packager](host/package_app.py) · [ROM image format](../dv/soc/boot/image.py)

| Layout | Directory capacity and slot stride | Committed slot | Maximum initialized performance image |
| --- | --- | --- | --- |
| `--layout slot-a` | 64 KiB, three 20 KiB slots | A at `0x6000`, positive generation | 20,220 bytes with four-byte held-lite image and empty configuration |
| `--layout golden` | 128 KiB, three 32 KiB slots | Factory golden at `0x1000`, generation zero | 30,720 bytes, including initialized data |

In the large layout A at `0x9000` and B at `0x11000` are erased. The production ROM checks them and falls back to golden. The application has **30,720 total bytes** for initialized code/data, BSS, heap and stack in either layout. A fully initialized image leaves no additional SRAM for stack or BSS. The default allocation reserves the whole window. Use `--allocation` for a smaller allocation, `--require-f` for an RV32IMFC application or `--lite PROGRAM.bin --start-lite` for a paired RV32E program. The ROM permits 1,024 bytes of lite program, a separate 1,024 bytes of lite data/stack and up to 256 bytes of configuration.

The bench stores only the lower 64 KiB. Its 24-bit NOR interface returns erased bytes (`0xff`) above that address. The packager normally emits the backed 65,536 bytes. Add `--full-image` to emit the complete logical file, including the erased tail. The uploader accepts either representation and verifies the larger file's directory and every byte above 64 KiB before trimming. It rejects any programmed byte above that boundary. A compatible image from another packager can be uploaded directly.

To exercise the upper SRAM boundary, build with `--full-window`. The two non-flight programs use the same code and initialized test pattern, use zero stack bytes, and load the word at `0x200077fc` to set the timer width. The `full` program starts channel 0 at 1,160 µs and `full-alt` starts it at 1,240 µs. Each subsequent channel adds 5 µs. The production ROM checks and copies all 30 KiB at cold boot.

```powershell
py tools/env/run.py run -- python3 -B sw/examples/pwm-marker/build.py --full-window --output build/pwm-full
py -B sw/host/upload_fpga.py --bench-release $bench --firmware build/pwm-full/full/marker.flash
```

## Production flash and recovery

For the 16 KiB ASIC, link your application for its 14 KiB window and pass `--main-sram-kib 16` to `sw/host/package_app.py`. The packager enforces that window and records it in the boot header. The default 32 KiB setting targets the Nexys configuration.

On the deployed MCU the immutable ROM boots from external NOR. The production 16 KiB SRAM configuration has a 14 KiB performance application window. A normal cold boot selects the newest fully valid A/B generation, uses A for a tie and falls back to golden if both field slots fail. The ROM checks compatibility, lengths, alignment and payload CRCs before entering the application. J13 readback establishes the image bytes. The BOOT response confirms that the loader released its reset request. Application-specific output, such as the timer markers, establishes successful execution.

Production field updates use the ROM recovery protocol over MCU UART0. Enter recovery boot mode on cold reset and use the configured UART0 pins and gateway-v1 framing at 115200 baud, 8N1. The ROM requires a valid factory directory and a generation newer than the currently valid field generations. BEGIN selects an eligible inactive A or B slot, DATA sends aligned chunks of up to 256 bytes, and COMMIT verifies payloads and writes the commit word last. Directory, golden and the previous usable slot stay protected. Boot the new generation with a cold reset into normal mode. These production commands address the physical NOR. The J13 bench command replaces the emulated flash through the FPGA fixture and cannot update the Nexys configuration flash or a production device. [UART0 command formats and update rules](../docs/spec/boot-rom-proposal.md#firmware-uart-capability-and-update-commands) · [Production recovery tests](../dv/soc/boot/README.md)

Provisioning a real device with the 128 KiB directory requires physical NOR covering its declared capacity and applications compatible with that device's SRAM geometry. The large bench image is a factory layout with one runnable slot. J13 can replace the whole image on each load. The ROM's in-field updater writes A or B on real NOR and preserves golden.
