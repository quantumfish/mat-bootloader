import io,json,unittest
from contextlib import redirect_stdout,redirect_stderr
from unittest.mock import patch,MagicMock
import main

class AppConsoleTests(unittest.TestCase):
    def invoke(self,args):
        out=io.StringIO();err=io.StringIO()
        with patch('sys.argv',['flasher',*args]),redirect_stdout(out),redirect_stderr(err):
            try:code=main.main()
            except SystemExit as exc:code=exc.code
        return code,out.getvalue(),err.getvalue()

    def test_ambiguous_single_target_auto_port_is_rejected_before_open(self):
        with patch('mat_flasher.fleet.Connections') as factory:
            code,_,err=self.invoke(['probe','--port','auto','--id','123456'])
            self.assertEqual(code,2);self.assertIn('specific COM port',err);factory.assert_not_called()

    def test_batch_requires_explicit_clock_and_write_flag(self):
        for args,fragment in [(['program','--all-matching','--file','app.hex','--port','auto'],'--clock'),
                              (['program','--all-matching','--clock','1000000','--file','app.hex','--port','auto'],'--yes-write')]:
            with patch('mat_flasher.fleet.Connections') as factory:
                code,_,err=self.invoke(args)
                self.assertEqual(code,2);self.assertIn(fragment,err);factory.assert_not_called()

    def test_batch_routes_discovery_plan_and_always_releases(self):
        nodes=[dict(port='COM12',id='123456',baud=4800,
               compatible_profiles=[dict(selected_mcu='atmega328p',cpu_hz=1000000)])]
        with patch('mat_flasher.fleet.Connections') as factory,patch('mat_flasher.protocol.load_image',return_value=b'app'):
            owner=factory.return_value
            owner.execute.side_effect=[nodes,{'status':'programmed_and_verified'}]
            code,out,err=self.invoke(['program','--mcu','atmega328p','--clock','1000000',
                                     '--all-matching','--file','app.hex','--port','auto','--yes-write'])
            self.assertEqual(code,0);self.assertEqual(json.loads(out)['status'],'programmed_and_verified')
            self.assertEqual([c.args[0] for c in owner.execute.call_args_list],['find','program_all'])
            self.assertEqual(owner.execute.call_args.kwargs['targets'],[dict(port='COM12',id='123456',baud=4800)])
            self.assertIn('COM12 ID 123456',err);owner.release.assert_called_once()

    def test_primary_error_is_not_hidden_by_cleanup_error(self):
        with patch('mat_flasher.fleet.Connections') as factory:
            factory.return_value.execute.side_effect=RuntimeError('discovery failed')
            factory.return_value.release.side_effect=RuntimeError('cleanup failed')
            code,_,err=self.invoke(['find','--port','auto'])
            self.assertEqual(code,1);self.assertIn('discovery failed',err);self.assertIn('cleanup failed',err)

    def test_cleanup_error_after_success_still_exits_nonzero(self):
        with patch('mat_flasher.fleet.Connections') as factory:
            factory.return_value.execute.return_value=[]
            factory.return_value.release.side_effect=RuntimeError('cleanup failed')
            code,_,err=self.invoke(['find','--port','auto'])
            self.assertEqual(code,1);self.assertIn('cleanup failed',err)
