"""R4.3 occlusion regression. R4.2 crop behavior is historical context.
No desktop read or system input; optional 13:07 clip."""
import ctypes as C
from ctypes import wintypes as W
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock,patch

import numpy as np
import suona_control_prototype as ui
import suona_window as sw
import suona_rail_live as live
from suona_rail import SEARCH_RECT,detect
from suona_rail_offline import controls


class Scene:
    def __init__(self):
        self.target=ui.Target(22,33,'private',(0,0,2560,1440),96,(0,0,2560,1440))
        n=self.win=sw.NativeEvidence.__new__(sw.NativeEvidence); n.u=Mock(); n.dwm=Mock(); n.enum_cb=lambda f:f
        n.dwm.DwmGetWindowAttribute.return_value=1; n.u.IsIconic.return_value=False
        n.u.IsWindowVisible.return_value=True; n.controller_window=lambda h:h==11
        n.check=Mock(); n.point=Mock(return_value=self.target.hwnd)
        self.order=[11,12,13,22]; self.rects={11:(346,339,1087,1010),12:(0,1390,2560,1440),13:(2380,366,2545,448)}
        def enum(cb,_):
            for h in self.order:
                if not cb(h,0): return 0
            return 1
        def rect(h,out):
            if h not in self.rects:return 0
            out._obj.left,out._obj.top,out._obj.right,out._obj.bottom=self.rects[h];return 1
        n.u.EnumWindows.side_effect=enum;n.u.GetWindowRect.side_effect=rect

    def check_roi(self):
        l,t,r,b=live.search_client_rect(*self.target.box[2:]); self.win.clear_rail(self.target,(l,t),(r-1,b-1),area='轨道搜索区')


class BoundsTests(unittest.TestCase):
    def test_visible_gray_checks_only_rail_before_and_after_capture(self):
        s=Scene(); events=[]; s.win.check.side_effect=lambda target:events.append('check')
        s.win.clear_rail=Mock(side_effect=lambda *args,**kwargs:events.append(('clear',kwargs.get('area'))))
        get=Mock(return_value=123); release=Mock(return_value=1)
        def fake_binding(lib,name,*args):
            if lib is s.win.u: return {'GetDC':get,'ReleaseDC':release}[name]
            return Mock()
        with patch.object(live,'binding',side_effect=fake_binding), \
             patch.object(live,'sample_search_dc',side_effect=lambda *args:events.append('sample') or np.zeros((360,640),np.uint8)):
            live.visible_gray(s.win,s.target)
        self.assertEqual(events,['check',('clear','轨道搜索区'),'sample','check',('clear','轨道搜索区')])
        self.assertEqual(get.call_count,1); self.assertEqual(release.call_count,1)

    def test_old_whole_client_rejects_offrail_even_without_controller(self):
        s=Scene();s.order.remove(11)
        with self.assertRaisesRegex(ui.Stopped,'遮挡'):s.win.clear_rail(s.target,(0,0),(2559,1439))
        s.check_roi()
        self.assertEqual(live.search_client_rect(2560,1440),(1248,64,2368,1168))

    def test_inside_rejected_before_acquisition_and_unknown_order_fails_closed(self):
        s=Scene();s.rects[12]=(1770,581,1784,617)
        with patch.object(live,'sample_search_dc') as grab:
            with self.assertRaisesRegex(ui.Stopped,'搜索区被遮挡'):live.visible_gray(s.win,s.target)
            grab.assert_not_called()
        s.order=[11,13]  # game missing in Z-order snapshot
        with self.assertRaisesRegex(ui.Stopped,'未在窗口顺序'):s.check_roi()
        s.order=[90,22]  # unreadable upper window
        with self.assertRaisesRegex(ui.Stopped,'边界不可读'):s.check_roi()

    def test_one_pixel_touch_and_zero_area(self):
        s=Scene();s.order=[11,22];s.rects[11]=(2368,200,2500,300);s.check_roi()
        s.rects[11]=(2367,200,2500,300)
        with self.assertRaises(sw.ControllerCover):s.check_roi()
        s.rects[11]=(2000,200,2000,300);s.check_roi()


@unittest.skipUnless(sys.platform=='win32' and os.environ.get('SUONA_OCCLUSION_VIDEO'),'optional local 13:07 clip')
class RecordingTests(unittest.TestCase):
    def test_recorded_attempts_through_cropped_native_blit_and_real_detector(self):
        # Capture metadata says 2560x1440; video omits 2 columns and 6 rows.
        # Try nine possible placements of that crop; frames alone don't supply Z-order.
        picks=(0,46,81,104,132,161,203)
        args=[os.environ.get('FFMPEG','ffmpeg'),'-nostdin','-v','error','-i',os.environ['SUONA_OCCLUSION_VIDEO'],
              '-an','-vf',"select='"+'+'.join(f'eq(n,{i})' for i in picks)+"'",'-vsync','0','-pix_fmt','bgra','-f','rawvideo','pipe:1']
        frames=np.frombuffer(subprocess.check_output(args),np.uint8).reshape(len(picks),1434,2558,4)
        s=Scene(); g=C.WinDLL('gdi32'); dc=live.binding(g,'CreateCompatibleDC',W.HDC,W.HDC)(None);self.assertTrue(dc)
        hdr=live.BitmapHeader(C.sizeof(live.BitmapHeader),2560,-1440,1,32);ptr=C.c_void_p()
        dib=live.binding(g,'CreateDIBSection',W.HBITMAP,W.HDC,C.POINTER(live.BitmapHeader),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD)
        bmp=dib(dc,C.byref(hdr),0,C.byref(ptr),None,0);self.assertTrue(bmp)
        select=live.binding(g,'SelectObject',W.HANDLE,W.HDC,W.HANDLE);old=select(dc,bmp)
        bg=np.ctypeslib.as_array((C.c_ubyte*(2560*1440*4)).from_address(ptr.value)).reshape(1440,2560,4)
        bind=live.binding; region=SEARCH_RECT; before=Mock(return_value=dc); after=Mock(return_value=1)
        def fake_bind(lib,name,*args):
            if lib is s.win.u:return {'GetDC':before,'ReleaseDC':after}[name]
            return bind(lib,name,*args)
        try:
            with patch.object(live,'binding',side_effect=fake_bind),patch.object(live,'sample_dc',wraps=live.sample_dc) as blit:
                for num,frame in zip(picks,frames):
                    for dx in (0,1,2):
                        for dy in (0,3,6):
                            with self.subTest(frame=num,offset=(dx,dy)):
                                bg[:]=0; bg[dy:dy+1434,dx:dx+2558]=frame
                                gray=live.visible_gray(s.win,s.target); call=blit.call_args
                                self.assertEqual(call.args[1:5],(1248,64,1120,1104));self.assertFalse(gray[:,:region[0]].any())
                                ans=detect(gray); self.assertIsNotNone(ans); x,rows,knob=ans
                                self.assertEqual(len(rows),15); self.assertAlmostEqual(x,444,delta=2);self.assertAlmostEqual(knob,rows[7],delta=2)
                for name,negative in controls(gray,ans):
                    with self.subTest(negative=name): self.assertIsNone(detect(negative))
                # Verify the extra post-capture protection too, with a window appearing mid-read.
                def cover(*args,**kw):s.rects[12]=(1768,590,1800,625); return np.zeros((276,280),np.uint8)
                blit.side_effect=cover
                with self.assertRaisesRegex(ui.Stopped,'搜索区被遮挡'):live.visible_gray(s.win,s.target)
                self.assertEqual(before.call_count,after.call_count)
        finally:
            select(dc,old);bind(g,'DeleteObject',W.BOOL,W.HANDLE)(bmp);bind(g,'DeleteDC',W.BOOL,W.HDC)(dc)
