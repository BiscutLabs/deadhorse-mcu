"""Read native XInput reports only when a single 1708 Bluetooth HID and XInput slot agree."""
import ctypes as c


class Gamepad(c.Structure):
    _fields_ = [("buttons", c.c_uint16), ("lt", c.c_uint8), ("rt", c.c_uint8),
                *[(k, c.c_int16) for k in ("lx", "ly", "rx", "ry")]]


class State(c.Structure):
    _fields_ = [("packet", c.c_uint32), ("pad", Gamepad)]


class Capabilities(c.Structure):
    _fields_ = [("type", c.c_uint8), ("subtype", c.c_uint8), ("flags", c.c_uint16),
                ("pad", Gamepad), ("vibration", c.c_uint16*2)]


class RawDevice(c.Structure):
    _fields_ = [("handle", c.c_void_p), ("kind", c.c_uint32)]


def choose(paths, slots):
    """Microsoft identifies XInput collections by 'IG_'. Reject ambiguous pairings."""
    ig = [s for s in paths if "&IG_" in s.upper()]
    prefix = r"\\?\HID#{00001124-0000-1000-8000-00805F9B34FB}&VID_045E&PID_02E0&IG_"
    return ig[0] if len(slots)==1 and len(ig)==1 and ig[0].upper().startswith(prefix) else None


class XInputPad:
    def __init__(self):
        self.xi = c.WinDLL("xinput1_4")
        self.xi.XInputGetState.argtypes = [c.c_uint32, c.POINTER(State)]
        self.xi.XInputGetCapabilities.argtypes = [c.c_uint32, c.c_uint32, c.POINTER(Capabilities)]
        self.user32 = c.WinDLL("user32")
        self.user32.GetRawInputDeviceList.argtypes = [c.POINTER(RawDevice), c.POINTER(c.c_uint), c.c_uint]
        self.user32.GetRawInputDeviceInfoW.argtypes = [c.c_void_p, c.c_uint, c.c_void_p, c.POINTER(c.c_uint)]

    def paths(self):
        count = c.c_uint()
        size = c.sizeof(RawDevice)
        enumerate_raw = self.user32.GetRawInputDeviceList
        if enumerate_raw(None,c.byref(count),size) != 0:
            return []
        devices = (RawDevice*count.value)()
        actual = enumerate_raw(devices,c.byref(count),size)
        if actual < 0:
            return []
        result = []
        get = self.user32.GetRawInputDeviceInfoW
        for device in devices[:actual]:
            if device.kind != 2:
                continue
            chars = c.c_uint()
            if get(device.handle,0x20000007,None,c.byref(chars)) < 0 or not chars.value:
                return []
            name = c.create_unicode_buffer(chars.value)
            if get(device.handle,0x20000007,name,c.byref(chars)) < 0:
                return []
            result.append(name.value)
        return result

    def read(self, ident):
        slots = {}
        for i in range(4):
            state = State()
            status = self.xi.XInputGetState(i,c.byref(state))
            if status == 0:
                slots[i] = state
            elif status != 1167: # ERROR_DEVICE_NOT_CONNECTED
                return None, None
        path = choose(self.paths(),slots)
        if path is None:
            return None, None
        slot, state = next(iter(slots.items()))
        cap = Capabilities()
        if self.xi.XInputGetCapabilities(slot,1,c.byref(cap)) or (cap.type,cap.subtype)!=(1,1):
            return None, None
        identity = dict(ident, winmm_slot=ident["slot"], xinput_slot=slot, raw_path=path,
                        type=cap.type, subtype=cap.subtype)
        return (state.packet, *(getattr(state.pad,k) for k,_ in Gamepad._fields_)), identity
