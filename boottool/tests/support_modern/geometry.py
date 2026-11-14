# One geometry per model run. Do not mix different MCU families in one bus.
FLASH_BYTES=8192
BOOT=0x1f00
PAGE_BYTES=64
RAMEND=0x4ff
EEPROM_BYTES=512
NRWW_START=0x1800
def configure(flash,boot,page,ramend,eeprom,nrww):
    global FLASH_BYTES,BOOT,PAGE_BYTES,RAMEND,EEPROM_BYTES,NRWW_START
    FLASH_BYTES,BOOT,PAGE_BYTES,RAMEND,EEPROM_BYTES,NRWW_START=flash,boot,page,ramend,eeprom,nrww
