"""R4.3 receiver-coordinate and bounded diagnostic checks. Only test-owned HWNDs."""
import ctypes as C
from ctypes import wintypes as W
import sys
import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock

import suona_control_prototype as ui
import suona_window as sw
from suona_rail_live import binding
from suona_follow import RailTrace


@unittest.skipUnless(sys.platform=='win32','Win32 private windows')
class ReceiverTest(unittest.TestCase):
    def test_root_vs_offset_child_actual_hwnds_and_client_lparams(self):
        real=ui.Windows(); u=real.u
        create=binding(u,'CreateWindowExW',W.HWND,W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p)
        # Hidden POPUP and hidden child, never shown/activated. The foreground/hit test
        # is modeled; HWND tree, coordinates, packing, PostMessage and queues are real.
        root=create(0,'STATIC','private R4 geometry',0x80000000,12,31,2560,1440,None,None,None,None); self.assertTrue(root)
        destroy=binding(u,'DestroyWindow',W.BOOL,W.HWND); peek=binding(u,'PeekMessageW',W.BOOL,C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT,W.UINT)
        try:
            child=create(0,'STATIC','private receiver',0x40000000,100,200,2300,1000,root,None,None,None); self.assertTrue(child)
            origin=W.POINT(); self.assertTrue(u.ClientToScreen(root,C.byref(origin)))
            t=ui.Target(root,111,'fixture',(origin.x,origin.y,2560,1440),96,())
            ident=sw.Identity(root,111,12,44,'fixture.exe','Static'); win=Mock()
            win.identity.side_effect=lambda hwnd:replace(ident,hwnd=hwnd); win.dpi_safe.return_value=True
            win.u.GetDpiForWindow.return_value=96
            win.u.ScreenToClient.side_effect=u.ScreenToClient; win.u.ClientToScreen.side_effect=u.ClientToScreen
            win.u.GetClientRect.side_effect=u.GetClientRect; win.u.GetAncestor.side_effect=u.GetAncestor
            win.u.GetForegroundWindow.return_value=root; win.message.side_effect=lambda *a:sw.NativeEvidence.message(win,*a)
            win.drag_to.side_effect=lambda *a:sw.NativeEvidence.drag_to(win,*a)
            for recipient,dx,dy in [(root,0,0),(child,100,200)]:
                win.point.return_value=recipient
                win.u.WindowFromPoint.return_value=recipient
                grab=sw.NativeEvidence.endpoint(win,t,(1778,602)); dest=sw.NativeEvidence.endpoint(win,t,(1778,542))
                def post(h,msg,flags,lp):
                    self.assertEqual(h,recipient); return u.PostMessageW(h,msg,flags,lp)
                win.u.PostMessageW.side_effect=post
                trace=RailTrace(t,{(1778,602):grab,(1778,542):dest},lambda _:None,root_identity=ident)
                trace.grab=(1778,602); trace.last=(trace.t0,trace.t0,trace.grab,None)
                m=sw.RailMouse(win,ident,lambda:grab,threading.RLock(),lambda:None,trace,
                               evidence=lambda ep: sw.NativeEvidence.endpoint_evidence(win,t,ep))
                m.press(grab,lambda:None); m.press(dest,lambda:None); m.release(); self.assertEqual(m.sent,[1,1,1])
                got=[]; msg=W.MSG()
                while peek(C.byref(msg),recipient,0x200,0x202,1): got.append((msg.hWnd,msg.message,msg.wParam,msg.lParam&65535,msg.lParam>>16))
                self.assertEqual(got,[(recipient,0x201,1,1778-dx,602-dy),(recipient,0x200,1,1778-dx,542-dy),(recipient,0x202,0,1778-dx,542-dy)])
                report='\n'.join(trace.finish()); self.assertIn(f'本次游戏根 HWND={root:#x} 类=Static PID=111',report)
                self.assertIn(f'屏幕={(origin.x+1778,origin.y+542)}',report)
                self.assertIn(f'接收客户区=({1778-dx},{542-dy})',report)
                self.assertIn(('主窗自身' if recipient==root else '子/后代窗（GA_ROOT=游戏根）')+f' HWND={recipient:#x}',report)
                self.assertIn('实际收件动作 | DOWN',report)
                self.assertIn(f'MOVE HWND={recipient:#x}',report)
                self.assertIn(f'UP HWND={recipient:#x}',report)
                self.assertIn('DPI=96',report)
                self.assertIn('客户区矩形=',report)
                self.assertIn('同点 WindowFromPoint=同点命中实际收件窗',report)
                self.assertIn('选择依据=',report)
        finally: destroy(root)


class TraceTests(unittest.TestCase):
    def test_single_sparse_frame_does_not_claim_motion_or_input_rejection(self):
        trace=RailTrace(ui.Target(12,11,'',(0,0,2560,1440),96,()),{},lambda _:None)
        ident=sw.Identity(12,11,7,88,'x','test'); source=(ident,sw.pack_point(1778,602)); dest=(ident,sw.pack_point(1778,542))
        trace.endpoints[(1778,542)]=dest; trace.grab=(1778,602); trace.last=(0,0,trace.grab,None)
        trace.posted('DOWN',source,trace.t0); trace.posted('MOVE',dest,trace.t0+.666)
        trace.add((trace.t0+.99,trace.t0+1,trace.grab,None)); reason=trace.reason()
        self.assertIn('samples=1/1',reason)
        self.assertIn('start_y=602',reason); self.assertIn('dest_y=542',reason)
        trace.missing(trace.t0+1.03,trace.t0+1.04); trace.posted('UP',dest,trace.t0+1.04)
        summary='\n'.join(trace.finish()); self.assertIn('实测 1/2',summary); self.assertIn('缺失/无',summary)
