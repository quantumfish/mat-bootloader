/* Identification only. Never construct ISP-entry, erase or memory-write commands. */
#ifndef MAT_SERIAL_IDENTITY_H
#define MAT_SERIAL_IDENTITY_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>
static void mat_stk2_signon_request(uint8_t sequence,uint8_t bytes[7])
{
    unsigned i;uint8_t checksum=0;
    bytes[0]=0x1b;bytes[1]=sequence;bytes[2]=0;bytes[3]=1;bytes[4]=0x0e;bytes[5]=1;
    for(i=0;i<6;++i)checksum^=bytes[i];
    bytes[6]=checksum;
}
static int mat_stk2_signon_response(const uint8_t *bytes,size_t length,uint8_t sequence,char *name,size_t capacity)
{
    size_t start;
    for(start=0;start+10<=length;++start){
        size_t body,i;uint8_t checksum=0;unsigned names;
        if(bytes[start]!=0x1b||bytes[start+1]!=sequence||bytes[start+4]!=0x0e)continue;
        body=((size_t)bytes[start+2]<<8)|bytes[start+3];
        if(body<4||body>80||start+body+6>length)continue;
        for(i=0;i<body+6;++i)checksum^=bytes[start+i];
        names=bytes[start+7];
        if(checksum||bytes[start+5]!=1||bytes[start+6]!=0||!names||body!=(size_t)names+3||names>=capacity)continue;
        for(i=0;i<names;++i)if(bytes[start+8+i]<0x20||bytes[start+8+i]>0x7e)break;
        if(i!=names)continue;
        memcpy(name,bytes+start+8,names);name[names]=0;
        return !strncmp(name,"STK500_2",8)||!strncmp(name,"AVRISP_2",8)||!strncmp(name,"AVRISP_MK2",10);
    }
    return 0;
}
static int mat_stk1_name(const uint8_t *bytes,size_t length,char *name,size_t capacity)
{
    size_t start,end,i;
    for(start=0;start<length;++start)if(bytes[start]==0x14){
        for(end=start+1;end<length&&end-start<=32;++end)if(bytes[end]==0x10){
            size_t n=end-start-1;
            if(!n||n>=capacity)break;
            for(i=start+1;i<end;++i)if(bytes[i]<0x20||bytes[i]>0x7e)break;
            if(i!=end)break;
            memcpy(name,bytes+start+1,n);name[n]=0;return 1;
        }
    }
    return 0;
}
static int mat_stk1_parameter(const uint8_t *bytes,size_t length,unsigned *value)
{
    size_t i;
    for(i=0;i+3<=length;++i)if(bytes[i]==0x14&&bytes[i+2]==0x10){*value=bytes[i+1];return 1;}
    return 0;
}
/* 2 = standard ArduinoISP; 1 = identified STK500v1; 0 = unknown/bootloader. */
static int mat_stk1_identity(const char *name,unsigned hardware,unsigned major,unsigned minor)
{
    if(!strcmp(name,"AVR ISP"))return hardware==2&&major==1&&minor==18?2:0;
    return !strcmp(name,"STK500")||!strcmp(name,"AVRISP");
}
#endif
