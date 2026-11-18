"""Match installed boot bytes independently of the user's MCU/clock hint."""
from functools import lru_cache
from .protocol import DEVICES,allowed_clocks,allowed_bauds,device
from .profile import ProfileInspector
from .engine import Session


@lru_cache(maxsize=96)
def inspector(mcu,hz):return ProfileInspector(mcu,hz)


def matching_profiles(boot,address,baud,identity,preferred_mcu,preferred_hz):
    found=[]
    names=sorted(DEVICES,key=lambda name:name!=device(preferred_mcu).name)
    for name in names:
        target=DEVICES[name]
        if (target.app_size,target.boot_bytes)!=(address,len(boot)):continue
        clocks=sorted(allowed_clocks(name),key=lambda hz:hz!=preferred_hz)
        for hz in clocks:
            if baud not in allowed_bauds(hz):continue
            try:found.append(inspector(name,hz).boot(boot,baud,identity))
            except ValueError:continue
    return found


def select_profile(node,mcu,hz):
    return next((p for p in node.get('compatible_profiles',())
                 if p['selected_mcu']==device(mcu).name and p['cpu_hz']==hz),None)


def profile_choices(node):
    return ', '.join(f"{p['mcu']} / {p['cpu_hz']/1000000:g} MHz" for p in node.get('compatible_profiles',())) or 'unrecognized bootloader'


def identify_node(io,identity,baud,preferred_mcu,preferred_hz,progress=lambda *a:None,log=lambda text:None):
    """Only READ candidate boot locations; never infer a unique silicon variant.

    The largest host READ geometry permits the three known boot locations.
    Matching starts at the selected model's location. Smaller-device aliases
    or virtual INFO data cannot pass exact regenerated boot comparison.
    """
    target=device(preferred_mcu)
    regions=list(dict.fromkeys([(target.app_size,target.boot_bytes),
                                *((d.app_size,d.boot_bytes) for d in DEVICES.values())]))
    reader=Session(io,identity,baud,None,mcu='atmega328p',log=log)
    for address,length in regions:
        progress('Identify bootloader',address,32768)
        reader.select()
        boot=b''.join(reader.read_range(at,min(256,address+length-at)) for at in range(address,address+length,256))
        reader.hold()
        matches=matching_profiles(boot,address,baud,identity,target,preferred_hz)
        if not matches:continue
        selected=next((p for p in matches if p['selected_mcu']==target.name and p['cpu_hz']==preferred_hz),None)
        profile=selected or matches[0]
        session=Session(io,identity,baud,inspector(profile['selected_mcu'],profile['cpu_hz']),mcu=profile['selected_mcu'],log=log)
        session.qualify_break(boot,progress)
        session.select();bus_address=session.info();session.hold()
        return dict(id=f'{identity:06X}',address=bus_address,baud=baud,profile=profile,
                    compatible_profiles=matches,selection_matches=selected is not None,
                    silicon_identified=False,discovery_read='candidate_boot_sections'),boot
    reader.hold()
    return dict(id=f'{identity:06X}',address=None,baud=baud,
                profile={'mcu':'Unrecognized bootloader','led_enabled':False},compatible_profiles=[],
                selection_matches=False,silicon_identified=False,discovery_read='candidate_boot_sections'),None
