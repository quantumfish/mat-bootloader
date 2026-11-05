#include <assert.h>
#include <stdio.h>
#include "../serial_identity.h"
int main(void)
{
    uint8_t request[7],frame[]={0x1b,1,0,11,0x0e,1,0,8,'S','T','K','5','0','0','_','2',0};
    uint8_t arduino[]={0x14,'A','V','R',' ','I','S','P',0x10},sync[]={0x14,0x10},value[]={0x14,18,0x10};
    unsigned i,bit,cases=0,number;char name[64];
    mat_stk2_signon_request(1,request);
    assert(!memcmp(request,(uint8_t[]){0x1b,1,0,1,0x0e,1,0x14},7));++cases;
    for(i=0;i<sizeof(frame)-1;++i)frame[sizeof(frame)-1]^=frame[i];
    assert(mat_stk2_signon_response(frame,sizeof(frame),1,name,sizeof(name))&&!strcmp(name,"STK500_2"));++cases;
    for(i=0;i<sizeof(frame);++i)for(bit=0;bit<8;++bit){frame[i]^=(uint8_t)(1u<<bit);assert(!mat_stk2_signon_response(frame,sizeof(frame),1,name,sizeof(name)));frame[i]^=(uint8_t)(1u<<bit);++cases;}
    for(i=0;i<sizeof(frame);++i){assert(!mat_stk2_signon_response(frame,i,1,name,sizeof(name)));++cases;}
    assert(!mat_stk2_signon_response(frame,sizeof(frame),2,name,sizeof(name)));++cases;
    assert(mat_stk1_name(arduino,sizeof(arduino),name,sizeof(name))&&!strcmp(name,"AVR ISP"));++cases;
    assert(!mat_stk1_name(sync,sizeof(sync),name,sizeof(name)));++cases;
    assert(mat_stk1_parameter(value,sizeof(value),&number)&&number==18);++cases;
    assert(mat_stk1_identity("AVR ISP",2,1,18)==2);++cases;
    assert(!mat_stk1_identity("AVR ISP",2,4,4));++cases;
    assert(!mat_stk1_identity("AVRBOOT",2,1,18));++cases;
    assert(mat_stk1_identity("STK500",2,1,18)==1);++cases;
    printf("PASS serial identity: %u cases, v2 checksum/sequence/length, v1 full name+versions, sync-only and bootloader rejection; no hardware.\n",cases);
    return 0;
}
