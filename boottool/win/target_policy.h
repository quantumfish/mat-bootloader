/* GUI and CLI share the rule: prefer only confirmed matching targets. */
static unsigned mat_target_candidates(const mat_programmer_list *list,unsigned indices[MAT_PROGRAMMER_LIMIT])
{
    unsigned i,count=0,checked=0;
    for(i=0;i<list->count;++i)if(list->devices[i].target_checked)++checked;
    for(i=0;i<list->count;++i)
        if(!checked||(list->devices[i].target_checked&&list->devices[i].target_matches))indices[count++]=i;
    return count;
}
