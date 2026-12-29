#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PC 唢呐控制原型。

开始演奏只向已验证的前台面板投递客户区消息；只预演不发送输入。
按 F12 或“安全急停”停止序列。
"""
from __future__ import annotations

import ctypes
import json
from ctypes import wintypes as wt
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog
from dataclasses import dataclass
from pathlib import Path

from suona_score import Stopped, parse, perform, resolve, pitch_zone
from suona_follow import RailTrace

from suona_window import ControllerCover, NativeEvidence, WindowMouse, RailMouse, SystemRailMouse, GAME_ADAPTERS, UNSUPPORTED, select_adapter


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    title: str  # optional caption; not a proof of identity
    box: tuple  # client area, screen pixels
    dpi: int
    desktop: tuple

    def screen(self, point):
        x, y = point
        l, t, w, h = self.box
        if not (0 <= x < w and 0 <= y < h):
            raise ValueError('音位超出当前客户区')
        return l + x, t + y


class Windows(NativeEvidence):
    def __init__(self):
        self.u = ctypes.WinDLL('user32', use_last_error=True)
        for name, args, result in (
            ('GetForegroundWindow', [], wt.HWND), ('GetAncestor', [wt.HWND, wt.UINT], wt.HWND),
            ('GetShellWindow', [], wt.HWND),
            ('WindowFromPoint', [wt.POINT], wt.HWND),
            ('IsWindowVisible', [wt.HWND], wt.BOOL), ('IsIconic', [wt.HWND], wt.BOOL),
            ('IsWindowEnabled', [wt.HWND], wt.BOOL), ('GetDpiForWindow', [wt.HWND], wt.UINT),
            ('GetSystemMetrics', [ctypes.c_int], ctypes.c_int),
            ('GetThreadDpiAwarenessContext', [], ctypes.c_void_p),
            ('AreDpiAwarenessContextsEqual', [ctypes.c_void_p, ctypes.c_void_p], wt.BOOL),
            ('GetWindowThreadProcessId', [wt.HWND, ctypes.POINTER(wt.DWORD)], wt.DWORD),
            ('GetClientRect', [wt.HWND, ctypes.POINTER(wt.RECT)], wt.BOOL),
            ('ClientToScreen', [wt.HWND, ctypes.POINTER(wt.POINT)], wt.BOOL),
            ('ScreenToClient', [wt.HWND, ctypes.POINTER(wt.POINT)], wt.BOOL),
            ('GetWindowTextW', [wt.HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int),
            ('GetCursorPos', [ctypes.POINTER(wt.POINT)], wt.BOOL),
            ('GetAsyncKeyState', [ctypes.c_int], ctypes.c_short),
            ('SetWindowPos', [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint], wt.BOOL),
        ):
            fn = getattr(self.u, name)
            fn.argtypes, fn.restype = args, result
        self.native_init()

    def capture(self):
        if not self.u.AreDpiAwarenessContextsEqual(self.u.GetThreadDpiAwarenessContext(), ctypes.c_void_p(-4)):
            raise Stopped('当前线程不支持逐屏物理像素定位，请使用 dry-run')
        w = self.u.GetForegroundWindow()
        pid, title, rect, origin = wt.DWORD(), ctypes.create_unicode_buffer(512), wt.RECT(), wt.POINT()
        if not w: raise Stopped('系统尚无前台窗口')
        if not self.u.GetWindowThreadProcessId(w,ctypes.byref(pid)) or not pid.value:
            raise Stopped('不能读取前台 HWND 的进程身份')
        if pid.value==os.getpid(): raise Stopped('前台仍是控制器进程')
        if not self.u.GetClientRect(w,ctypes.byref(rect)): raise Stopped('无法读取游戏客户区大小')
        if not self.u.ClientToScreen(w,ctypes.byref(origin)): raise Stopped('无法换算游戏客户区原点')
        self.u.GetWindowTextW(w,title,len(title))  # may legitimately return zero
        dpi = self.u.GetDpiForWindow(w)
        if not self.dpi_safe(w):
            raise Stopped('无法确认目标窗口坐标比例：需逐屏 DPI 或同一块 100% 显示器')
        desktop = tuple(self.u.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        if (not self.u.IsWindowVisible(w) or self.u.IsIconic(w) or not self.u.IsWindowEnabled(w)
                or not dpi or min(rect.right, rect.bottom, *desktop[2:]) <= 0):
            raise Stopped('目标不可用，窗口不可见或不可用')
        return Target(w, pid.value, title.value, (origin.x, origin.y, rect.right, rect.bottom), dpi, desktop)

    def check(self, target):
        if self.u.GetForegroundWindow()!=target.hwnd: raise Stopped('游戏已失焦')
        if self.capture() != target:
            raise Stopped('目标失焦或窗口、客户区、DPI、桌面已改变，已停止')

    def cursor(self):
        p = wt.POINT()
        if not self.u.GetCursorPos(ctypes.byref(p)):
            raise OSError('不能读取指针位置')
        return p.x, p.y

    def point(self, target, point):
        x, y = point
        l, t, w, h = target.box
        hit = self.u.WindowFromPoint(wt.POINT(x, y))
        pid = wt.DWORD()
        if not (l <= x < l+w and t <= y < t+h and hit and self.u.GetAncestor(hit, 2) == target.hwnd
                and self.u.GetWindowThreadProcessId(hit, ctypes.byref(pid)) and pid.value == target.pid):
            raise ValueError('坐标不在目标可见客户区内，已停止')
        return hit


class App:
    def __init__(self, root, live_available=True, *, adapters=GAME_ADAPTERS):
        self.root = root
        root.title("唢呐控制原型 · 安全测试")
        root.geometry("740x640")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.stop_event = threading.Event()
        self.action_gate = threading.RLock()
        self.worker = None
        self.pending = None
        self.hidden_req=None; self.closing=False
        self.log_queue = queue.Queue()
        self.adapters = tuple(adapters)  # developer-owned; never populated from user data
        self.win = Windows() if self.adapters and live_available and sys.platform == 'win32' else None
        self.example = '@bpm=90\n1 2 3 2 1'
        self.locked = False
        self.drag_summary=''
        self.status = tk.StringVar(value='加载或粘贴简谱后，选择开始演奏或只预演。')
        self._build()
        self.root.after(60, self._drain_log)
        root.bind("<F12>", lambda _e: self.stop())

    def _build(self):
        frame = ttk.Frame(self.root, padding=12); frame.pack(fill="both", expand=True)
        grid = ttk.Frame(frame); grid.pack(fill="x")
        ttk.Label(grid, text="短谱（数字、延长 -；低音用 ,3、3, 或 .3；高音 1 用 '1 或 1'；数字后 . 表示附点时值）").grid(row=0, columnspan=3, sticky='w')
        self.sequence = tk.Text(grid, height=5, width=62)
        self.sequence.grid(row=1, columnspan=3, sticky='we'); self.sequence.insert('1.0', self.example)
        ttk.Button(grid, text='加载 TXT 简谱', command=self.load_score).grid(row=2, column=0, sticky='w')
        ttk.Label(frame, text='轨区交接 R4.3 · 自动收起本程序窗口，实查轨区无遮挡后起奏。').pack(anchor='w')
        buttons = ttk.Frame(frame); buttons.pack(fill="x", pady=8)
        ttk.Button(buttons, text="开始演奏", command=self.start).pack(side="left")
        ttk.Button(buttons, text='在游戏按 F8 起奏', command=lambda:self.start(from_game=True)).pack(side='left')
        ttk.Button(buttons, text="只预演", command=lambda: self.start(True)).pack(side='left')
        ttk.Button(buttons, text="人工鼠标测试", command=self.start_manual_test).pack(side='left')
        ttk.Button(buttons, text="SendInput测试", command=self.start_sendinput_test).pack(side='left')
        ttk.Button(buttons, text="SendInput下移", command=self.start_sendinput_down_test).pack(side='left')
        ttk.Button(buttons, text="停止", command=self.stop).pack(side="left", padx=8)
        ttk.Button(buttons, text="安全急停 (F12)", command=self.stop).pack(side="left")
        ttk.Button(buttons,text='复制本次摘要',command=self.copy_summary).pack(side='left')
        ttk.Label(frame, textvariable=self.status, foreground="#245",wraplength=690).pack(anchor="w")
        self.log = tk.Text(frame, height=15, state="disabled", wrap="word"); self.log.pack(fill="both", expand=True, pady=(8, 0))

    def _write(self, text): self.log_queue.put(('log', text))
    def _drain_log(self):
        try:
            for _ in range(100):
                kind, text = self.log_queue.get_nowait()
                if kind == 'status': self.status.set(text)
                self.log.configure(state="normal"); self.log.insert("end", text + "\n"); self.log.see("end"); self.log.configure(state="disabled")
        except queue.Empty: pass
        self.settle_visibility()
        self.root.after(60, self._drain_log)

    def busy(self):
        self.settle_visibility()
        return getattr(self,'pending',None) is not None or self.worker and self.worker.is_alive()

    def settle_visibility(self):
        req=getattr(self,'hidden_req',None)
        if req is not None and self.pending is None and self.worker and not self.worker.is_alive():
            self.restore_visibility(req)  # main Tk thread, only after worker cleanup and UP attempt

    def hide_visibility(self,req):
        if not req['yielded']:
            req.update(yielded=True,root_state=self.root.state(),tk_hidden=[],native_hidden=[],skip=set(),cover_until=time.monotonic()+1.5)
            self.hidden_req=req
        def visit(widget):
            for sub in widget.winfo_children():
                if isinstance(sub,tk.Toplevel) and sub.state() in ('normal','zoomed'):
                    req['skip'].add(self.win.u.GetAncestor(sub.winfo_id(),2))
                    req['tk_hidden'].append((sub,sub.state())); sub.withdraw()
                visit(sub)
        if isinstance(self.root,tk.Misc): visit(self.root)
        # Withdraw the main controller before touching owned native popups.  The
        # rail must never be sampled while our main window can still cover it.
        if self.root.state()!='withdrawn': self.root.withdraw()
        if isinstance(self.root,tk.Misc) and self.root.state()!='withdrawn':
            raise ControllerCover('控制器主窗未完成退场')
        try:
            self.win.hide_owned_popups(req['owner'],req['native_hidden'],req['skip'])
        finally:
            if isinstance(self.root,tk.Misc) and self.root.state()!='withdrawn': self.root.withdraw()

    def restore_visibility(self,req):
        if getattr(self,'hidden_req',None) is not req: return
        self.hidden_req=None
        if getattr(self,'closing',False): return
        if req['root_state']!='withdrawn':
            self.root.deiconify()
            if req.get('restore_no_activate') and self.win:
                hwnd=self.win.u.GetAncestor(self.root.winfo_id(),2)
                self.win.u.SetWindowPos(hwnd,ctypes.c_void_p(0),0,0,0,0,0x0001|0x0002|0x0010|0x0040)
            if req['root_state']=='zoomed': self.root.state('zoomed')
        for sub,state in req['tk_hidden']:
            if sub.winfo_exists():
                sub.deiconify()
                if state=='zoomed': sub.state('zoomed')
        self.win.restore_owned_popups(req['owner'],req['native_hidden'])

    def copy_summary(self):
        if self.busy(): return
        if not self.drag_summary: self.status.set('本次尚无拖动诊断，请查看前置核验日志'); return
        self.root.clipboard_clear(); self.root.clipboard_append(self.drag_summary)
        self.status.set('本次数字诊断已复制（无图像）；演奏结果见日志')

    def load_score(self):
        if self.busy(): return
        name = filedialog.askopenfilename(filetypes=[('简谱 TXT', '*.txt')])
        if name:
            try:
                text = Path(name).read_text(encoding='utf-8-sig'); parse(text)
                self.sequence.delete('1.0', 'end'); self.sequence.insert('1.0', text)
            except (OSError, ValueError) as exc: self.status.set(f'未加载：{exc}')

    def start_manual_test(self): self.start_input_test('manual')

    def start_sendinput_test(self): self.start_input_test('sendinput')

    def start_sendinput_down_test(self): self.start_input_test('sendinput_down')

    def start_input_test(self, mode):
        if self.busy(): return
        if not self.adapters or not self.win:
            self.status.set('当前环境只可预演，不能做真实游戏测试')
            return
        label='人工鼠标测试' if mode=='manual' else 'SendInput下移' if mode=='sendinput_down' else 'SendInput测试'
        self.status.set(label+'将隐藏控制器，请保持游戏前台')
        self._write(label+' | 点击后不弹窗，控制器隐藏后开始测试')
        self.stop_event.clear(); owner=self.win.u.GetAncestor(self.root.winfo_id(),2)
        if not owner or self.win.u.GetForegroundWindow()!=owner:
            self.status.set('控制器不在前台，已取消测试'); return
        now=time.monotonic()
        req={'owner':owner,'score':None,'t0':now,'deadline':now+1.5,'f8':False,
             'f8_down':False,'last':None,'hwnd':None,'wanted':None,'yielded':False,
             'stage':label,'mode':'ab_'+mode,'restore_no_activate':True}
        self.pending=req
        try:
            req['wanted']=self.win.discover(self.adapters)
            select_adapter(self.adapters,req['wanted'])
            self.win.request_foreground(owner,req['wanted'])
            self._write(label+' | 已核实游戏目标，等待前台确认')
            self.advance(req)
        except Exception as exc:
            self.pending=None; self.refused(req['stage'],exc)

    def launch_ab_test(self,ident,target,points,adapter,req,initial_state=None):
        mode=req.get('mode','ab_compare')
        label='人工鼠标测试' if mode=='ab_manual' else 'SendInput测试' if mode=='ab_sendinput' else 'A/B对照'
        self.status.set(label+'进行中')
        self.worker=threading.Thread(target=self._ab_test_worker,
                                     args=(ident,target,points,adapter,req,initial_state),daemon=True)
        self.worker.start()

    def _ab_test_worker(self,ident,target,points,adapter,req,initial_state=None):
        win=self.win
        mode=req.get('mode','ab_compare')
        def observe():
            win.check(target); return adapter.observe(win,target)
        def observe_retry(timeout=3.0):
            deadline=time.monotonic()+timeout; last=None
            while time.monotonic()<deadline:
                try: return observe()
                except Exception as exc:
                    last=exc; time.sleep(.05)
            raise last or Stopped('轨区暂时无法识别')
        def observe_now():
            try: return observe()
            except Exception: return None
        result={}
        try:
            if mode in ('ab_manual','ab_compare'):
                self._write('人工鼠标阶段 | 现在用真实鼠标向上拖一格，采样 12 秒')
                try: start=observe_retry()
                except Exception:
                    if initial_state is None: raise
                    start=initial_state
                pointer_start=win.cursor(); rows=[]
                deadline=time.monotonic()+12
                while time.monotonic()<deadline:
                    state=observe_now()
                    if state is not None: rows.append((state.knob[1],win.cursor()))
                    time.sleep(.02)
                try: end=observe_retry(.5)
                except Exception: end=start
                ys=[y for y,_ in rows]
                result['manual']={'visual_start_y':start.knob[1],'visual_end_y':end.knob[1],
                                  'visual_min_y':min(ys) if ys else None,'visual_max_y':max(ys) if ys else None,
                                  'pointer_start':pointer_start,'pointer_end':win.cursor(),'samples':len(rows)}
                if mode=='ab_manual':
                    self._write('人工鼠标结果（声音由人工确认） | '+json.dumps(result,ensure_ascii=False))
                    self.log_queue.put(('status','人工鼠标测试完成，请确认游戏声音和游标变化'))
                    return
            else:
                try: start=observe_retry()
                except Exception:
                    if initial_state is None: raise
                    start=initial_state
            above=[] if mode=='ab_sendinput_down' else [(p[1],name,p) for name,p in start.points.items() if p[1]<start.knob[1]]
            below=[(p[1],name,p) for name,p in start.points.items() if p[1]>start.knob[1]]
            if above:
                _,target_note,dest=max(above,key=lambda item:item[0]); direction='上移'
            elif below:
                _,target_note,dest=min(below,key=lambda item:item[0]); direction='下移'
            else:
                raise Stopped('当前游标没有可用的相邻音位')
            win.check(target); original=win.cursor(); rows=[]
            try:
                win.system_move(target.screen(start.knob)); win.system_button(True); time.sleep(.04)
                for _ in range(4):
                    state=observe_now()
                    if state is not None: rows.append((state.knob[1],win.cursor()))
                    time.sleep(.01)
                win.system_drag_to(target.screen(dest),step_px=3,interval=.01,gain=1.6)
                for _ in range(12):
                    state=observe_now()
                    if state is not None: rows.append((state.knob[1],win.cursor()))
                    time.sleep(.02)
                try: end=observe_retry(.5)
                except Exception: end=start
                ys=[y for y,_ in rows]
            finally:
                win.system_button(False); win.restore_cursor(original,target)
            result['sendinput']={'direction':direction,'target_note':target_note,'requested_start':start.knob,
                                 'requested_dest':dest,'visual_start_y':rows[0][0] if rows else None,
                                 'visual_end_y':end.knob[1],'visual_min_y':min(ys) if ys else None,
                                 'visual_max_y':max(ys) if ys else None,'pointer_start':rows[0][1] if rows else None,
                                 'pointer_end':win.cursor(),'gain':1.6,'samples':len(rows)}
            self._write('输入测试结果（声音由人工确认） | '+json.dumps(result,ensure_ascii=False))
            self.log_queue.put(('status','输入测试完成，请听游戏声音并查看游标数据'))
        except Exception as exc:
            self._write('A/B 对照失败 | '+str(exc))
            self.log_queue.put(('status','A/B 对照失败：'+str(exc)))
        finally:
            self.root.after(0,lambda:self.restore_visibility(req))

    def start(self, preview=False, *, from_game=False):
        if self.busy(): return
        self.drag_summary=''
        self.stop_event.clear()
        stage='起奏预检'
        try:
            score = parse(self.sequence.get('1.0', 'end-1c'))
            if preview: return self.launch(score,None,None,{},None)
            if not self.adapters: raise ValueError(UNSUPPORTED)
            if self.locked: raise ValueError('上次定向释放失败，请人工复位面板后再重开控制器')
            if not self.win: raise ValueError('系统不支持安全的客户区定位，仅可预演')
            owner=self.win.u.GetAncestor(self.root.winfo_id(),2)
            if not owner or self.win.u.GetForegroundWindow()!=owner: raise ValueError('控制器不在前台，已取消')
            now=time.monotonic()
            req={'owner':owner,'score':score,'t0':now,'deadline':now+(15 if from_game else 1.5),
                 'f8':from_game,'f8_down':bool(self.win.u.GetAsyncKeyState(0x77)&0x8000) if from_game else False,
                 'last':None,'hwnd':None,'wanted':None,'yielded':False,'stage':'游戏内 F8' if from_game else '前台交接'}
            self.pending=req
            if from_game:
                self.status.set('当前短谱已就绪：15 秒内在游戏按一次 F8；F12 取消，不会自动起奏')
            else:
                stage='后台发现'; self._write('R4.3 | 谱面通过 | 开始查找唯一游戏主窗')
                wanted=self.win.discover(self.adapters); select_adapter(self.adapters,wanted)
                req['wanted']=wanted; stage='请求前台'
                self._write('后台发现通过 | 已核实安装路径、进程和主窗，尚未采集/投递')
                self.win.request_foreground(owner,wanted)
                req['deadline']=time.monotonic()+1.5
            self._write('R4.3 | '+('等待一次 F8' if from_game else '已申请激活唯一目标，等待核实前台'))
            self.advance(req)
        except Exception as exc:
            self.pending=None; self.refused(stage,exc)

    def refused(self,stage,exc,geometry=None,expected=None):
        text=f'未开始 [{stage}]：{exc}（未投递）'
        self.drag_summary='\n'.join(filter(None,['轨区交接 R4.3',expected,geometry,text,'未进入演奏，无收件 HWND、游标跟随采样或按/移/放记录。按下 0，移动 0，释放 0。']))
        self.status.set(text); self._write(text)

    def advance(self,req):
        """Yield to Tk between foreground samples. No sleep, focus stealing or background input."""
        if self.pending is not req: return
        win=self.win
        try:
            if self.stop_event.is_set() or win.u.GetAsyncKeyState(0x7b)&0x8001: raise Stopped('用户停止 / F12')
            now=time.monotonic(); fg=win.u.GetForegroundWindow()
            if req['hwnd'] is not None and fg!=req['hwnd']: raise Stopped('已核实的游戏失焦，取消重试')
            if req['yielded'] and now>=req['cover_until']: raise Stopped('本程序退场/轨区准备超时：'+req.get('cover_reason','未确认无遮挡'))
            if not req['yielded'] and not req['f8'] and now>=req['deadline']:
                reason=('前台 HWND 为空' if not fg else '前台仍是控制器' if fg==req['owner'] else
                        '游戏主窗仍未还原' if req['last']=='restore' else '控制器遮挡未消退' if req['last']=='cover' else '未在期限内确认游戏前台')
                raise Stopped('已找到游戏，但'+reason+'，前台激活未确认；可改选一次性 F8')
            if req['f8'] and not req.get('triggered'):
                if now>=req['deadline']: raise Stopped('一次性 F8 已过期')
                down=bool(win.u.GetAsyncKeyState(0x77)&0x8000); edge=down and not req['f8_down']; req['f8_down']=down
                if not edge: self.root.after(25, self.advance, req); return
                if not fg or fg==req['owner']: raise Stopped('按 F8 时游戏不在前台')
                req['triggered']=True
            elif not fg or fg==req['owner'] or fg==win.u.GetShellWindow() or win.controller_window(fg) is True:
                reason=('前台 HWND 为空' if not fg else '前台暂为系统桌面' if fg==win.u.GetShellWindow() else '前台仍是控制器')
                if reason!=req['last']: self._write(f'前台交接 | {reason}'); req['last']=reason
                self.root.after(25,self.advance,req); return
            req['stage']='前台身份'
            if req['wanted'] is not None and fg!=req['wanted'].hwnd:
                raise Stopped('系统前台不是刚找到的游戏主窗，未重新选择')
            ident=win.identity(fg); adapter=select_adapter(self.adapters,ident); win.unique(ident)
            if req['wanted'] is not None and ident!=req['wanted']: raise Stopped('激活后游戏实例已改变')
            if req['hwnd'] is not None and ident!=req['identity']: raise Stopped('游戏窗口实例已改变')
            req['stage']='客户区'
            if req['wanted'] is not None and win.u.IsIconic(fg):
                req['stage']='等待还原'; req['last']='restore'
                self.root.after(25,self.advance,req); return
            target=win.capture()
            if (target.hwnd!=fg or target.pid!=ident.pid or win.u.GetForegroundWindow()!=fg
                    or win.identity(fg)!=ident): raise Stopped('核验时前台实例已改变')
            if req['hwnd'] is None:
                req['expected']=f'已核验游戏主窗 HWND={fg:#x} PID={ident.pid}；预期目标，尚未投递，不是实际收件回执'
                self._write(req['expected'])
                req['geometry']=f'前台身份通过 | 客户区 {target.box[2]}×{target.box[3]}，DPI {target.dpi}，标题'+('非空' if target.title else '为空（不影响身份校验）')
                self._write(req['geometry'])
            req['hwnd'],req['identity']=fg,ident
            ab_mode=str(req.get('mode','')).startswith('ab_')
            ab_initial_state=None
            pre_state=None
            if not req['yielded'] and req['last']!='cover':
                req['stage']='面板与音位'
                pre_deadline=time.monotonic()+3.0; pre_last=None
                while time.monotonic()<pre_deadline:
                    try:
                        pre_state=adapter.observe(win,target); break
                    except Exception as exc:
                        pre_last=exc; time.sleep(.05)
                if pre_state is None:
                    raise pre_last or Stopped('演奏前置轨道暂时无法识别')
                points=pre_state.points
                if ab_mode: req['ab_initial_state']=pre_state
                else: req['pre_state']=pre_state
                self._write('演奏前置轨道已确认，准备隐藏控制器')
            if not req['yielded'] or req['last']=='cover':
                req['stage']='控制器退场'; self.hide_visibility(req)
                win.check(target)
            req['stage']='面板与音位'
            if pre_state is None:
                try: points=adapter.layout(win,target)
                except ControllerCover as exc:
                    req['cover_reason']=str(exc)
                    if time.monotonic()>=req['cover_until']: raise
                    if req['last']!='cover': self._write('面板检查 | 等待本程序退场：'+str(exc)); req['last']='cover'
                    self.root.after(25,self.advance,req); return
            win.check(target)
            if str(req.get('mode','')).startswith('ab_'):
                self._write(f'A/B 面板与音位通过 | 准备开始人工采样')
                initial_state=req.get('ab_initial_state') or req.get('pre_state') or adapter.observe(win,target)
                points=initial_state.points
                self.launch_ab_test(ident,target,points,adapter,req,initial_state); self.pending=None
            else:
                resolve(req['score'],points,lambda p:None)
                self._write(f'面板与音位通过 | 起奏准备耗时 {time.monotonic()-req["t0"]:.2f}s，准备执行（尚未投递）')
                self.launch(req['score'],ident,target,points,adapter,pre_state); self.pending=None
        except Exception as exc:
            self.pending=None
            self.refused(req['stage'],exc,req.get('geometry'),req.get('expected'))
            if req['yielded']: self.restore_visibility(req)

    def launch(self,score,ident,target,points,adapter,initial_state=None):
        self.status.set('只预演（无系统输入）' if ident is None else '执行短谱 · F12 急停')
        self.worker = threading.Thread(target=self._play, args=(score, ident, target, points, adapter,initial_state)); self.worker.start()

    def _play(self, score, ident, target, points, adapter,initial_state=None):
        live = ident is not None
        win = self.win if live else None
        rail = live and getattr(adapter,'rail_drag',False) is True
        endpoints = {}; next_panel = float('inf'); next_instances = float('inf')
        hidden=getattr(self,'hidden_req',None)
        cover_until=hidden['cover_until'] if hidden and hidden.get('identity')==ident else 0
        waiting=False
        def observe():
            nonlocal waiting
            while True:
                try: return adapter.observe(win,target,probe=trace) if rail else adapter.layout(win,target)
                except ControllerCover as exc:
                    # Only before the first DOWN, same verified game and same bounded
                    # UI handoff. Never recover or start another note after losing focus.
                    stop_check(); win.check(target)
                    if mouse.sent[0] or time.monotonic()>=cover_until: raise
                    if not waiting: self._write('执行前复核 | 本程序退场中，尚未投递：'+str(exc)); waiting=True
                    self.stop_event.wait(.025); stop_check(); win.check(target)
        trace=RailTrace(target,endpoints,self._write,root_identity=ident,
                        transport=getattr(adapter,'input_mode','postmessage')) if rail else None
        def instances():
            nonlocal next_instances
            win.unique(ident); next_instances = time.monotonic() + .25
        def panel(allow_confirm=True):
            nonlocal next_panel
            win.check(target)
            observation=observe(); state=observation if rail else None
            if rail:
                w,h=target.box[2:]
                if state.points.keys()!=points.keys() or any(abs(x-state.points[k][0])>w/320 or abs(y-state.points[k][1])>h/180 for k,(x,y) in points.items()):
                    raise Stopped('竖轨或刻度移动，已停止')
                if mouse.held and mouse.moved_at and time.monotonic()-mouse.moved_at>.25:
                    expected=next((p for p,ep in endpoints.items() if ep==mouse.held),None)
                    if expected and abs(state.knob[1]-expected[1])>h/120:
                        # A slow capture/detection starting before 250 ms cannot be used
                        # as evidence of the position AFTER 250 ms. One read-only sample,
                        # no input retry; all checks, including the note deadline, still apply.
                        if allow_confirm and trace.last[0]-mouse.moved_at<.25:
                            stop_check(); win.check(target)
                            return panel(False)
                        raise Stopped('未见游标在核验时到达目标：'+trace.reason())
            elif observation != points: raise Stopped('面板音区布局已改变，已停止')
            next_panel = time.monotonic() + .05
            return state
        def pre_down():
            if mouse.held is not None:
                grab=mouse.held; state=None
            else:
                state=initial_state or observe()
                grab=win.endpoint(target,state.knob) if rail else None
            if state is not None:
                for point, ep in endpoints.items():
                    if win.endpoint(target, point) != ep:
                        raise Stopped('接收控件或客户区坐标已变化，已停止')
            # Check physical mouse buttons only before the first synthetic
            # press. After SendInput releases its own button, Windows can keep
            # the asynchronous button state high for the next scheduling tick.
            # Rechecking it before every note falsely stops a valid legato run.
            keys = (16, 17, 18, 91, 92)  # Shift/Ctrl/Alt/Win always remain unsafe
            if not mouse.sent[0]:
                keys = (1, 2, 4, 5, 6, *keys)
            names = {1:'鼠标左键',2:'鼠标右键',4:'鼠标中键',5:'鼠标X1',6:'鼠标X2',
                     16:'Shift',17:'Ctrl',18:'Alt',91:'左Win',92:'右Win'}
            pressed = [names[k] for k in keys if win.u.GetAsyncKeyState(k) & 0x8000]
            if pressed:
                raise Stopped('请先松开鼠标按键和修饰键（检测到：'+ '、'.join(pressed) +'）')
            if rail:
                if state is not None: trace.grab=state.knob
                trace.recv_dpi[grab[0].hwnd]=win.u.GetDpiForWindow(grab[0].hwnd)
                trace.thread_capture=win.thread_capture(ident,grab[0])
                return grab
        def stop_check():
            if self.stop_event.is_set() or (win and win.u.GetAsyncKeyState(0x7B) & 0x8001):
                raise Stopped('用户停止 / F12')
        mouse_class = SystemRailMouse if rail and getattr(adapter,'input_mode','postmessage') == 'system' else RailMouse
        if rail:
            self._write('执行输入链路 | '+('真实虚拟鼠标（SendInput）' if mouse_class is SystemRailMouse else '窗口消息（PostMessageW）'))
        if rail:
            mouse_kwargs={'evidence':lambda ep: win.endpoint_evidence(target,ep)}
            if mouse_class is SystemRailMouse:
                mouse_kwargs['observe_knob']=lambda: observe().knob
                mouse_kwargs['diagnostic']=lambda text: self._write(text)
            mouse=mouse_class(win,ident,pre_down,self.action_gate,stop_check,trace,**mouse_kwargs)
        else:
            mouse=WindowMouse(win,ident,pre_down)
        checked_once=False
        def guard():
            nonlocal checked_once
            stop_check()
            if live:
                if win.u.GetForegroundWindow()!=target.hwnd: raise Stopped('游戏已失焦')
                if not checked_once:
                    win.check(target); checked_once=True
        def notify(note, point, duration):
            dest = f' → {points.get(note.pitch, "预演")}' if note.pitch else ''
            zone = f' [{pitch_zone(note.pitch)}]' if note.pitch else ''
            self._write(f'{note.where} {note.pitch or "休止"}{zone}{dest} · {note.beats:g} 拍 / {duration:g} 秒')
        result = ('已投递窗口消息（仅表示进入目标线程队列，未证明游戏接收或发声）'
                  if live else '预演完成')
        try:
            if live:
                guard()
                def preflight(p):
                    stop_check()
                    if p not in endpoints: endpoints[p] = win.endpoint(target, p)
                calibrated = resolve(score, points, preflight)
                events = [(n, endpoints[p] if p is not None else None) for n, p in calibrated]
                recipients=sorted({e[0].hwnd for e in endpoints.values()})
                if recipients: self._write('执行前复核通过 | 预期收件 HWND='+', '.join(hex(h) for h in recipients)+'（尚未投递）')
                seen=[]
                for note in score.notes:
                    if note.pitch and note.pitch not in seen:
                        seen.append(note.pitch)
                mapping='；'.join(f'{p}[{pitch_zone(p)}]→x={points[p][0]},y={points[p][1]}' for p in seen)
                if mapping: self._write('谱面音位映射（按画面实测，不按等距猜测） | '+mapping)
            else:
                events = [(n, None) for n in score.notes]
            perform(events, score.bpm, mouse, guard, notify, self.stop_event.wait, legato=rail)
            if live and not any(mouse.sent): result='已完成：全段休止，未投递鼠标消息'
        except (Stopped, ValueError, OSError) as exc: result = f'已停止：{exc}'
        except Exception as exc: result = f'异常中止：{exc}'
        finally:
            try: mouse.release()
            except Exception:
                result = '定向释放失败；已禁止演奏，请人工复位游戏面板后重开控制器。'
                self.locked = True  # block live immediately, before the UI drains its queue
            if live:
                counts='窗口成功入队计数（非发声回执） | 按下 %d，移动 %d，释放 %d' % tuple(mouse.sent)
                if trace: self.drag_summary='\n'.join(['轨区交接 R4.3',*trace.finish(),counts,result])
                self._write(counts)
            self.log_queue.put(('status', result))

    def stop(self):
        self.stop_event.set()  # cancel also during identity checks; drain any in-flight post
        with self.action_gate: pass
        req=getattr(self,'pending',None); self.pending=None
        if req and req['yielded']: self.restore_visibility(req)
        self.status.set('已请求停止')

    def close(self):
        self.closing=True
        self.stop()
        if self.worker and self.worker.is_alive(): self.root.after(20, self.close)
        else: self.root.destroy()


def main():
    if sys.argv[1:2] == ['--preview'] and len(sys.argv) == 3:
        from pathlib import Path
        try:
            score = parse(Path(sys.argv[2]).read_text(encoding='utf-8-sig'))
        except (ValueError, OSError) as exc: sys.exit(str(exc))
        for n in score.notes:
            print(f'{n.where} {n.pitch or "休止"}: {n.beats:g} 拍 / {n.beats * 60 / score.bpm:g} 秒')
        return
    single_modes = {
        '--single-note': '@bpm=60\n1',
        '--single-note-up': "@bpm=60\n1'",
        '--single-note-down': '@bpm=60\n1,',
    }
    single_args=tuple([mode] for mode in single_modes)
    if sys.argv[1:] not in ([], ['--test-panel'], *single_args):
        sys.exit('用法：无参数 | --preview 曲谱.txt | --test-panel | --single-note | --single-note-up | --single-note-down')
    live_available = False
    if sys.platform == 'win32':
        # 先于 Tk 启用逐屏 DPI，不能保证物理像素时仅开放预演。
        u = ctypes.windll.user32
        if hasattr(u, 'SetProcessDpiAwarenessContext'):
            pmv2 = ctypes.c_void_p(-4)
            u.SetProcessDpiAwarenessContext(pmv2)
            u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
            u.AreDpiAwarenessContextsEqual.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
            live_available = bool(u.AreDpiAwarenessContextsEqual(u.GetThreadDpiAwarenessContext(), pmv2))
    root = tk.Tk()
    if sys.argv[1:] == ['--test-panel']:
        build_test_panel(root)
    else:
        app=App(root, live_available)
        if sys.argv[1:] in single_args:
            mode=sys.argv[1]
            app.sequence.delete('1.0','end')
            app.sequence.insert('1.0',single_modes[mode])
            label={'--single-note':'中音 1','--single-note-up':'上移升音 1\'','--single-note-down':'下移降音 1,'}[mode]
            app.status.set(f'单音测试已就绪：只会尝试{label}。确认游戏唢呐面板已打开后再点“开始演奏”。')
    root.mainloop()


def build_test_panel(root):
    root.title('唢呐输入验收板（无游戏）')
    holder = ttk.Frame(root,width=56,height=56); holder.pack(); holder.pack_propagate(False)
    marker = tk.Canvas(holder, width=56, height=56, background='white', highlightthickness=0)
    marker.pack(); marker_on = True
    for i in range(0, 56, 4):
        for j in range(0, 56, 4):
            if (i+j) % 8 == 0: marker.create_rectangle(i,j,i+4,j+4, fill='black', outline='', tags='icon')
    def toggle():
        nonlocal marker_on
        marker_on = not marker_on
        if marker_on: marker.pack()
        else: marker.pack_forget()
    ttk.Button(root, text='开 / 关模拟面板标记', command=toggle).pack()
    log = tk.Listbox(root, height=8, width=52); pads = []
    def record(n, action):
        log.insert('end', f'{time.monotonic():.3f} 秒：{action} {n}'); log.see('end')
    for n in range(1, 8):
        pad = ttk.Label(root, text=f'音 {n}', padding=8, relief='ridge', anchor='center'); pad.pack(fill='x'); pads.append(pad)
        for event, action in [('<ButtonPress-1>', '按下'), ('<ButtonRelease-1>', '释放')]:
            pad.bind(event, lambda e, n=n, a=action: record(n, a))
    log.pack()
    return marker, pads, log, toggle


if __name__ == "__main__": main()

