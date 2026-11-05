/* Exact selection, independently testable without USB/COM access. */
static int mat_choose_usbasp(const mat_programmer_list *list,const char *port,mat_programmer_device *device,mat_error *error)
{
    unsigned i,matches=0;
    if(!mat_usbasp_port_valid(port)) {snprintf(error->message,sizeof(error->message),"Invalid USBasp selector.");return 0;}
    for(i=0;i<list->count;++i) if(!strcmp(list->devices[i].type,"usbasp")&&
        (!strcmp(port,"usb")||!strcmp(port,list->devices[i].port))) {*device=list->devices[i];++matches;}
    if(matches!=1u) {snprintf(error->message,sizeof(error->message),"USBasp missing or ambiguous. Use Find programmer to choose an exact USB device.");return 0;}
    return 1;
}
