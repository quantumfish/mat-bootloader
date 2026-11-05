#include <assert.h>
#include <stdio.h>
#include "../backend/mat_usbasp_port.h"
int main(void)
{
    unsigned bus,address,cases=0,i;
    const char *bad[]={"", ":14", "2:", "2:0", "2:256", "256:14", "2:14:1", "+2:14", "2:-14", "2:14 -e", "02x:14", "0002:14"};
    assert(mat_usbasp_bus_device_match("002:014","2","14"));++cases;
    assert(mat_usbasp_bus_device_match("2:14","002","014"));++cases;
    assert(!mat_usbasp_bus_device_match("2:14","20","14"));++cases;
    assert(!mat_usbasp_bus_device_match("20:14","2","14"));++cases;
    for(bus=0;bus<256;++bus)for(address=1;address<256;++address){
        char padded[16],plain[16],b[8],a[8],other[8];
        snprintf(padded,sizeof(padded),"%03u:%03u",bus,address);
        snprintf(plain,sizeof(plain),"%u:%u",bus,address);
        snprintf(b,sizeof(b),"%u",bus);snprintf(a,sizeof(a),"%u",address);
        snprintf(other,sizeof(other),"%u",(bus+1u)%256u);
        assert(mat_usbasp_bus_device_match(padded,b,a));++cases;
        assert(mat_usbasp_bus_device_match(plain,b,a));++cases;
        assert(!mat_usbasp_bus_device_match(padded,other,a));++cases;
    }
    for(i=0;i<sizeof(bad)/sizeof(bad[0]);++i){assert(!mat_usbasp_bus_device_match(bad[i],"2","14"));++cases;}
    printf("PASS USBasp backend port matcher: %u cases; padded/unpadded decimal, all bus/device values, bus-prefix collision and invalid selectors. No hardware.\n",cases);
    return 0;
}
