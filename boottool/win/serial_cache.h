/* A performance hint only. Never reuse an identity or MCU result from it. */
#ifndef MAT_SERIAL_CACHE_KEY
#define MAT_SERIAL_CACHE_KEY L"Software\\MAT\\BootTool\\Discovery"
#endif
typedef struct {
    DWORD version,baud;
    char port[128];
    wchar_t instance_id[256];
} mat_serial_hint;

static int mat_serial_hint_valid(const mat_serial_hint *hint)
{
    size_t i;
    if(hint->version!=1||!memchr(hint->port,0,sizeof(hint->port))||
       !wmemchr(hint->instance_id,0,256)||hint->baud<9600||hint->baud>1000000||
       strncmp(hint->port,"COM",3)||hint->port[3]<'1'||hint->port[3]>'9')return 0;
    for(i=3;hint->port[i]>='0'&&hint->port[i]<='9';++i){}
    return !hint->port[i]&&i<=8;
}
static int mat_load_serial_hint(mat_serial_hint *hint)
{
    DWORD size=sizeof(*hint),type=0;
    memset(hint,0,sizeof(*hint));
    if(RegGetValueW(HKEY_CURRENT_USER,MAT_SERIAL_CACHE_KEY,L"LastSerial.v1",RRF_RT_REG_BINARY,&type,hint,&size)!=ERROR_SUCCESS||
       type!=REG_BINARY||size!=sizeof(*hint)||!mat_serial_hint_valid(hint)) {
        memset(hint,0,sizeof(*hint));return 0;
    }
    return 1;
}
static void mat_save_serial_hint(const mat_programmer_device *device)
{
    mat_serial_hint hint;HKEY key;
    if(!device->target_checked||!device->target_matches||!strcmp(device->type,"usbasp"))return;
    memset(&hint,0,sizeof(hint));hint.version=1;hint.baud=device->serial_baud;
    memcpy(hint.port,device->port,sizeof(hint.port));memcpy(hint.instance_id,device->instance_id,sizeof(hint.instance_id));
    if(!mat_serial_hint_valid(&hint))return;
    if(RegCreateKeyExW(HKEY_CURRENT_USER,MAT_SERIAL_CACHE_KEY,0,NULL,0,KEY_SET_VALUE,NULL,&key,NULL)!=ERROR_SUCCESS)return;
    RegSetValueExW(key,L"LastSerial.v1",0,REG_BINARY,(const BYTE*)&hint,sizeof(hint));RegCloseKey(key);
}
