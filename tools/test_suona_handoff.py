"""R4.3 foreground handoff regression; R2 behavior is historical context.

SUONA_FAILED_VIDEO + FFMPEG optionally reproduce the 11:07 recording's geometry.
"""
import ctypes as C
from ctypes import wintypes as W
import os
import queue
import subprocess
import sys
import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import suona_control_prototype as ui
import suona_window as sw
from suona_rail_live import GAME_IMAGE


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.now=0; self.fg=11; self.f8=False; self.f12=False; self.timers=[]
        self.clock=patch.object(ui.time,'monotonic',side_effect=lambda:self.now); self.clock.start(); self.addCleanup(self.clock.stop)
        a=self.a=ui.App.__new__(ui.App); a.root=Mock(); a.root.after.side_effect=lambda ms,fn,*args:self.timers.append((fn,args))
        a.worker=a.pending=None; a.stop_event=threading.Event(); a.action_gate=threading.RLock(); a.log_queue=queue.Queue(); a.locked=False
        a.sequence=Mock(); a.sequence.get.return_value='@bpm=90\n1 2 3 2 1 0'; a.status=Mock(); a.launch=Mock()
        self.ident=sw.Identity(22,44,55,66,GAME_IMAGE,'UnityWndClass'); a.win=Mock(); a.win.u.GetAncestor.return_value=11
        a.win.u.GetForegroundWindow.side_effect=lambda:self.fg; a.win.u.GetShellWindow.return_value=99
        a.win.controller_window.side_effect=lambda h:h in (11,12)
        a.win.u.GetAsyncKeyState.side_effect=lambda k:0x8000 if (k==0x77 and self.f8) or (k==0x7b and self.f12) else 0
        a.win.identity.side_effect=lambda h:self.ident if h==22 else replace(self.ident,hwnd=h,exe='C:/wrong/preternatural.exe')
        a.win.capture.return_value=ui.Target(22,44,'',(0,0,2560,1440),96,(0,0,2560,1440))
        a.win.discover.return_value=self.ident; a.win.u.IsIconic.return_value=False
        self.adapter=Mock(); self.adapter.matches.side_effect=sw.GAME_ADAPTERS[0].matches
        self.adapter.layout.return_value={1:(10,30),2:(10,20),3:(10,10)}; a.adapters=(self.adapter,)

    def tick(self,t,hwnd):
        self.now=t; self.fg=hwnd; fn,args=self.timers.pop(0); fn(*args)

    def test_recorded_animation_and_delayed_foreground(self):
        # Reproduce the old 250 ms deadline with an empty/self foreground during
        # minimize, without claiming the mp4 contains HWND samples.
        self.a.start(); self.tick(.15,0); self.tick(.25,12); self.tick(.32,99)
        self.a.launch.assert_not_called(); self.a.win.capture.assert_not_called()
        self.tick(.41,22); self.a.launch.assert_called_once(); self.assertFalse(self.timers)
        self.assertEqual(self.a.launch.call_args.args[2].title,''); self.a.root.deiconify.assert_not_called()

    def test_retry_only_own_cover_and_pin_prevalidated_instance(self):
        self.adapter.layout.side_effect=[sw.ControllerCover('控制器遮挡'),self.adapter.layout.return_value]
        self.a.start(); self.tick(.08,22); self.assertTrue(self.timers); self.tick(.19,22)
        self.a.launch.assert_called_once()

    def test_controller_withdrawn_before_rail_layout(self):
        seen=[]
        def layout(*args):
            seen.append(self.a.root.withdraw.called)
            return {1:(10,30),2:(10,20),3:(10,10)}
        self.adapter.layout.side_effect=layout
        self.a.start(); self.tick(.08,22)
        self.assertEqual(seen,[True])
        self.a.root.withdraw.assert_called_once()

    def test_main_controller_withdraws_before_owned_popups(self):
        events=[]
        self.a.root.withdraw.side_effect=lambda:events.append('main')
        self.a.win.hide_owned_popups.side_effect=lambda *args:events.append('popups')
        self.a.start(); self.tick(.08,22)
        self.assertEqual(events,['main','popups'])

    def test_controller_withdrawn_even_when_owned_popup_hide_fails(self):
        self.a.win.hide_owned_popups.side_effect=ui.Stopped('附窗隐藏失败')
        self.a.start(); self.tick(.08,22)
        self.a.root.withdraw.assert_called_once()
        self.a.launch.assert_not_called()
        self.assertIn('控制器退场',self.a.status.set.call_args.args[0])

    def test_focus_change_during_cover_or_unrelated_overlay_refuses(self):
        self.adapter.layout.side_effect=sw.ControllerCover('控制器遮挡'); self.a.start(); self.tick(.05,22); self.tick(.10,33)
        self.a.launch.assert_not_called(); self.assertIn('失焦',self.a.status.set.call_args.args[0]); self.assertFalse(self.timers)
        self.fg=11; self.adapter.layout.side_effect=ui.Stopped('第三方遮挡'); self.a.start(); self.tick(.16,22)
        self.assertIn('面板与音位',self.a.status.set.call_args.args[0]); self.assertFalse(self.timers); self.a.launch.assert_not_called()
        self.assertIn('客户区 2560×1440',self.a.drag_summary); self.assertIn('第三方遮挡',self.a.drag_summary)
        self.assertIn('无收件 HWND',self.a.drag_summary)

    def test_foreground_timeout_reports_stage_no_posts_and_restores(self):
        self.a.start(); self.tick(1.51,0); self.a.root.iconify.assert_not_called()
        self.assertIn('前台 HWND 为空',self.a.status.set.call_args.args[0]); self.assertIn('未投递',self.a.status.set.call_args.args[0])
        self.a.launch.assert_not_called(); self.a.win.identity.assert_not_called()

    def test_one_shot_f8_requires_new_edge_and_verified_game(self):
        self.f8=True; self.a.start(from_game=True); self.tick(.1,22); self.a.launch.assert_not_called()
        self.f8=False; self.tick(.15,22); self.f8=True; self.tick(.20,22)
        self.a.root.iconify.assert_not_called(); self.a.launch.assert_called_once(); self.assertFalse(self.timers)

    def test_f8_wrong_window_timeout_and_f12_are_zero_input(self):
        self.a.start(from_game=True); self.f8=True; self.tick(.1,33)
        self.a.win.capture.assert_not_called(); self.assertIn('前台身份',self.a.status.set.call_args.args[0])
        self.f8=False; self.fg=11; self.a.start(from_game=True); self.tick(16,22)
        self.assertIn('过期',self.a.status.set.call_args.args[0]); self.a.launch.assert_not_called()
        self.fg=11; self.a.start(); self.f12=True; self.tick(16.1,22); self.a.launch.assert_not_called(); self.assertFalse(self.timers)

    def test_stop_invalidates_queued_callback(self):
        self.a.start(); self.a.stop(); self.tick(.1,22); self.a.launch.assert_not_called()

    def test_cold_start_discovers_then_activates_before_panel(self):
        self.a.start(); self.a.win.discover.assert_called_once_with(self.a.adapters)
        self.a.win.request_foreground.assert_called_once_with(11,self.ident)
        self.a.win.capture.assert_not_called(); self.adapter.layout.assert_not_called()
        self.tick(.1,22); self.a.launch.assert_called_once()

    def test_focus_denied_not_reported_as_no_game(self):
        self.a.win.request_foreground.side_effect=ui.Stopped('Windows 拒绝切到前台')
        self.a.start(); self.assertIn('请求前台',self.a.status.set.call_args.args[0]);self.assertFalse(self.timers)
        self.a.root.iconify.assert_not_called();self.a.win.capture.assert_not_called();self.a.launch.assert_not_called()

    def test_approved_target_not_yet_restored_or_foreground_no_panel(self):
        self.a.win.u.IsIconic.return_value=True; self.a.start(); self.tick(.10,22)
        self.a.win.capture.assert_not_called(); self.a.root.iconify.assert_not_called()
        self.a.win.u.IsIconic.return_value=False; self.tick(.20,22);self.a.launch.assert_called_once()

    def test_never_substitute_other_window_after_activation_request(self):
        self.a.start();self.tick(.10,33); self.assertIn('不是刚找到',self.a.status.set.call_args.args[0])
        self.a.win.capture.assert_not_called();self.a.launch.assert_not_called()


class BackgroundDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.n=n=sw.NativeEvidence(); n.u=Mock(); n.dwm=Mock(); n.dwm.DwmGetWindowAttribute.return_value=1
        self.game=sw.Identity(22,12345,7,88,GAME_IMAGE,'UnityWndClass'); self.pids={11:os.getpid(),22:self.game.pid,33:999}
        self.visible=[11,33,22]; n.named_pids=Mock(return_value=[self.game.pid]); n.enum_cb=lambda cb:cb
        def visit(cb,_):
            for hwnd in self.visible:
                if not cb(hwnd,0): return 0
            return 1
        n.u.EnumWindows.side_effect=visit; n.u.GetWindowThreadProcessId.side_effect=lambda h,p:setattr(p._obj,'value',self.pids[h]) or 1
        n.u.GetWindow.return_value=0; n.u.IsWindowEnabled.return_value=n.u.IsWindowVisible.return_value=True
        n.identity=Mock(side_effect=lambda hwnd:replace(self.game,hwnd=hwnd)); n.u.GetForegroundWindow.return_value=11

    def test_controller_and_same_title_chat_are_not_candidates(self):
        self.assertEqual(self.n.discover(sw.GAME_ADAPTERS),self.game)
        self.n.identity.assert_called_once_with(22); self.n.u.GetWindowTextW.assert_not_called()
        self.n.u.GetForegroundWindow.assert_not_called(); self.n.u.PostMessageW.assert_not_called()

    def test_absent_duplicate_pid_no_main_multiple_mains_and_wrong_path(self):
        for ids,reason in [([], '没有找到'),([6,7],'不唯一')]:
            self.n.named_pids.return_value=ids
            with self.assertRaisesRegex(ValueError,reason):self.n.discover(sw.GAME_ADAPTERS)
        self.n.named_pids.return_value=[self.game.pid]; self.visible=[11,33]
        with self.assertRaisesRegex(ValueError,'没有可用'):self.n.discover(sw.GAME_ADAPTERS)
        self.visible+=[22,23]; self.pids[23]=self.game.pid
        with self.assertRaisesRegex(ValueError,'多个候选'):self.n.discover(sw.GAME_ADAPTERS)
        self.visible=[22]; self.n.identity.side_effect=lambda h:replace(self.game,exe='C:/fake/preternatural.exe')
        with self.assertRaisesRegex(ValueError,'安装路径'):self.n.discover(sw.GAME_ADAPTERS)
        self.n.u.SetForegroundWindow.assert_not_called();self.n.u.PostMessageW.assert_not_called()

    def test_modal_or_owned_popup_not_used_as_game(self):
        self.n.u.IsWindowEnabled.return_value=False
        with self.assertRaisesRegex(ValueError,'禁用'):self.n.discover(sw.GAME_ADAPTERS)
        self.n.u.IsWindowEnabled.return_value=True;self.n.u.GetWindow.return_value=333
        with self.assertRaisesRegex(ValueError,'附属'):self.n.discover(sw.GAME_ADAPTERS)

    def test_restore_and_request_once_no_input_when_windows_denies(self):
        self.n.u.IsIconic.return_value=True; self.n.u.ShowWindowAsync.return_value=1;self.n.u.SetForegroundWindow.return_value=0
        with self.assertRaisesRegex(ui.Stopped,'Windows 拒绝'): self.n.request_foreground(11,self.game)
        self.n.u.ShowWindowAsync.assert_called_once_with(22,9);self.n.u.SetForegroundWindow.assert_called_once_with(22)
        self.n.u.PostMessageW.assert_not_called()

    def test_identity_race_before_activation_no_focus_to_replacement(self):
        self.n.identity.side_effect=[self.game,replace(self.game,birth=120)]; self.n.u.IsIconic.return_value=False
        with self.assertRaisesRegex(ui.Stopped,'实例'): self.n.request_foreground(11,self.game)
        self.n.u.SetForegroundWindow.assert_not_called()


class CaptureReasonTests(unittest.TestCase):
    def test_optional_caption_does_not_lump_together_hwnd_and_client_errors(self):
        win=ui.Windows.__new__(ui.Windows); u=win.u=Mock(); u.GetForegroundWindow.return_value=22
        u.GetWindowThreadProcessId.side_effect=lambda h,p:(setattr(p._obj,'value',44) or 1)
        u.GetWindowTextW.return_value=0; u.IsIconic.return_value=False
        def rect(h,p): p._obj.right=2560; p._obj.bottom=1440; return True
        u.GetClientRect.side_effect=rect; u.GetDpiForWindow.return_value=96; win.dpi_safe=lambda h:True
        u.GetSystemMetrics.side_effect={76:0,77:0,78:2560,79:1440}.__getitem__
        self.assertEqual(win.capture().title,''); self.assertEqual(win.capture().box,(0,0,2560,1440))
        for api,reason in [('GetForegroundWindow','尚无前台'),('GetWindowThreadProcessId','进程身份'),
                           ('GetClientRect','客户区大小'),('ClientToScreen','客户区原点')]:
            with self.subTest(api=api),patch.object(u,api,return_value=0),self.assertRaisesRegex(ui.Stopped,reason): win.capture()


@unittest.skipUnless(sys.platform=='win32' and os.environ.get('SUONA_FAILED_VIDEO'),'optional local failure clip')
class FailureFrameTests(unittest.TestCase):
    def test_failure_frames_through_measured_client_and_production_gdi_scaler(self):
        import numpy as np
        from suona_rail import detect
        from suona_rail_live import BitmapHeader,binding,sample_dc
        # Two unobscured transition frames and one with controller visible. Client
        # measured AFTER recording: (0,0,2560,1440); crop offsets at capture unknown.
        args=[os.environ.get('FFMPEG','ffmpeg'),'-v','error','-nostdin','-i',os.environ['SUONA_FAILED_VIDEO'],
              '-an','-vf',"select='eq(n,90)+eq(n,103)+eq(n,189)'",'-vsync','0','-pix_fmt','bgra','-f','rawvideo','pipe:1']
        frames=np.frombuffer(subprocess.check_output(args),np.uint8).reshape(3,1438,2558,4)
        g=C.WinDLL('gdi32'); dc=binding(g,'CreateCompatibleDC',W.HDC,W.HDC)(None); self.assertTrue(dc)
        hdr=BitmapHeader(C.sizeof(BitmapHeader),2560,-1440,1,32); bits=C.c_void_p()
        dib=binding(g,'CreateDIBSection',W.HBITMAP,W.HDC,C.POINTER(BitmapHeader),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD)
        bmp=dib(dc,C.byref(hdr),0,C.byref(bits),None,0); self.assertTrue(bmp)
        select=binding(g,'SelectObject',W.HANDLE,W.HDC,W.HANDLE); old=select(dc,bmp)
        buf=np.ctypeslib.as_array((C.c_ubyte*(2560*1440*4)).from_address(bits.value)).reshape(1440,2560,4)
        try:
            for i,frame in enumerate(frames):
                for dx in (0,1,2):
                    for dy in (0,1,2):
                        buf[:]=0; buf[dy:dy+1438,dx:dx+2558]=frame
                        with self.subTest(frame=i,dx=dx,dy=dy):
                            ans=detect(sample_dc(dc,0,0,2560,1440,np)); self.assertIsNotNone(ans)
                            x,rows,y=ans; self.assertEqual(len(rows),15); self.assertAlmostEqual(y,rows[7],delta=2)
        finally:
            select(dc,old); binding(g,'DeleteObject',W.BOOL,W.HANDLE)(bmp); binding(g,'DeleteDC',W.BOOL,W.HDC)(dc)
