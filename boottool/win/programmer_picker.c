#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include <commctrl.h>
#include <string.h>
#include "target_policy.h"
static HRESULT CALLBACK device_dialog_callback(HWND dialog, UINT notification, WPARAM wparam, LPARAM lparam, LONG_PTR context)
{
    (void)wparam; (void)lparam; (void)context;
    if(notification==TDN_CREATED) SendMessageW(dialog,TDM_ENABLE_BUTTON,IDOK,FALSE);
    if(notification==TDN_RADIO_BUTTON_CLICKED) SendMessageW(dialog,TDM_ENABLE_BUTTON,IDOK,TRUE);
    return S_OK;
}

int mat_win_choose_programmer(HWND parent,const mat_programmer_list *list)
{
    TASKDIALOGCONFIG dialog;
    TASKDIALOG_BUTTON choices[MAT_PROGRAMMER_LIMIT];
    int button=IDCANCEL,radio=0;unsigned i,eligible,indices[MAT_PROGRAMMER_LIMIT];
    if(!list||!list->count||list->count>MAT_PROGRAMMER_LIMIT) return -1;
    eligible=mat_target_candidates(list,indices);
    if(!eligible)return -2;
    if(eligible==1u)return (int)indices[0];
    memset(&dialog,0,sizeof(dialog));
    for(i=0;i<eligible;++i){choices[i].nButtonID=(int)indices[i]+100;choices[i].pszButtonText=list->devices[indices[i]].label;}
    dialog.cbSize=sizeof(dialog);dialog.hwndParent=parent;
    dialog.dwFlags=TDF_ALLOW_DIALOG_CANCELLATION|TDF_NO_DEFAULT_RADIO_BUTTON|TDF_POSITION_RELATIVE_TO_WINDOW;
    dialog.dwCommonButtons=TDCBF_OK_BUTTON|TDCBF_CANCEL_BUTTON;
    dialog.pszWindowTitle=L"Choose programmer";dialog.pszMainInstruction=L"Несколько программаторов подходят. Выберите устройство.";
    dialog.pszContent=L"Для Arduino должен быть установлен скетч ArduinoISP. Обычные RS-485 COM-адаптеры автоматически не выбираются.";
    dialog.cRadioButtons=eligible;dialog.pRadioButtons=choices;dialog.pfCallback=device_dialog_callback;dialog.cxWidth=430;
    if(FAILED(TaskDialogIndirect(&dialog,&button,&radio,NULL))||button!=IDOK||radio<100||(unsigned)(radio-100)>=list->count) return -1;
    for(i=0;i<eligible;++i)if((int)indices[i]==radio-100)return radio-100;
    return -1;
}

