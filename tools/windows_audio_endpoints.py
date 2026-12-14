"""Installer-only Windows endpoint access. Never opens an audio stream."""
import ctypes as c
from contextlib import contextmanager
import uuid
import winreg


class GUID(c.Structure):
    _fields_ = [('bytes', c.c_ubyte * 16)]

    @classmethod
    def of(cls, value):
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)


class PROPERTYKEY(c.Structure):
    _fields_ = [('fmtid', GUID), ('pid', c.c_uint32)]


class PROPVARIANT(c.Structure):
    _fields_ = [('vt', c.c_ushort), ('reserved', c.c_ushort * 3), ('value', c.c_void_p * 2)]


DEVICE_KEY = 'a45c254e-df1c-4efd-8020-67d146a850e0'
INTERFACE_KEY = '026e516e-b814-414b-83cd-856d6fef4822'
ENDPOINT_KEY = '1da5d803-d492-4edd-8c23-e0c0ffee7f0e'


def check(result):
    if result < 0:
        raise OSError('Windows audio API failed: 0x%08X' % (result & 0xffffffff))


def method(pointer, slot, result_type, *argtypes):
    table = c.cast(pointer, c.POINTER(c.POINTER(c.c_void_p))).contents
    return c.WINFUNCTYPE(result_type, c.c_void_p, *argtypes)(table[slot])


def release(pointer):
    if pointer:
        method(pointer, 2, c.c_ulong)(pointer)


def create(clsid, iid):
    instance = c.c_void_p()
    function = c.windll.ole32.CoCreateInstance
    function.argtypes = [c.POINTER(GUID), c.c_void_p, c.c_uint32, c.POINTER(GUID), c.POINTER(c.c_void_p)]
    function.restype = c.c_long
    check(function(c.byref(GUID.of(clsid)), None, 1, c.byref(GUID.of(iid)), c.byref(instance)))
    return instance


@contextmanager
def com_initialized():
    result = c.windll.ole32.CoInitializeEx(None, 2)
    # An existing MTA also permits these calls; do not uninitialize its ownership.
    if result != -2147417850:
        check(result)
    try:
        yield
    finally:
        if result >= 0:
            c.windll.ole32.CoUninitialize()


def property_value(store, fmtid, pid):
    key = PROPERTYKEY(GUID.of(fmtid), pid)
    value = PROPVARIANT()
    check(method(store, 5, c.c_long, c.POINTER(PROPERTYKEY), c.POINTER(PROPVARIANT))(
        store, c.byref(key), c.byref(value)))
    try:
        if value.vt == 31:
            return c.wstring_at(value.value[0]) if value.value[0] else ''
        if value.vt == 19:
            return int(value.value[0] or 0)
        return None
    finally:
        c.windll.ole32.PropVariantClear(c.byref(value))


def enumerate_endpoints():
    result = []
    with com_initialized():
        enumerator = create('bcde0395-e52f-467c-8e3d-c4579291692e', 'a95664d2-9614-4f35-a746-de8db63617e6')
        try:
            for flow, direction in ((0, 'render'), (1, 'capture')):
                collection = c.c_void_p()
                check(method(enumerator, 3, c.c_long, c.c_int, c.c_uint32, c.POINTER(c.c_void_p))(
                    enumerator, flow, 11, c.byref(collection)))
                try:
                    count = c.c_uint32()
                    check(method(collection, 3, c.c_long, c.POINTER(c.c_uint32))(collection, c.byref(count)))
                    for number in range(count.value):
                        device, store, identifier = c.c_void_p(), c.c_void_p(), c.c_void_p()
                        try:
                            check(method(collection, 4, c.c_long, c.c_uint32, c.POINTER(c.c_void_p))(collection, number, c.byref(device)))
                            check(method(device, 4, c.c_long, c.c_uint32, c.POINTER(c.c_void_p))(device, 0, c.byref(store)))
                            check(method(device, 5, c.c_long, c.POINTER(c.c_void_p))(device, c.byref(identifier)))
                            state = c.c_uint32()
                            check(method(device, 6, c.c_long, c.POINTER(c.c_uint32))(device, c.byref(state)))
                            result.append(dict(id=c.wstring_at(identifier), direction=direction, state=state.value,
                                name=property_value(store, DEVICE_KEY, 14), description=property_value(store, DEVICE_KEY, 2),
                                adapter=property_value(store, INTERFACE_KEY, 2),
                                form_factor=property_value(store, ENDPOINT_KEY, 0)))
                        finally:
                            if identifier:
                                c.windll.ole32.CoTaskMemFree(identifier)
                            release(store)
                            release(device)
                finally:
                    release(collection)
        finally:
            release(enumerator)
    return result


def cable_service_present():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r'SYSTEM\CurrentControlSet\Services\VBAudioVACMME', 0, winreg.KEY_READ):
            return True
    except FileNotFoundError:
        return False


def default_endpoints():
    result = []
    with com_initialized():
        enumerator = create('bcde0395-e52f-467c-8e3d-c4579291692e', 'a95664d2-9614-4f35-a746-de8db63617e6')
        try:
            for flow in (0, 1):
                for role in (0, 1, 2):
                    device, identifier = c.c_void_p(), c.c_void_p()
                    try:
                        hr = method(enumerator, 4, c.c_long, c.c_int, c.c_int, c.POINTER(c.c_void_p))(enumerator, flow, role, c.byref(device))
                        if (hr & 0xffffffff) == 0x80070490:
                            continue
                        check(hr)
                        check(method(device, 5, c.c_long, c.POINTER(c.c_void_p))(device, c.byref(identifier)))
                        result.append(dict(flow=flow, role=role, id=c.wstring_at(identifier)))
                    finally:
                        if identifier:
                            c.windll.ole32.CoTaskMemFree(identifier)
                        release(device)
        finally:
            release(enumerator)
    return result


def restore_defaults(previous):
    current = {(item['flow'], item['role']): item['id'] for item in default_endpoints()}
    devices = enumerate_endpoints()
    available = {item['id'] for item in devices if item['state'] == 1}
    cables = {item['id'] for item in devices if item.get('adapter') == 'VB-Audio Virtual Cable'}
    with com_initialized():
        policy = create('870af99c-171d-4f9e-af0d-e63df40c2bc9', 'f8679f50-850a-41cf-9c72-430f290290c8')
        try:
            for item in previous:
                if item['id'] in available and current.get((item['flow'], item['role'])) in cables and current.get((item['flow'], item['role'])) != item['id']:
                    check(method(policy, 13, c.c_long, c.c_wchar_p, c.c_int)(policy, item['id'], item['role']))
        finally:
            release(policy)


def set_display_name(endpoint_id, name, description=None):
    """Use the Windows policy service; do not edit driver files or registry ACLs.

    IPolicyConfig is not a supported public Microsoft API. Caller must verify
    readback and report failure on unsupported Windows versions, not fall back
    to taking registry ownership or changing a different audio device.
    """
    with com_initialized():
        policy = create('870af99c-171d-4f9e-af0d-e63df40c2bc9', 'f8679f50-850a-41cf-9c72-430f290290c8')
        try:
            function = method(policy, 12, c.c_long, c.c_wchar_p, c.c_int, c.POINTER(PROPERTYKEY), c.POINTER(PROPVARIANT))
            # FriendlyName (14) is derived by Windows. Only change DeviceDesc;
            # do not require a particular adapter suffix/spacing on readback.
            for pid, label in ((2, description if description is not None else name),):
                text = c.create_unicode_buffer(label)
                value = PROPVARIANT()
                value.vt = 31
                value.value[0] = c.cast(text, c.c_void_p).value
                key = PROPERTYKEY(GUID.of(DEVICE_KEY), pid)
                try:
                    check(function(policy, endpoint_id, False, c.byref(key), c.byref(value)))
                except OSError as exc:
                    elevated = bool(c.windll.shell32.IsUserAnAdmin())
                    raise OSError('%s; operation=SetPropertyValue; endpoint=%s; property=%s; administrator=%s' %
                                  (exc, endpoint_id, pid, elevated)) from exc
        finally:
            release(policy)
