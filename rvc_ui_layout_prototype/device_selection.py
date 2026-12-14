"""Resolve saved audio choices without treating enumeration indexes as identity."""


def match_device(devices, name, index=None, host=None):
    if not name:
        return None
    matches = [device for device in devices
               if device.get("name") == name
               and not device.get("missing")
               and (not host or device.get("hostapi_name") == host)]
    if not matches and (not host or host in ('Windows WASAPI', 'MME', 'Windows DirectSound')):
        role = cable_role(name)
        if role:
            matches = [device for device in devices if not device.get('missing')
                       and (not host or device.get('hostapi_name') == host)
                       and cable_role(device.get('name', '')) == role]
            # Migration must be unambiguous; a stale index cannot resolve duplicates.
            return matches[0] if len(matches) == 1 else None
    try:
        index = int(index) if index is not None else None
    except (TypeError, ValueError):
        index = None
    # An index is only a hint among devices whose name AND host already match.
    if index is not None:
        for device in matches:
            if device.get("index") == index:
                return device
    return matches[0] if len(matches) == 1 else None


def cable_role(name):
    """Recognize only our exact alias plus the known adapter suffix, never substrings."""
    for suffix in (' (VB-Audio Virtual Cable)', '(VB-Audio Virtual Cable)'):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    for role in ('Output', '16ch', 'Mic'):
        if name in ('Blackwhale '+role, 'Blackwhale RVCv2 Client '+role):
            return role
    return None
