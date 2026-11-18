"""Explicit sequential application jobs for compatible discovered boards."""
import hashlib,json,uuid
from .identify import select_profile
from .protocol import load_image,device
from .engine import durable_write
from .transport import Cancelled

def matching_targets(nodes,mcu,cpu_hz):
    found={}
    for node in nodes:
        if node.get('port') and select_profile(node,mcu,cpu_hz):
            found[(node['port'],node['id'])]={'port':node['port'],'id':node['id'],'baud':node['baud']}
    return [found[k] for k in sorted(found,key=lambda k:(int(k[0][3:]),int(k[1],16)))]

class BatchError(RuntimeError):pass
class BatchCancelled(Cancelled):pass

def execute_batch(owner,operation,args):
    from .workflow import job_root
    mcu=device(args.get('mcu','atmega8l')).name;hz=args.get('cpu_hz')
    nodes=[{**node,'port':port} for port,c in owner.connections.items() if c.connected for node in c.nodes.values()]
    targets=matching_targets(nodes,mcu,hz)
    if not targets:raise ValueError('No discovered boards match the selected MCU and CPU frequency.')
    if args.get('targets')!=targets:
        raise ValueError('The batch target list changed. Review it again before starting.')
    image=load_image(args.get('image_path'),mcu)
    owner.hold()
    folder=job_root()/('batch-'+str(uuid.uuid4()));folder.mkdir(parents=True)
    frozen=folder/'application.bin';durable_write(frozen,image)
    report=dict(status='running',operation=operation,mcu=mcu,cpu_hz=hz,targets=targets,
                image_sha256=hashlib.sha256(image).hexdigest(),completed=[],failed_target=None,
                job=str(folder),automatic_write_retry=False)
    def save():
        pending=folder/('report-'+str(uuid.uuid4())+'.tmp')
        durable_write(pending,(json.dumps(report,indent=2)+'\n').encode('utf-8'))
        pending.replace(folder/'report.json')
    save();current=None
    try:
        for index,current in enumerate(targets):
            if owner.cancel.is_set():raise Cancelled('Batch cancelled before the next board.')
            owner.progress(f"Board {index+1}/{len(targets)}: {current['port']} ID {current['id']}",index,len(targets))
            options=dict(args,port=current['port'],board_port=current['port'],identity=int(current['id'],16),
                         baud='auto',entry=None,reset_dtr=False,image_path=str(frozen))
            options.pop('targets',None)
            selected=owner._execute('select',**options)
            if not selected.get('selection_matches'):raise ValueError('Board no longer matches the batch profile.')
            result=owner._execute('program' if operation=='program_all' else 'verify',**options)
            report['completed'].append({**current,'result':result})
            owner.hold();save()
        report['status']='programmed_and_verified' if operation=='program_all' else 'verified'
        report['boot_retained']=True;save();return report
    except BaseException as exc:
        report.update(status='cancelled' if isinstance(exc,(Cancelled,KeyboardInterrupt)) else 'failed',
                      failed_target=current,error=str(exc))
        try:owner.hold()
        except Exception as cleanup:report['hold_error']=str(cleanup)
        save()
        error=BatchCancelled if isinstance(exc,(Cancelled,KeyboardInterrupt)) else BatchError
        raise error(f"Batch stopped after {len(report['completed'])}/{len(targets)} boards. "
                    f"{exc}\nReport: {folder/'report.json'}") from exc
