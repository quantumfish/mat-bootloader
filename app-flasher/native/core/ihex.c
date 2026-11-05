#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>

static int bad(mat_error *e,const char *message) {
    if(e) snprintf(e->message,sizeof(e->message),"%s",message);
    return 0;
}
static int record(char *out,size_t cap,size_t *used,unsigned address,unsigned type,
                  const uint8_t *bytes,unsigned length) {
    static const char hex[]="0123456789ABCDEF";
    uint8_t data[260];unsigned i,sum=0,n=0;
    size_t required=1+2*(5+length)+1;
    if(length>255 || *used>=cap || required>=cap-*used) return 0;
    data[n++]=(uint8_t)length;data[n++]=(uint8_t)(address>>8);data[n++]=(uint8_t)address;
    data[n++]=(uint8_t)type;
    for(i=0;i<length;++i)data[n++]=bytes[i];
    for(i=0;i<n;++i)sum+=data[i];
    data[n++]=(uint8_t)(0-sum);
    out[(*used)++]=':';
    for(i=0;i<n;++i){out[(*used)++]=hex[data[i]>>4];out[(*used)++]=hex[data[i]&15];}
    out[(*used)++]='\n';out[*used]=0;return 1;
}
int mat_ihex_encode(const uint8_t *bytes,size_t length,uint32_t address,
                    char *output,size_t capacity,mat_error *error) {
    size_t used=0,offset=0;uint32_t high=0;
    if(!output || !capacity || (!bytes && length))return bad(error,"Invalid Intel HEX buffers");
    output[0]=0;
    if(length>UINT32_MAX || (uint64_t)address+(uint64_t)length>UINT64_C(0x100000000))
        return bad(error,"Intel HEX address overflow");
    while(offset<length){
        uint32_t at=address+(uint32_t)offset;unsigned n=(unsigned)(length-offset>16?16:length-offset);
        if((at>>16)!=high){
            uint8_t ext[2];high=at>>16;ext[0]=(uint8_t)(high>>8);ext[1]=(uint8_t)high;
            if(!record(output,capacity,&used,0,4,ext,2))return bad(error,"Intel HEX output too small");
        }
        if(n>0x10000u-(at&0xffffu))n=0x10000u-(at&0xffffu);
        if(!record(output,capacity,&used,at&0xffff,0,bytes+offset,n))return bad(error,"Intel HEX output too small");
        offset+=n;
    }
    if(!record(output,capacity,&used,0,1,NULL,0))return bad(error,"Intel HEX output too small");
    if(error)error->message[0]=0;
    return 1;
}
