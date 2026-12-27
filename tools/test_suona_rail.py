"""R4.3 rail-specific tests. Set SUONA_RAIL_VIDEO / FFMPEG and optionally SUONA_RAIL_BMP
to include the authorized local recording. No real game or desktop window is targeted.
"""
import ctypes as C
import gc
from ctypes import wintypes as W
from dataclasses import replace
import os
import queue
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

import suona_control_prototype as ui
import suona_window as sw
from suona_rail import detect
from suona_rail_offline import controls
from suona_rail_live import GAME_IMAGE, RailAdapter, binding, sample_dc
from suona_score import parse, perform, resolve, Stopped


class RailTests(unittest.TestCase):
    def test_production_identity_and_bounds(self):
        a=sw.GAME_ADAPTERS[0]
        game=sw.Identity(10,11,12,13,'D:/超自然/preternatural/preternatural.exe','UnityWndClass')
        self.assertTrue(a.matches(game)); self.assertFalse(a.matches(replace(game,cls='#32770')))
        for path in ('D:/other/preternatural.exe', GAME_IMAGE+'.bak', 'C:/Players/video.exe'):
            with self.assertRaises(ValueError): sw.select_adapter(sw.GAME_ADAPTERS,Mock(exe=path))
        self.assertEqual([n.pitch for n in parse("1,7,171'").notes],['1,','7,',1,7,"1'"])
        for p in ('1,,',"2'","1''",'#4',"0'"):
            with self.assertRaises(ValueError): parse(p)

    def test_timed_legato_rest_detach_and_tie(self):
        score=parse('@bpm=120\n1 2 3 - 2! 1 0 1'); clk=[0.]; trace=[]; last=[('rail',150)]
        def message(i,ep,down,check=None): trace.append(('D' if down else 'U',ep[1],round(clk[0],3))); last[0]=ep
        def move(i,ep,check=None): trace.append(('M',ep[1],round(clk[0],3))); last[0]=ep
        mouse=sw.RailMouse(Mock(message=message,drag_to=move),'root',lambda:last[0],threading.RLock(),lambda:None)
        perform(resolve(score,{1:('rail',150),2:('rail',135),3:('rail',120)},lambda p:None),120,mouse,
                lambda:None,lambda *args:None,lambda t:clk.__setitem__(0,clk[0]+t),lambda:clk[0],legato=True)
        self.assertEqual(trace,[('D',150,0),('M',135,.5),('M',120,1),('M',135,2),('U',135,2.25),
                                ('D',135,2.5),('M',150,2.5),('U',150,3),('D',150,3.5),('U',150,4)])

    def test_system_mouse_path_moves_down_up_and_restores_pointer(self):
        ident=sw.Identity(10,11,12,13,'game.exe','UnityWndClass')
        ep1=(ident,0x00200010); ep2=(ident,0x00400020)
        win=Mock()
        win.endpoint_screen.side_effect=lambda ep:(100,200) if ep==ep1 else (100,300)
        win.cursor.return_value=(7,8); win.foreground_is.return_value=True
        current=[ep1]
        mouse=sw.SystemRailMouse(win,ident,lambda:current[0],threading.RLock(),lambda:None)
        mouse.press(ep1,lambda:None)
        mouse.press(ep2,lambda:None)
        mouse.release()
        self.assertEqual(mouse.sent,[1,1,1])
        self.assertEqual(win.system_move.call_args_list[0].args,((100,200),))
        win.system_drag_to.assert_called_once_with((100,300),step_px=3,interval=.01)
        win.system_button.assert_any_call(True); win.system_button.assert_any_call(False)
        win.restore_cursor.assert_called_once_with((7,8),ident)

    def test_system_mouse_rejects_horizontal_move(self):
        ident=sw.Identity(10,11,12,13,'game.exe','UnityWndClass')
        ep1=(ident,0x00200010); ep2=(ident,0x00400020)
        win=Mock()
        win.endpoint_screen.side_effect=lambda ep:(100,200) if ep==ep1 else (120,300)
        win.cursor.return_value=(7,8); win.foreground_is.return_value=True
        mouse=sw.SystemRailMouse(win,ident,lambda:ep1,threading.RLock(),lambda:None)
        mouse.press(ep1,lambda:None)
        with self.assertRaisesRegex(Stopped,'竖直移动'):
            mouse.press(ep2,lambda:None)
        mouse.release()

    def test_cancel_between_down_and_first_drag_releases_only(self):
        stopped=threading.Event(); trace=[]
        def check():
            if stopped.is_set(): raise Stopped('F12')
        def msg(i,ep,down,check=None): trace.append(('D' if down else 'U',ep)); stopped.set()
        win=Mock(message=msg); knob=('child',20)
        mouse=sw.RailMouse(win,1,lambda:knob,threading.RLock(),check)
        with self.assertRaises(Stopped):
            perform(resolve(parse('123'),{k:('child',k) for k in (1,2,3)},lambda p:None),120,mouse,
                    check,lambda *a:None,lambda t:None,legato=True)
        self.assertEqual(trace,[('D',knob),('U',knob)]); win.drag_to.assert_not_called()

    def test_recipient_mismatch_and_failed_move(self):
        win=Mock(); knob=('one',10); m=sw.RailMouse(win,1,lambda:knob,threading.RLock(),lambda:None)
        with self.assertRaises(Stopped): m.press(('two',12),lambda:None)
        win.message.assert_not_called(); win.drag_to.side_effect=OSError('refused')
        with self.assertRaises(OSError):
            perform(resolve(parse('1'),{1:('one',20)},lambda p:None),120,m,lambda:None,lambda *a:None,lambda t:None,legato=True)
        self.assertEqual([c.args[:3] for c in win.message.call_args_list],[(1,knob,True),(1,knob,False)])

    def test_occlusion_and_legacy_dpi_fail_closed(self):
        n=sw.NativeEvidence(); n.u=Mock(); n.dwm=Mock(); n.shcore=Mock(); n.enum_cb=lambda fn:fn
        t=ui.Target(22,123,'fixture',(100,100,640,360),96,(0,0,1000,1000))
        n.u.IsIconic.return_value=False; n.dwm.DwmGetWindowAttribute.return_value=1
        def enum(cb,_):
            for h in (11,22):
                if not cb(h,0): break
        def rect(h,p): p._obj.left,p._obj.top,p._obj.right,p._obj.bottom=(540,200,550,210); return 1
        n.u.EnumWindows.side_effect=enum;n.u.GetWindowRect.side_effect=rect
        n.u.GetWindowThreadProcessId.side_effect=lambda h,p:(setattr(p._obj,'value',999) or 1)
        n.u.GetClassNameW.side_effect=lambda h,b,size:(setattr(b,'value','ExternalOverlay') or 15)
        n.u.GetWindowTextW.side_effect=lambda h,b,size:(setattr(b,'value','External panel') or 14)
        n.u.GetWindow.return_value=0; n.u.GetAncestor.return_value=0
        with self.assertRaisesRegex(Stopped,'HWND=0xb.*PID=999.*ExternalOverlay.*External panel.*目标拥有层=否'):
            n.clear_rail(t,(430,50),(490,250))
        n.u.GetWindowThreadProcessId.side_effect=lambda h,p:(setattr(p._obj,'value',123) or 1)
        n.u.GetWindow.return_value=22; n.u.GetAncestor.side_effect=lambda h,which:22 if which==3 else h
        n.u.IsWindowVisible.return_value=True; n.clear_rail(t,(430,50),(490,250))
        n.u.GetWindow.return_value=0; n.u.GetAncestor.side_effect=None
        n.u.IsWindowVisible.return_value=False; n.clear_rail(t,(430,50),(490,250))
        n.u.GetAwarenessFromDpiAwarenessContext.return_value=1; n.u.GetDpiForWindow.return_value=96
        def monitor(h,p): p._obj.screen.right=p._obj.screen.bottom=1000; return 1
        n.u.GetMonitorInfoW.side_effect=monitor
        def dpi(v):
            def get(h,typ,x,y): x._obj.value=y._obj.value=v; return 0
            return get
        n.shcore.GetDpiForMonitor.side_effect=dpi(96); self.assertTrue(n.dpi_safe(22))
        n.shcore.GetDpiForMonitor.side_effect=dpi(144); self.assertFalse(n.dpi_safe(22))

    def test_same_process_root_layer_requires_and_accepts_clickthrough_proof(self):
        n=sw.NativeEvidence(); n.u=Mock(); n.dwm=Mock(); n.shcore=Mock(); n.enum_cb=lambda fn:fn
        t=ui.Target(22,123,'fixture',(100,100,640,360),96,(0,0,1000,1000))
        n.u.IsIconic.return_value=False; n.u.IsWindowVisible.return_value=True; n.dwm.DwmGetWindowAttribute.return_value=1
        n.u.EnumWindows.side_effect=lambda cb,_:[cb(h,0) for h in (11,22)] and 1
        n.u.GetWindowRect.side_effect=lambda h,p:(setattr(p._obj,'left',540) or setattr(p._obj,'top',200) or setattr(p._obj,'right',550) or setattr(p._obj,'bottom',210) or 1)
        n.u.GetWindowThreadProcessId.side_effect=lambda h,p:(setattr(p._obj,'value',123) or 1)
        n.u.GetClassNameW.side_effect=lambda h,b,size:(setattr(b,'value','UnityChild') or 10)
        n.u.GetWindowTextW.side_effect=lambda h,b,size:(setattr(b,'value','') or 0)
        n.u.GetWindow.return_value=0
        n.u.GetAncestor.side_effect=lambda h,which:22 if which in (2,3) else 0
        n.point=lambda target,screen:target.hwnd
        n.clear_rail(t,(430,50),(490,250),sample_points=((440,100),))
        n.point=lambda target,screen:11
        with self.assertRaisesRegex(Stopped,'同进程游戏层遮挡'):
            n.clear_rail(t,(430,50),(490,250),sample_points=((440,100),))

    def test_known_capture_overlay_requires_clickthrough_proof(self):
        n=sw.NativeEvidence(); n.u=Mock(); n.dwm=Mock(); n.enum_cb=lambda fn:fn
        t=ui.Target(22,123,'fixture',(100,100,640,360),96,(0,0,1000,1000))
        n.u.IsIconic.return_value=False; n.u.IsWindowVisible.return_value=True; n.dwm.DwmGetWindowAttribute.return_value=1
        n.u.EnumWindows.side_effect=lambda cb,_:[cb(h,0) for h in (11,22)] and 1
        n.u.GetWindowRect.side_effect=lambda h,p:(setattr(p._obj,'left',540) or setattr(p._obj,'top',200) or setattr(p._obj,'right',550) or setattr(p._obj,'bottom',210) or 1)
        n.u.GetWindowThreadProcessId.side_effect=lambda h,p:(setattr(p._obj,'value',999) or 1)
        n.u.GetClassNameW.side_effect=lambda h,b,size:(setattr(b,'value','CEF-OSC-WIDGET') or 15)
        n.u.GetWindowTextW.side_effect=lambda h,b,size:(setattr(b,'value','NVIDIA GeForce Overlay') or 22)
        n.u.GetWindow.return_value=0; n.u.GetAncestor.return_value=0; n.point=lambda target,screen:11
        with self.assertRaisesRegex(Stopped,'未证明点击穿透'):
            n.clear_rail(t,(430,50),(490,250),sample_points=((440,100),))
        n.point=lambda target,screen:target.hwnd
        n.clear_rail(t,(430,50),(490,250),sample_points=((440,100),))


@unittest.skipUnless(sys.platform=='win32' and os.environ.get('SUONA_RAIL_BMP'),'optional local frame BMP')
class GDICaptureTest(unittest.TestCase):
    def test_full_resolution_bitmap_through_production_scaler(self):
        # Caller provides the 2558x1438 frame at 4 s. Only memory DCs; no screen read.
        u=C.WinDLL('user32'); g=C.WinDLL('gdi32')
        load=binding(u,'LoadImageW',W.HANDLE,W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT)
        bmp=load(None,os.environ['SUONA_RAIL_BMP'],0,0,0,0x2010); self.assertTrue(bmp)
        dc=binding(g,'CreateCompatibleDC',W.HDC,W.HDC)(None); self.assertTrue(dc)
        select=binding(g,'SelectObject',W.HANDLE,W.HDC,W.HANDLE); old=select(dc,bmp)
        try:
            rail=detect(sample_dc(dc,0,0,2558,1438,np)); self.assertIsNotNone(rail)
            x,rows,knob=rail; self.assertAlmostEqual(x,444,delta=1); self.assertAlmostEqual(knob,83,delta=2)
            self.assertEqual(len(rows),15); self.assertAlmostEqual(rows[7],150,delta=2)
        finally:
            select(dc,old); binding(g,'DeleteDC',W.BOOL,W.HDC)(dc); binding(g,'DeleteObject',W.BOOL,W.HANDLE)(bmp)


@unittest.skipUnless(sys.platform=='win32' and os.environ.get('SUONA_RAIL_VIDEO'),'authorized recording not supplied')
class ReplayQueueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        args=[os.environ.get('FFMPEG','ffmpeg'),'-v','error','-nostdin','-i',os.environ['SUONA_RAIL_VIDEO'],
              '-an','-vf','scale=640:360,format=gray','-frames:v','120','-f','rawvideo','pipe:1']
        frames=np.frombuffer(subprocess.check_output(args),np.uint8).reshape(-1,360,640); cls.frames={}
        for frame in frames:
            answer=detect(frame)
            if answer is None: continue
            x,rows,y=answer
            if y==144: cls.frames.setdefault('partial',frame)
            for k in (1,2,3):
                if y is not None and abs(y-rows[8-k])<=1: cls.frames.setdefault(k,frame)
        assert set(cls.frames)=={1,2,3,'partial'}

    def test_all_natural_degrees_from_observed_rows(self):
        a=RailAdapter(); win=Mock(); win.rail_gray.return_value=self.frames[1]; win.point.return_value=123
        t=ui.Target(123,33,'fixture',(0,0,640,360),96,(0,0,640,360))
        state=a.observe(win,t); labels=("1'",7,6,5,4,3,2,1,'7,','6,','5,','4,','3,','2,','1,')
        for n,y in zip(labels,(62,70,84,98,113,120,135,150,157,172,187,201,209,223,238)):
            self.assertEqual(state.points[n][0],444); self.assertAlmostEqual(state.points[n][1],y,delta=1)

    def test_replay_to_private_win32_queue(self): self.exercise('normal')
    def test_explicit_f8_start_to_private_queue(self): self.exercise('f8start')
    def test_first_sound_grabs_current_knob_before_moving(self): self.exercise('first')
    def test_replay_focus_loss(self): self.exercise('focus')
    def test_replay_F12(self): self.exercise('F12')
    def test_replay_missing_panel(self): self.exercise('negative')
    def test_replay_rejects_frozen_knob(self): self.exercise('ignored')
    def test_matching_pixels_in_other_process_never_authorize_capture(self): self.exercise('wrong')
    def test_cold_tk_start_button_requests_game_then_private_queue(self):
        # Tcl objects from this integration test must be collected on their owner thread,
        # not by cyclic GC of a later playback worker doing NumPy allocations.
        self.addCleanup(gc.collect); self.exercise('coldclick')
    def test_screenshot_602_to_542_no_visible_response(self): self.exercise('frozen2560')
    def test_screenshot_partial_response_not_classified_as_static(self): self.exercise('partial')
    def test_screenshot_knob_missing_despite_aux_candidate_still_releases(self): self.exercise('miss')
    def test_slow_predeadline_capture_confirmed_once_without_another_move(self): self.exercise('slowread')

    def exercise(self,mode):
        real=ui.Windows(); u=real.u; adapter=sw.GAME_ADAPTERS[0]
        create=binding(u,'CreateWindowExW',W.HWND,W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p)
        hwnd=create(0,'STATIC','suona-test-private',0,0,0,640,360,-3,None,None,None); self.assertTrue(hwnd)
        # Simulate foreground and authorized identity only. Actual PostMessageW is fenced to
        # the private HWND created above; no game/desktop processes are inspected or used.
        ident=sw.Identity(hwnd,123,55,44,GAME_IMAGE if mode!='wrong' else 'C:/video/preternatural.exe','UnityWndClass'); t=ui.Target(hwnd,123,'fixture',(0,0,640,360),96,(0,0,640,360))
        diagnostics=mode in ('frozen2560','partial','miss','slowread')
        if diagnostics: t=replace(t,box=(0,0,2560,1440),desktop=(0,0,2560,1440))
        root=Mock(); native=Mock(); native.identity.return_value=ident; native.capture.return_value=t
        native.discover.return_value=ident; native.u.IsIconic.return_value=False
        native.u.GetDpiForWindow.return_value=96
        native.point.return_value=hwnd; native.u.GetAncestor.side_effect=lambda h,flag:111 if h==root.winfo_id() else hwnd
        f8=[False]
        native.u.GetForegroundWindow.side_effect=lambda:111 if not native.request_foreground.called and not f8[0] else (999 if mode=='focus' and 0x200 in posted else hwnd)
        native.u.GetAsyncKeyState.side_effect=lambda key:0x8000 if ((mode=='F12' and key==0x7b and 0x200 in posted) or (key==0x77 and f8[0])) else 0
        def check(target):
            if native.u.GetForegroundWindow()!=hwnd: raise Stopped('失焦')
        native.check.side_effect=check; active=[1]; posted=[]; results=[]
        negative=next(iter(controls(self.frames[1],None)))[1]
        bad=self.frames[2].copy(); bad[124:148,440:442]=0
        self.assertIsNone(detect(bad)[2]); self.assertIsNotNone(detect(bad))
        slow=[False]
        def image(t):
            if mode=='negative': return negative
            if 0x200 in posted:
                if mode=='miss': return bad
                if mode=='partial': return self.frames['partial']
                if mode=='slowread' and not slow[0]:
                    slow[0]=True; time.sleep(.27); return self.frames[1]  # stale content; NOT measured after deadline
            return self.frames[active[0]]
        native.rail_gray.side_effect=image
        native.endpoint.side_effect=lambda t,p:(ident,sw.pack_point(*p))
        native.message.side_effect=lambda *a:sw.NativeEvidence.message(native,*a)
        native.drag_to.side_effect=lambda *a:sw.NativeEvidence.drag_to(native,*a)
        def post(h,code,buttons,lp):
            self.assertEqual(h,hwnd); posted.append(code)
            if code==0x200 and mode not in ('ignored','frozen2560'):
                active[0]=min((1,2,3),key=lambda k:abs((lp>>16)-([602,542,482] if diagnostics else [150,135,120])[k-1]))
            # Scope the observation to the actual call, not seconds of unrelated
            # human mouse activity on the interactive desktop. Never lock the pointer.
            before=real.cursor(); ok=u.PostMessageW(hwnd,code,buttons,lp)
            self.assertEqual(real.cursor(),before); return ok
        native.u.PostMessageW.side_effect=post
        app=ui.App.__new__(ui.App); app.root=root; app.adapters=sw.GAME_ADAPTERS; app.worker=None; app.win=native
        app.sequence=Mock(); app.sequence.get.return_value='@bpm=120\n'+('3!' if mode=='first' else '1 2 3 2 1 0'); app.status=Mock(); app.log_queue=queue.Queue()
        if diagnostics: app.sequence.get.return_value='@bpm=90\n1 2 3 2 1 0'
        app.locked=False; app.stop_event=threading.Event(); app.action_gate=threading.RLock()
        peek=binding(u,'PeekMessageW',W.BOOL,C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT,W.UINT)
        try:
            if mode=='coldclick':
                root=ui.tk.Tk(); root.withdraw(); app=ui.App(root,live_available=False); app.win=native
                app.sequence.delete('1.0','end'); app.sequence.insert('1.0','@bpm=120\n1 2 3 2 1 0')
                owner=root.winfo_id(); foreground=[111]; root.iconify=Mock()
                native.u.GetAncestor.side_effect=lambda h,flag:111 if h==owner else hwnd
                native.u.GetForegroundWindow.side_effect=lambda:foreground[0]
                native.u.SetForegroundWindow.side_effect=lambda h:foreground.__setitem__(0,h) or 1
                native.request_foreground.side_effect=lambda o,i:sw.NativeEvidence.request_foreground(native,o,i)
                def controls_of(widget):
                    for child in widget.winfo_children():
                        yield child; yield from controls_of(child)
                button=next(c for c in controls_of(root) if isinstance(c,ui.ttk.Button) and c.cget('text')=='开始演奏')
                button.invoke()  # actual production Tk binding; modeled foreground grant, real private queue
                native.discover.assert_called_once(); native.u.SetForegroundWindow.assert_called_once_with(hwnd)
            else: app.start(from_game=mode=='f8start')
            if mode=='f8start':
                self.assertFalse(posted); self.assertIsNone(app.worker); f8[0]=True
                app.advance(app.pending); root.iconify.assert_not_called()
            if mode in ('negative','wrong'):
                self.assertIsNone(app.worker); self.assertIn('未识别' if mode=='negative' else '不是可验证',app.status.set.call_args.args[0])
                if mode=='wrong': native.rail_gray.assert_not_called()
            else:
                self.assertIsNotNone(app.worker); app.worker.join(8); self.assertFalse(app.worker.is_alive())
                status=list(app.log_queue.queue)[-1][1]
                self.assertIn({'normal':'已投递','coldclick':'已投递','f8start':'已投递','first':'已投递','F12':'F12','focus':'失焦','ignored':'未见游标',
                               'frozen2560':'持续在起点','partial':'偏离起点','miss':'读数缺失','slowread':'已投递'}[mode],status)
            msg=W.MSG()
            while peek(C.byref(msg),hwnd,0x200,0x202,1): results.append((msg.message,msg.wParam,msg.lParam>>16))
            if mode not in ('negative','wrong'):
                expected='按下 %d，移动 %d，释放 %d'%tuple(sum(r[0]==m for r in results) for m in (0x201,0x200,0x202))
                self.assertTrue(any(expected in line for _,line in list(app.log_queue.queue)))
            if mode in ('normal','coldclick','f8start'):
                self.assertEqual(results,[(0x201,1,150),(0x200,1,135),(0x200,1,120),(0x200,1,135),(0x200,1,150),(0x202,0,150)])
            elif mode=='first': self.assertEqual(results,[(0x201,1,150),(0x200,1,120),(0x202,0,120)])
            elif mode in ('negative','wrong'): self.assertEqual(results,[])
            elif diagnostics:
                yseq=[602,542,482,542,602,602] if mode=='slowread' else [602,542,542]
                self.assertEqual(results,[(0x201,1,yseq[0])]+[(0x200,1,y) for y in yseq[1:-1]]+[(0x202,0,yseq[-1])])
                lines='\n'.join(text for _,text in app.log_queue.queue)
                for word in ('实测游标(游戏客户区)=(1778, 602)','请求(游戏客户区)=(1778, 542)','接收客户区=(1778,542)',
                             '容差 ±12px','最近成功 UP wParam=0','MK_LBUTTON=1'): self.assertIn(word,lines)
                if mode=='miss':
                    import re
                    candidate=re.search(r'缺失/(\d+)\(r=',lines); self.assertIsNotNone(candidate)
                    self.assertLessEqual(abs(int(candidate[1])-542),12)
                elif mode=='partial': self.assertIn('578/',lines)
                elif mode=='frozen2560': self.assertIn('602/',lines)
            else: self.assertEqual(results,[(0x201,1,150),(0x200,1,135),(0x202,0,135)])
        finally:
            app.stop()
            if app.worker: app.worker.join(2)
            if mode=='coldclick':
                root.destroy()
                gc.collect()  # collect Tk objects on the test/main thread
            binding(u,'DestroyWindow',W.BOOL,W.HWND)(hwnd)
