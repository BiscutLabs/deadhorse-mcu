"""Session-local low-latency transport for the Nexys Video J13 FT232R on Windows."""
import ctypes as c
from ctypes import wintypes as win


class FtdiUart:
    def __init__(self, port, baud):
        from serial.tools.list_ports import comports
        devices = [d for d in comports() if d.device.casefold() == port.casefold()
                   and (d.vid, d.pid) == (0x0403, 0x6001) and d.serial_number]
        if len(devices) != 1:
            raise ValueError(f"{port} must identify the Nexys J13 FT232R USB UART")
        self.dll = c.WinDLL("ftd2xx.dll", winmode=0x800)  # System32 CDM driver
        self.handle = c.c_void_p()
        count = win.DWORD()
        self.call("FT_CreateDeviceInfoList", c.byref(count))
        matches = []
        for index in range(count.value):
            info = [win.DWORD() for _ in range(4)]
            serial, description = c.create_string_buffer(64), c.create_string_buffer(128)
            handle = c.c_void_p()
            self.call("FT_GetDeviceInfoDetail", index, *[c.byref(v) for v in info],
                      serial, description, c.byref(handle))
            identifier = serial.value.decode("ascii")
            if (info[2].value == 0x04036001 and identifier and
                    devices[0].serial_number in (identifier, identifier + "A")):
                matches.append(serial.value)
        if len(matches) != 1:
            raise IOError(f"no unique D2XX device for {port}")
        self.call("FT_OpenEx", c.c_char_p(matches[0]), 1, c.byref(self.handle))
        try:
            number = win.LONG()
            self.call("FT_GetComPortNumber", self.handle, c.byref(number))
            if f"com{number.value}" != port.casefold():
                raise ValueError("D2XX handle and requested COM port differ")
            self.call("FT_SetUSBParameters", self.handle, 64, 64)
            self.call("FT_SetLatencyTimer", self.handle, 2)
            self.call("FT_SetBaudRate", self.handle, baud)
            self.call("FT_SetDataCharacteristics", self.handle, 8, 0, 0)
            self.call("FT_SetFlowControl", self.handle, 0, 0, 0)
            self.call("FT_SetTimeouts", self.handle, 20, 100)
            latency = c.c_ubyte()
            self.call("FT_GetLatencyTimer", self.handle, c.byref(latency))
            if latency.value != 2:
                raise IOError("FT232R latency setting did not take effect")
            self.settings = dict(driver="D2XX", port=port, serial=matches[0].decode(),
                                 usb_in_bytes=64, latency_ms=latency.value, baud=baud)
        except BaseException:
            self.close()
            raise

    def call(self, name, *args):
        status = getattr(self.dll, name)(*args)
        if status:
            raise IOError(f"{name} returned FT_STATUS {status}")

    @property
    def in_waiting(self):
        count = win.DWORD()
        self.call("FT_GetQueueStatus", self.handle, c.byref(count))
        return count.value

    def read(self, count):
        data = c.create_string_buffer(count)
        actual = win.DWORD()
        self.call("FT_Read", self.handle, data, count, c.byref(actual))
        return data.raw[:actual.value]

    def write(self, data):
        actual = win.DWORD()
        self.call("FT_Write", self.handle, c.c_char_p(data), len(data), c.byref(actual))
        return actual.value

    def reset_input_buffer(self):
        self.call("FT_Purge", self.handle, 1)

    def close(self):
        if self.handle.value:
            self.call("FT_Close", self.handle)
            self.handle = c.c_void_p()
