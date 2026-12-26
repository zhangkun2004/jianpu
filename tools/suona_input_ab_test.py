#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人工鼠标拖动与 SendInput 的单次竖轨 A/B 对照。

只做一个起点到相邻上方音位的拖动，不播放曲谱，不保存画面。
"""
from __future__ import annotations

import json
import ctypes
import sys
import time
import tkinter as tk
from tkinter import messagebox
from pathlib import Path

from suona_control_prototype import Windows
from suona_rail_live import RailAdapter
from suona_window import select_adapter

VK_LBUTTON = 1

def button_down(win):
    return bool(win.u.GetAsyncKeyState(VK_LBUTTON) & 0x8000)

def observe(win, adapter, target):
    return adapter.observe(win, target)

def collect_drag(win, adapter, target, *, wait_timeout=60.0):
    root=tk.Tk(); root.withdraw()
    try:
        messagebox.showinfo('唢呐 A/B 对照', '请点击确定后切回游戏，在竖轨上用真实鼠标按住当前游标，向上拖到相邻刻度后松开。', parent=root)
    finally:
        root.destroy()
    while button_down(win):
        time.sleep(.01)
    print('请在游戏竖轨中按住当前游标，向上拖到相邻刻度后松开。')
    deadline=time.monotonic()+wait_timeout
    while not button_down(win):
        if time.monotonic() >= deadline:
            raise TimeoutError('等待人工鼠标按下超时')
        if win.u.GetForegroundWindow()!=target.hwnd:
            raise RuntimeError('游戏失去前台，请保持游戏在前台后重试')
        time.sleep(.01)
    start_state=observe(win,adapter,target)
    pointer_start=win.cursor()
    rows=[]
    while button_down(win):
        state=observe(win,adapter,target)
        rows.append((time.monotonic(),state.knob[1],win.cursor()))
        time.sleep(.02)
    end_state=observe(win,adapter,target)
    ys=[row[1] for row in rows]
    return {'visual_start_y':start_state.knob[1],'visual_end_y':end_state.knob[1],
            'visual_min_y':min(ys) if ys else None,'visual_max_y':max(ys) if ys else None,
            'pointer_start':pointer_start,'pointer_end':win.cursor(),'samples':len(rows)}

def choose_upper(state):
    start_y=state.knob[1]
    candidates=[(p[1],name,p) for name,p in state.points.items() if p[1] < start_y]
    if not candidates:
        raise RuntimeError('当前游标已经在最上方，无法选择上方相邻音位')
    y,name,point=max(candidates,key=lambda item:item[0])
    return name,point

def collect_sendinput(win, adapter, target):
    state=observe(win,adapter,target)
    name,dest=choose_upper(state)
    start=state.knob
    original=win.cursor()
    samples=[]
    try:
        win.system_move(target.screen(start)); win.system_button(True)
        time.sleep(.08)
        for _ in range(8):
            state=observe(win,adapter,target); samples.append((state.knob[1],win.cursor())); time.sleep(.02)
        win.system_drag_to(target.screen(dest),steps=8)
        for _ in range(12):
            state=observe(win,adapter,target); samples.append((state.knob[1],win.cursor())); time.sleep(.02)
        end=observe(win,adapter,target)
    finally:
        win.system_button(False); win.restore_cursor(original,target)
    return {'target_note':name,'requested_start':start,'requested_dest':dest,
            'visual_start_y':samples[0][0] if samples else None,'visual_end_y':end.knob[1],
            'visual_min_y':min(y for y,_ in samples) if samples else None,
            'visual_max_y':max(y for y,_ in samples) if samples else None,
            'pointer_start':samples[0][1] if samples else None,'pointer_end':win.cursor(),
            'samples':len(samples)}

def main():
    if sys.platform != 'win32': raise SystemExit('此对照测试只支持 Windows')
    win=Windows(); adapter=RailAdapter()
    ident=win.discover((adapter,)); select_adapter((adapter,),ident)
    target=win.capture()
    if win.u.GetForegroundWindow()!=target.hwnd: raise SystemExit('请先让游戏保持前台')
    print(f'目标已核实 HWND={target.hwnd:#x} PID={target.pid} 客户区={target.box[2:]}')
    manual=collect_drag(win,adapter,target)
    print('人工拖动完成，准备发送一次 SendInput 对照。'); time.sleep(.5)
    automated=collect_sendinput(win,adapter,target)
    result={'manual':manual,'sendinput':automated}
    out=Path.cwd()/'suona_input_ab_result.json'
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2)); print(f'结果已写入 {out}')

if __name__ == '__main__':
    main()
