"""R4.3 mocks and a private HWND_MESSAGE queue; no input to any user application."""
import ctypes
import gc
from pathlib import Path
import queue
import threading
import unittest
import tempfile
import os
import sys
from dataclasses import replace
from unittest.mock import Mock, patch

import suona_control_prototype as ui
import suona_window as sw
from suona_score import Stopped, parse, perform, resolve


EXAMPLE = (Path(__file__).parent / 'examples/suona_short.txt').read_text(encoding='utf8')


class ScoreTests(unittest.TestCase):
    def test_short_song_timed_actions(self):
        clock = 0
        actions = []
        held = None

        def press(point, guard):
            nonlocal held
            held = point
            actions.append(('down', point, clock))

        def release(guard=None):
            if guard: guard()
            nonlocal held
            if held is not None: actions.append(('up', held, clock))
            held = None

        def wait(dt):
            nonlocal clock
            self.assertLessEqual(dt, .01)
            clock += dt

        score = parse(EXAMPLE)
        mapping = {k: (5, k) for k in (1, 2, 3)}
        events = resolve(score, mapping, lambda p: None)
        perform(events, score.bpm, Mock(press=press, release=release), lambda: None,
                lambda *args: None, wait, lambda: clock)
        self.assertEqual(actions, [('down', (5, 1), 0), ('up', (5, 1), .5),
                                   ('down', (5, 2), .5), ('up', (5, 2), .75),
                                   ('down', (5, 3), 1), ('up', (5, 3), 2)])

    def test_repository_notation(self):
        # 《花海》电脑版第一句（紧排）、《鸟之诗》电脑版第 2 小节。
        notes = parse('1_2_3_5_5- // 紧排\n3 3_ 2__ 3__ 3 - | 7_.').notes
        self.assertEqual([n.beats for n in notes], [.5, .5, .5, .5, 2, 1, .5, .25, .25, 2, .75])

    def test_absolute_beats_with_input_cost_and_late_wakeups(self):
        now, presses = [10.0], []
        def wait(dt): now[0] += dt + .002
        def press(point, guard):
            presses.append(now[0]); now[0] += .013
        def release(guard=None): now[0] += .003
        score = parse('1_' * 100)
        perform(resolve(score, {1: (1,1)}, lambda p: None), score.bpm,
                Mock(press=press, release=release), lambda: None, lambda *a: None, wait, lambda: now[0])
        for i, t in enumerate(presses): self.assertAlmostEqual(t, 10 + i * .25, delta=.005001)
        self.assertAlmostEqual(now[0], 35, delta=.005001)

    def test_missed_note_is_not_replayed_in_burst(self):
        clock, mouse = [0], Mock()
        def stall(dt): clock[0] += 4
        with self.assertRaisesRegex(Stopped, '延迟'):
            perform(resolve(parse('111'), {1:(1,1)}, lambda p: None), 120, mouse,
                    lambda: None, lambda *a: None, stall, lambda: clock[0])
        self.assertEqual(mouse.press.call_count, 1)

    def test_slow_panel_validation_never_posts_an_expired_note(self):
        now, win = [0], Mock()
        def slow(): now[0] += 2
        mouse = sw.WindowMouse(win,'target',slow)
        with self.assertRaisesRegex(Stopped,'核验延迟'):
            perform(resolve(parse('1'),{1:(1,1)},lambda p:None),120,mouse,
                    lambda:None,lambda *a:None,lambda t:None,lambda:now[0])
        win.message.assert_not_called()

    def test_reject_instead_of_guessing(self):
        for text in ('', '- 2', '@bpm=0\n1', '1\n@bpm=120', '@zone=up\n1', '1 2 x', "1 2'", '1 6,,', '1 #2'):
            with self.subTest(text=text), self.assertRaises(ValueError): parse(text)


class WindowTests(unittest.TestCase):
    """真实转换与校验代码，所有窗口查询都由假 user32 回答。"""
    def setUp(self):
        self.win = ui.Windows.__new__(ui.Windows)
        u = self.u = self.win.u = Mock()
        u.GetForegroundWindow.return_value = 101
        def pid(hwnd, out): out._obj.value = 321; return 1
        def title(hwnd, buf, size): buf.value = 'panel'; return 5
        def rect(hwnd, out): out._obj.right, out._obj.bottom = (800, 600); return 1
        def translate(point, sign):
            point._obj.x += sign * -1200; point._obj.y += sign * -300; return 1
        def cursor(out): out._obj.x, out._obj.y = -1150, -250; return 1
        u.GetWindowThreadProcessId.side_effect = pid
        u.GetClientRect.side_effect = rect; u.GetWindowTextW.side_effect = title
        u.ClientToScreen.side_effect = lambda hwnd, p: translate(p, 1)
        u.ScreenToClient.side_effect = lambda hwnd, p: translate(p, -1)
        u.GetCursorPos.side_effect = cursor
        u.GetSystemMetrics.side_effect = {76:-1920, 77:-1080, 78:4480, 79:2520}.__getitem__
        u.IsIconic.return_value = False; u.GetDpiForWindow.return_value = 144
        u.GetAwarenessFromDpiAwarenessContext.return_value = 2
        u.WindowFromPoint.return_value = 102; u.GetAncestor.return_value = 101
        self.target = self.win.capture()

    def test_negative_origin_client_and_message_round_trip(self):
        self.assertEqual(self.target.screen((50, 50)), (-1150, -250))
        with patch.object(self.win,'identity',return_value='child'):
            self.assertEqual(self.win.endpoint(self.target, (50,50)), ('child', 50 << 16 | 50))
        with self.assertRaises(ValueError): sw.pack_point(32768, 10)
        self.u.ScreenToClient.side_effect = lambda *args: 1
        with patch.object(self.win,'identity',return_value='child'), self.assertRaises(ValueError): self.win.endpoint(self.target,(50,50))

    def test_reject_changed_binding_or_state(self):
        for name, value in [('GetForegroundWindow', 999), ('IsIconic', True), ('IsWindowVisible', False),
                            ('IsWindowEnabled', False), ('GetDpiForWindow', 96), ('AreDpiAwarenessContextsEqual', False)]:
            with self.subTest(name=name), patch.object(self.u, name, return_value=value), self.assertRaises(Stopped):
                self.win.check(self.target)
        with patch.object(self.u, 'GetClientRect', return_value=1), self.assertRaises(Stopped):
            self.win.check(self.target)
        def changed_pid(hwnd, p): p._obj.value = 987; return 1
        self.u.GetWindowThreadProcessId.side_effect = changed_pid
        with self.assertRaises(Stopped): self.win.check(self.target)
        with self.assertRaises(ValueError): self.win.point(self.target, (-1150, -250))

    def test_live_window_resize_and_other_window_hit(self):
        def resized(hwnd, out): out._obj.right, out._obj.bottom = (801,600); return 1
        self.u.GetClientRect.side_effect = resized
        with self.assertRaises(Stopped): self.win.check(self.target)
        self.u.GetAncestor.return_value = 333
        with self.assertRaises(ValueError): self.win.point(self.target, (-1150,-250))

    def test_child_nonclient_border_never_becomes_a_note(self):
        def small(hwnd,out): out._obj.right=out._obj.bottom=10; return 1
        self.u.GetClientRect.side_effect=small
        with self.assertRaisesRegex(ValueError,'接收控件的客户区'):
            self.win.endpoint(self.target,(50,50))
        self.u.PostMessageW.assert_not_called()

class RunnerTests(unittest.TestCase):
    """Exercise the actual GUI worker and its Win32 adapter against a fake user32 only."""
    def setUp(self):
        self.app = ui.App.__new__(ui.App)
        self.app.stop_event = threading.Event()
        self.app.log_queue = queue.Queue()
        self.app.locked = False
        self.win = self.app.win = Mock()
        self.target = ui.Target(123, 44, 'panel', (0, 0, 100, 100), 144, (-200, -150, 500, 350))
        self.ident = sw.Identity(123, 44, 55, 66, 'fixture.exe', 'panel')
        self.adapter = Mock(); self.adapter.matches.side_effect = lambda ident: ident == self.ident
        self.adapter.layout.return_value = {1:(20,20),2:(80,80)}
        self.child = sw.Identity(456, 44, 55, 66, self.ident.exe, 'note')
        self.win.identity.side_effect = {123:self.ident,456:self.child}.__getitem__
        self.win.u.GetAncestor.return_value = 123
        self.win.u.GetForegroundWindow.return_value = 123
        self.win.u.IsIconic.return_value = False
        self.win.u.GetAsyncKeyState.return_value = 0
        self.win.endpoint.side_effect = lambda target, pt: (self.child, sw.pack_point(*pt))
        self.win.point.return_value = self.child.hwnd
        self.win.message.side_effect = lambda *args: sw.NativeEvidence.message(self.win, *args)
        self.flags = []
        self.after_send = lambda f: None
        def send(hwnd, flag, buttons, lp):
            self.assertEqual(hwnd, self.child.hwnd)
            self.assertEqual(buttons, int(flag == 0x201))
            self.flags.append(flag)
            self.after_send(flag)
            return 1
        self.win.u.PostMessageW.side_effect = send

    def tearDown(self):
        self.win.u.SendInput.assert_not_called(); self.win.u.SetCursorPos.assert_not_called()

    def play(self, text='1 - 2', points=None):
        self.app._play(parse(text), self.ident, self.target, points if points is not None else {1:(20,20), 2:(80,80)}, self.adapter)
        return list(self.app.log_queue.queue)[-1][1]

    def test_late_missing_note_sends_nothing(self):
        self.assertIn('第 2 行第 3 列：当前适配器未能识别音 4', self.play('1 2\n0 4'))
        self.assertEqual(self.flags, [])

    def test_late_obstructed_point_sends_nothing(self):
        self.win.endpoint.side_effect = [(self.child, 15), ValueError('遮挡')]
        self.assertIn('第 1 行第 3 列：音 2', self.play('1 2'))
        self.assertEqual(self.flags, [])

    def test_focus_lost_before_start(self):
        self.win.check.side_effect = Stopped('失焦')
        self.assertIn('失焦', self.play())
        self.assertEqual(self.flags, [])

    def test_focus_lost_after_preflight_before_press(self):
        self.win.u.GetForegroundWindow.return_value = 999
        self.assertIn('失焦', self.play())
        self.assertEqual(self.flags, [])

    def test_child_moves_within_unchanged_root_no_down(self):
        self.win.endpoint.side_effect = [(self.child,100),(self.child,102)]
        self.assertIn('坐标已变化',self.play('1')); self.assertFalse(self.flags)

    def test_interrupt_while_held(self):
        for trigger in ('stop', 'F12', 'focus', 'exception'):
            with self.subTest(trigger=trigger):
                self.flags.clear(); self.app.stop_event.clear()
                self.win.check.side_effect = self.win.u.GetAsyncKeyState.side_effect = None
                def interrupt(flag):
                    if flag != 0x201: return
                    if trigger == 'stop': self.app.stop_event.set()
                    elif trigger == 'F12': self.win.u.GetAsyncKeyState.side_effect = lambda k: 0x8000 if k == 0x7b else 0
                    else: self.win.check.side_effect = Stopped('失焦') if trigger == 'focus' else RuntimeError('模拟故障')
                self.after_send = interrupt
                self.assertNotIn('已投递', self.play())
                self.assertEqual(self.flags, [0x201, 0x202])

    def test_preview_never_calls_windows(self):
        self.setup_entry('@bpm=300\n1__')
        self.app.start(preview=True); self.app.worker.join(2)
        self.assertEqual(list(self.app.log_queue.queue)[-1][1], '预演完成')
        self.assertFalse(self.win.mock_calls)

    def test_preheld_user_button_and_intervening_user_press(self):
        self.win.u.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key == 1 else 0
        self.assertIn('松开', self.play()); self.assertEqual(self.flags, [])
        self.win.u.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key == 1 and self.flags else 0
        self.assertIn('松开', self.play('@bpm=300\n1__2__')); self.assertEqual(self.flags, [0x201,0x202])

    def test_failed_down_has_no_matching_up(self):
        self.after_send = lambda flag: None
        self.win.u.PostMessageW.side_effect = [0]
        self.assertIn('拒绝', self.play()); self.assertEqual(self.win.u.PostMessageW.call_count, 1)

    def test_other_note_obscured_while_held(self):
        def check(target, pt):
            if 0x201 in self.flags and pt == (80,80): raise ValueError('遮挡')
            return self.child.hwnd
        self.win.point.side_effect = check
        self.assertIn('遮挡', self.play(points={1:(20,20), 2:(80,80)}))
        self.assertEqual(self.flags, [0x201,0x202])

    def test_release_failure_retries_then_locks_live(self):
        def interrupt(flag):
            if flag == 0x201: self.app.stop_event.set()
            if flag == 0x202: raise OSError('模拟输入被拒绝')
        self.after_send = interrupt
        self.assertIn('释放失败', self.play())
        self.assertEqual(self.flags, [0x201, 0x202, 0x202])
        self.assertTrue(self.app.locked)

    def setup_entry(self, text):
        self.app.worker = None; self.app.root = Mock()
        self.app.adapters = (self.adapter,)
        self.app.sequence, self.app.status = Mock(), Mock()
        self.app.sequence.get.return_value = text
        self.win.u.GetAncestor.side_effect = lambda h, which: 111 if h == self.app.root.winfo_id() else 123
        self.win.u.GetForegroundWindow.side_effect = lambda:123 if self.win.u.SetForegroundWindow.called else 111
        self.win.capture.return_value = self.target
        self.win.discover.return_value = self.ident
        self.win.request_foreground.side_effect=lambda owner,i:sw.NativeEvidence.request_foreground(self.win,owner,i)

    def test_gui_one_click_no_countdown_no_mode(self):
        self.setup_entry('@bpm=300\n1__0__2__'); self.app.start(); self.app.worker.join(2)
        self.assertEqual(self.flags, [0x201,0x202,0x201,0x202])
        self.app.root.withdraw.assert_called_once(); self.win.u.SetForegroundWindow.assert_called_once_with(self.ident.hwnd)

    def test_gui_start_rejects_without_starting_worker(self):
        self.setup_entry('1')
        with patch.object(ui.threading, 'Thread') as thread:
            for text, expected in [('1 3', '第 1 行第 3 列'), ("1 2'", '第 1 行第 3 列')]:
                self.win.u.SetForegroundWindow.reset_mock()
                self.app.sequence.get.return_value = text
                self.app.start()
                self.assertIn(expected, self.app.status.set.call_args.args[0])
            thread.assert_not_called()
        self.assertFalse(self.flags)

    def test_ambiguous_or_foreign_window_never_activated(self):
        self.setup_entry('1')
        for reason in ('多个游戏实例', '同标题聊天进程路径不同'):
            self.app.root.iconify.reset_mock()
            self.win.unique.side_effect = ValueError(reason); self.app.start()
            self.assertIn(reason, self.app.status.set.call_args.args[0]); self.assertEqual(self.flags, [])
        self.win.u.SetForegroundWindow.assert_not_called()

    def test_missing_panel_before_and_during_note(self):
        self.adapter.layout.side_effect = Stopped('标记缺失'); self.assertIn('标记缺失', self.play()); self.assertFalse(self.flags)
        self.adapter.layout.side_effect = lambda *a: (_ for _ in ()).throw(Stopped('标记关闭')) if self.flags else {1:(20,20),2:(80,80)}
        self.assertIn('标记关闭', self.play()); self.assertEqual(self.flags, [0x201,0x202])

    def test_recycled_recipient_never_gets_release(self):
        def die(flag):
            if flag == 0x201:
                self.app.stop_event.set(); self.win.identity.side_effect = lambda h: self.ident
        self.after_send = die
        self.assertIn('释放失败', self.play()); self.assertEqual(self.flags,[0x201]); self.assertTrue(self.app.locked)

    def test_wrong_exe_or_multiple_adapters_rejected(self):
        for registry, ident in [((self.adapter,),replace(self.ident,exe='chat.exe')), ((self.adapter,self.adapter),self.ident)]:
            with self.assertRaises(ValueError): sw.select_adapter(registry,ident)
        self.assertFalse(self.flags)

    def test_process_scan_rejects_hidden_second_instance(self):
        n = sw.NativeEvidence(); n.k = Mock(); n.k.CreateToolhelp32Snapshot.return_value = 100
        def entry(pid, out):
            out._obj.name = Path(self.ident.exe).name; out._obj.pid = pid; return 1
        n.k.Process32FirstW.side_effect = lambda s,p:entry(self.ident.pid,p)
        ids = iter([999,None]); n.k.Process32NextW.side_effect = lambda s,p:entry(i,p) if (i:=next(ids)) else 0
        with patch.object(ctypes,'get_last_error',return_value=18,create=True), self.assertRaisesRegex(ValueError,'不唯一'):
            n.unique(self.ident)
        n.k.CloseHandle.assert_called_once_with(100)

    def test_wrong_foreground_no_worker_no_posts(self):
        self.setup_entry('1'); self.win.u.GetForegroundWindow.side_effect = lambda:999; self.app.start()
        self.assertIn('不在前台',self.app.status.set.call_args.args[0]); self.assertIsNone(self.app.worker)
        self.win.message.assert_not_called(); self.app.root.iconify.assert_not_called()

    def test_message_checks_instance_even_when_foreground_check_passes(self):
        self.win.identity.side_effect = {123:replace(self.ident,birth=999),456:self.child}.__getitem__
        self.assertIn('已失效', self.play()); self.assertFalse(self.flags)


@unittest.skipUnless(sys.platform == 'win32', 'Win32 message-only fixture')
class NativeQueueTests(unittest.TestCase):
    def test_message_only_window_receives_client_down_up_without_moving_pointer(self):
        # 仅测底层投递：本测试线程新建且永不显示的系统队列窗口；不替代前台/面板验收。
        from ctypes import wintypes as w
        win = ui.Windows(); u = win.u
        create = sw.api(u,'CreateWindowExW',w.HWND,w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,
                        ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.HWND,w.HMENU,w.HINSTANCE,ctypes.c_void_p)
        peek = sw.api(u,'PeekMessageW',w.BOOL,ctypes.POINTER(w.MSG),w.HWND,w.UINT,w.UINT,w.UINT)
        destroy = sw.api(u,'DestroyWindow',w.BOOL,w.HWND)
        hwnd = create(0,'STATIC','suona-private-queue',0,0,0,32,32,-3,None,None,None)
        self.assertTrue(hwnd)
        try:
            lp = sw.pack_point(11,23)
            for down in (True,False):
                # Scope the invariant to the actual PostMessage call. The
                # interactive desktop may move between unrelated test steps.
                before = win.cursor(); sw.post_button(u,hwnd,lp,down)
                self.assertEqual(before,win.cursor())
            for code, buttons in [(0x201,1),(0x202,0)]:
                msg = w.MSG(); self.assertTrue(peek(ctypes.byref(msg),hwnd,0x201,0x202,1))
                self.assertEqual((msg.hWnd,msg.message,msg.wParam,msg.lParam),(hwnd,code,buttons,lp))
        finally: destroy(hwnd)


class CleanStartTests(unittest.TestCase):
    def test_fresh_start_and_obsolete_file_cannot_enable_input(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            legacy = Path(temp) / 'JianpuSuona/panel-v1.json'
            for obsolete in (False, True):
                if obsolete:
                    legacy.parent.mkdir(); legacy.write_bytes(b'old user mapping; must never be opened')
                root = ui.tk.Tk(); root.withdraw()
                with patch.object(Path,'read_text',side_effect=AssertionError('unexpected configuration read')), patch.object(ui,'Windows') as native:
                    app = ui.App(root)
                    try:
                        native.return_value.u.GetAncestor.return_value=11
                        native.return_value.u.GetForegroundWindow.return_value=12
                        app.start(); self.assertIn('前台',app.status.get()); self.assertIsNone(app.worker)
                        app.sequence.delete('1.0','end'); app.sequence.insert('1.0','@bpm=300\n1__')
                        app.start(True); app.worker.join(2); self.assertEqual(list(app.log_queue.queue)[-1][1],'预演完成')
                        native.return_value.rail_gray.assert_not_called(); native.return_value.message.assert_not_called()
                    finally:
                        app.close()
                        gc.collect()  # collect Tk objects on the test/main thread
                self.assertEqual(legacy.exists(),obsolete)
                if obsolete: self.assertEqual(legacy.read_bytes(),b'old user mapping; must never be opened')

    def test_zero_config_start_maps_both_layouts_by_id_not_order(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, LOCALAPPDATA=temp):
            for flip in (False,True):
                target=ui.Target(22,333,'fixture',(80,90,200,100),144,())
                ident=sw.Identity(22,333,7,88,'test-only','fixture')
                adapter=sw.ControlLayout(lambda row:row==ident,900,((1,901),(2,902)))
                # The public child IDs remain fixed, the two on-screen positions are exchanged.
                rows=[(900,30,(0,0,20,20)),(902,32,(0,30,20,50)),(901,31,(50,30,70,50))]
                if flip: rows=[rows[0],(901,31,rows[1][2]),(902,32,rows[2][2])]
                centers={((r[0]+r[2])//2,(r[1]+r[3])//2):hw for _,hw,r in rows}
                win=Mock(); win.public_controls.return_value=rows
                win.point.side_effect=lambda t,xy:centers[xy[0]-80,xy[1]-90]
                win.capture.return_value=target; win.identity.return_value=ident
                win.discover.return_value=ident; win.u.IsIconic.return_value=False
                win.endpoint.side_effect=lambda t,p:(replace(ident,hwnd=centers[p]),sw.pack_point(*p))
                win.u.GetAsyncKeyState.return_value=0; win.u.GetAncestor.return_value=11
                root=ui.tk.Tk(); root.withdraw()
                with patch.object(ui,'Windows',return_value=win),patch.object(root,'iconify') as minimize:
                    win.u.GetForegroundWindow.side_effect=lambda:22 if win.request_foreground.called else 11
                    app=ui.App(root,adapters=(adapter,)); app.win=win
                    try:
                        app.sequence.delete('1.0','end'); app.sequence.insert('1.0','@bpm=300\n1__ 0__ 2__')
                        app.start(); self.assertIsNotNone(app.worker,app.status.get()); app.worker.join(2)
                        self.assertEqual([(c.args[1][0].hwnd,c.args[2]) for c in win.message.call_args_list],
                                         [(31,True),(31,False),(32,True),(32,False)])
                        win.message.reset_mock(); win.public_controls.return_value=rows[1:]; minimize.reset_mock(); win.request_foreground.reset_mock()
                        app.start(); self.assertIn('未识别',app.status.get()); win.message.assert_not_called()
                    finally:
                        app.close()
                        gc.collect()  # collect Tk objects on the test/main thread
            self.assertEqual(list(Path(temp).iterdir()),[])

    def test_bad_layout_rejected_before_dispatch(self):
        adapter=sw.ControlLayout(lambda row:True,10,((1,11),)); win=Mock()
        t=ui.Target(22,333,'fixture',(0,0,100,100),144,()); marker=(10,1,(0,0,5,5)); note=(11,2,(20,20,25,25))
        win.point.side_effect=lambda t,p:1 if p==(2,2) else 2
        for rows in [[marker], [marker,note,note], [marker,(11,2,(-1,1,3,5))], [marker,(11,2,(2,2,3,3))],
                     [marker,(11,777,note[2])]]:
            win.public_controls.return_value=rows
            with self.subTest(rows=rows),self.assertRaises(ValueError): adapter.layout(win,t)
        win.message.assert_not_called()


if __name__ == '__main__': unittest.main()
