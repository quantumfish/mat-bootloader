"""Native Windows/offline verification; no programmer operation is performed."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
BUILD=ROOT/'build/windows'
OUT=BUILD/'verification'
CORE=[ROOT/'src'/f'{name}.c' for name in ('config','firmware','sha256','ihex','identity')]
EXE=BUILD/'MAT_BootTool_x64.exe'

def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def verify_328_layout(flash,code_bytes):
    assert len(flash)==32768 and 0<code_bytes<=256 and code_bytes%2==0
    code=flash[0x7e00:0x7e00+code_bytes]
    assert all(code[i:i+2]!=b'\xff\xff' for i in range(0,code_bytes,2)), 'erased hole in contiguous328 code'
    assert flash[0x7e00+code_bytes:]==b'\xff'*(512-code_bytes), '328 reserved boot tail must remain erased'

def decode(p):
    data={};base=0;eof=False
    for line in p.read_text(encoding='ascii').splitlines():
        assert not eof and line.startswith(':')
        b=bytes.fromhex(line[1:]);assert len(b)==b[0]+5 and sum(b)%256==0
        addr=int.from_bytes(b[1:3],'big');kind=b[3];payload=b[4:-1]
        if kind==0:
            for i,value in enumerate(payload):
                assert base+addr+i not in data
                data[base+addr+i]=value
        elif kind==4:
            assert addr==0 and len(payload)==2
            base=int.from_bytes(payload,'big')<<16
        elif kind==1:
            assert addr==0 and not payload;eof=True
        else:raise AssertionError(kind)
    assert eof
    return bytes(data[i] for i in range(len(data)))

def main():
    global EXE
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser()
    parser.add_argument('--compiler',type=Path,required=True)
    parser.add_argument('--model',action='store_true')
    parser.add_argument('--avr-bin',type=Path,help='with --model, also run modern AVR models and independent GNU assemblies')
    parser.add_argument('--executable',type=Path,default=EXE)
    args=parser.parse_args()
    EXE=args.executable.resolve()
    OUT.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();env['PATH']=str(args.compiler.parent)+os.pathsep+env['PATH']
    report={'status':'INCOMPLETE','hardware_access':False,'sanitizers':False,
            'bounded_models_requested':args.model,'modern_model_requested':bool(args.model and args.avr_bin),
            'modern_execution_model':{'status':'NOT_RUN'},
            'no_de_execution_model':{'status':'NOT_RUN'},
            'm328_counter_execution_model':{'status':'NOT_RUN'},
            'compiler':str(args.compiler),'commands':[],'cli_cases':[]}
    path=OUT/'windows-verification.json'
    def save():path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    def run(cmd,expected=0,label=None,timeout=120):
        start=time.monotonic()
        r=subprocess.run(list(map(str,cmd)),cwd=ROOT,env=env,capture_output=True,
                         text=True,encoding='utf-8',errors='replace',timeout=timeout)
        row={'label':label,'arguments':list(map(str,cmd)),'exit_code':r.returncode,
             'elapsed_seconds':round(time.monotonic()-start,3),'stdout':r.stdout,'stderr':r.stderr}
        report['commands'].append(row);save()
        assert r.returncode==expected,f'{label or cmd[0]}: {r.returncode}, expected {expected}\n{r.stdout}\n{r.stderr}'
        print('PASS',label or Path(str(cmd[0])).name,flush=True)
        return r
    save()
    run([args.compiler,'--version'],label='compiler version')
    run([sys.executable,'-B',ROOT/'tools/prepare_templates.py','--check'],label='frozen templates/provenance')
    run([sys.executable,'-B',ROOT/'tools/prepare_m16_templates.py'],label='ATmega16 templates/provenance')
    run([sys.executable,'-B',ROOT/'tools/prepare_modern_templates.py'],label='modern templates/provenance')
    run([sys.executable,'-B',ROOT/'tools/prepare_no_de_templates.py'],label='no-DE templates/provenance')
    run([sys.executable,'-B',ROOT/'tools/prepare_legacy_modern_templates.py'],label='immutable legacy modern templates/provenance')
    common=['-std=c11','-O2','-Wall','-Wextra','-Wpedantic','-Werror','-Wformat=2','-I',ROOT/'include']
    for name in ['test_config','test_util','test_identity','test_firmware','test_m16','test_modern','test_modern_revisions','test_m8_revisions','test_nano_clock','test_clocks','test_no_de','test_usbasp_sck','test_usbasp_port']:
        target=OUT/f'{name}.exe'
        run([args.compiler,*common,*CORE,ROOT/'tests'/f'{name}.c','-o',target],label=f'compile {name}')
        run([target],label=name)
    run([args.compiler,*common,'-I',ROOT/'win',ROOT/'win/quote.c',ROOT/'win/tests/test_quote.c',
         '-o',OUT/'test_quote.exe'],label='compile argument quoting')
    run([OUT/'test_quote.exe'],label='argument quoting')
    run([args.compiler,*common,*CORE,ROOT/'win/file_io.c',ROOT/'win/tests/test_gui_form.c',
         '-lole32','-o',OUT/'test_gui_form.exe'],label='compile production form logic')
    run([OUT/'test_gui_form.exe'],label='production form logic (in-memory controls, no desktop input)')
    for name in ['test_factory_sequence','test_target_snapshot','test_discovery_policy','test_readback_id','test_serial_identity','test_serial_discovery','test_target_selection','test_discovery_scan','test_parallel_discovery','test_serial_cache']:
        run([args.compiler,*common,'-I',ROOT/'src',*CORE,ROOT/'win/tests'/f'{name}.c','-ladvapi32','-o',OUT/f'{name}.exe'],label=f'compile {name}')
        run([OUT/f'{name}.exe'],label=name)
    run([args.compiler,*common,'-municode',ROOT/'win/tests/test_single_instance.c','-luser32','-o',OUT/'test_single_instance.exe'],label='compile single instance')
    run([OUT/'test_single_instance.exe'],label='single instance cross-process lease and activation policy')
    preview_rc=OUT/'picker-preview.rc'
    preview_rc.write_text('1 24 "'+(ROOT/'win/app.manifest').as_posix()+'"\n',encoding='utf-8')
    run([args.compiler.parent/'windres.exe','-i',preview_rc,'-o',OUT/'picker-preview.o'],label='picker preview manifest')
    run([args.compiler,*common,ROOT/'win/programmer_picker.c',ROOT/'win/tests/preview_programmer_picker.c',OUT/'picker-preview.o','-lcomctl32','-o',OUT/'preview_programmer_picker.exe'],label='compile production picker UI preview (synthetic list, no hardware)')
    library=OUT/'matboottool_core.dll' 
    run([args.compiler,*common,'-shared','-Wl,--export-all-symbols',*CORE,'-o',library],label='Windows core DLL for independent AVR model')
    config=json.loads((ROOT/'examples/board.example.json').read_text(encoding='utf-8'))
    copy=OUT/('Unicode and spaces — проверка '+str(time.time_ns()))
    copy.mkdir(exist_ok=True)
    config_path=copy/'плата MAT.json'
    config['profile_name']='MAT — проверка Unicode и пробелов'
    config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    jobs=Path(os.environ['LOCALAPPDATA'])/'MAT/BootTool/jobs'
    journal=Path(os.environ.get('PROGRAMDATA',r'C:\ProgramData'))/'MATBootTool/identity-utc20-v1.journal'
    def snapshot():
        return {'jobs':sorted(p.name for p in jobs.iterdir()) if jobs.exists() else None,
                'journal_sha256':digest(journal) if journal.exists() else None}
    before=snapshot()
    def cli(label,arguments,expected=0,executable=EXE):
        r=run([executable,*arguments],expected,label)
        report['cli_cases'].append({'name':label,'exit_code':r.returncode});save()
        return r
    def legacy_upgrade(c,expected_flash,version,sha,label):
        legacy=json.loads(json.dumps(c));legacy['bootloader'].update(version=version,source_sha256=sha)
        legacy_path=copy/f'{label}-legacy.json';legacy_path.write_text(json.dumps(legacy),encoding='utf-8')
        before_digest=digest(legacy_path)
        cli(f'{label} historical profile rejected',['validate','--config',legacy_path],3)
        prefix=copy/f'{label}-legacy-export'
        cli(f'{label} historical profile export rejected',['generate-test','--config',legacy_path,'--id','123456','--output',prefix],3)
        assert digest(legacy_path)==before_digest and not Path(str(prefix)+'.flash.hex').exists()
        legacy['bootloader']['source_sha256']='0'*64;legacy_path.write_text(json.dumps(legacy),encoding='utf-8')
        cli(f'{label} unknown old provenance rejected',['validate','--config',legacy_path],3)
    cli('help',['--help'])
    cli('validate Unicode configuration',['validate','--config',config_path])
    cli('plan',['plan','--config',config_path])
    shared_config=json.loads(json.dumps(config))
    shared_config['led'].update(port='B',bit=5)
    shared_config['safety']['shared_isp_pins_confirmed']=False
    shared_path=copy/'unconfirmed-shared.json'
    shared_path.write_text(json.dumps(shared_config),encoding='utf-8')
    for name,argv,code in [
        ('unknown command',['unknown'],2),
        ('probe erase option refused',['probe','--config',config_path,'--yes-erase'],2),
        ('missing config',['validate'],2),
        ('duplicate config',['validate','--config',config_path,'--config',config_path],2),
        ('missing erase consent',['program','--config',config_path],2),
        ('unconfirmed shared ISP program',['program','--config',shared_path,'--yes-erase'],3),
        ('unconfirmed shared ISP verify',['verify','--config',shared_path,'--id','123456'],3),
        ('reserved verify ID',['verify','--config',config_path,'--id','FFFFFF'],2),
        ('ID prefix rejected',['verify','--config',config_path,'--id','0x123456'],2),
        ('offline config COM device rejected',['validate','--config','COM9'],3),
        ('offline config superscript device rejected',['validate','--config','COM¹'],3),
        ('offline config namespace rejected',['validate','--config',r'\\.\COM9'],3),
        ('offline config stream rejected',['validate','--config',str(config_path)+':data'],3),
    ]:cli(name,argv,code)
    cli('auto-ID verify with unconfirmed shared ISP refused',['verify','--config',shared_path],3)
    cli('quick discovery unexpected option refused',['find-programmer','--invalid'],2)
    cli('discovery unexpected option refused',['list-programmers','--config',config_path],2)
    cli('discovery unsupported MCU refused before hardware',['find-programmer','--mcu','unsupported'],3)
    bad=copy/'bad.json';bad.write_text('{"schema_version":1,"schema_version":1}',encoding='utf-8')
    cli('duplicate JSON field',['validate','--config',bad],3)
    bad.write_text('{"schema_version":1,"unknown":0}',encoding='utf-8')
    cli('unknown JSON field',['validate','--config',bad],3)
    saved_programmer=json.loads(json.dumps(config['programmer']))
    for kind,baud in [('stk500v2',115200),('stk500v1',19200),('arduino_as_isp',19200)]:
        config['programmer'].update(type=kind,port='COM21',serial_baud=baud)
        config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        cli(f'{kind} serial profile',['validate','--config',config_path])
        cli(f'{kind} offline plan',['plan','--config',config_path])
    config['programmer']=saved_programmer
    for mode in ['auto','software','legacy','invalid']:
        config['programmer']['usbasp_sck_mode']=mode
        config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        cli(f'SCK mode {mode}', ['validate','--config',config_path], 3 if mode=='invalid' else 0)
    config['programmer'].pop('usbasp_sck_mode')
    config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    cli('old 0.1.0 JSON defaults to auto',['validate','--config',config_path])
    config['programmer']['usbasp_sck_mode']='auto'
    saved_config=json.loads(json.dumps(config))
    config['bootloader'].update(version='mat-guard24-discovery01-id24-256-r1',source_sha256='3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910')
    config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    cli('stale r1 profile refused by CLI',['validate','--config',config_path],3)
    config=saved_config
    for supply,bod,low,code in [(3300,4000,0x3f,3),(5000,4000,0x3f,0),(3300,2700,0xbf,0)]:
        config['power'].update(supply_mv=supply,bod_mv=bod);config['fuses']['lfuse']=low
        config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        cli(f'supply {supply} BOD {bod}', ['validate','--config',config_path],code)
    moved=copy/'MAT BootTool проверка.exe';moved.write_bytes(EXE.read_bytes())
    cli('EXE Unicode/spaces path',['validate','--config',config_path],executable=moved)
    reference=ROOT/'build/gnu-m8-r3'
    generated=[]
    for pin,level in [(3,0),(3,1),(5,1),(None,1)]:
        for baud in [9600,19200,38400,57600,115200,230400,460800]:
            config['led'].update(enabled=pin is not None,port='D',bit=pin if pin is not None else 3,active_level=level)
            config['rs485']['baud']=baud
            config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            prefix=copy/f'образ_D{pin}_{level}_{baud}'
            cli(f'generate D{pin}/{level}/{baud}',['generate-test','--config',config_path,'--id','123456','--output',prefix])
            flash=decode(Path(str(prefix)+'.flash.hex'));eeprom=decode(Path(str(prefix)+'.eeprom.hex'))
            assert len(flash)==8192 and flash[:2]==bytes.fromhex('9acf' if pin is not None else '99cf') and flash[2:0x1f00]==b'\xff'*(0x1f00-2)
            assert eeprom==bytes([config['rs485']['address']])+b'\xff'*511
            profile=f'led_PD{pin}_{"high" if level else "low"}' if pin is not None else 'led_none'
            expected=reference/profile/f'baud_{baud}/program.bin'
            assert flash[0x1f00:]==expected.read_bytes(),f'Windows generator vs real GNU mismatch: {prefix}'
            generated.append({'pin':f'PD{pin}','active_level':level,'baud':baud,
                              'boot_sha256':hashlib.sha256(flash[0x1f00:]).hexdigest()})
    before_files={s:digest(Path(str(prefix)+s)) for s in ['.flash.hex','.eeprom.hex']}
    cli('export overwrite refused',['generate-test','--config',config_path,'--id','123456','--output',prefix],4)
    assert all(digest(Path(str(prefix)+suffix))==value for suffix,value in before_files.items())
    m16_header=(ROOT/'src/templates_m16.h').read_text(encoding='utf-8')
    m16_version=re.search(r'#define MAT_BOOT_VERSION_M16 "([^"]+)"',m16_header).group(1)
    m16_sha=re.search(r'#define MAT_SOURCE_SHA256_M16 "([^"]+)"',m16_header).group(1)
    m16_generated=[]
    for variant,supply in [('atmega16',5000),('atmega16l',3300),('atmega16a',3300)]:
        m16_config=json.loads(json.dumps(config))
        m16_config.update(mcu=variant)
        m16_config['bootloader'].update(version=m16_version,source_sha256=m16_sha)
        m16_config['power'].update(supply_mv=supply,bod_mv=2700)
        m16_config['fuses'].update(lfuse=0xbf,hfuse=0xce)
        m16_config['rs485']['baud']=115200
        for led in [True,False]:
            m16_config['led'].update(enabled=led,port='D',bit=5,active_level=1)
            m16_path=copy/f'{variant}-led{int(led)}.json'
            m16_path.write_text(json.dumps(m16_config),encoding='utf-8')
            cli(f'{variant} LED={led} configuration',['validate','--config',m16_path])
            plan=cli(f'{variant} LED={led} plan',['plan','--config',m16_path]).stdout
            assert '16384' in plan and '0x3F00' in plan and 'page 128' in plan
            m16_prefix=copy/f'{variant}-led{int(led)}'
            cli(f'{variant} LED={led} Windows export',['generate-test','--config',m16_path,'--id','123456','--output',m16_prefix])
            flash=decode(Path(str(m16_prefix)+'.flash.hex'));eeprom=decode(Path(str(m16_prefix)+'.eeprom.hex'))
            assert len(flash)==16384 and len(flash[0x3f00:])==256
            assert flash[0x3ffa:]==b'\xff'*6,'ATmega16 boot tail is free padding, without legacy urboot metadata'
            assert flash[:2]==bytes.fromhex('0c94') and int.from_bytes(flash[2:4],'little')*2==(0x3f36 if led else 0x3f34)
            assert flash[4:0x3f00]==b'\xff'*(0x3f00-4)
            assert eeprom==bytes([m16_config['rs485']['address']])+b'\xff'*511
            m16_generated.append({'mcu':variant,'led':led,'flash_bytes':len(flash),'boot_sha256':hashlib.sha256(flash[0x3f00:]).hexdigest()})
        if variant=='atmega16':
            m16_config['power']['supply_mv']=3300
            m16_path.write_text(json.dumps(m16_config),encoding='utf-8')
            cli('plain ATmega16 undervoltage rejected',['validate','--config',m16_path],3)
    modern=json.loads((ROOT/'refs/modern-provenance.json').read_text())
    modern_generated=[]
    for variant,base,size,boot,page,ee in [
        ('atmega88','atmega88',8192,0x1f00,64,512),('atmega88p','atmega88',8192,0x1f00,64,512),
        ('atmega168','atmega168',16384,0x3f00,128,512),('atmega168p','atmega168',16384,0x3f00,128,512),
        ('atmega328','atmega328p',32768,0x7e00,128,1024),('atmega328p','atmega328p',32768,0x7e00,128,1024),
        ('atmega328pb','atmega328p',32768,0x7e00,128,1024)]:
        modern_config=json.loads(json.dumps(config));modern_config['mcu']=variant
        modern_config['bootloader'].update(version=modern['version'],source_sha256=modern['source_sha256'])
        modern_config['power'].update(supply_mv=3300,bod_mv=2700)
        modern_config['fuses'].update(lfuse=0xf7,hfuse=0xce if size==32768 else 0xcd,efuse=0xfd if size==32768 else 0xfe)
        if variant=='atmega328pb':
            modern_config['clock']['full_swing']=False
            modern_config['fuses'].update(lfuse=0xfd,efuse=0xf5)
        modern_config['rs485']['baud']=115200
        for led in [True,False]:
            modern_config['led'].update(enabled=led,port='D',bit=3,active_level=1)
            fixture=next(p for p in modern['profiles'] if p['mcu']==base and p['enabled']==led)
            modern_path=copy/f'{variant}-led{int(led)}.json';modern_path.write_text(json.dumps(modern_config),encoding='utf-8')
            cli(f'{variant} LED={led} configuration',['validate','--config',modern_path])
            plan=cli(f'{variant} LED={led} plan',['plan','--config',modern_path]).stdout
            assert f'Flash {size} bytes' in plan and f'boot {size-boot} bytes at 0x{boot:04X}' in plan and f'page {page} bytes; EEPROM {ee}' in plan
            assert f'Extended={modern_config["fuses"]["efuse"]:02X}' in plan
            modern_prefix=copy/f'{variant}-led{int(led)}'
            cli(f'{variant} LED={led} Windows export',['generate-test','--config',modern_path,'--id','123456','--output',modern_prefix])
            flash=decode(Path(str(modern_prefix)+'.flash.hex'));eeprom=decode(Path(str(modern_prefix)+'.eeprom.hex'))
            assert len(flash)==size and flash[boot:]==bytes.fromhex(fixture['hex'])
            assert len(eeprom)==ee and eeprom==bytes([modern_config['rs485']['address']])+b'\xff'*(ee-1)
            if size==32768:verify_328_layout(flash,fixture['code_bytes'])
            if size==32768 and led and variant!='atmega328pb':
                legacy_upgrade(modern_config,flash,'mat-guard24-discovery01-id24-256-r3-modern',
                               'e63327123dccdb663ebb4c12e7b7c31825277a5718180bdacc05b015568397c0',variant)
            modern_generated.append({'mcu':variant,'led':led,'flash_bytes':size,'boot_bytes':size-boot,'code_bytes':fixture['code_bytes'],'boot_sha256':hashlib.sha256(flash[boot:]).hexdigest()})
        modern_config['fuses']['efuse']^=1;modern_path.write_text(json.dumps(modern_config),encoding='utf-8')
        cli(f'{variant} wrong extended fuse rejected',['validate','--config',modern_path],3)
    no_de_manifest=json.loads((ROOT/'refs/no-de-provenance.json').read_text(encoding='utf-8'))
    no_de_configs=OUT/'no-de-profiles';no_de_configs.mkdir(exist_ok=True)
    run([args.compiler,*common,*CORE,ROOT/'win/tests/make_no_de_profiles.c','-o',OUT/'make_no_de_profiles.exe'],label='compile no-DE configuration fixture producer')
    run([OUT/'make_no_de_profiles.exe',no_de_configs],label='generate no-DE configuration fixtures with public profile setter')
    no_de_generated=[]
    aliases={'atmega16l':'atmega16','atmega16a':'atmega16','atmega88p':'atmega88','atmega168p':'atmega168','atmega328':'atmega328p','atmega328pb':'atmega328p'}
    for no_de_path in sorted(no_de_configs.glob('*.json')):
        c=json.loads(no_de_path.read_text(encoding='utf-8'));assert c['rs485']['de']['enabled'] is False
        variant=c['mcu'];led=c['led']['enabled'];fixture=next(p for p in no_de_manifest['profiles'] if p['mcu']==aliases.get(variant,variant) and p['enabled']==led)
        no_de_path=copy/no_de_path.name;no_de_path.write_text(json.dumps(c,ensure_ascii=False),encoding='utf-8')
        cli(f'{variant} no-DE LED={led} configuration',['validate','--config',no_de_path])
        plan=cli(f'{variant} no-DE LED={led} plan',['plan','--config',no_de_path]).stdout;assert 'DE/RE unused' in plan
        prefix=copy/f'no-de-{variant}-led{int(led)}'
        cli(f'{variant} no-DE LED={led} Windows export',['generate-test','--config',no_de_path,'--id','123456','--output',prefix])
        flash=decode(Path(str(prefix)+'.flash.hex'));boot=fixture['boot_start']
        assert flash[boot:]==bytes.fromhex(fixture['hex'])
        if variant in ('atmega328','atmega328p','atmega328pb'):verify_328_layout(flash,fixture['code_bytes'])
        if variant in ('atmega328','atmega328p') and led:
            legacy_upgrade(c,flash,'mat-guard24-discovery01-id24-256-r4-modern-node',
                           '46cddbe9cf2706da17bae0d10155eabea5fe673ccd58fdfd875b6a1c61377f41',variant+'-node')
        no_de_generated.append({'mcu':variant,'led':led,'boot_sha256':hashlib.sha256(flash[boot:]).hexdigest(),'code_bytes':fixture['code_bytes']})
        c['rs485']['de'].update(port='B',bit=3)
        no_de_path.write_text(json.dumps(c),encoding='utf-8')
        cli(f'{variant} unused ISP DE pin ignores consent',['validate','--config',no_de_path])
        prefix=copy/f'no-de-stored-pin-{variant}-led{int(led)}'
        cli(f'{variant} unused DE pin preserves bytes',['generate-test','--config',no_de_path,'--id','123456','--output',prefix])
        assert decode(Path(str(prefix)+'.flash.hex'))==flash
        c['rs485']['de']['enabled']=True;no_de_path.write_text(json.dumps(c),encoding='utf-8')
        cli(f'{variant} DE flag/provenance mismatch refused',['validate','--config',no_de_path],3)
    examples=[]
    for example_path in sorted((ROOT/'examples').glob('*.json')):
        c=json.loads(example_path.read_text(encoding='utf-8'));variant=c['mcu']
        result=cli(f'shipped example {example_path.name} validates',['validate','--config',example_path])
        assert 'profile upgraded' not in result.stderr, 'shipped example must already use current provenance'
        prefix=copy/('example-'+example_path.stem)
        cli(f'shipped example {example_path.name} exports',['generate-test','--config',example_path,'--id','123456','--output',prefix])
        flash=decode(Path(str(prefix)+'.flash.hex'));eeprom=decode(Path(str(prefix)+'.eeprom.hex'))
        size=32768 if variant.startswith('atmega328') else 16384 if variant.startswith(('atmega16','atmega168')) else 8192
        assert len(flash)==size and len(eeprom)==(1024 if size==32768 else 512)
        assert eeprom==bytes([c['rs485']['address']])+b'\xff'*(len(eeprom)-1)
        if size==32768:
            de=c['rs485']['de'].get('enabled',True);led=c['led']['enabled']
            verify_328_layout(flash,(256 if led else 250) if de else (250 if led else 244))
        examples.append({'path':example_path.relative_to(ROOT).as_posix(),'mcu':variant,
                         'flash_sha256':hashlib.sha256(flash).hexdigest()})
    after=snapshot();assert before==after,'Offline/unconfirmed commands touched jobs or production identity journal'
    report['offline_filesystem_snapshot_before']=before
    report['offline_filesystem_snapshot_after']=after
    report['generated_images_matching_independent_GNU']=generated
    report['m16_windows_exports']=m16_generated
    report['modern_windows_exports_matching_GNU']=modern_generated
    report['no_de_windows_exports_matching_GNU']=no_de_generated
    report['shipped_example_exports']=examples
    if args.model:
        run([sys.executable,'-B',ROOT/'tests/test_clock_models.py','--library',library],label='seven-clock bounded timing models',timeout=180)
        run([sys.executable,'-B',ROOT/'tests/test_firmware_model.py','--library',library],label='bounded AVR execution of Windows-generated bytes',timeout=900)
        model={'status':'PASS_R2_FIRMWARE_MODEL_WINDOWS','command':report['commands'][-1],
               'core_source_sha256':{p.relative_to(ROOT).as_posix():digest(p) for p in [*CORE,ROOT/'include/mat_boottool.h',ROOT/'src/templates.h',ROOT/'tests/test_firmware_model.py']}}
        (OUT/'firmware-model-verification.json').write_text(json.dumps(model,indent=2)+'\n',encoding='utf-8')
        run([sys.executable,'-B',ROOT/'tests/test_m16_model.py','--library',library],label='bounded ATmega16 execution of Windows-generated bytes',timeout=900)
        report['m16_execution_model']={'status':'PASS_M16_FIRMWARE_MODEL_WINDOWS','command':report['commands'][-1]}
        if args.avr_bin:
            run([sys.executable,'-B',ROOT/'tests/test_modern_model.py','--library',library,'--avr-bin',args.avr_bin],label='bounded modern AVR execution of Windows-generated bytes',timeout=900)
            report['modern_execution_model']={'status':'PASS_MODERN_FIRMWARE_MODEL_WINDOWS','command':report['commands'][-1]}
            run([sys.executable,'-B',ROOT/'tests/test_no_de_model.py','--library',library,'--avr-bin',args.avr_bin],label='bounded no-DE AVR execution of Windows-generated bytes',timeout=900)
            report['no_de_execution_model']={'status':'PASS_NO_DE_FIRMWARE_MODEL_WINDOWS','command':report['commands'][-1]}
            run([sys.executable,'-B',ROOT/'tests/test_m328_counters.py','--library',library,'--avr-bin',args.avr_bin],label='ATmega328 read lengths and unaligned WRITE counters of Windows-generated bytes',timeout=900)
            report['m328_counter_execution_model']={'status':'PASS_M328_COUNTER_MODEL_WINDOWS','command':report['commands'][-1]}
    report.update(status='PASS_WINDOWS_CORE_AND_CLI_OFFLINE' ,exe_sha256=digest(EXE),
                  physical_ISP_tested=False,gui_runtime_tested=False)
    save();print('REPORT',path,flush=True)

if __name__=='__main__':main()
